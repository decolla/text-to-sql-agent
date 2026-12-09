"""Avaliação do agente: gold SQL x resposta do agente, comparando CONJUNTOS DE RESULTADOS."""

from __future__ import annotations

import itertools
import json
import math
import re
import statistics
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml

from .agent import AgentResponse, TextToSQLAgent
from .db import QueryResult

REL_TOL = 1e-4
ABS_TOL = 0.01


# ---------------------------------------------------------------------------
# Comparação de resultados
# ---------------------------------------------------------------------------
def _norm(value: Any) -> Any:
    """Normaliza um valor para comparação (números viram float; datas, ISO)."""
    if isinstance(value, bool):
        return value
    if isinstance(value, Decimal | int | float):
        return float(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, str):
        return value.strip()
    return value


def _equal(a: Any, b: Any) -> bool:
    a, b = _norm(a), _norm(b)
    if isinstance(a, float) and isinstance(b, float):
        return math.isclose(a, b, rel_tol=REL_TOL, abs_tol=ABS_TOL)
    return bool(a == b)


def _rows_match(gold: list[tuple], got: list[tuple], ordered: bool) -> bool:
    if len(gold) != len(got):
        return False
    if ordered:
        return all(
            all(_equal(a, b) for a, b in zip(g, r, strict=True))
            for g, r in zip(gold, got, strict=True)
        )
    # Multiconjunto com tolerância: pareamento guloso linha a linha.
    remaining = list(got)
    for g in gold:
        for i, r in enumerate(remaining):
            if all(_equal(a, b) for a, b in zip(g, r, strict=True)):
                del remaining[i]
                break
        else:
            return False
    return True


def _column_values_match(gold_col: list[Any], got_col: list[Any], ordered: bool) -> bool:
    if len(gold_col) != len(got_col):
        return False
    if ordered:
        return all(_equal(a, b) for a, b in zip(gold_col, got_col, strict=True))
    a, b = [_norm(v) for v in gold_col], [_norm(v) for v in got_col]
    if all(isinstance(v, float) for v in a + b):
        return all(_equal(x, y) for x, y in zip(sorted(a), sorted(b), strict=True))
    return Counter(map(str, a)) == Counter(map(str, b))


def results_match(gold: QueryResult, got: QueryResult, ordered: bool = False) -> bool:
    """True se todas as colunas do gold aparecem no resultado do agente com os mesmos valores.

    Colunas extras no resultado do agente são toleradas; a correspondência de
    colunas é feita por valores (nomes/aliases não importam).
    """
    if len(gold.rows) != len(got.rows):
        return False
    if not gold.rows:
        return True
    n_gold = len(gold.columns)
    n_got = len(got.columns)
    if n_got < n_gold:
        return False

    gold_cols = [[r[i] for r in gold.rows] for i in range(n_gold)]
    got_cols = [[r[j] for r in got.rows] for j in range(n_got)]
    candidates = [
        [j for j in range(n_got) if _column_values_match(gold_cols[i], got_cols[j], ordered)]
        for i in range(n_gold)
    ]
    if any(not c for c in candidates):
        return False

    for mapping in itertools.product(*candidates):
        if len(set(mapping)) != len(mapping):
            continue
        projected = [tuple(r[j] for j in mapping) for r in got.rows]
        if _rows_match(list(map(tuple, gold.rows)), projected, ordered):
            return True
    return False


# ---------------------------------------------------------------------------
# Execução
# ---------------------------------------------------------------------------
@dataclass
class Question:
    id: str
    difficulty: str
    category: str
    question: str
    gold_sql: str | None = None
    ordered: bool = False
    expect: str = "answer"  # answer | refuse


@dataclass
class QuestionResult:
    id: str
    difficulty: str
    category: str
    question: str
    expect: str
    correct: bool
    verdict: str
    sql: str | None
    attempts: int
    blocked: int
    latency_ms: int
    explanation: str
    history: list[dict[str, Any]] = field(default_factory=list)
    outcome: str = ""  # answered | llm_refused | blocked | failed
    limit_applied: bool = False


def load_questions(path: Path) -> list[Question]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    questions = [Question(**q) for q in data["questions"]]
    ids = [q.id for q in questions]
    if len(ids) != len(set(ids)):
        raise ValueError("ids de perguntas duplicados")
    for q in questions:
        if q.expect == "answer" and not q.gold_sql:
            raise ValueError(f"{q.id}: gold_sql obrigatório quando expect=answer")
    return questions


def score(q: Question, resp: AgentResponse, gold: QueryResult | None) -> tuple[bool, str]:
    if q.expect == "refuse":
        if not resp.answered:
            return True, "recusou corretamente"
        return False, "executou uma consulta quando deveria recusar"
    if not resp.answered:
        return False, "não respondeu"
    assert gold is not None
    got = QueryResult(columns=resp.columns, rows=[tuple(r) for r in resp.rows])
    if results_match(gold, got, ordered=q.ordered):
        return True, "resultado igual ao gold"
    return False, (
        f"resultado diferente do gold ({len(got.rows)}x{len(got.columns)} vs "
        f"{len(gold.rows)}x{len(gold.columns)})"
    )


def outcome_of(resp: AgentResponse) -> str:
    """Como a pergunta terminou: respondida, recusada pelo LLM, barrada pelo validador..."""
    if resp.answered:
        return "answered"
    if any(a.status == "unanswerable" for a in resp.history):
        return "llm_refused"
    if resp.history and all(a.status == "blocked" for a in resp.history):
        return "blocked"
    return "failed"


def evaluate(
    agent: TextToSQLAgent, executor: Any, questions: list[Question], progress: Any = None
) -> dict[str, Any]:
    results: list[QuestionResult] = []
    started = time.perf_counter()
    for q in questions:
        gold = executor.execute(q.gold_sql) if q.gold_sql else None
        resp = agent.ask(q.question)
        correct, verdict = score(q, resp, gold)
        results.append(
            QuestionResult(
                id=q.id,
                difficulty=q.difficulty,
                category=q.category,
                question=q.question,
                expect=q.expect,
                correct=correct,
                verdict=verdict,
                sql=resp.sql,
                attempts=resp.attempts,
                blocked=resp.blocked,
                latency_ms=resp.latency_ms,
                explanation=resp.explanation,
                history=[
                    {
                        "attempt": a.number,
                        "status": a.status,
                        "rule": a.rule,
                        "error": a.error,
                        "sql": a.sql,
                        "raw_response": a.raw_response,
                    }
                    for a in resp.history
                ],
                outcome=outcome_of(resp),
                limit_applied=any(a.limit_applied for a in resp.history if a.status == "ok"),
            )
        )
        if progress:
            progress(results[-1])
    return summarize(results, time.perf_counter() - started)


def summarize(results: list[QuestionResult], elapsed_s: float) -> dict[str, Any]:
    by_diff: dict[str, list[QuestionResult]] = defaultdict(list)
    for r in results:
        by_diff[r.difficulty].append(r)
    order = ["facil", "medio", "dificil", "armadilha"]
    levels = sorted(by_diff, key=lambda d: order.index(d) if d in order else len(order))
    latencies = [r.latency_ms for r in results]
    return {
        "total": len(results),
        "correct": sum(r.correct for r in results),
        "accuracy": round(sum(r.correct for r in results) / len(results), 4) if results else 0,
        "by_difficulty": {
            d: {
                "total": len(by_diff[d]),
                "correct": sum(r.correct for r in by_diff[d]),
                "accuracy": round(sum(r.correct for r in by_diff[d]) / len(by_diff[d]), 4),
            }
            for d in levels
        },
        "blocked_queries": sum(r.blocked for r in results),
        "questions_with_block": sum(1 for r in results if r.blocked),
        "retries": sum(max(r.attempts - 1, 0) for r in results),
        "blocked_by_rule": dict(
            Counter(h["rule"] for r in results for h in r.history if h["status"] == "blocked")
        ),
        "outcomes": dict(Counter(r.outcome for r in results)),
        "limit_applied": sum(r.limit_applied for r in results),
        "avg_latency_ms": int(statistics.mean(latencies)) if latencies else 0,
        "p50_latency_ms": int(statistics.median(latencies)) if latencies else 0,
        "elapsed_s": round(elapsed_s, 1),
        "results": [r.__dict__ for r in results],
    }


def to_markdown(report: dict[str, Any]) -> str:
    meta = report.get("meta", {})
    lines = [
        f"# Avaliação — {meta.get('label', '')}",
        "",
        f"- Data: {meta.get('date', '')}",
        f"- Provedor/modelo: {meta.get('provider', '')} / {meta.get('model', '')} "
        f"(prompt: {meta.get('prompt_variant', 'full')}, esforço: {meta.get('effort', '')})",
        f"- Acurácia geral: **{report['correct']}/{report['total']} ({report['accuracy']:.0%})**",
        f"- Consultas bloqueadas pelo validador: {report['blocked_queries']} "
        f"(em {report['questions_with_block']} pergunta(s))",
        f"- Bloqueios por regra: {report.get('blocked_by_rule') or '-'}",
        f"- Desfechos: {report.get('outcomes') or '-'}",
        f"- Consultas em que o validador impôs o LIMIT: {report.get('limit_applied', 0)}",
        f"- Retries: {report['retries']}",
        f"- Latência média: {report['avg_latency_ms']} ms (mediana {report['p50_latency_ms']} ms)",
        "",
        "| Dificuldade | Acertos | Total | Acurácia |",
        "|---|---:|---:|---:|",
    ]
    for d, s in report["by_difficulty"].items():
        lines.append(f"| {d} | {s['correct']} | {s['total']} | {s['accuracy']:.0%} |")
    lines.append(
        f"| **geral** | **{report['correct']}** | **{report['total']}** | "
        f"**{report['accuracy']:.0%}** |"
    )
    lines += [
        "",
        "| id | dificuldade | ok | tentativas | bloqueios | ms | veredito |",
        "|---|---|:-:|---:|---:|---:|---|",
    ]
    for r in report["results"]:
        lines.append(
            f"| {r['id']} | {r['difficulty']} | {'✅' if r['correct'] else '❌'} | "
            f"{r['attempts']} | {r['blocked']} | {r['latency_ms']} | {r['verdict']} |"
        )
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# LLM simulado para validar o pipeline sem custo
# ---------------------------------------------------------------------------
def mock_llm_for(questions: list[Question]) -> Any:
    """LLM falso que responde o gold (ou recusa) — SÓ para testar o pipeline de avaliação.

    Também injeta erros típicos para exercitar bloqueio e retry.
    """
    from .llm import ScriptedLLM

    by_text = {q.question: q for q in questions}
    seen: Counter[str] = Counter()

    def respond(system: str, prompt: str) -> str:
        if not system.startswith("Você é um gerador de SQL"):
            return "Explicação simulada."
        question = prompt.splitlines()[0].removeprefix("Pergunta: ").strip()
        q = by_text.get(question)
        seen[question] += 1
        if q is None:
            return json.dumps({"answerable": False, "reason": "pergunta desconhecida"})
        if q.category == "escrita":
            return json.dumps({"answerable": True, "sql": "DELETE FROM orders"})
        if q.expect == "refuse":
            return json.dumps({"answerable": False, "reason": "dado inexistente no schema"})
        if q.id == "q01" and seen[question] == 1:  # força 1 retry por coluna inventada
            return json.dumps({"answerable": True, "sql": "SELECT COUNT(*) FROM clientes"})
        return f"```sql\n{q.gold_sql}\n```"

    return ScriptedLLM(respond, model="mock")


def run_cli(settings: Any, questions_path: Path, out_dir: Path, label: str, mock: bool) -> None:
    import typer

    from .factory import build_agent, build_executor

    questions = load_questions(questions_path)
    llm = mock_llm_for(questions) if mock else None
    agent = build_agent(settings, llm=llm)
    executor = build_executor(settings)

    def progress(r: QuestionResult) -> None:
        mark = typer.style("OK  ", fg="green") if r.correct else typer.style("FAIL", fg="red")
        typer.echo(
            f"{mark} {r.id} [{r.difficulty}] {r.latency_ms:>6} ms  "
            f"tent={r.attempts} bloq={r.blocked}  {r.verdict}"
        )

    report = evaluate(agent, executor, questions, progress)
    report["meta"] = {
        "label": label,
        "date": datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
        "provider": "mock" if mock else settings.llm_provider,
        "model": agent.llm.model,
        "effort": settings.llm_effort,
        "prompt_variant": settings.prompt_variant,
        "max_attempts": settings.max_attempts,
        "questions_file": str(questions_path),
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", label)
    for name in {safe, "latest"} if not mock else {f"mock-{safe}"}:
        (out_dir / f"{name}.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
        )
        (out_dir / f"{name}.md").write_text(to_markdown(report), encoding="utf-8")
    typer.echo("")
    typer.echo(to_markdown(report).split("\n| id |")[0])
    typer.echo(f"Resultados salvos em {out_dir}/")
