"""O DER versionado (docs/er-diagram.md) precisa bater com o schema real."""

from __future__ import annotations

import importlib.util
import os
import re
import sys
from pathlib import Path

import psycopg
import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("er_diagram", ROOT / "scripts" / "er_diagram.py")
assert _spec and _spec.loader
er = importlib.util.module_from_spec(_spec)
sys.modules["er_diagram"] = er  # necessário para @dataclass
_spec.loader.exec_module(er)


def _parse_mermaid(doc: str) -> tuple[dict[str, set[str]], set[tuple[str, str, str]]]:
    """Extrai {tabela: {colunas}} e {(tabela_ref, tabela, coluna_fk)} do bloco Mermaid."""
    block = doc.split("```mermaid", 1)[1].split("```", 1)[0]
    tables: dict[str, set[str]] = {}
    for name, body in re.findall(r"^\s{4}(\w+) \{\n(.*?)\n\s{4}\}", block, re.M | re.S):
        tables[name] = {line.split()[1] for line in body.strip().splitlines()}
    rels = set(re.findall(r'^\s{4}(\w+) \S+ (\w+) : "(\w+)"', block, re.M))
    return tables, rels


def test_er_doc_is_up_to_date_with_ddl() -> None:
    tables = er.parse_schema(er.SCHEMA_SQL.read_text(encoding="utf-8"))
    assert er.ER_DOC.read_text(encoding="utf-8") == er.render_doc(tables), (
        "rode: python scripts/er_diagram.py --write"
    )


def test_readme_embeds_the_same_er_diagram() -> None:
    tables = er.parse_schema(er.SCHEMA_SQL.read_text(encoding="utf-8"))
    assert er.readme_block(tables) in er.README.read_text(encoding="utf-8")


def test_er_doc_matches_ddl_structure() -> None:
    tables = er.parse_schema(er.SCHEMA_SQL.read_text(encoding="utf-8"))
    doc_tables, doc_rels = _parse_mermaid(er.ER_DOC.read_text(encoding="utf-8"))
    assert (
        set(doc_tables)
        == set(tables)
        == {"categories", "customers", "products", "orders", "order_items", "payments"}
    )
    for name, t in tables.items():
        assert doc_tables[name] == {c.name for c in t.columns}
    assert doc_rels == {(ref, t.name, col) for t in tables.values() for col, ref, _, _ in t.fks}


def _db_reachable() -> bool:
    from dotenv import load_dotenv

    load_dotenv()
    dsn = os.getenv("DATABASE_URL", "")
    try:
        with psycopg.connect(dsn, connect_timeout=3):
            return bool(dsn)
    except psycopg.Error:
        return False


@pytest.mark.db
@pytest.mark.skipif(not _db_reachable(), reason="PostgreSQL indisponível")
def test_er_doc_matches_live_database() -> None:
    """Compara o DER com o catálogo do banco em execução (tabelas, colunas e FKs)."""
    doc_tables, doc_rels = _parse_mermaid(er.ER_DOC.read_text(encoding="utf-8"))
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        cols = conn.execute(
            "SELECT c.relname, a.attname FROM pg_attribute a "
            "JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'shop' AND c.relkind = 'r' AND a.attnum > 0 AND NOT a.attisdropped"
        ).fetchall()
        fks = conn.execute(
            "SELECT rt.relname, t.relname, a.attname FROM pg_constraint con "
            "JOIN pg_class t ON t.oid = con.conrelid JOIN pg_class rt ON rt.oid = con.confrelid "
            "JOIN pg_namespace n ON n.oid = t.relnamespace "
            "JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = con.conkey[1] "
            "WHERE con.contype = 'f' AND n.nspname = 'shop'"
        ).fetchall()
    live: dict[str, set[str]] = {}
    for table, col in cols:
        live.setdefault(table, set()).add(col)
    assert doc_tables == live
    assert doc_rels == set(fks)
