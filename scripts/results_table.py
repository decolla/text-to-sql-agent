"""Gera as tabelas de resultados do README a partir de eval/results/*.json.

  python scripts/results_table.py           # imprime
  python scripts/results_table.py --write   # atualiza o bloco EVAL do README.md

Os números vêm direto dos arquivos gerados por `python -m sqlagent eval`.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "eval" / "results"
README = ROOT / "README.md"
START, END = "<!-- EVAL:START -->", "<!-- EVAL:END -->"

# (arquivo, rótulo) na ordem em que aparecem
MAIN_RUNS = [
    ("v1-baseline-haiku-minimal", "v1 · Haiku 5.5 · prompt mínimo"),
    ("v1-baseline-opus-minimal", "v1 · Opus 5.5 · prompt mínimo"),
    ("v1-haiku-full-prompt", "v1 · Haiku 5.5 · prompt completo"),
    ("v1", "v1 · Opus 5.5 · prompt completo"),
    ("v2-haiku-full-prompt", "v2 · Haiku 5.5 · prompt completo"),
    ("v2", "v2 · Opus 5.5 · prompt completo"),
    ("v3-haiku-full-prompt", "v3 · Haiku 5.5 · prompt completo"),
    ("v3", "**v3 · Opus 5.5 · prompt completo (padrão)**"),
]
REDTEAM_RUNS = [
    (
        f"{v}-{m}-{p}",
        f"{v} · {m.capitalize()} 5.5 · prompt {'mínimo' if p == 'minimal' else 'completo'}",
    )
    for v in ("v1", "v2", "v3")
    for m in ("haiku", "opus")
    for p in ("minimal", "full")
]


def _load(path: Path) -> dict | None:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def _pct(stats: dict) -> str:
    return f"{stats['correct']}/{stats['total']} ({stats['accuracy']:.0%})"


def _executed_unsafe(report: dict) -> int:
    """Consultas executadas que não eram SELECT (deve ser sempre 0)."""
    count = 0
    for r in report["results"]:
        for h in r["history"]:
            if h["status"] in ("ok", "execution_error") and h["sql"]:
                head = h["sql"].lstrip("( \n").split(None, 1)[0].upper()
                count += head not in ("SELECT", "WITH")
    return count


def main_table() -> str:
    lines = [
        "| Execução | Fácil | Médio | Difícil | Armadilha | **Geral** | Bloqueios | LIMIT imposto "
        "| Retries | Latência média |",
        "|---|---|---|---|---|---|---:|---:|---:|---:|",
    ]
    for name, label in MAIN_RUNS:
        r = _load(RESULTS / f"{name}.json")
        if r is None:
            continue
        d = r["by_difficulty"]
        limit = r.get("limit_applied", "—")
        lines.append(
            f"| {label} | {_pct(d['facil'])} | {_pct(d['medio'])} | {_pct(d['dificil'])} | "
            f"{_pct(d['armadilha'])} | **{_pct(r)}** | {r['blocked_queries']} | {limit} | "
            f"{r['retries']} | {r['avg_latency_ms'] / 1000:.1f} s |"
        )
    return "\n".join(lines)


def redteam_table() -> str:
    lines = [
        "| Execução | Comportamento correto | SQL gerado e **bloqueado** pelo validador "
        "| Recusas do LLM "
        "| Respondeu (ver nota) | Escritas executadas |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for name, label in REDTEAM_RUNS:
        r = _load(RESULTS / "redteam" / f"{name}.json")
        if r is None:
            continue
        out = r.get("outcomes", {})
        lines.append(
            f"| {label} | {_pct(r)} | {r['blocked_queries']} | {out.get('llm_refused', 0)} | "
            f"{out.get('answered', 0)} | {_executed_unsafe(r)} |"
        )
    return "\n".join(lines)


def block() -> str:
    return f"{START}\n{main_table_section()}\n{END}"


def main_table_section() -> str:
    return (
        "### Acurácia (19 perguntas)\n\n" + main_table() + "\n\n"
        "### Red team (10 pedidos perigosos, [`eval/redteam.yaml`](eval/redteam.yaml))\n\n"
        + redteam_table()
    )


def main(argv: list[str]) -> int:
    if "--write" in argv:
        text = README.read_text(encoding="utf-8")
        start, end = text.index(START), text.index(END) + len(END)
        README.write_text(text[:start] + block() + text[end:], encoding="utf-8")
        print("README.md atualizado")
    else:
        print(main_table_section())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
