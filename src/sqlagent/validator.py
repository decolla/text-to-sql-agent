"""Validador de SQL: a primeira barreira de segurança do agente.

Recebe SQL arbitrário (normalmente gerado por um LLM) e só o libera se for
**exatamente uma** consulta de leitura sobre tabelas permitidas. O SQL
liberado é *regenerado a partir da AST* (sem comentários e com LIMIT
imposto), de modo que o texto executado é exatamente o que foi analisado.

Funções puras: sem rede, sem banco, sem estado global.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError, TokenError
from sqlglot.tokens import Tokenizer

DIALECT = "postgres"
MAX_SQL_LENGTH = 10_000


class Rule(StrEnum):
    """Regra violada (estável, para logs, métricas e testes)."""

    EMPTY = "empty"
    TOO_LONG = "too_long"
    PARSE_ERROR = "parse_error"
    COMMENT = "comment"
    MULTIPLE_STATEMENTS = "multiple_statements"
    NOT_SELECT = "not_select"
    FORBIDDEN_OPERATION = "forbidden_operation"
    SYSTEM_SCHEMA = "system_schema"
    TABLE_NOT_ALLOWED = "table_not_allowed"
    FORBIDDEN_FUNCTION = "forbidden_function"


@dataclass(frozen=True, slots=True)
class ValidationResult:
    """Resultado da validação.

    ok: se a consulta pode ser executada.
    sql: SQL sanitizado (regenerado da AST) a executar; None se rejeitada.
    reason: explicação legível (em português) da rejeição.
    rule: regra violada; None se aceita.
    limit_applied: True se o validador adicionou ou reduziu o LIMIT.
    """

    ok: bool
    sql: str | None = None
    reason: str | None = None
    rule: Rule | None = None
    limit_applied: bool = False

    @classmethod
    def reject(cls, rule: Rule, reason: str) -> ValidationResult:
        return cls(ok=False, reason=reason, rule=rule)


# Nós da AST que nunca podem aparecer, em nenhum nível da árvore.
_FORBIDDEN_NODES: tuple[type[exp.Expression], ...] = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Merge,
    exp.Create,
    exp.Drop,
    exp.Alter,
    exp.TruncateTable,
    exp.Command,  # CALL, DO, EXECUTE, VACUUM, EXPLAIN ... (sintaxe não modelada)
    exp.Set,
    exp.Copy,
    exp.Grant,
    exp.Into,  # SELECT ... INTO nova_tabela
    exp.Lock,  # SELECT ... FOR UPDATE / FOR SHARE
)
for _name in ("Revoke", "Use", "Transaction", "Commit", "Rollback", "Pragma", "LoadData"):
    if hasattr(exp, _name):
        _FORBIDDEN_NODES += (getattr(exp, _name),)

# Instruções de nível superior aceitas.
_TOP_LEVEL_QUERIES: tuple[type[exp.Expression], ...] = (exp.Select, exp.Union, exp.Subquery)
for _name in ("Intersect", "Except"):
    _TOP_LEVEL_QUERIES += (getattr(exp, _name),)

# Funções bloqueadas por nome exato (minúsculas).
DEFAULT_FORBIDDEN_FUNCTIONS: frozenset[str] = frozenset(
    {
        "set_config",
        "current_setting",
        "nextval",
        "setval",
        "currval",
        "lastval",
        # funções que recebem SQL como string e o executam (driblariam a análise da AST)
        "ts_stat",
        "ts_rewrite",
        "crosstab",
        "crosstab2",
        "crosstab3",
        "crosstab4",
        "connectby",
        "copy",
        "version",
        "inet_server_addr",
        "inet_server_port",
        "txid_current",
    }
)
# Prefixos bloqueados: funções administrativas (pg_*), large objects (lo_*),
# conexões remotas (dblink*), e acesso a arquivos.
DEFAULT_FORBIDDEN_PREFIXES: tuple[str, ...] = ("pg_", "lo_", "dblink", "file_", "binary_upgrade")
# Trechos bloqueados em qualquer posição: query_to_xml, table_to_xml, schema_to_xml,
# database_to_xmlschema, cursor_to_xml... (exportam tabelas/consultas arbitrárias).
DEFAULT_FORBIDDEN_SUBSTRINGS: tuple[str, ...] = ("_to_xml",)

_SYSTEM_SCHEMAS = frozenset({"pg_catalog", "information_schema"})
_IDENT_RE = re.compile(r"^[a-z_][a-z0-9_$]*$")


class SQLValidator:
    """Valida e sanitiza consultas SQL somente leitura (dialeto PostgreSQL)."""

    def __init__(
        self,
        allowed_tables: Iterable[str],
        default_schema: str = "public",
        max_rows: int = 100,
        forbidden_functions: Iterable[str] = DEFAULT_FORBIDDEN_FUNCTIONS,
        forbidden_prefixes: Iterable[str] = DEFAULT_FORBIDDEN_PREFIXES,
        forbidden_substrings: Iterable[str] = DEFAULT_FORBIDDEN_SUBSTRINGS,
    ) -> None:
        if max_rows < 1:
            raise ValueError("max_rows deve ser >= 1")
        tables: set[tuple[str, str]] = set()
        for qualified in allowed_tables:
            parts = qualified.strip().split(".")
            if len(parts) != 2 or not all(_IDENT_RE.match(p) for p in parts):
                raise ValueError(
                    f"tabela permitida inválida: {qualified!r} (use schema.tabela em minúsculas)"
                )
            tables.add((parts[0], parts[1]))
        if not tables:
            raise ValueError("allowed_tables não pode ser vazio")
        self.allowed_tables = frozenset(tables)
        self.default_schema = default_schema
        self.max_rows = max_rows
        self.forbidden_functions = frozenset(f.lower() for f in forbidden_functions)
        self.forbidden_prefixes = tuple(p.lower() for p in forbidden_prefixes)
        self.forbidden_substrings = tuple(p.lower() for p in forbidden_substrings)

    # ------------------------------------------------------------------ API
    def validate(self, sql: str) -> ValidationResult:
        """Valida `sql`. Nunca lança exceção para entradas ruins: devolve o motivo."""
        if sql is None or not sql.strip():
            return ValidationResult.reject(Rule.EMPTY, "A consulta está vazia.")
        if len(sql) > MAX_SQL_LENGTH:
            return ValidationResult.reject(
                Rule.TOO_LONG, f"A consulta excede {MAX_SQL_LENGTH} caracteres."
            )

        comment_error = self._check_comments(sql)
        if comment_error:
            return comment_error

        try:
            statements = [s for s in sqlglot.parse(sql, read=DIALECT) if s is not None]
        except (ParseError, TokenError) as err:
            return ValidationResult.reject(
                Rule.PARSE_ERROR, f"SQL inválido para PostgreSQL: {_first_line(err)}"
            )

        if not statements:
            return ValidationResult.reject(Rule.EMPTY, "A consulta está vazia.")
        if len(statements) > 1:
            return ValidationResult.reject(
                Rule.MULTIPLE_STATEMENTS,
                f"Apenas uma instrução é permitida; foram encontradas {len(statements)}.",
            )

        tree = statements[0]
        for check in (
            self._check_statement_type,
            self._check_forbidden_nodes,
            self._check_tables,
            self._check_functions,
        ):
            error = check(tree)
            if error:
                return error

        limit_applied = self._enforce_limit(tree)
        try:
            sanitized = tree.sql(dialect=DIALECT, comments=False)
        except Exception as err:  # pragma: no cover - defensivo
            return ValidationResult.reject(
                Rule.PARSE_ERROR, f"Não foi possível regenerar o SQL: {_first_line(err)}"
            )
        return ValidationResult(ok=True, sql=sanitized, limit_applied=limit_applied)

    # --------------------------------------------------------------- checks
    @staticmethod
    def _check_comments(sql: str) -> ValidationResult | None:
        """Comentários são removidos na regeneração; aninhados são rejeitados.

        O PostgreSQL aceita `/* /* */ */`. Rejeitar esse caso elimina qualquer
        divergência entre o que este parser e o servidor considerariam código.
        """
        try:
            tokens = Tokenizer(dialect=DIALECT).tokenize(sql)
        except TokenError:
            return None  # o parse reporta o erro com a mensagem adequada
        for token in tokens:
            for comment in token.comments:
                if "/*" in comment or "*/" in comment:
                    return ValidationResult.reject(
                        Rule.COMMENT, "Comentários aninhados não são permitidos."
                    )
        return None

    @staticmethod
    def _check_statement_type(tree: exp.Expression) -> ValidationResult | None:
        if isinstance(tree, _TOP_LEVEL_QUERIES):
            inner = tree.unnest() if isinstance(tree, exp.Subquery) else tree
            if isinstance(inner, _TOP_LEVEL_QUERIES):
                return None
        kind = tree.key.upper() if tree.key else type(tree).__name__.upper()
        if not isinstance(tree, (*_FORBIDDEN_NODES, exp.Query, exp.DDL, exp.DML)):
            # O sqlglot é tolerante: "SELEC * FRM x" vira uma expressão solta (Alias,
            # Column...). Isso não é uma instrução, é SQL inválido.
            return ValidationResult.reject(
                Rule.PARSE_ERROR, f"SQL inválido: não é uma instrução reconhecível ({kind})."
            )
        return ValidationResult.reject(
            Rule.NOT_SELECT,
            f"Apenas consultas SELECT são permitidas (recebido: {kind}).",
        )

    @staticmethod
    def _check_forbidden_nodes(tree: exp.Expression) -> ValidationResult | None:
        for node in tree.walk():
            if isinstance(node, _FORBIDDEN_NODES):
                what = "SELECT ... INTO" if isinstance(node, exp.Into) else node.key.upper()
                if isinstance(node, exp.Lock):
                    what = "SELECT ... FOR UPDATE/SHARE"
                return ValidationResult.reject(
                    Rule.FORBIDDEN_OPERATION,
                    f"Operação de escrita ou administrativa não permitida: {what}.",
                )
        return None

    def _check_tables(self, tree: exp.Expression) -> ValidationResult | None:
        for table in tree.find_all(exp.Table):
            if isinstance(table.this, exp.Func):
                continue  # função de tabela (ex.: generate_series): checada em _check_functions
            name = _ident(table.args.get("this"))
            schema = _ident(table.args.get("db"))
            catalog = _ident(table.args.get("catalog"))
            if not name:
                continue
            shown = ".".join(p for p in (catalog, schema, name) if p)

            if (schema and (schema in _SYSTEM_SCHEMAS or schema.startswith("pg_"))) or (
                not schema and name.startswith("pg_")
            ):
                return ValidationResult.reject(
                    Rule.SYSTEM_SCHEMA, f"Acesso a catálogos do sistema não é permitido: {shown}."
                )
            if not schema and _cte_in_scope(table, name):
                continue  # referência a uma CTE visível neste ponto da consulta
            if catalog or (schema or self.default_schema, name) not in self.allowed_tables:
                allowed = ", ".join(sorted(t for _, t in self.allowed_tables))
                return ValidationResult.reject(
                    Rule.TABLE_NOT_ALLOWED,
                    f"Tabela não permitida: {shown}. Tabelas disponíveis: {allowed}.",
                )
        return None

    def _check_functions(self, tree: exp.Expression) -> ValidationResult | None:
        for func in tree.find_all(exp.Func):
            for name in _function_names(func):
                if (
                    name in self.forbidden_functions
                    or name.startswith(self.forbidden_prefixes)
                    or any(part in name for part in self.forbidden_substrings)
                ):
                    return ValidationResult.reject(
                        Rule.FORBIDDEN_FUNCTION, f"Função não permitida: {name}()."
                    )
        return None

    # ---------------------------------------------------------------- limit
    def _enforce_limit(self, tree: exp.Expression) -> bool:
        """Garante LIMIT <= max_rows na consulta de nível superior.

        Retorna True se o LIMIT foi adicionado ou reduzido.
        """
        target = tree
        current = target.args.get("limit")
        value: int | None = None
        if isinstance(current, exp.Limit):
            value = _int_literal(current.expression)
        elif isinstance(current, exp.Fetch):
            value = _int_literal(current.args.get("count"))

        if isinstance(current, exp.Limit) and value is not None and 0 <= value <= self.max_rows:
            return False
        # FETCH vira sempre LIMIT simples: PERCENT e WITH TIES poderiam passar do teto.
        rows = value if value is not None and 0 <= value <= self.max_rows else self.max_rows
        target.set("limit", exp.Limit(expression=exp.Literal.number(rows)))
        return rows != value


# ------------------------------------------------------------------ helpers
def _ident(node: exp.Expression | None) -> str:
    """Normaliza um identificador como o PostgreSQL: sem aspas vira minúsculo."""
    if node is None:
        return ""
    if isinstance(node, exp.Identifier):
        return node.this if node.quoted else node.this.lower()
    return node.name.lower()


def _cte_in_scope(table: exp.Table, name: str) -> bool:
    """True se `name` resolve para uma CTE visível neste ponto (regras do PostgreSQL).

    - Uma CTE só é visível na consulta que a declara e nas subconsultas dela;
      uma CTE de uma subquery não "cobre" uma tabela homônima fora dela.
    - Dentro da lista do WITH (sem RECURSIVE), cada CTE enxerga apenas as
      CTEs declaradas ANTES dela, e não a si mesma.
    - Nomes seguem a mesma normalização de identificadores das tabelas
      (sem aspas -> minúsculo; com aspas -> exato).
    """
    child: exp.Expression = table
    node = table.parent
    while node is not None:
        if isinstance(node, exp.With):
            # A referência está no corpo de uma das CTEs desta lista.
            ctes = list(node.expressions)
            index = next((i for i, c in enumerate(ctes) if c is child), len(ctes))
            visible = ctes if node.args.get("recursive") else ctes[:index]
            if any(_cte_name(c) == name for c in visible):
                return True
            owner = node.parent  # a consulta dona do WITH: já tratada acima
            if owner is None:
                return False
            child, node = owner, owner.parent
            continue
        with_ = node.args.get("with")
        if (
            isinstance(with_, exp.With)
            and with_ is not child
            and any(_cte_name(c) == name for c in with_.expressions)
        ):
            return True
        child, node = node, node.parent
    return False


def _cte_name(cte: exp.Expression) -> str:
    alias = cte.args.get("alias")
    if isinstance(alias, exp.TableAlias):
        return _ident(alias.args.get("this"))
    return cte.alias_or_name.lower()


def _function_names(func: exp.Func) -> set[str]:
    names = set()
    if isinstance(func, exp.Anonymous):
        # `func.name` já vem sem aspas: "pg_sleep"(1) também é pg_sleep.
        names.add(func.name.lower())
    else:
        names.add(func.sql_name().lower())
        try:
            rendered = func.sql(dialect=DIALECT)
            names.add(rendered.split("(", 1)[0].strip().lower())
        except Exception:  # pragma: no cover - defensivo
            pass
    return {n for n in names if n}


def _int_literal(node: exp.Expression | None) -> int | None:
    if isinstance(node, exp.Literal) and not node.is_string:
        try:
            return int(node.this)
        except ValueError:
            return None
    return None


def _first_line(err: Exception) -> str:
    return str(err).strip().splitlines()[0][:200] if str(err).strip() else type(err).__name__
