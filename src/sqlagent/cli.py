"""Interface de linha de comando: `python -m sqlagent ask "pergunta"`."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any

import typer

from .agent import AgentResponse, format_value
from .config import Settings

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Agente text-to-SQL somente leitura para o banco de e-commerce.",
)


def _settings() -> Settings:
    try:
        settings = Settings.from_env()
    except RuntimeError as err:
        typer.secho(f"Erro de configuração: {err}", fg="red", err=True)
        raise typer.Exit(2) from err
    from .factory import configure_logging

    configure_logging(settings.log_level)
    return settings


def _build(builder: Any, settings: Settings) -> Any:
    """Constrói o agente transformando erros de configuração em mensagens curtas."""
    import psycopg

    from .db import UnsafeConnectionError
    from .llm import LLMError

    try:
        return builder(settings)
    except (LLMError, UnsafeConnectionError, ValueError) as err:
        typer.secho(f"Erro de configuração: {err}", fg="red", err=True)
    except psycopg.OperationalError as err:
        first = str(err).strip().splitlines()[0] if str(err).strip() else "sem detalhes"
        typer.secho(f"Não foi possível conectar ao banco: {first}", fg="red", err=True)
    raise typer.Exit(2)


def _table(columns: list[str], rows: list[list[Any]], max_rows: int = 20) -> str:
    shown = [[format_value(v) if v is not None else "∅" for v in r] for r in rows[:max_rows]]
    widths = [len(c) for c in columns]
    for r in shown:
        widths = [max(w, len(v)) for w, v in zip(widths, r, strict=False)]
    widths = [min(w, 40) for w in widths]

    def fmt(values: list[str]) -> str:
        return " | ".join(v[:40].ljust(w) for v, w in zip(values, widths, strict=False))

    lines = [fmt(columns), "-+-".join("-" * w for w in widths)]
    lines += [fmt(r) for r in shown]
    if len(rows) > max_rows:
        lines.append(f"... (+{len(rows) - max_rows} linhas)")
    return "\n".join(lines)


def _print(resp: AgentResponse, show_sql: bool, as_json: bool) -> None:
    if as_json:
        typer.echo(json.dumps(resp.to_dict(), ensure_ascii=False, indent=2, default=str))
        return
    if show_sql:
        for a in resp.history:
            if a.status != "ok":
                label = {
                    "blocked": "BLOQUEADO",
                    "execution_error": "ERRO NO BANCO",
                    "unanswerable": "RECUSADO PELO LLM",
                    "parse_error": "RESPOSTA SEM SQL",
                    "llm_error": "ERRO NO LLM",
                }.get(a.status, a.status.upper())
                typer.secho(f"[tentativa {a.number}] {label}: {a.error}", fg="yellow")
                if a.sql:
                    typer.secho(f"  {a.sql}", fg="yellow", dim=True)
        if resp.sql:
            typer.secho(f"SQL: {resp.sql}", fg="cyan")
    if resp.answered and resp.columns:
        typer.echo(_table(resp.columns, resp.rows))
    typer.secho(resp.explanation, fg="green" if resp.answered else "red", bold=True)
    typer.secho(
        f"({resp.attempts} tentativa(s), {resp.blocked} bloqueio(s), {resp.latency_ms} ms)",
        dim=True,
    )


@app.command()
def ask(
    question: Annotated[str | None, typer.Argument(help="Pergunta em português.")] = None,
    show_sql: Annotated[bool, typer.Option("--show-sql", help="Mostra o SQL gerado.")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Saída em JSON.")] = False,
    interactive: Annotated[
        bool, typer.Option("--interactive", "-i", help="Modo interativo (várias perguntas).")
    ] = False,
) -> None:
    """Responde uma pergunta (ou abre o modo interativo com -i)."""
    from . import factory

    agent = _build(factory.build_agent, _settings())
    if question and not interactive:
        _print(agent.ask(question), show_sql, as_json)
        return
    typer.secho("Modo interativo. Linha vazia ou Ctrl+D para sair.", dim=True)
    while True:
        try:
            q = input("\npergunta> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not q:
            break
        _print(agent.ask(q), show_sql, as_json)


@app.command()
def schema() -> None:
    """Mostra o schema (como o LLM o recebe)."""
    from .db import render_schema
    from .factory import build_executor

    settings = _settings()
    typer.echo(render_schema(build_executor(settings).introspect(settings.default_schema)))


@app.command()
def validate(sql: Annotated[str, typer.Argument(help="SQL a validar (não executa).")]) -> None:
    """Roda só o validador sobre um SQL (útil para depurar regras)."""
    from .factory import build_validator

    result = build_validator(_settings()).validate(sql)
    if result.ok:
        typer.secho(f"OK: {result.sql}", fg="green")
    else:
        typer.secho(
            f"BLOQUEADO [{result.rule.value if result.rule else '?'}]: {result.reason}", fg="red"
        )
        raise typer.Exit(1)


@app.command(name="eval")
def evaluate(
    questions: Annotated[Path, typer.Option(help="Arquivo YAML de perguntas.")] = Path(
        "eval/questions.yaml"
    ),
    out_dir: Annotated[Path, typer.Option(help="Diretório de saída.")] = Path("eval/results"),
    label: Annotated[str, typer.Option(help="Rótulo da execução (ex.: v1).")] = "latest",
    mock: Annotated[bool, typer.Option(help="Usa LLM simulado (sem custo).")] = False,
) -> None:
    """Roda a avaliação (gold SQL x agente) e salva JSON + Markdown."""
    from .evaluation import run_cli

    run_cli(_settings(), questions, out_dir, label, mock)


@app.command()
def serve(
    host: Annotated[str, typer.Option(help="Interface (use 0.0.0.0 só em container).")] = (
        "127.0.0.1"
    ),
    port: int = 8000,
) -> None:
    """Sobe a API HTTP mínima (POST /ask)."""
    import os

    import uvicorn

    if host not in ("127.0.0.1", "localhost", "::1") and not os.getenv("API_TOKEN"):
        typer.secho(
            f"AVISO: API em {host} sem API_TOKEN: qualquer cliente que alcance a porta pode "
            "consultar o banco. Defina API_TOKEN ou publique a porta só em 127.0.0.1.",
            fg="yellow",
            err=True,
        )
    uvicorn.run("sqlagent.api:app", host=host, port=port)


if __name__ == "__main__":  # pragma: no cover
    app()
