"""Clientes de LLM atrás de uma interface mínima (`LLMClient`), trocável e mockável."""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
from collections.abc import Callable, Iterable
from typing import Protocol, runtime_checkable

logger = logging.getLogger(__name__)


class LLMError(RuntimeError):
    """Falha ao obter resposta do LLM (rede, autenticação, recusa, timeout...)."""


@runtime_checkable
class LLMClient(Protocol):
    """Qualquer coisa que transforme (system, prompt) em texto."""

    model: str

    def complete(self, system: str, prompt: str) -> str: ...


class AnthropicClient:
    """Cliente via SDK oficial `anthropic` (Messages API)."""

    def __init__(
        self,
        model: str,
        api_key: str | None = None,
        effort: str | None = "low",
        timeout: float = 120,
        max_tokens: int = 4096,
    ) -> None:
        import anthropic  # import tardio: os testes não precisam do SDK configurado

        self.model = model
        self.effort = effort or None
        self.max_tokens = max_tokens
        # Sem api_key explícita, o SDK resolve credenciais sozinho (env ou `ant auth login`).
        self._client = anthropic.Anthropic(api_key=api_key, timeout=timeout, max_retries=2)
        self._anthropic = anthropic

    def complete(self, system: str, prompt: str) -> str:
        kwargs: dict = {}
        if self.effort:
            kwargs["output_config"] = {"effort": self.effort}
        try:
            response = self._client.messages.create(
                model=self.model,
                max_tokens=self.max_tokens,
                system=system,
                messages=[{"role": "user", "content": prompt}],
                **kwargs,
            )
        except self._anthropic.AuthenticationError as err:
            raise LLMError("credencial da Anthropic inválida ou ausente") from err
        except self._anthropic.RateLimitError as err:
            raise LLMError("limite de requisições da API atingido") from err
        except self._anthropic.APIStatusError as err:
            raise LLMError(f"erro da API Anthropic (HTTP {err.status_code})") from err
        except self._anthropic.APIConnectionError as err:
            raise LLMError("falha de conexão com a API Anthropic") from err
        except TypeError as err:
            # O SDK só descobre a falta de credencial na hora da chamada.
            if "authentication" not in str(err):
                raise
            raise LLMError(
                "nenhuma credencial da Anthropic encontrada: defina ANTHROPIC_API_KEY no .env "
                "(ou use LLM_PROVIDER=claude-cli)"
            ) from err

        if response.stop_reason == "refusal":
            raise LLMError("o modelo recusou a solicitação")
        text = "".join(block.text for block in response.content if block.type == "text")
        if not text.strip():
            raise LLMError("resposta vazia do modelo")
        return text


class ClaudeCLIClient:
    """Cliente que usa o binário `claude -p` (Claude Code em modo headless).

    Útil para quem tem assinatura do Claude (Pro/Max) e não tem chave de API:
    a autenticação é a do próprio CLI. Ferramentas, MCP, skills e configurações
    locais são desativadas para que a chamada seja só "texto entra, texto sai".
    """

    def __init__(
        self,
        model: str,
        effort: str | None = "low",
        timeout: float = 120,
        binary: str = "claude",
    ) -> None:
        path = shutil.which(binary)
        if not path:
            raise LLMError(f"binário '{binary}' não encontrado no PATH")
        self.model = model
        self.effort = effort or None
        self.timeout = timeout
        self._binary = path

    def _command(self, system: str) -> list[str]:
        cmd = [
            self._binary, "-p",
            "--model", self.model,
            "--output-format", "json",
            "--system-prompt", system,
            "--tools", "",
            "--no-session-persistence",
            "--strict-mcp-config",
            "--setting-sources", "",
            "--disable-slash-commands",
        ]  # fmt: skip
        if self.effort:
            cmd += ["--effort", self.effort]
        return cmd

    def complete(self, system: str, prompt: str) -> str:
        try:
            proc = subprocess.run(
                self._command(system),
                input=prompt,
                capture_output=True,
                text=True,
                timeout=self.timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as err:
            raise LLMError(f"claude CLI excedeu {self.timeout}s") from err
        try:
            payload = json.loads(proc.stdout)
        except json.JSONDecodeError as err:
            raise LLMError(
                f"saída inesperada do claude CLI (exit {proc.returncode}): "
                f"{(proc.stderr or proc.stdout)[:200]}"
            ) from err
        if payload.get("is_error") or proc.returncode != 0:
            raise LLMError(f"claude CLI retornou erro: {str(payload.get('result'))[:200]}")
        text = str(payload.get("result") or "")
        if not text.strip():
            raise LLMError("resposta vazia do claude CLI")
        return text


class ScriptedLLM:
    """LLM falso para testes e para validar o pipeline sem custo.

    Recebe respostas prontas (em ordem) ou uma função (system, prompt) -> texto.
    Guarda as chamadas feitas para inspeção.
    """

    def __init__(
        self,
        responses: Iterable[str] | Callable[[str, str], str],
        model: str = "scripted",
    ) -> None:
        self.model = model
        self.calls: list[tuple[str, str]] = []
        if callable(responses):
            self._fn: Callable[[str, str], str] | None = responses
            self._queue: list[str] = []
        else:
            self._fn = None
            self._queue = list(responses)

    def complete(self, system: str, prompt: str) -> str:
        self.calls.append((system, prompt))
        if self._fn is not None:
            return self._fn(system, prompt)
        if not self._queue:
            raise LLMError("ScriptedLLM sem respostas restantes")
        return self._queue.pop(0)


def build_llm(
    provider: str, model: str, api_key: str | None, effort: str | None, timeout: float
) -> LLMClient:
    """Fábrica a partir da configuração (LLM_PROVIDER)."""
    provider = provider.lower().strip()
    if provider == "anthropic":
        return AnthropicClient(model=model, api_key=api_key, effort=effort, timeout=timeout)
    if provider in {"claude-cli", "claude_cli", "cli"}:
        return ClaudeCLIClient(model=model, effort=effort, timeout=timeout)
    raise ValueError(f"LLM_PROVIDER desconhecido: {provider!r} (use anthropic ou claude-cli)")
