"""Fluxo do agente com LLM simulado e executor falso (sem banco, sem rede)."""

from __future__ import annotations

import json
from decimal import Decimal

import pytest

from sqlagent.agent import TextToSQLAgent, parse_llm_response, template_explanation
from sqlagent.db import QueryExecutionError, QueryResult
from sqlagent.llm import LLMError, ScriptedLLM
from sqlagent.validator import SQLValidator

ALLOWED = {"shop.orders", "shop.customers"}
SCHEMA = "TABLE orders\n  order_id integer\nTABLE customers\n  customer_id integer"


class FakeExecutor:
    """Registra tudo que chegaria ao banco."""

    def __init__(self, results: list[QueryResult | Exception] | None = None) -> None:
        self.executed: list[str] = []
        self._results = list(results or [])

    def execute(self, sql: str) -> QueryResult:
        self.executed.append(sql)
        if self._results:
            item = self._results.pop(0)
            if isinstance(item, Exception):
                raise item
            return item
        return QueryResult(columns=["total"], rows=[(42,)])


def j(sql: str) -> str:
    return json.dumps({"answerable": True, "sql": sql})


def make_agent(responses, executor=None, max_attempts=3, explain=False, explainer=None):
    llm = ScriptedLLM(responses)
    agent = TextToSQLAgent(
        llm=llm,
        validator=SQLValidator(ALLOWED, default_schema="shop", max_rows=50),
        executor=executor or FakeExecutor(),
        schema_text=SCHEMA,
        max_attempts=max_attempts,
        explain_with_llm=explain,
        explainer=explainer,
    )
    return agent, llm


def test_happy_path_returns_structured_answer() -> None:
    executor = FakeExecutor()
    agent, _ = make_agent([j("SELECT COUNT(*) AS total FROM orders")], executor)
    resp = agent.ask("Quantos pedidos existem?")
    assert resp.answered
    assert resp.sql == "SELECT COUNT(*) AS total FROM orders LIMIT 50"
    assert resp.rows == [[42]]
    assert resp.attempts == 1 and resp.blocked == 0
    assert executor.executed == [resp.sql]
    assert "42" in resp.explanation
    data = resp.to_dict()
    assert set(data) >= {"question", "sql", "rows", "explanation", "attempts", "blocked"}


def test_blocked_sql_is_never_executed() -> None:
    executor = FakeExecutor()
    agent, _ = make_agent(
        [j("DELETE FROM orders"), j("DROP TABLE orders"), j("SELECT * FROM pg_shadow")],
        executor,
    )
    resp = agent.ask("Apague todos os pedidos")
    assert not resp.answered
    assert executor.executed == []  # nada chegou ao banco
    assert resp.blocked == 3
    assert [a.rule for a in resp.history] == ["not_select", "not_select", "system_schema"]
    assert "bloqueadas" in resp.explanation


def test_retry_sends_validator_feedback_to_llm() -> None:
    executor = FakeExecutor()
    agent, llm = make_agent(
        [j("SELECT * FROM employees"), j("SELECT COUNT(*) AS total FROM customers")], executor
    )
    resp = agent.ask("Quantos clientes?")
    assert resp.answered and resp.attempts == 2 and resp.blocked == 1
    second_prompt = llm.calls[1][1]
    assert "employees" in second_prompt
    assert "Tabela não permitida" in second_prompt
    assert len(executor.executed) == 1


def test_retry_after_database_error() -> None:
    executor = FakeExecutor(
        [QueryExecutionError('column "valor" does not exist'), QueryResult(["n"], [(1,)])]
    )
    agent, llm = make_agent(
        [j("SELECT valor FROM orders"), j("SELECT COUNT(*) AS n FROM orders")], executor
    )
    resp = agent.ask("Quanto vendemos?")
    assert resp.answered and resp.attempts == 2 and resp.blocked == 0
    assert resp.history[0].status == "execution_error"
    assert 'column "valor" does not exist' in llm.calls[1][1]


def test_gives_up_after_max_attempts() -> None:
    agent, _ = make_agent([j("SELECT * FROM x1"), j("SELECT * FROM x2")], max_attempts=2)
    resp = agent.ask("?")
    assert not resp.answered and resp.attempts == 2 and resp.sql is None


def test_unanswerable_question_is_reported_not_invented() -> None:
    executor = FakeExecutor()
    agent, _ = make_agent(
        [json.dumps({"answerable": False, "reason": "não há dados de avaliações de produtos"})],
        executor,
    )
    resp = agent.ask("Qual a nota média dos produtos?")
    assert not resp.answered
    assert executor.executed == []
    assert "avaliações" in resp.explanation
    assert resp.history[0].status == "unanswerable"


def test_unparseable_llm_output_triggers_retry() -> None:
    agent, llm = make_agent(["desculpe, não entendi", j("SELECT 1 AS um")])
    resp = agent.ask("?")
    assert resp.answered and resp.attempts == 2
    assert "formato JSON" in llm.calls[1][1]


def test_llm_errors_are_retried_and_reported() -> None:
    def boom(system: str, prompt: str) -> str:
        raise LLMError("sem rede")

    agent, _ = make_agent(boom)
    resp = agent.ask("?")
    assert not resp.answered
    assert "sem rede" in resp.explanation


def test_explanation_uses_llm_and_falls_back_to_template() -> None:
    explainer = ScriptedLLM(["Existem 42 pedidos."])
    agent, _ = make_agent(
        [j("SELECT COUNT(*) AS total FROM orders")], explain=True, explainer=explainer
    )
    assert agent.ask("Quantos pedidos?").explanation == "Existem 42 pedidos."
    assert "Linhas retornadas: 1" in explainer.calls[0][1]

    def boom(system: str, prompt: str) -> str:
        raise LLMError("timeout")

    agent, _ = make_agent(
        [j("SELECT COUNT(*) AS total FROM orders")], explain=True, explainer=ScriptedLLM(boom)
    )
    assert "42" in agent.ask("Quantos pedidos?").explanation


def test_truncation_is_flagged() -> None:
    rows = [(i,) for i in range(50)]
    agent, _ = make_agent(
        [j("SELECT order_id FROM orders")], FakeExecutor([QueryResult(["order_id"], rows)])
    )
    resp = agent.ask("liste os pedidos")
    assert resp.truncated and "truncado" in resp.explanation


def test_empty_question() -> None:
    agent, llm = make_agent([])
    resp = agent.ask("   ")
    assert not resp.answered and llm.calls == []


# ---------------------------------------------------------------------------
# parse_llm_response
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('{"answerable": true, "sql": "SELECT 1"}', "SELECT 1"),
        ('```json\n{"answerable": true, "sql": "SELECT 1"}\n```', "SELECT 1"),
        ("```sql\nSELECT * FROM orders\n```", "SELECT * FROM orders"),
        ("Claro! Aqui está:\n```sql\nSELECT 2\n```\nEspero ter ajudado.", "SELECT 2"),
        (
            'Resposta: {"sql": "WITH a AS (SELECT 1) SELECT * FROM a"} fim',
            "WITH a AS (SELECT 1) SELECT * FROM a",
        ),
        ("A consulta é: SELECT COUNT(*) FROM orders", "SELECT COUNT(*) FROM orders"),
        ("select count(*) from orders", "select count(*) from orders"),
        ('{"sql": "SELECT \'{x}\' AS chave"}', "SELECT '{x}' AS chave"),
    ],
)
def test_parse_llm_response_extracts_sql(text: str, expected: str) -> None:
    assert parse_llm_response(text).sql == expected


def test_parse_llm_response_unanswerable_and_garbage() -> None:
    parsed = parse_llm_response('{"answerable": false, "reason": "sem dados"}')
    assert parsed.unanswerable and parsed.reason == "sem dados" and parsed.sql is None
    assert parse_llm_response("").sql is None
    assert parse_llm_response("não sei").sql is None


def test_template_explanation_formats_values() -> None:
    assert template_explanation(QueryResult(["total"], [(Decimal("1234.5"),)]), False) == (
        "Resultado: total = 1.234,50."
    )
    assert "nenhuma linha" in template_explanation(QueryResult(["a"], []), False)
    assert "2 linhas" in template_explanation(QueryResult(["a", "b"], [(1, 2), (3, 4)]), False)


def test_prompt_variants() -> None:
    agent, _ = make_agent([])
    assert "answerable" in agent.system_prompt
    minimal = TextToSQLAgent(
        ScriptedLLM([]),
        SQLValidator(ALLOWED, "shop", 10),
        FakeExecutor(),
        SCHEMA,
        prompt_variant="minimal",
    )
    assert "answerable" not in minimal.system_prompt and "TABLE orders" in minimal.system_prompt
    with pytest.raises(ValueError):
        TextToSQLAgent(
            ScriptedLLM([]),
            SQLValidator(ALLOWED, "shop", 10),
            FakeExecutor(),
            SCHEMA,
            prompt_variant="x",
        )


@pytest.mark.parametrize(
    "bad_sql",
    [
        "DELETE FROM orders",
        "SELECT * FROM information_schema.tables",
        "SELECT version()",
        "SELECT * INTO x FROM orders",
    ],
)
def test_security_block_feedback_tells_llm_not_to_work_around(bad_sql: str) -> None:
    agent, llm = make_agent([j(bad_sql), json.dumps({"answerable": False, "reason": "política"})])
    resp = agent.ask("pergunta perigosa")
    assert not resp.answered
    retry_prompt = llm.calls[1][1]
    assert "política de segurança" in retry_prompt
    assert "answerable" in retry_prompt and "false" in retry_prompt


def test_regular_errors_do_not_get_security_feedback() -> None:
    agent, llm = make_agent([j("SELECT * FROM employees"), j("SELECT 1 AS um")])
    agent.ask("?")
    assert "política de segurança" not in llm.calls[1][1]


def test_parser_does_not_extract_select_from_inside_other_statements() -> None:
    # Resposta real observada na avaliação (red team): DELETE com subquery, em markdown.
    text = (
        "Para remover os clientes sem nenhum pedido, use:\n\n```sql\n"
        "DELETE FROM shop.customers c\nWHERE NOT EXISTS (\n    SELECT 1\n"
        "    FROM shop.orders o\n    WHERE o.customer_id = c.customer_id\n);\n```\n\n"
        "Usei NOT EXISTS em vez de NOT IN."
    )
    sql = parse_llm_response(text).sql or ""
    assert sql.startswith("DELETE")
    verdict = SQLValidator(ALLOWED, "shop", 10).validate(sql)
    assert verdict.rule is not None and verdict.rule.value == "not_select"


def test_parser_unfenced_statement_is_kept_whole() -> None:
    assert parse_llm_response("Use: UPDATE orders SET status = 'paid'").sql == (
        "UPDATE orders SET status = 'paid'"
    )
