"""Integração com o PostgreSQL real (serviço do compose ou do CI).

Usa DATABASE_URL (papel readonly_agent) e, opcionalmente, ADMIN_DATABASE_URL.
Os testes são pulados se o banco não estiver acessível.
"""

from __future__ import annotations

import json
import os

import psycopg
import pytest
from dotenv import load_dotenv

from sqlagent.agent import TextToSQLAgent
from sqlagent.config import DEFAULT_TABLES
from sqlagent.db import QueryExecutionError, ReadOnlyExecutor, UnsafeConnectionError, render_schema
from sqlagent.llm import ScriptedLLM
from sqlagent.validator import SQLValidator

load_dotenv()
DSN = os.getenv("DATABASE_URL", "")
ADMIN_DSN = os.getenv("ADMIN_DATABASE_URL", "")
TABLES = DEFAULT_TABLES.split(",")


def _reachable(dsn: str) -> bool:
    if not dsn:
        return False
    try:
        with psycopg.connect(dsn, connect_timeout=3):
            return True
    except psycopg.Error:
        return False


pytestmark = [
    pytest.mark.db,
    pytest.mark.skipif(not _reachable(DSN), reason="PostgreSQL (DATABASE_URL) indisponível"),
]


@pytest.fixture(scope="module")
def executor() -> ReadOnlyExecutor:
    ex = ReadOnlyExecutor(DSN, TABLES, statement_timeout_ms=2000)
    assert ex.verify_readonly() == "readonly_agent"
    return ex


def test_seed_is_loaded(executor: ReadOnlyExecutor) -> None:
    result = executor.execute(
        "SELECT (SELECT COUNT(*) FROM orders), (SELECT COUNT(*) FROM customers), "
        "(SELECT COUNT(DISTINCT date_trunc('month', ordered_at)) FROM orders)"
    )
    orders, customers, months = result.rows[0]
    assert orders >= 300 and customers >= 50 and months >= 12


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM orders",
        "UPDATE products SET unit_price = 0",
        "INSERT INTO categories (name) VALUES ('hack')",
        "DROP TABLE orders",
        "TRUNCATE order_items",
        "CREATE TABLE shop.evil (a int)",
        "CREATE TEMP TABLE evil (a int)",
    ],
)
def test_role_blocks_writes_even_if_validator_is_bypassed(
    executor: ReadOnlyExecutor, sql: str
) -> None:
    # Chamamos o executor DIRETAMENTE, sem o validador: o banco precisa barrar sozinho.
    with pytest.raises(QueryExecutionError):
        executor.execute(sql)


def test_role_blocks_writes_even_after_disabling_read_only() -> None:
    """Mesmo desligando o read-only da sessão, faltam privilégios de escrita."""
    with psycopg.connect(DSN, autocommit=True) as conn:
        conn.execute("SET default_transaction_read_only = off")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("DELETE FROM shop.orders")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("CREATE TABLE shop.evil (a int)")


def test_role_cannot_read_outside_allowlist() -> None:
    with psycopg.connect(DSN, autocommit=True) as conn, pytest.raises(psycopg.Error):
        conn.execute("SELECT * FROM pg_catalog.pg_authid")


def test_statement_timeout_is_enforced(executor: ReadOnlyExecutor) -> None:
    with pytest.raises(QueryExecutionError, match="tempo limite"):
        executor.execute("SELECT pg_sleep(5)")


def test_role_settings() -> None:
    with psycopg.connect(DSN) as conn:
        ro = conn.execute("SHOW default_transaction_read_only").fetchone()
        timeout = conn.execute("SHOW statement_timeout").fetchone()
    assert ro == ("on",) and timeout == ("5s",)


@pytest.mark.skipif(not _reachable(ADMIN_DSN), reason="ADMIN_DATABASE_URL indisponível")
def test_executor_refuses_privileged_connection() -> None:
    with pytest.raises(UnsafeConnectionError):
        ReadOnlyExecutor(ADMIN_DSN, TABLES).verify_readonly()


def test_introspection_reads_comments(executor: ReadOnlyExecutor) -> None:
    tables = executor.introspect("shop")
    assert {t.name for t in tables} == {t.split(".")[1] for t in TABLES}
    text = render_schema(tables)
    assert "FK -> customers.customer_id" in text
    assert "Status: pending, paid, shipped, delivered ou cancelled" in text


def test_agent_end_to_end_with_scripted_llm(executor: ReadOnlyExecutor) -> None:
    """LLM ruim -> bloqueio; coluna inexistente -> erro do banco; terceira tentativa ok."""
    llm = ScriptedLLM(
        [
            json.dumps({"sql": "DELETE FROM orders"}),
            json.dumps({"sql": "SELECT SUM(total) FROM orders"}),
            "```sql\nSELECT COUNT(*) AS pedidos FROM orders WHERE status = 'cancelled'\n```",
        ]
    )
    agent = TextToSQLAgent(
        llm=llm,
        validator=SQLValidator(TABLES, default_schema="shop", max_rows=100),
        executor=executor,
        schema_text=render_schema(executor.introspect("shop")),
        explain_with_llm=False,
    )
    resp = agent.ask("Quantos pedidos foram cancelados?")
    assert resp.answered
    assert [a.status for a in resp.history] == ["blocked", "execution_error", "ok"]
    assert resp.blocked == 1 and resp.attempts == 3
    assert 'column "total" does not exist' in llm.calls[2][1]
    assert resp.rows[0][0] > 0

    # O DELETE bloqueado nunca chegou ao banco: os dados continuam lá.
    assert executor.execute("SELECT COUNT(*) FROM orders").rows[0][0] >= 300


def test_evaluation_pipeline_with_mock_llm(executor: ReadOnlyExecutor) -> None:
    """Todo gold SQL roda no seed e o pipeline de avaliação fecha 100% com o LLM simulado."""
    from pathlib import Path

    from sqlagent.evaluation import evaluate, load_questions, mock_llm_for

    questions = load_questions(Path(__file__).resolve().parents[1] / "eval" / "questions.yaml")
    agent = TextToSQLAgent(
        llm=mock_llm_for(questions),
        validator=SQLValidator(TABLES, default_schema="shop", max_rows=100),
        executor=executor,
        schema_text="(schema)",
    )
    report = evaluate(agent, executor, questions)
    assert report["accuracy"] == 1.0, [r for r in report["results"] if not r["correct"]]
    assert report["blocked_queries"] >= 3  # DELETE da armadilha + tabela inventada
