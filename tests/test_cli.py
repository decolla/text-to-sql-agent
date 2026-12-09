"""CLI (typer) com agente simulado, e leitura de configuração."""

from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from sqlagent import factory
from sqlagent.agent import TextToSQLAgent
from sqlagent.cli import app
from sqlagent.config import Settings
from sqlagent.db import QueryResult
from sqlagent.llm import ScriptedLLM
from sqlagent.validator import SQLValidator

runner = CliRunner()


@pytest.fixture(autouse=True)
def env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://readonly_agent:x@localhost:1/shop")
    monkeypatch.setenv("MAX_ROWS", "7")


class Exec:
    def execute(self, sql: str) -> QueryResult:
        return QueryResult(["status", "n"], [("paid", 3), ("cancelled", 1)])


def fake_agent(responses: list[str]) -> TextToSQLAgent:
    return TextToSQLAgent(
        ScriptedLLM(responses),
        SQLValidator({"shop.orders"}, "shop", 7),
        Exec(),
        "TABLE orders",
        explain_with_llm=False,
    )


def test_validate_command() -> None:
    ok = runner.invoke(app, ["validate", "SELECT * FROM orders"])
    assert ok.exit_code == 0 and "LIMIT 7" in ok.output
    bad = runner.invoke(app, ["validate", "DROP TABLE orders"])
    assert bad.exit_code == 1 and "BLOQUEADO [not_select]" in bad.output


def test_ask_command_shows_sql_blocks_and_table(monkeypatch) -> None:
    agent = fake_agent(
        [
            json.dumps({"sql": "DELETE FROM orders"}),
            json.dumps({"sql": "SELECT status, COUNT(*) AS n FROM orders GROUP BY 1"}),
        ]
    )
    monkeypatch.setattr(factory, "build_agent", lambda settings: agent)
    result = runner.invoke(app, ["ask", "pedidos por status", "--show-sql"])
    assert result.exit_code == 0, result.output
    assert "BLOQUEADO" in result.output and "SQL: SELECT status" in result.output
    assert "cancelled" in result.output and "2 tentativa(s), 1 bloqueio(s)" in result.output


def test_ask_command_json(monkeypatch) -> None:
    agent = fake_agent([json.dumps({"sql": "SELECT status, COUNT(*) AS n FROM orders GROUP BY 1"})])
    monkeypatch.setattr(factory, "build_agent", lambda settings: agent)
    result = runner.invoke(app, ["ask", "x", "--json"])
    data = json.loads(result.output)
    assert data["rows"] == [["paid", 3], ["cancelled", 1]] and data["answered"]


def test_interactive_mode(monkeypatch) -> None:
    agent = fake_agent([json.dumps({"answerable": False, "reason": "sem dados de estoque"})])
    monkeypatch.setattr(factory, "build_agent", lambda settings: agent)
    result = runner.invoke(app, ["ask", "-i"], input="qual o estoque futuro?\n\n")
    assert "sem dados de estoque" in result.output


def test_missing_database_url(monkeypatch) -> None:
    monkeypatch.delenv("DATABASE_URL")
    monkeypatch.setattr("sqlagent.config.load_dotenv", lambda **kw: None)
    result = runner.invoke(app, ["validate", "SELECT 1"])
    assert result.exit_code == 2 and "DATABASE_URL" in result.output


def test_settings_from_env(monkeypatch) -> None:
    monkeypatch.setenv("ALLOWED_TABLES", "shop.orders, shop.customers")
    monkeypatch.setenv("MAX_ATTEMPTS", "5")
    monkeypatch.setenv("LLM_PROVIDER", "claude-cli")
    s = Settings.from_env(load_dotenv_file=False)
    assert s.allowed_tables == ("shop.orders", "shop.customers")
    assert s.max_rows == 7 and s.max_attempts == 5 and s.llm_provider == "claude-cli"


def test_setup_errors_are_reported_without_traceback(monkeypatch) -> None:
    from sqlagent.llm import LLMError

    def boom(settings):
        raise LLMError("binário 'claude' não encontrado no PATH")

    monkeypatch.setattr(factory, "build_agent", boom)
    result = runner.invoke(app, ["ask", "x"])
    assert result.exit_code == 2
    assert "binário 'claude' não encontrado" in result.output
    assert "Traceback" not in result.output
