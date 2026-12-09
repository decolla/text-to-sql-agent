"""API HTTP com agente simulado."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from sqlagent import api
from sqlagent.agent import TextToSQLAgent
from sqlagent.db import QueryResult
from sqlagent.llm import ScriptedLLM
from sqlagent.validator import SQLValidator


class Exec:
    def execute(self, sql: str) -> QueryResult:
        return QueryResult(["n"], [(7,)])


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    agent = TextToSQLAgent(
        llm=ScriptedLLM(lambda s, p: json.dumps({"sql": "SELECT COUNT(*) AS n FROM orders"})),
        validator=SQLValidator({"shop.orders"}, "shop", 10),
        executor=Exec(),
        schema_text="TABLE orders",
        explain_with_llm=False,
    )
    monkeypatch.setattr(api, "get_agent", lambda: agent)
    return TestClient(api.app)


def test_ask_returns_answer(client: TestClient, monkeypatch) -> None:
    monkeypatch.delenv("API_TOKEN", raising=False)
    r = client.post("/ask", json={"question": "Quantos pedidos?"})
    assert r.status_code == 200
    body = r.json()
    assert body["rows"] == [[7]] and body["sql"].endswith("LIMIT 10")
    assert body["history"][0]["status"] == "ok"


def test_ask_validates_payload(client: TestClient) -> None:
    assert client.post("/ask", json={"question": ""}).status_code == 422
    assert client.get("/health").json() == {"status": "ok"}


def test_optional_token(client: TestClient, monkeypatch) -> None:
    monkeypatch.setenv("API_TOKEN", "s3cr3t")
    assert client.post("/ask", json={"question": "x"}).status_code == 401
    ok = client.post("/ask", json={"question": "x"}, headers={"Authorization": "Bearer s3cr3t"})
    assert ok.status_code == 200
    wrong_scheme = client.post("/ask", json={"question": "x"}, headers={"Authorization": "s3cr3t"})
    assert wrong_scheme.status_code == 401
