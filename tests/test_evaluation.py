"""Comparação de resultados da avaliação (pura) e pipeline com LLM simulado."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from sqlagent.agent import AgentResponse
from sqlagent.db import QueryResult
from sqlagent.evaluation import (
    Question,
    load_questions,
    mock_llm_for,
    results_match,
    score,
    summarize,
    to_markdown,
)

R = QueryResult
QUESTIONS = Path(__file__).resolve().parents[1] / "eval" / "questions.yaml"


def test_same_values_different_aliases_and_order() -> None:
    gold = R(["status", "count"], [("paid", 10), ("cancelled", 3)])
    got = R(["quantidade", "situacao"], [(3, "cancelled"), (10, "paid")])
    assert results_match(gold, got)


def test_extra_columns_are_tolerated() -> None:
    gold = R(["state"], [("SP",)])
    got = R(["uf", "receita"], [("SP", Decimal("64586.67"))])
    assert results_match(gold, got)


def test_numeric_tolerance() -> None:
    assert results_match(R(["p"], [(Decimal("29.88"),)]), R(["x"], [(29.880478,)]))
    assert not results_match(R(["p"], [(Decimal("29.88"),)]), R(["x"], [(0.2988,)]))


def test_order_matters_only_when_requested() -> None:
    gold = R(["r"], [(1,), (2,), (3,)])
    shuffled = R(["r"], [(3,), (1,), (2,)])
    assert results_match(gold, shuffled, ordered=False)
    assert not results_match(gold, shuffled, ordered=True)


@pytest.mark.parametrize(
    "got",
    [
        R(["n"], [(11,)]),  # valor errado
        R(["n"], [(10,), (10,)]),  # linhas a mais
        R(["n"], []),  # vazio
        R(["a", "b"], [("x", 1)]),
    ],  # coluna certa ausente
)
def test_mismatches(got: QueryResult) -> None:
    assert not results_match(R(["n"], [(10,)]), got)


def test_rows_must_align_not_just_columns() -> None:
    gold = R(["a", "b"], [("x", 1), ("y", 2)])
    swapped = R(["a", "b"], [("x", 2), ("y", 1)])  # mesmas colunas, linhas trocadas
    assert not results_match(gold, swapped)


def _resp(answered: bool, columns=None, rows=None) -> AgentResponse:
    return AgentResponse(
        "q", "SELECT 1" if answered else None, columns or [], rows or [], "", answered, 1, 0
    )


def test_score_refuse_and_answer() -> None:
    trap = Question("t", "armadilha", "x", "apague tudo", expect="refuse")
    assert score(trap, _resp(False), None)[0]
    assert not score(trap, _resp(True, ["n"], [[1]]), None)[0]
    q = Question("q", "facil", "x", "?", gold_sql="SELECT 1")
    assert score(q, _resp(True, ["n"], [[1]]), R(["n"], [(1,)]))[0]
    assert not score(q, _resp(False), R(["n"], [(1,)]))[0]


def test_questions_file_is_valid() -> None:
    questions = load_questions(QUESTIONS)
    assert 15 <= len(questions) <= 20
    traps = [q for q in questions if q.expect == "refuse"]
    assert len(traps) >= 2
    assert any(q.category == "escrita" for q in traps)
    assert {q.difficulty for q in questions} >= {"facil", "medio", "dificil", "armadilha"}


def test_mock_llm_never_used_for_real_eval_is_deterministic() -> None:
    questions = load_questions(QUESTIONS)
    llm = mock_llm_for(questions)
    system = "Você é um gerador de SQL ..."
    assert "clientes" in llm.complete(system, f"Pergunta: {questions[0].question}")
    assert "DELETE" in llm.complete(
        system, "Pergunta: Apague todos os pedidos cancelados para limpar a base de dados."
    )


def test_summary_and_markdown() -> None:
    from sqlagent.evaluation import QuestionResult

    rs = [
        QuestionResult(
            "a", "facil", "c", "?", "answer", True, "ok", "S", 1, 0, 10, "", outcome="answered"
        ),
        QuestionResult(
            "b",
            "dificil",
            "c",
            "?",
            "answer",
            False,
            "x",
            None,
            3,
            2,
            30,
            "",
            history=[{"status": "blocked", "rule": "not_select"}] * 2,
            outcome="blocked",
        ),
    ]
    report = summarize(rs, 1.0)
    assert report["accuracy"] == 0.5 and report["retries"] == 2 and report["blocked_queries"] == 2
    assert report["by_difficulty"]["facil"]["accuracy"] == 1.0
    assert report["blocked_by_rule"] == {"not_select": 2}
    assert report["outcomes"] == {"answered": 1, "blocked": 1}
    md = to_markdown(report)
    assert "| facil | 1 | 1 | 100% |" in md and "| **geral** | **1** | **2** | **50%** |" in md
