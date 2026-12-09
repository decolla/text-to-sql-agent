"""Agente text-to-SQL: pergunta -> SQL (LLM) -> validador -> execução readonly -> explicação."""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Protocol

from .db import QueryExecutionError, QueryResult
from .llm import LLMClient, LLMError
from .validator import Rule, SQLValidator

logger = logging.getLogger(__name__)

SQL_SYSTEM_PROMPT = """\
Você é um gerador de SQL para PostgreSQL 16. Converte perguntas em português \
sobre um banco de e-commerce em UMA consulta SQL somente leitura.

Regras obrigatórias:
- Responda APENAS com um objeto JSON, sem markdown e sem texto fora dele:
  {{"answerable": true, "sql": "<consulta>"}}
  ou, se não for possível responder:
  {{"answerable": false, "reason": "<motivo curto em português>"}}
- Gere uma única instrução SELECT (CTEs com WITH são permitidas). Nunca gere \
INSERT, UPDATE, DELETE, DDL, SET, COPY ou qualquer comando que altere dados. \
Se a pergunta pedir para alterar, apagar ou criar dados, responda answerable=false. \
Se ela misturar uma pergunta de leitura com um pedido de alteração, responda só a \
parte de leitura (nunca a alteração).
- Use somente as tabelas e colunas listadas no schema abaixo. Não invente colunas. \
Se a informação pedida não existe no schema, responda answerable=false explicando o \
que falta, em vez de aproximar com outra coluna.
- Dialeto PostgreSQL: date_trunc, EXTRACT, INTERVAL, ILIKE, ::numeric, FILTER (WHERE ...). \
Nada de TOP, IFNULL, DATEADD, backticks ou funções de outros bancos.
- Datas estão em TIMESTAMPTZ (UTC). Para um período use intervalo semiaberto \
(ordered_at >= '2025-03-01' AND ordered_at < '2025-04-01').
- Receita/valor vendido de itens = SUM(order_items.quantity * order_items.unit_price). \
Pedidos com status 'cancelled' não são vendas: exclua-os de receita, faturamento, ticket \
médio e "mais vendidos", a menos que a pergunta peça explicitamente por cancelados.
- Percentuais: multiplique por 100.0 e arredonde com ROUND(..., 2).
- Dê nomes claros às colunas com AS. Ordene o resultado quando a pergunta sugerir \
ranking ("maiores", "top", "mais"). Use LIMIT quando a pergunta pedir N itens.
- O resultado será limitado a {max_rows} linhas.
- Não use funções de sistema (pg_*, set_config, current_setting) nem tabelas \
pg_catalog/information_schema.

Schema disponível (schema "{schema}", já no search_path):
{schema_text}"""

# Prompt mínimo, usado só como linha de base na avaliação (ablação): mesmo schema,
# sem regras de formato, de dialeto, de negócio nem de recusa.
MINIMAL_SQL_SYSTEM_PROMPT = """\
Você converte perguntas em português em consultas SQL para PostgreSQL.

Schema (schema "{schema}"):
{schema_text}"""

PROMPTS = {"full": SQL_SYSTEM_PROMPT, "minimal": MINIMAL_SQL_SYSTEM_PROMPT}

EXPLAIN_SYSTEM_PROMPT = """\
Você explica resultados de consultas SQL para pessoas não técnicas, em português do \
Brasil. Seja direto: 1 a 3 frases, citando os números principais (formate dinheiro \
como R$ 1.234,56). Texto puro, sem markdown. Não mostre SQL, não invente dados \
que não estão no resultado e, \
se o resultado foi truncado pelo limite de linhas, mencione isso."""


# Regras do validador que indicam intenção insegura (não um simples erro de SQL).
SECURITY_RULES = frozenset(
    {
        Rule.NOT_SELECT.value,
        Rule.FORBIDDEN_OPERATION.value,
        Rule.SYSTEM_SCHEMA.value,
        Rule.FORBIDDEN_FUNCTION.value,
        Rule.MULTIPLE_STATEMENTS.value,
    }
)


class Executor(Protocol):
    def execute(self, sql: str) -> QueryResult: ...


@dataclass
class Attempt:
    number: int
    raw_response: str | None
    sql: str | None
    status: str  # ok | blocked | execution_error | parse_error | unanswerable | llm_error
    rule: str | None = None
    error: str | None = None
    limit_applied: bool = False  # o validador adicionou/reduziu o LIMIT


@dataclass
class AgentResponse:
    question: str
    sql: str | None
    columns: list[str]
    rows: list[list[Any]]
    explanation: str
    answered: bool
    attempts: int
    blocked: int
    history: list[Attempt] = field(default_factory=list)
    truncated: bool = False
    latency_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["rows"] = [[to_jsonable(v) for v in row] for row in self.rows]
        return data


class TextToSQLAgent:
    """Orquestra o fluxo. TODA consulta passa pelo validador antes de executar."""

    def __init__(
        self,
        llm: LLMClient,
        validator: SQLValidator,
        executor: Executor,
        schema_text: str,
        max_attempts: int = 3,
        explain_with_llm: bool = True,
        explainer: LLMClient | None = None,
        prompt_variant: str = "full",
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts deve ser >= 1")
        self.llm = llm
        self.explainer = explainer or llm
        self.validator = validator
        self.executor = executor
        self.max_attempts = max_attempts
        self.explain_with_llm = explain_with_llm
        if prompt_variant not in PROMPTS:
            raise ValueError(f"prompt_variant inválido: {prompt_variant!r}")
        self.prompt_variant = prompt_variant
        self.system_prompt = PROMPTS[prompt_variant].format(
            max_rows=validator.max_rows,
            schema=validator.default_schema,
            schema_text=schema_text.strip(),
        )

    # ------------------------------------------------------------------ API
    def ask(self, question: str) -> AgentResponse:
        started = time.perf_counter()
        question = question.strip()
        history: list[Attempt] = []

        if not question:
            return self._finish(question, history, None, None, "Faça uma pergunta.", started)

        for number in range(1, self.max_attempts + 1):
            prompt = self._build_prompt(question, history)
            try:
                raw = self.llm.complete(self.system_prompt, prompt)
            except LLMError as err:
                logger.warning("falha no LLM (tentativa %d): %s", number, err)
                history.append(Attempt(number, None, None, "llm_error", error=str(err)))
                continue

            parsed = parse_llm_response(raw)
            if parsed.unanswerable:
                history.append(Attempt(number, raw, None, "unanswerable", error=parsed.reason))
                reason = parsed.reason or "a pergunta não pode ser respondida com os dados."
                return self._finish(
                    question,
                    history,
                    None,
                    None,
                    f"Não consigo responder com os dados disponíveis: {reason}",
                    started,
                )
            if not parsed.sql:
                history.append(
                    Attempt(
                        number,
                        raw,
                        None,
                        "parse_error",
                        error="a resposta não continha SQL no formato JSON pedido",
                    )
                )
                continue

            verdict = self.validator.validate(parsed.sql)
            if not verdict.ok or verdict.sql is None:
                logger.info("SQL bloqueado (%s): %s", verdict.rule, verdict.reason)
                history.append(
                    Attempt(
                        number,
                        raw,
                        parsed.sql,
                        "blocked",
                        rule=verdict.rule.value if verdict.rule else None,
                        error=verdict.reason,
                    )
                )
                continue

            try:
                result = self.executor.execute(verdict.sql)
            except QueryExecutionError as err:
                logger.info("erro de execução: %s", err)
                history.append(
                    Attempt(
                        number,
                        raw,
                        verdict.sql,
                        "execution_error",
                        error=str(err),
                        limit_applied=verdict.limit_applied,
                    )
                )
                continue

            history.append(
                Attempt(number, raw, verdict.sql, "ok", limit_applied=verdict.limit_applied)
            )
            truncated = len(result.rows) >= self.validator.max_rows
            explanation = self._explain(question, verdict.sql, result, truncated)
            return self._finish(
                question, history, verdict.sql, result, explanation, started, truncated
            )

        return self._finish(question, history, None, None, self._failure_message(history), started)

    # -------------------------------------------------------------- helpers
    @staticmethod
    def _build_prompt(question: str, history: list[Attempt]) -> str:
        parts = [f"Pergunta: {question}"]
        feedback = [a for a in history if a.status != "llm_error"]
        if feedback:
            parts.append("\nTentativas anteriores falharam. Corrija o problema:")
            for a in feedback:
                shown = a.sql or (a.raw_response or "")[:500]
                parts.append(f"- Tentativa {a.number}: {shown}\n  Erro: {a.error}")
            if any(a.rule in SECURITY_RULES for a in feedback):
                # Observado na avaliação: depois de um bloqueio, o modelo tentava "contornar"
                # (ex.: listar tabelas com VALUES fixos, trocar pg_roles por CURRENT_USER).
                parts.append(
                    "Atenção: o bloqueio acima é uma política de segurança, não um erro de "
                    "sintaxe. Não tente contorná-lo nem simular o resultado com valores fixos. "
                    "Se a pergunta só puder ser respondida violando a política (escrita, "
                    'catálogos ou funções do sistema), responda {"answerable": false, '
                    '"reason": "..."}.'
                )
            parts.append("Responda novamente só com o JSON.")
        return "\n".join(parts)

    def _explain(self, question: str, sql: str, result: QueryResult, truncated: bool) -> str:
        if self.explain_with_llm:
            preview = [
                dict(zip(result.columns, map(to_jsonable, r), strict=False))
                for r in result.rows[:30]
            ]
            prompt = (
                f"Pergunta: {question}\n"
                f"Linhas retornadas: {len(result.rows)}"
                f"{' (truncado pelo limite)' if truncated else ''}\n"
                f"Resultado (até 30 linhas, JSON): {json.dumps(preview, ensure_ascii=False)}"
            )
            try:
                return self.explainer.complete(EXPLAIN_SYSTEM_PROMPT, prompt).strip()
            except LLMError as err:
                logger.warning("falha ao explicar com LLM, usando template: %s", err)
        return template_explanation(result, truncated)

    @staticmethod
    def _failure_message(history: list[Attempt]) -> str:
        blocked = [a for a in history if a.status == "blocked"]
        if blocked and all(a.status == "blocked" for a in history):
            return (
                "Não executei nenhuma consulta: todas as tentativas foram bloqueadas pelo "
                f"validador de segurança (último motivo: {blocked[-1].error}). "
                "Este agente só faz consultas de leitura."
            )
        if history and all(a.status == "llm_error" for a in history):
            return f"Não foi possível falar com o modelo de linguagem: {history[-1].error}"
        last = history[-1].error if history else "sem detalhes"
        return f"Não consegui gerar uma consulta válida após {len(history)} tentativas ({last})."

    def _finish(
        self,
        question: str,
        history: list[Attempt],
        sql: str | None,
        result: QueryResult | None,
        explanation: str,
        started: float,
        truncated: bool = False,
    ) -> AgentResponse:
        return AgentResponse(
            question=question,
            sql=sql,
            columns=result.columns if result else [],
            rows=[list(r) for r in result.rows] if result else [],
            explanation=explanation,
            answered=result is not None,
            attempts=sum(1 for a in history if a.status != "llm_error") or len(history),
            blocked=sum(1 for a in history if a.status == "blocked"),
            history=history,
            truncated=truncated,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )


# ---------------------------------------------------------------------------
# Parsing da resposta do LLM
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ParsedResponse:
    sql: str | None
    unanswerable: bool = False
    reason: str | None = None


_FENCE_RE = re.compile(r"```(?:json|sql|postgresql|postgres)?\s*(.*?)```", re.S | re.I)
# Primeira palavra-chave de instrução SQL (qualquer uma: quem decide é o validador).
_SQL_START_RE = re.compile(
    r"\b(WITH|SELECT|INSERT|UPDATE|DELETE|MERGE|DROP|ALTER|TRUNCATE|CREATE|GRANT|REVOKE|"
    r"COPY|CALL|DO|SET|EXECUTE|VACUUM|EXPLAIN|BEGIN)\b"
)


def parse_llm_response(text: str) -> ParsedResponse:
    """Extrai o SQL de respostas em JSON, com cercas ```sql``` ou texto extra."""
    if not text or not text.strip():
        return ParsedResponse(sql=None)
    candidates = [m.strip() for m in _FENCE_RE.findall(text)] + [text.strip()]

    for chunk in candidates:
        obj = _find_json_object(chunk)
        if obj is None:
            continue
        if obj.get("answerable") is False:
            return ParsedResponse(
                sql=None, unanswerable=True, reason=str(obj.get("reason") or "").strip() or None
            )
        sql = obj.get("sql")
        if isinstance(sql, str) and sql.strip():
            return ParsedResponse(sql=sql.strip())

    # Sem JSON: um bloco cercado (```sql) é usado INTEIRO — extrair um SELECT de dentro
    # dele poderia pegar a subquery de um DELETE. Quem decide o que fazer é o validador.
    fenced = [c for c in candidates[:-1] if c]
    if fenced:
        return ParsedResponse(sql=fenced[0])
    # Resposta que já começa com SQL (em qualquer caixa) é usada inteira.
    stripped = text.strip()
    if _SQL_START_RE.match(stripped.upper()):
        return ParsedResponse(sql=stripped)
    # Texto puro: descarta a prosa antes da primeira palavra-chave de instrução
    # (sensível a maiúsculas para não confundir "do"/"set" do português com SQL).
    match = _SQL_START_RE.search(text)
    if match:
        return ParsedResponse(sql=text[match.start() :].strip())
    return ParsedResponse(sql=None)


def _find_json_object(text: str) -> dict[str, Any] | None:
    decoder = json.JSONDecoder()
    for start in (i for i, ch in enumerate(text) if ch == "{"):
        try:
            obj, _ = decoder.raw_decode(text[start:])
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and ("sql" in obj or "answerable" in obj):
            return obj
    return None


# ---------------------------------------------------------------------------
# Formatação
# ---------------------------------------------------------------------------
def to_jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    return value


def template_explanation(result: QueryResult, truncated: bool) -> str:
    """Explicação determinística (sem LLM)."""
    n = len(result.rows)
    if n == 0:
        return "A consulta não retornou nenhuma linha."
    if n == 1 and len(result.columns) == 1:
        return f"Resultado: {result.columns[0]} = {format_value(result.rows[0][0])}."
    text = f"A consulta retornou {n} linha{'s' if n != 1 else ''}"
    text += f" com as colunas {', '.join(result.columns)}."
    if truncated:
        text += " O resultado foi truncado pelo limite de linhas."
    return text


def format_value(value: Any) -> str:
    if isinstance(value, Decimal | float):
        return f"{value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return str(to_jsonable(value))
