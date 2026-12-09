"""Acesso ao banco: execução somente leitura e introspecção do schema."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

import psycopg
from psycopg import sql as pgsql

logger = logging.getLogger(__name__)


class UnsafeConnectionError(RuntimeError):
    """A conexão configurada tem privilégios além de leitura: o agente se recusa a usá-la."""


class QueryExecutionError(RuntimeError):
    """Erro do PostgreSQL ao executar uma consulta (mensagem segura para o LLM)."""


@dataclass(frozen=True)
class QueryResult:
    columns: list[str]
    rows: list[tuple[Any, ...]]


@dataclass(frozen=True)
class ColumnInfo:
    name: str
    data_type: str
    nullable: bool
    description: str | None


@dataclass(frozen=True)
class TableInfo:
    schema: str
    name: str
    description: str | None
    columns: list[ColumnInfo]
    primary_key: list[str]
    foreign_keys: list[tuple[str, str, str]]  # (coluna, tabela_ref, coluna_ref)


class ReadOnlyExecutor:
    """Executa SQL **já validado** com o papel somente leitura.

    Na primeira utilização verifica que o usuário da conexão não é superusuário
    nem tem privilégios de escrita nas tabelas permitidas; caso contrário,
    recusa-se a executar qualquer coisa (`UnsafeConnectionError`).
    Cada consulta roda numa transação READ ONLY com statement_timeout local.
    """

    def __init__(
        self,
        dsn: str,
        allowed_tables: Iterable[str],
        statement_timeout_ms: int = 5000,
        connect_timeout: int = 10,
    ) -> None:
        self._dsn = dsn
        self._allowed = tuple(allowed_tables)
        self._timeout_ms = int(statement_timeout_ms)
        self._connect_timeout = connect_timeout
        self._verified = False

    def _connect(self) -> psycopg.Connection:
        return psycopg.connect(
            self._dsn, connect_timeout=self._connect_timeout, application_name="sqlagent"
        )

    def verify_readonly(self) -> str:
        """Garante que a conexão é de leitura. Retorna o nome do papel."""
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT current_user, r.rolsuper, r.rolcreaterole, r.rolcreatedb, r.rolbypassrls "
                "FROM pg_roles r WHERE r.rolname = current_user"
            )
            row = cur.fetchone()
            if row is None:  # pragma: no cover - papel sempre existe
                raise UnsafeConnectionError("não foi possível identificar o papel da conexão")
            role, is_super, create_role, create_db, bypass_rls = row
            if is_super or create_role or create_db or bypass_rls:
                raise UnsafeConnectionError(
                    f"o papel '{role}' tem privilégios administrativos; use readonly_agent"
                )
            for table in self._allowed:
                cur.execute(
                    "SELECT has_table_privilege(current_user, %s, "
                    "'INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER')",
                    (table,),
                )
                result = cur.fetchone()
                if result and result[0]:
                    raise UnsafeConnectionError(
                        f"o papel '{role}' pode escrever em {table}; use readonly_agent"
                    )
            cur.execute("SHOW default_transaction_read_only")
            ro = cur.fetchone()
            if not ro or ro[0] != "on":
                raise UnsafeConnectionError(
                    f"o papel '{role}' não tem default_transaction_read_only = on"
                )
        self._verified = True
        logger.info("conexão verificada como somente leitura (papel=%s)", role)
        return str(role)

    def execute(self, sql: str) -> QueryResult:
        """Executa uma consulta validada e devolve colunas e linhas."""
        if not self._verified:
            self.verify_readonly()
        try:
            with self._connect() as conn:
                # BEGIN READ ONLY explícito, além do default do papel.
                conn.read_only = True
                with conn.cursor() as cur:
                    cur.execute(
                        pgsql.SQL("SET LOCAL statement_timeout = {}").format(
                            pgsql.Literal(self._timeout_ms)
                        )
                    )
                    cur.execute(sql.encode())  # SQL já sanitizado pelo validador
                    columns = [d.name for d in (cur.description or [])]
                    rows = cur.fetchall() if cur.description else []
                # Nada a confirmar: a transação é só de leitura e termina aqui.
                conn.rollback()
        except psycopg.errors.QueryCanceled as err:
            raise QueryExecutionError(
                f"a consulta excedeu o tempo limite de {self._timeout_ms} ms"
            ) from err
        except psycopg.Error as err:
            message = (err.diag.message_primary if err.diag else None) or str(err)
            raise QueryExecutionError(message.strip().splitlines()[0]) from err
        return QueryResult(columns=columns, rows=[tuple(r) for r in rows])

    # ------------------------------------------------------------ schema
    def introspect(self, schema: str) -> list[TableInfo]:
        """Lê tabelas, colunas, PKs, FKs e comentários (COMMENT ON) do schema."""
        allowed_names = {t.split(".", 1)[1] for t in self._allowed if t.startswith(schema + ".")}
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT c.relname, obj_description(c.oid, 'pg_class')
                FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = %s AND c.relkind IN ('r', 'v', 'p')
                ORDER BY c.relname
                """,
                (schema,),
            )
            tables = [(name, desc) for name, desc in cur.fetchall() if name in allowed_names]
            result: list[TableInfo] = []
            for name, desc in tables:
                cur.execute(
                    """
                    SELECT a.attname, format_type(a.atttypid, a.atttypmod), NOT a.attnotnull,
                           col_description(a.attrelid, a.attnum)
                    FROM pg_attribute a
                    WHERE a.attrelid = %s::regclass AND a.attnum > 0 AND NOT a.attisdropped
                    ORDER BY a.attnum
                    """,
                    (f"{schema}.{name}",),
                )
                columns = [ColumnInfo(*row) for row in cur.fetchall()]
                cur.execute(
                    """
                    SELECT con.contype, a.attname, rt.relname, ra.attname
                    FROM pg_constraint con
                    CROSS JOIN LATERAL unnest(con.conkey) WITH ORDINALITY AS k(attnum, ord)
                    JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = k.attnum
                    LEFT JOIN pg_class rt ON rt.oid = con.confrelid
                    LEFT JOIN pg_attribute ra ON ra.attrelid = con.confrelid
                         AND ra.attnum = con.confkey[k.ord]
                    WHERE con.conrelid = %s::regclass AND con.contype IN ('p', 'f')
                    ORDER BY con.contype, k.ord
                    """,
                    (f"{schema}.{name}",),
                )
                pk, fks = [], []
                for contype, col, ref_table, ref_col in cur.fetchall():
                    if contype == "p":
                        pk.append(col)
                    else:
                        fks.append((col, ref_table, ref_col))
                result.append(TableInfo(schema, name, desc, columns, pk, fks))
        return result


def render_schema(tables: list[TableInfo]) -> str:
    """Formata o schema como texto compacto para o prompt do LLM."""
    lines: list[str] = []
    for t in tables:
        header = f"TABLE {t.name}"
        if t.description:
            header += f"  -- {t.description}"
        lines.append(header)
        fk_map = {col: f"{ref}.{ref_col}" for col, ref, ref_col in t.foreign_keys}
        for c in t.columns:
            tags = []
            if c.name in t.primary_key:
                tags.append("PK")
            if c.name in fk_map:
                tags.append(f"FK -> {fk_map[c.name]}")
            if not c.nullable:
                tags.append("NOT NULL")
            line = f"  {c.name} {c.data_type}"
            if tags:
                line += f" [{', '.join(tags)}]"
            if c.description:
                line += f"  -- {c.description}"
            lines.append(line)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
