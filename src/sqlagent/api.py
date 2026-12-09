"""API HTTP mínima: POST /ask {"question": "..."}."""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from fastapi import FastAPI
from pydantic import BaseModel, Field

from .agent import TextToSQLAgent
from .config import Settings

app = FastAPI(title="sqlagent", version="0.1.0")


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1000)


@lru_cache(maxsize=1)
def get_agent() -> TextToSQLAgent:
    from .factory import build_agent, configure_logging

    settings = Settings.from_env()
    configure_logging(settings.log_level)
    return build_agent(settings)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/ask")
def ask(req: AskRequest) -> dict[str, Any]:
    resp = get_agent().ask(req.question)
    data = resp.to_dict()
    data.pop("history", None)
    data["history"] = [
        {"attempt": a.number, "status": a.status, "rule": a.rule, "error": a.error, "sql": a.sql}
        for a in resp.history
    ]
    return data
