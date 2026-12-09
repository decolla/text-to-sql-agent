"""Gera o DER (Mermaid) a partir de db/init/01_schema.sql e valida que está em dia.

  python scripts/er_diagram.py           # imprime o bloco Mermaid
  python scripts/er_diagram.py --write   # reescreve docs/er-diagram.md
  python scripts/er_diagram.py --check   # sai com erro se o arquivo estiver desatualizado

O mesmo parser é usado nos testes para garantir que o DER bate com o schema real.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path

import sqlglot
from sqlglot import exp

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_SQL = ROOT / "db" / "init" / "01_schema.sql"
ER_DOC = ROOT / "docs" / "er-diagram.md"
README = ROOT / "README.md"
README_START, README_END = "<!-- ER:START -->", "<!-- ER:END -->"


@dataclass
class Column:
    name: str
    type: str
    pk: bool = False
    fk: bool = False
    unique: bool = False
    not_null: bool = False


@dataclass
class Table:
    name: str
    columns: list[Column] = field(default_factory=list)
    # (coluna, tabela_ref, coluna_ref, on_delete)
    fks: list[tuple[str, str, str, str]] = field(default_factory=list)
    unique_together: list[list[str]] = field(default_factory=list)


def parse_schema(sql: str) -> dict[str, Table]:
    tables: dict[str, Table] = {}
    for stmt in sqlglot.parse(sql, read="postgres"):
        if not isinstance(stmt, exp.Create) or stmt.kind != "TABLE":
            continue
        schema_node = stmt.this
        table = Table(schema_node.this.name)
        for item in schema_node.expressions:
            if isinstance(item, exp.ColumnDef):
                col = Column(item.name, _type_name(item.args["kind"]))
                for constraint in item.constraints:
                    kind = constraint.kind
                    if isinstance(kind, exp.PrimaryKeyColumnConstraint):
                        col.pk = col.not_null = True
                    elif isinstance(kind, exp.NotNullColumnConstraint):
                        col.not_null = True
                    elif isinstance(kind, exp.UniqueColumnConstraint):
                        col.unique = True
                    elif isinstance(kind, exp.Reference):
                        ref = kind.this
                        on_delete = ""
                        for opt in kind.args.get("options") or []:
                            text = str(opt).upper()
                            if text.startswith("ON DELETE"):
                                on_delete = text.removeprefix("ON DELETE ").strip()
                        col.fk = True
                        table.fks.append(
                            (col.name, ref.this.name, ref.expressions[0].name, on_delete)
                        )
                table.columns.append(col)
            elif isinstance(item, exp.UniqueColumnConstraint):
                table.unique_together.append([c.name for c in item.this.expressions])
        tables[table.name] = table
    return tables


_TYPE_NAMES = {"decimal": "numeric", "int": "integer"}


def _type_name(kind: exp.DataType) -> str:
    base = kind.sql(dialect="postgres").lower().split("(")[0].strip()
    return _TYPE_NAMES.get(base, base)


def to_mermaid(tables: dict[str, Table]) -> str:
    lines = ["erDiagram"]
    for t in tables.values():
        for col, ref_table, _ref_col, _on_delete in t.fks:
            nullable = not next(c for c in t.columns if c.name == col).not_null
            left = "|o" if nullable else "||"
            lines.append(f'    {ref_table} {left}--o{{ {t.name} : "{col}"')
    for t in tables.values():
        lines.append(f"    {t.name} {{")
        for c in t.columns:
            keys = [k for k, on in (("PK", c.pk), ("FK", c.fk), ("UK", c.unique)) if on]
            mtype = c.type.replace(" ", "_")
            key_text = f" {','.join(keys)}" if keys else ""
            lines.append(f"        {mtype} {c.name}{key_text}")
        lines.append("    }")
    return "\n".join(lines)


def render_doc(tables: dict[str, Table]) -> str:
    fk_rows = [
        f"| `{t.name}.{col}` | `{ref}.{ref_col}` | {on or 'NO ACTION'} |"
        for t in tables.values()
        for col, ref, ref_col, on in t.fks
    ]
    return (
        "# Diagrama entidade-relacionamento\n\n"
        "Gerado por `scripts/er_diagram.py` a partir de `db/init/01_schema.sql` "
        "(o teste `tests/test_er_diagram.py` falha se este arquivo ficar desatualizado).\n\n"
        "Todas as tabelas ficam no schema `shop`.\n\n"
        "```mermaid\n" + to_mermaid(tables) + "\n```\n\n"
        "## Chaves estrangeiras\n\n"
        "| Coluna | Referencia | ON DELETE |\n|---|---|---|\n"
        + "\n".join(fk_rows)
        + "\n"
        + "\n## Unicidade composta\n\n"
        + "\n".join(
            f"- `{t.name}` ({', '.join(cols)})"
            for t in tables.values()
            for cols in t.unique_together
        )
        + "\n"
    )


def readme_block(tables: dict[str, Table]) -> str:
    return f"{README_START}\n```mermaid\n{to_mermaid(tables)}\n```\n{README_END}"


def update_readme(text: str, tables: dict[str, Table]) -> str:
    start, end = text.index(README_START), text.index(README_END) + len(README_END)
    return text[:start] + readme_block(tables) + text[end:]


def main(argv: list[str]) -> int:
    tables = parse_schema(SCHEMA_SQL.read_text(encoding="utf-8"))
    doc = render_doc(tables)
    if "--write" in argv:
        ER_DOC.parent.mkdir(exist_ok=True)
        ER_DOC.write_text(doc, encoding="utf-8")
        README.write_text(
            update_readme(README.read_text(encoding="utf-8"), tables), encoding="utf-8"
        )
        print(f"wrote {ER_DOC} and README.md")
    elif "--check" in argv:
        readme = README.read_text(encoding="utf-8")
        if (
            not ER_DOC.exists()
            or ER_DOC.read_text(encoding="utf-8") != doc
            or readme_block(tables) not in readme
        ):
            print("DER desatualizado: rode scripts/er_diagram.py --write")
            return 1
        print("DER em dia com o schema")
    else:
        print(to_mermaid(tables))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
