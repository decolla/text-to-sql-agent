"""Clientes de LLM com subprocess/SDK simulados (sem rede)."""

from __future__ import annotations

import json
import subprocess
from types import SimpleNamespace

import pytest

from sqlagent import llm as llm_mod
from sqlagent.llm import AnthropicClient, ClaudeCLIClient, LLMError, build_llm


@pytest.fixture
def cli(monkeypatch: pytest.MonkeyPatch) -> ClaudeCLIClient:
    monkeypatch.setattr(llm_mod.shutil, "which", lambda _: "/usr/bin/claude")
    return ClaudeCLIClient(model="claude-haiku-5-5", effort="low", timeout=5)


def fake_run(stdout: str, returncode: int = 0):
    def run(cmd, **kwargs):
        run.cmd, run.kwargs = cmd, kwargs
        return subprocess.CompletedProcess(cmd, returncode, stdout=stdout, stderr="")

    return run


def test_cli_client_parses_result(cli, monkeypatch) -> None:
    run = fake_run(json.dumps({"is_error": False, "result": '{"sql": "SELECT 1"}'}))
    monkeypatch.setattr(llm_mod.subprocess, "run", run)
    assert cli.complete("sys", "pergunta") == '{"sql": "SELECT 1"}'
    assert run.kwargs["input"] == "pergunta"
    assert "--tools" in run.cmd and run.cmd[run.cmd.index("--tools") + 1] == ""
    assert run.cmd[run.cmd.index("--system-prompt") + 1] == "sys"
    assert run.cmd[run.cmd.index("--effort") + 1] == "low"


@pytest.mark.parametrize(
    "stdout,code",
    [
        ("not json", 1),
        (json.dumps({"is_error": True, "result": "auth"}), 1),
        (json.dumps({"is_error": False, "result": ""}), 0),
    ],
)
def test_cli_client_errors(cli, monkeypatch, stdout, code) -> None:
    monkeypatch.setattr(llm_mod.subprocess, "run", fake_run(stdout, code))
    with pytest.raises(LLMError):
        cli.complete("s", "p")


def test_cli_client_timeout(cli, monkeypatch) -> None:
    def run(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, 5)

    monkeypatch.setattr(llm_mod.subprocess, "run", run)
    with pytest.raises(LLMError, match="excedeu"):
        cli.complete("s", "p")


def test_cli_client_requires_binary(monkeypatch) -> None:
    monkeypatch.setattr(llm_mod.shutil, "which", lambda _: None)
    with pytest.raises(LLMError, match="não encontrado"):
        ClaudeCLIClient(model="m")


def test_anthropic_client_sends_expected_request(monkeypatch) -> None:
    client = AnthropicClient(model="claude-sonnet-5-5", api_key="sk-test", effort="low")
    captured = {}

    def create(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(
            stop_reason="end_turn",
            content=[
                SimpleNamespace(type="thinking", thinking=""),
                SimpleNamespace(type="text", text='{"sql": "SELECT 1"}'),
            ],
        )

    monkeypatch.setattr(client._client.messages, "create", create)
    assert client.complete("sys", "q") == '{"sql": "SELECT 1"}'
    assert captured["model"] == "claude-sonnet-5-5"
    assert captured["system"] == "sys"
    assert captured["messages"] == [{"role": "user", "content": "q"}]
    assert captured["output_config"] == {"effort": "low"}


def test_anthropic_client_refusal(monkeypatch) -> None:
    client = AnthropicClient(model="m", api_key="sk-test")
    monkeypatch.setattr(
        client._client.messages,
        "create",
        lambda **kw: SimpleNamespace(stop_reason="refusal", content=[]),
    )
    with pytest.raises(LLMError, match="recusou"):
        client.complete("s", "p")


def test_anthropic_client_connection_error(monkeypatch) -> None:
    import anthropic
    import httpx

    client = AnthropicClient(model="m", api_key="sk-test")

    def create(**kw):
        raise anthropic.APIConnectionError(request=httpx.Request("POST", "https://x"))

    monkeypatch.setattr(client._client.messages, "create", create)
    with pytest.raises(LLMError, match="conexão"):
        client.complete("s", "p")


def test_api_key_is_not_in_settings_repr() -> None:
    from sqlagent.config import Settings

    s = Settings(database_url="postgresql://x", anthropic_api_key="sk-ant-secret")
    assert "sk-ant-secret" not in repr(s)


def test_build_llm_rejects_unknown_provider() -> None:
    with pytest.raises(ValueError):
        build_llm("openai", "m", None, None, 10)


def test_anthropic_client_missing_credentials(monkeypatch) -> None:
    client = AnthropicClient(model="m", api_key="sk-test")

    def create(**kw):
        raise TypeError('"Could not resolve authentication method. Expected one of api_key"')

    monkeypatch.setattr(client._client.messages, "create", create)
    with pytest.raises(LLMError, match="ANTHROPIC_API_KEY"):
        client.complete("s", "p")
