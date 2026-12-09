"""Monta o agente a partir das configurações (ambiente/.env)."""

from __future__ import annotations

import logging

from .agent import TextToSQLAgent
from .config import Settings
from .db import ReadOnlyExecutor, render_schema
from .llm import LLMClient, build_llm
from .validator import SQLValidator


def configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.WARNING),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # Bibliotecas HTTP podem logar cabeçalhos em DEBUG; nunca deixamos isso vazar a chave.
    for noisy in ("httpx", "httpcore", "anthropic"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def build_validator(settings: Settings) -> SQLValidator:
    return SQLValidator(
        allowed_tables=settings.allowed_tables,
        default_schema=settings.default_schema,
        max_rows=settings.max_rows,
    )


def build_executor(settings: Settings) -> ReadOnlyExecutor:
    return ReadOnlyExecutor(
        settings.database_url,
        allowed_tables=settings.allowed_tables,
        statement_timeout_ms=settings.statement_timeout_ms,
    )


def build_agent(settings: Settings, llm: LLMClient | None = None) -> TextToSQLAgent:
    executor = build_executor(settings)
    executor.verify_readonly()  # falha cedo se a conexão não for somente leitura
    schema_text = render_schema(executor.introspect(settings.default_schema))
    if llm is None:
        llm = build_llm(
            settings.llm_provider,
            settings.llm_model,
            settings.anthropic_api_key,
            settings.llm_effort,
            settings.llm_timeout,
        )
    return TextToSQLAgent(
        llm=llm,
        validator=build_validator(settings),
        executor=executor,
        schema_text=schema_text,
        max_attempts=settings.max_attempts,
        prompt_variant=settings.prompt_variant,
    )
