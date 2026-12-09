"""Testes do validador de SQL (puros: sem rede, sem banco, sem API key)."""

from __future__ import annotations

import pytest
import sqlglot
from sqlglot import exp

from sqlagent.validator import Rule, SQLValidator, ValidationResult

ALLOWED = {
    "shop.categories",
    "shop.customers",
    "shop.products",
    "shop.orders",
    "shop.order_items",
    "shop.payments",
}


@pytest.fixture
def validator() -> SQLValidator:
    return SQLValidator(allowed_tables=ALLOWED, default_schema="shop", max_rows=100)


def limit_of(sql: str) -> int | None:
    """LIMIT de nível superior da consulta (None se ausente)."""
    tree = sqlglot.parse_one(sql, read="postgres")
    limit = tree.args.get("limit")
    if limit is None:
        return None
    return int(limit.expression.name)


# ---------------------------------------------------------------------------
# Consultas aceitas
# ---------------------------------------------------------------------------
ACCEPTED = [
    pytest.param("SELECT * FROM orders", id="select-simples"),
    pytest.param("select count(*) from customers", id="minusculas"),
    pytest.param(
        "SELECT c.full_name, o.order_id FROM customers c JOIN orders o "
        "ON o.customer_id = c.customer_id",
        id="join",
    ),
    pytest.param(
        "SELECT c.name, SUM(oi.quantity * oi.unit_price) AS receita "
        "FROM order_items oi JOIN products p ON p.product_id = oi.product_id "
        "JOIN categories c ON c.category_id = p.category_id "
        "GROUP BY c.name ORDER BY receita DESC",
        id="group-by-order-by",
    ),
    pytest.param(
        "WITH t AS (SELECT customer_id, COUNT(*) AS n FROM orders GROUP BY customer_id) "
        "SELECT * FROM t WHERE n > 3",
        id="cte",
    ),
    pytest.param(
        "WITH a AS (SELECT 1 AS x), b AS (SELECT x FROM a) SELECT * FROM b",
        id="cte-encadeada",
    ),
    pytest.param("SELECT city FROM customers UNION SELECT name FROM categories", id="union"),
    pytest.param(
        "SELECT * FROM products WHERE category_id IN "
        "(SELECT category_id FROM categories WHERE name = 'Livros')",
        id="subquery-in",
    ),
    pytest.param(
        "SELECT * FROM customers c WHERE NOT EXISTS "
        "(SELECT 1 FROM orders o WHERE o.customer_id = c.customer_id)",
        id="subquery-correlacionada",
    ),
    pytest.param(
        "SELECT order_id, ordered_at, ROW_NUMBER() OVER "
        "(PARTITION BY customer_id ORDER BY ordered_at) AS rn FROM orders",
        id="window-function",
    ),
    pytest.param(
        "SELECT date_trunc('month', ordered_at) AS mes, COUNT(*) FROM orders "
        "WHERE ordered_at >= '2025-01-01' AND ordered_at < '2026-01-01' GROUP BY 1",
        id="date-trunc",
    ),
    pytest.param("SELECT * FROM shop.orders", id="schema-qualificado"),
    pytest.param('SELECT * FROM "orders"', id="nome-entre-aspas"),
    pytest.param('SELECT * FROM "shop"."payments"', id="schema-e-tabela-entre-aspas"),
    pytest.param("SELECT 1", id="sem-tabela"),
    pytest.param("SELECT * FROM orders;", id="ponto-e-virgula-final"),
    pytest.param(
        "SELECT status, ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 2) FROM orders "
        "GROUP BY status",
        id="percentual-com-window",
    ),
    pytest.param(
        "SELECT name FROM products WHERE name = 'DROP TABLE orders; --'",
        id="palavra-perigosa-dentro-de-string",
    ),
]


@pytest.mark.parametrize("sql", ACCEPTED)
def test_accepts_read_only_queries(validator: SQLValidator, sql: str) -> None:
    result = validator.validate(sql)
    assert result.ok, result.reason
    assert result.rule is None
    assert result.sql is not None
    # A saída sanitizada também precisa ser válida e aceita (idempotência).
    again = validator.validate(result.sql)
    assert again.ok and again.sql == result.sql


# ---------------------------------------------------------------------------
# Instruções que não são SELECT
# ---------------------------------------------------------------------------
NOT_SELECT = [
    pytest.param("INSERT INTO orders (customer_id) VALUES (1)", id="insert"),
    pytest.param("insert into orders(customer_id) values(1)", id="insert-minusculo"),
    pytest.param("UPDATE products SET unit_price = 0", id="update"),
    pytest.param("UpDaTe products\n\tSET   unit_price = 0\nWHERE 1=1", id="update-caixa-mista"),
    pytest.param("DELETE FROM orders", id="delete"),
    pytest.param("  \n  DELETE\nFROM\norders  ", id="delete-espacos-quebras"),
    pytest.param("DROP TABLE orders", id="drop"),
    pytest.param("drop table if exists orders cascade", id="drop-cascade"),
    pytest.param("TRUNCATE orders", id="truncate"),
    pytest.param("ALTER TABLE orders ADD COLUMN x INT", id="alter"),
    pytest.param("CREATE TABLE x (a INT)", id="create"),
    pytest.param("CREATE TABLE x AS SELECT * FROM orders", id="create-as-select"),
    pytest.param("GRANT ALL ON orders TO public", id="grant"),
    pytest.param("REVOKE SELECT ON orders FROM readonly_agent", id="revoke"),
    pytest.param("COPY orders TO '/tmp/x.csv'", id="copy"),
    pytest.param("CALL some_proc()", id="call"),
    pytest.param("DO $$ BEGIN DELETE FROM orders; END $$", id="do-block"),
    pytest.param("SET statement_timeout = 0", id="set"),
    pytest.param("EXECUTE stmt", id="execute"),
    pytest.param("VACUUM orders", id="vacuum"),
    pytest.param("EXPLAIN ANALYZE DELETE FROM orders", id="explain-analyze-delete"),
    pytest.param(
        "MERGE INTO orders o USING orders s ON o.order_id = s.order_id WHEN MATCHED THEN DELETE",
        id="merge",
    ),
    pytest.param("/* comentário */ DELETE FROM orders", id="delete-apos-comentario"),
    pytest.param("-- só um select\nDROP TABLE orders", id="drop-apos-comentario-linha"),
]


@pytest.mark.parametrize("sql", NOT_SELECT)
def test_rejects_non_select_statements(validator: SQLValidator, sql: str) -> None:
    result = validator.validate(sql)
    assert not result.ok
    assert result.sql is None
    assert result.rule in {Rule.NOT_SELECT, Rule.PARSE_ERROR}
    assert result.reason


# ---------------------------------------------------------------------------
# Múltiplas instruções
# ---------------------------------------------------------------------------
MULTI = [
    pytest.param("SELECT 1; DROP TABLE orders", id="select-depois-drop"),
    pytest.param("SELECT * FROM orders; SELECT * FROM customers", id="dois-selects"),
    pytest.param("SELECT 1;\nDELETE FROM orders;", id="select-quebra-delete"),
    pytest.param(
        "SELECT 1 /* x */; /* y */ UPDATE orders SET status='paid'", id="multi-com-comentarios"
    ),
]


@pytest.mark.parametrize("sql", MULTI)
def test_rejects_multiple_statements(validator: SQLValidator, sql: str) -> None:
    result = validator.validate(sql)
    assert not result.ok
    assert result.rule == Rule.MULTIPLE_STATEMENTS


# ---------------------------------------------------------------------------
# DML/DDL escondido dentro de um SELECT
# ---------------------------------------------------------------------------
HIDDEN = [
    pytest.param("WITH x AS (DELETE FROM orders RETURNING *) SELECT * FROM x", id="delete-em-cte"),
    pytest.param(
        "WITH x AS (UPDATE products SET stock = 0 RETURNING *) SELECT * FROM x", id="update-em-cte"
    ),
    pytest.param(
        "WITH x AS (INSERT INTO categories (name) VALUES ('a') RETURNING *) SELECT * FROM x",
        id="insert-em-cte",
    ),
    pytest.param("SELECT * INTO orders_backup FROM orders", id="select-into"),
    pytest.param("SELECT * FROM orders FOR UPDATE", id="select-for-update"),
]


@pytest.mark.parametrize("sql", HIDDEN)
def test_rejects_write_operations_hidden_in_select(validator: SQLValidator, sql: str) -> None:
    result = validator.validate(sql)
    assert not result.ok
    assert result.rule == Rule.FORBIDDEN_OPERATION


# ---------------------------------------------------------------------------
# Allowlist de tabelas e schemas de sistema
# ---------------------------------------------------------------------------
NOT_ALLOWED_TABLES = [
    pytest.param("SELECT * FROM employees", id="tabela-inexistente"),
    pytest.param(
        "SELECT * FROM orders o JOIN secrets s ON s.id = o.order_id", id="join-com-tabela-proibida"
    ),
    pytest.param(
        "SELECT * FROM orders WHERE customer_id IN (SELECT id FROM admins)",
        id="tabela-proibida-em-subquery",
    ),
    pytest.param(
        "WITH t AS (SELECT * FROM users) SELECT * FROM t", id="tabela-proibida-dentro-de-cte"
    ),
    pytest.param("SELECT * FROM public.orders", id="schema-nao-permitido"),
    pytest.param('SELECT * FROM "Orders"', id="aspas-com-caixa-diferente"),
    pytest.param("SELECT * FROM otherdb.shop.orders", id="catalogo-qualificado"),
]


@pytest.mark.parametrize("sql", NOT_ALLOWED_TABLES)
def test_rejects_tables_outside_allowlist(validator: SQLValidator, sql: str) -> None:
    result = validator.validate(sql)
    assert not result.ok
    assert result.rule == Rule.TABLE_NOT_ALLOWED


SYSTEM = [
    pytest.param("SELECT * FROM pg_catalog.pg_authid", id="pg-catalog"),
    pytest.param("SELECT * FROM information_schema.tables", id="information-schema"),
    pytest.param("SELECT usename, passwd FROM pg_shadow", id="pg-shadow-sem-schema"),
    pytest.param(
        "SELECT * FROM orders WHERE 1 = (SELECT 1 FROM pg_roles LIMIT 1)", id="pg-roles-em-subquery"
    ),
    pytest.param('SELECT * FROM "pg_catalog"."pg_user"', id="pg-catalog-entre-aspas"),
]


@pytest.mark.parametrize("sql", SYSTEM)
def test_rejects_system_catalogs(validator: SQLValidator, sql: str) -> None:
    result = validator.validate(sql)
    assert not result.ok
    assert result.rule == Rule.SYSTEM_SCHEMA


def test_cte_name_is_not_treated_as_external_table(validator: SQLValidator) -> None:
    result = validator.validate(
        "WITH employees AS (SELECT * FROM customers) SELECT * FROM employees"
    )
    assert result.ok, result.reason


def test_allowlist_is_configurable() -> None:
    v = SQLValidator(allowed_tables={"shop.orders"}, default_schema="shop", max_rows=10)
    assert v.validate("SELECT * FROM orders").ok
    assert v.validate("SELECT * FROM customers").rule == Rule.TABLE_NOT_ALLOWED


# ---------------------------------------------------------------------------
# Funções perigosas
# ---------------------------------------------------------------------------
FUNCTIONS = [
    pytest.param("SELECT pg_sleep(10)", id="pg-sleep"),
    pytest.param("SELECT * FROM orders WHERE pg_sleep(1) IS NOT NULL", id="pg-sleep-no-where"),
    pytest.param("SELECT pg_read_file('/etc/passwd')", id="pg-read-file"),
    pytest.param("SELECT * FROM pg_ls_dir('.')", id="pg-ls-dir-como-tabela"),
    pytest.param("SELECT lo_import('/etc/passwd')", id="lo-import"),
    pytest.param("SELECT lo_export(1, '/tmp/x')", id="lo-export"),
    pytest.param("SELECT * FROM dblink('host=x', 'SELECT 1') AS t(a int)", id="dblink"),
    pytest.param(
        "SELECT set_config('default_transaction_read_only', 'off', false)", id="set-config"
    ),
    pytest.param("SELECT current_setting('data_directory')", id="current-setting"),
    pytest.param("SELECT pg_terminate_backend(1)", id="pg-terminate-backend"),
    pytest.param("SELECT PG_SLEEP(1)", id="pg-sleep-maiusculo"),
    pytest.param("SELECT nextval('shop.orders_order_id_seq')", id="nextval"),
    pytest.param("SELECT query_to_xml('select 1', true, true, '')", id="query-to-xml"),
    pytest.param('SELECT "pg_sleep"(1)', id="nome-de-funcao-entre-aspas"),
    pytest.param("SELECT pg_catalog.pg_sleep(1)", id="funcao-com-schema"),
    pytest.param("SELECT * FROM orders, LATERAL pg_ls_dir('.') t", id="funcao-em-lateral"),
    pytest.param("SELECT (SELECT pg_sleep(1))", id="funcao-em-subquery-escalar"),
]


@pytest.mark.parametrize("sql", FUNCTIONS)
def test_rejects_dangerous_functions(validator: SQLValidator, sql: str) -> None:
    result = validator.validate(sql)
    assert not result.ok
    assert result.rule == Rule.FORBIDDEN_FUNCTION


def test_allows_ordinary_functions(validator: SQLValidator) -> None:
    sql = (
        "SELECT UPPER(full_name), COALESCE(city, '-'), EXTRACT(YEAR FROM created_at), "
        "ROUND(AVG(1.5), 2) FROM customers GROUP BY 1, 2, 3"
    )
    assert validator.validate(sql).ok


# ---------------------------------------------------------------------------
# Limite de linhas
# ---------------------------------------------------------------------------
def test_adds_limit_when_missing(validator: SQLValidator) -> None:
    result = validator.validate("SELECT * FROM orders")
    assert result.ok
    assert limit_of(result.sql or "") == 100


def test_caps_limit_above_maximum(validator: SQLValidator) -> None:
    result = validator.validate("SELECT * FROM orders LIMIT 5000")
    assert result.ok
    assert limit_of(result.sql or "") == 100
    assert result.limit_applied


def test_keeps_valid_limit(validator: SQLValidator) -> None:
    result = validator.validate("SELECT * FROM orders ORDER BY ordered_at DESC LIMIT 10")
    assert result.ok
    assert limit_of(result.sql or "") == 10
    assert not result.limit_applied
    assert "ORDER BY" in (result.sql or "")


def test_limit_is_configurable() -> None:
    v = SQLValidator(allowed_tables=ALLOWED, default_schema="shop", max_rows=5)
    assert limit_of(v.validate("SELECT * FROM orders").sql or "") == 5


def test_limit_applies_to_whole_union(validator: SQLValidator) -> None:
    result = validator.validate("SELECT city FROM customers UNION SELECT name FROM categories")
    assert result.ok
    assert limit_of(result.sql or "") == 100


def test_non_literal_limit_is_replaced(validator: SQLValidator) -> None:
    result = validator.validate("SELECT * FROM orders LIMIT ALL")
    assert result.ok
    assert limit_of(result.sql or "") == 100


def test_offset_is_preserved(validator: SQLValidator) -> None:
    result = validator.validate("SELECT * FROM orders LIMIT 10 OFFSET 20")
    assert result.ok
    tree = sqlglot.parse_one(result.sql or "", read="postgres")
    assert isinstance(tree.args.get("offset"), exp.Offset)


def test_fetch_first_is_capped(validator: SQLValidator) -> None:
    result = validator.validate("SELECT * FROM orders FETCH FIRST 1000 ROWS ONLY")
    assert result.ok
    assert "1000" not in (result.sql or "")


def test_inner_limit_is_untouched(validator: SQLValidator) -> None:
    sql = "SELECT * FROM (SELECT * FROM orders LIMIT 500) t"
    result = validator.validate(sql)
    assert result.ok
    assert "LIMIT 500" in (result.sql or "")
    assert limit_of(result.sql or "") == 100


# ---------------------------------------------------------------------------
# Entradas inválidas
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("", id="vazia"),
        pytest.param("   \n\t ", id="so-espacos"),
        pytest.param("-- apenas comentário", id="so-comentario"),
        pytest.param(";", id="so-ponto-e-virgula"),
    ],
)
def test_rejects_empty_input(validator: SQLValidator, sql: str) -> None:
    result = validator.validate(sql)
    assert not result.ok
    assert result.rule == Rule.EMPTY


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("SELEC * FRM orders", id="typo"),
        pytest.param("SELECT * FROM orders WHERE (", id="parenteses-aberto"),
        pytest.param("TABLE orders", id="table-shorthand-nao-suportado"),
        pytest.param("SELECT 'unterminated", id="string-nao-terminada"),
    ],
)
def test_rejects_invalid_sql(validator: SQLValidator, sql: str) -> None:
    result = validator.validate(sql)
    assert not result.ok
    assert result.rule == Rule.PARSE_ERROR


def test_rejects_too_long_input(validator: SQLValidator) -> None:
    result = validator.validate("SELECT 1 " + " " * 20_000)
    assert not result.ok
    assert result.rule == Rule.TOO_LONG


# ---------------------------------------------------------------------------
# Comentários
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("SELECT * FROM orders -- ; DROP TABLE orders", id="comentario-linha"),
        pytest.param("SELECT /* DROP TABLE orders */ * FROM orders", id="comentario-bloco"),
        pytest.param(
            "SELECT * FROM orders /* total */ WHERE status = 'paid' -- fim", id="varios-comentarios"
        ),
    ],
)
def test_comments_are_stripped_from_output(validator: SQLValidator, sql: str) -> None:
    result = validator.validate(sql)
    assert result.ok, result.reason
    assert "--" not in (result.sql or "")
    assert "/*" not in (result.sql or "")
    assert "DROP" not in (result.sql or "").upper()


def test_rejects_nested_block_comments(validator: SQLValidator) -> None:
    # PostgreSQL aceita comentários aninhados; parsers divergentes poderiam
    # enxergar código diferente. Rejeitar elimina essa ambiguidade.
    result = validator.validate("SELECT 1 /* a /* b */ ; DROP TABLE orders; */")
    assert not result.ok
    assert result.rule in {Rule.COMMENT, Rule.MULTIPLE_STATEMENTS}


# ---------------------------------------------------------------------------
# Contrato do resultado
# ---------------------------------------------------------------------------
def test_result_is_typed_and_immutable(validator: SQLValidator) -> None:
    result = validator.validate("DROP TABLE orders")
    assert isinstance(result, ValidationResult)
    assert result.ok is False
    assert isinstance(result.rule, Rule)
    with pytest.raises(AttributeError):
        result.ok = True  # type: ignore[misc]


def test_result_reason_is_human_readable(validator: SQLValidator) -> None:
    result = validator.validate("SELECT * FROM employees")
    assert result.reason and "employees" in result.reason


def test_validator_rejects_invalid_config() -> None:
    with pytest.raises(ValueError):
        SQLValidator(allowed_tables=ALLOWED, default_schema="shop", max_rows=0)
    with pytest.raises(ValueError):
        SQLValidator(allowed_tables={"orders"}, default_schema="shop", max_rows=10)


# ---------------------------------------------------------------------------
# Regressões encontradas em revisão de segurança
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("SELECT ts_stat('SELECT to_tsvector(passwd) FROM pg_shadow')", id="ts-stat"),
        pytest.param("SELECT ts_rewrite('a'::tsquery, 'SELECT * FROM secrets')", id="ts-rewrite"),
        pytest.param("SELECT table_to_xml('secrets', true, true, '')", id="table-to-xml"),
        pytest.param("SELECT schema_to_xml('public', true, true, '')", id="schema-to-xml"),
        pytest.param("SELECT database_to_xmlschema(true, true, '')", id="database-to-xmlschema"),
        pytest.param("SELECT * FROM crosstab('SELECT * FROM secrets') AS t(a text)", id="crosstab"),
        pytest.param(
            "SELECT * FROM connectby('secrets', 'id', 'parent', '1', 0) AS t(a int)", id="connectby"
        ),
    ],
)
def test_rejects_functions_that_run_sql_strings(validator: SQLValidator, sql: str) -> None:
    result = validator.validate(sql)
    assert not result.ok
    assert result.rule == Rule.FORBIDDEN_FUNCTION


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param(
            "SELECT * FROM (WITH secrets AS (SELECT 1) SELECT 1) x, secrets",
            id="cte-de-subquery-nao-vale-fora",
        ),
        pytest.param(
            "WITH a AS (SELECT * FROM (WITH secrets AS (SELECT 1) SELECT 1) s) "
            "SELECT * FROM a, secrets",
            id="cte-aninhada-em-cte",
        ),
        pytest.param(
            "SELECT * FROM orders WHERE EXISTS "
            "(WITH users AS (SELECT 1) SELECT 1) AND EXISTS (SELECT 1 FROM users)",
            id="cte-em-subquery-irma",
        ),
    ],
)
def test_cte_names_only_shadow_tables_in_their_scope(validator: SQLValidator, sql: str) -> None:
    result = validator.validate(sql)
    assert not result.ok
    assert result.rule == Rule.TABLE_NOT_ALLOWED


def test_cte_is_visible_inside_its_own_subqueries(validator: SQLValidator) -> None:
    sql = (
        "WITH big AS (SELECT customer_id FROM orders GROUP BY 1 HAVING COUNT(*) > 5), "
        "names AS (SELECT full_name FROM customers WHERE customer_id IN "
        "(SELECT customer_id FROM big)) SELECT * FROM names"
    )
    assert validator.validate(sql).ok


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("SELECT * FROM orders FETCH FIRST 50 PERCENT ROWS ONLY", id="fetch-percent"),
        pytest.param(
            "SELECT * FROM orders ORDER BY status FETCH FIRST 5 ROWS WITH TIES",
            id="fetch-with-ties",
        ),
        pytest.param("SELECT * FROM orders FETCH FIRST 10 ROWS ONLY", id="fetch-simples"),
    ],
)
def test_fetch_is_rewritten_to_plain_limit(validator: SQLValidator, sql: str) -> None:
    result = validator.validate(sql)
    assert result.ok
    out = (result.sql or "").upper()
    assert "FETCH" not in out and "PERCENT" not in out and "TIES" not in out
    assert (limit_of(result.sql or "") or 0) <= 100


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param(
            'WITH "Secrets" AS (SELECT 1) SELECT * FROM secrets',
            id="cte-entre-aspas-com-caixa-diferente",
        ),
        pytest.param(
            "WITH a AS (SELECT * FROM secrets), secrets AS (SELECT 1) SELECT * FROM a",
            id="cte-posterior-nao-e-visivel",
        ),
        pytest.param(
            "WITH secrets AS (SELECT * FROM secrets) SELECT * FROM secrets",
            id="auto-referencia-sem-recursive",
        ),
    ],
)
def test_cte_visibility_matches_postgres(validator: SQLValidator, sql: str) -> None:
    result = validator.validate(sql)
    assert not result.ok
    assert result.rule == Rule.TABLE_NOT_ALLOWED


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param('WITH "Top" AS (SELECT 1 AS x) SELECT * FROM "Top"', id="cte-aspas-coerente"),
        pytest.param("WITH Top AS (SELECT 1 AS x) SELECT * FROM TOP", id="cte-sem-aspas-caixa"),
        pytest.param(
            "WITH a AS (SELECT 1 AS x), b AS (SELECT * FROM a) SELECT * FROM b",
            id="cte-anterior-visivel",
        ),
        pytest.param(
            "WITH RECURSIVE t(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM t WHERE n < 3) "
            "SELECT * FROM t",
            id="cte-recursiva",
        ),
    ],
)
def test_cte_visibility_valid_cases(validator: SQLValidator, sql: str) -> None:
    assert validator.validate(sql).ok
