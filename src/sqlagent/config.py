"""Configuração via variáveis de ambiente (com suporte a arquivo .env)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

DEFAULT_TABLES = (
    "shop.categories,shop.customers,shop.products,shop.orders,shop.order_items,shop.payments"
)


def _int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    return int(raw) if raw else default


@dataclass(frozen=True)
class Settings:
    """Parâmetros do agente. Use `Settings.from_env()` para ler do ambiente."""

    database_url: str
    llm_provider: str = "anthropic"
    llm_model: str = "claude-opus-5-5"
    llm_effort: str = "low"
    llm_timeout: int = 120
    anthropic_api_key: str | None = field(default=None, repr=False)  # nunca aparece em logs
    max_rows: int = 100
    max_attempts: int = 3
    allowed_tables: tuple[str, ...] = tuple(DEFAULT_TABLES.split(","))
    default_schema: str = "shop"
    statement_timeout_ms: int = 5000
    log_level: str = "WARNING"
    prompt_variant: str = "full"

    @classmethod
    def from_env(cls, load_dotenv_file: bool = True) -> Settings:
        if load_dotenv_file:
            load_dotenv(override=False)
        database_url = os.getenv("DATABASE_URL", "").strip()
        if not database_url:
            raise RuntimeError("DATABASE_URL não definida (veja .env.example)")
        tables = tuple(
            t.strip() for t in os.getenv("ALLOWED_TABLES", DEFAULT_TABLES).split(",") if t.strip()
        )
        return cls(
            database_url=database_url,
            llm_provider=os.getenv("LLM_PROVIDER", "anthropic").strip() or "anthropic",
            llm_model=os.getenv("LLM_MODEL", "claude-opus-5-5").strip() or "claude-opus-5-5",
            llm_effort=os.getenv("LLM_EFFORT", "low").strip(),
            llm_timeout=_int("LLM_TIMEOUT", 120),
            anthropic_api_key=os.getenv("ANTHROPIC_API_KEY") or None,
            max_rows=_int("MAX_ROWS", 100),
            max_attempts=_int("MAX_ATTEMPTS", 3),
            allowed_tables=tables,
            default_schema=os.getenv("DEFAULT_SCHEMA", "shop").strip() or "shop",
            statement_timeout_ms=_int("STATEMENT_TIMEOUT_MS", 5000),
            log_level=os.getenv("LOG_LEVEL", "WARNING").strip().upper() or "WARNING",
            prompt_variant=os.getenv("PROMPT_VARIANT", "full").strip() or "full",
        )
