"""Let the agent write SQL without letting it do damage or read outside its tables."""
import sqlglot
from sqlglot import exp

TABLES = {"sessions", "orders", "catalog", "change_log"}
MAX_ROWS = 30


class UnsafeSQL(ValueError):
    pass


def guard(sql: str) -> str:
    """Return a safe, row-limited query or raise UnsafeSQL with a reason the agent can act on."""
    try:
        parsed = [s for s in sqlglot.parse(sql, read="duckdb") if s is not None]
    except sqlglot.errors.ParseError as e:
        raise UnsafeSQL(f"could not parse the query: {str(e)[:160]}") from e
    if len(parsed) != 1:
        raise UnsafeSQL("send exactly one statement")
    tree = parsed[0]
    if not isinstance(tree, (exp.Select, exp.SetOperation)):
        raise UnsafeSQL("only SELECT queries are allowed")
    if tree.find(exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Create, exp.Alter, exp.Command, exp.Copy, exp.Attach, exp.Into):
        raise UnsafeSQL("only SELECT queries are allowed")
    ctes = {c.alias.lower() for c in tree.find_all(exp.CTE)}
    for t in tree.find_all(exp.Table):
        # A table that is really a function, like read_csv('/etc/passwd'), has no plain name.
        if not isinstance(t.this, exp.Identifier) or t.db or t.catalog:
            raise UnsafeSQL(f"table not allowed: {t.sql()}")
        if t.name.lower() not in TABLES | ctes:
            raise UnsafeSQL(f"unknown table {t.name}; available: {sorted(TABLES)}")
    for f in tree.find_all(exp.Anonymous):
        if f.name.lower().startswith(("read_", "getenv", "glob", "duckdb_", "pragma", "query", "current_setting", "http")):
            raise UnsafeSQL(f"function not allowed: {f.name}")
    if any(isinstance(n, (exp.ReadCSV, exp.ReadParquet)) for n in tree.walk()):
        raise UnsafeSQL("reading files is not allowed")
    return f"SELECT * FROM ({tree.sql(dialect='duckdb')}) LIMIT {MAX_ROWS}"
