"""Run a Contract against its data file with DuckDB. Property checks only (quality rules, freshness: Task 3).

How a file is read (docs/spike-datacontract-cli.md section 0, F2): every declared column is cast to the
type below, the casts are materialised into a table named after the schema object, and every check runs
on that table. Stricter than datacontract-cli, by decision: the logicalType family is checked against the
file's OWN column type, and column names match case-sensitively.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from decimal import Decimal

import duckdb

from .contract import Contract, Property

class DataError(Exception):
    """The data file is missing, unreadable or not the declared format (CLI exit 2)."""

@dataclass(frozen=True)
class Result:
    status: str  # "passed" | "failed" | "warning" | "not checked"
    check: str
    column: str | None
    detail: str
    severity: str = "error"

OPS = {
    "mustBe": lambda v, t: v == t,
    "mustNotBe": lambda v, t: v != t,
    "mustBeGreaterThan": lambda v, t: v > t,
    "mustBeGreaterOrEqualTo": lambda v, t: v >= t,
    "mustBeLessThan": lambda v, t: v < t,
    "mustBeLessOrEqualTo": lambda v, t: v <= t,
    "mustBeBetween": lambda v, t: t[0] <= v <= t[1],  # inclusive, as datacontract-cli
    "mustNotBeBetween": lambda v, t: not t[0] <= v <= t[1],  # exact negation: the edges are inside
}

def compare(value, op: str, threshold) -> bool:
    # datacontract-cli: a NULL or non-number actual value fails every operator, `mustNotBe` and `mustNotBeBetween` included
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return False
    return OPS[op](value, threshold)

_INT = {"TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT",
        "UTINYINT", "USMALLINT", "UINTEGER", "UBIGINT", "UHUGEINT"}
# logicalType -> DuckDB base type names the file's own column type may have (DECIMAL(p,s) is matched as DECIMAL)
FAMILIES = {
    "string": {"VARCHAR"},
    "integer": _INT,
    "number": _INT | {"FLOAT", "DOUBLE", "DECIMAL"},
    "boolean": {"BOOLEAN"},
    "date": {"DATE"},
    "timestamp": {"TIMESTAMP", "TIMESTAMP WITH TIME ZONE", "TIMESTAMP_S", "TIMESTAMP_MS", "TIMESTAMP_NS"},
}
# logicalType -> cast target, same as datacontract-cli (spike F2)
CAST = {
    "parquet": {"string": "VARCHAR", "integer": "INTEGER", "number": "DECIMAL(18,3)", "boolean": "BOOLEAN",
                "date": "DATE", "timestamp": "TIMESTAMPTZ"},
    "csv": {"string": "VARCHAR", "integer": "BIGINT", "number": "DOUBLE", "boolean": "BOOLEAN",
            "date": "DATE", "timestamp": "TIMESTAMP"},
}
RAW = "__odcs_check_raw"  # temporary view/table over the file; dropped once the cast table is built

def q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'

def _first_line(e: Exception) -> str:
    return str(e).splitlines()[0]

# Known gaps, left alone: DuckDB renames Parquet columns that differ only in case (`ID_1`), a false fail (stricter,
# not looser); the `duckdb>=1.1` floor is untested and the python_enable_replacements try/except skips on older versions.
def _check_path(path: str) -> None:
    # The loader applies the same rules to a server path; --path / run(path=) bypasses the loader.
    if "://" in path:
        raise DataError(f"remote path {path!r} is not supported (local files only)")
    if any(ch in path for ch in "*?["):
        raise DataError(f"path {path!r} contains a glob character; give one file")
    if path.endswith(("/", "\\")) or os.path.isdir(path):
        raise DataError(f"path {path!r} is a directory; give one file")

def _open(c: Contract, path: str | None) -> tuple[duckdb.DuckDBPyConnection, dict[str, str], dict[str, str]]:
    """Read the file, build the cast table, lock the connection.

    Returns (connection, {column: file type of every column in the file}, {declared column: problem}).
    Cast table holds only the declared columns that exist in the file; no table at all if there are none.
    ponytail: the table is materialised in memory; fine for portfolio-size files, stream if it ever is not.
    """
    path = path or c.server.path
    _check_path(path)
    fmt = c.server.format
    con = duckdb.connect()
    con.execute("SET TimeZone='UTC'")  # naive timestamps are read as UTC, same on every machine
    try:
        if fmt == "parquet":
            rel = data = con.read_parquet(path)
        else:
            rel = con.read_csv(path, sample_size=-1)  # sniffed types = the file's own column types
            # datacontract-cli keeps CSV string columns as raw text (`007` stays `007`); so do we
            strings = {p.name: "VARCHAR" for p in c.properties if p.logical_type == "string" and p.name in rel.columns}
            if strings:
                rel = con.read_csv(path, sample_size=-1, dtype=strings)
            # DuckDB pushes a cast down into the CSV scan (even over all_varchar), so a bad value would abort
            # the query instead of being counted: land the raw text in a table, cast from there.
            data = con.read_csv(path, sample_size=-1, all_varchar=True)
        data.create_view(RAW) if fmt == "parquet" else data.to_table(RAW)
    except duckdb.Error as e:
        raise DataError(f"cannot read {path}: {_first_line(e)}") from None
    file_types = {n: str(t) for n, t in zip(rel.columns, rel.types)}
    targets = CAST[fmt]
    problems: dict[str, str] = {}
    exprs, stats = [], []
    for p in c.properties:
        if p.name not in file_types:  # exact match: DuckDB itself would resolve `ID` to `id`
            continue
        t, src = targets[p.logical_type], q(p.name)
        exprs.append(f"TRY_CAST({src} AS {t}) AS {src}")
        stats.append(f"count({src}), count({src}) FILTER (WHERE TRY_CAST({src} AS {t}) IS NULL)")
    present = [p for p in c.properties if p.name in file_types]
    try:
        if present:
            row = con.execute(f"SELECT {', '.join(stats)} FROM {RAW}").fetchone()
            for i, p in enumerate(present):
                non_null, bad_cast = row[2 * i], row[2 * i + 1]
                ft = file_types[p.name]
                base = "DECIMAL" if re.fullmatch(r"DECIMAL\(\d+,\s*\d+\)", ft) else ft  # `DECIMAL(18,3)[]` is not a DECIMAL
                if base not in FAMILIES[p.logical_type]:
                    # a CSV column with no values at all is sniffed as VARCHAR: its type is unknowable, not wrong
                    if not (fmt == "csv" and base == "VARCHAR" and non_null == 0):
                        problems[p.name] = f"file column is {file_types[p.name]}, not {p.logical_type}"
                elif bad_cast:
                    problems[p.name] = f"{bad_cast} value(s) do not fit {targets[p.logical_type]}"
            con.execute(f"CREATE TABLE {q(c.object_name)} AS SELECT {', '.join(exprs)} FROM {RAW}")
        con.execute(f"DROP {'VIEW' if fmt == 'parquet' else 'TABLE'} {RAW}")
    except duckdb.Error as e:
        raise DataError(f"cannot read {path}: {_first_line(e)}") from None
    # A contract's `sql` rule must not read other files or load extensions (nor write: see _Checker.count).
    try:
        con.execute("SET python_enable_replacements=false")  # no `FROM some_python_variable` either
    except duckdb.Error:
        pass  # option missing in older DuckDB
    con.execute("SET enable_external_access=false")
    con.execute("SET lock_configuration=true")
    return con, file_types, problems

class _Checker:
    def __init__(self, con):
        self.con = con
        self.results: list[Result] = []

    def add(self, status, check, column, detail="", severity="error"):
        self.results.append(Result(status, check, column, detail, severity))

    def count(self, check, column, sql, params, what, severity="error"):
        """`sql` returns the number of violations; any engine error is a failure, never a pass.

        Runs in a transaction that is always rolled back: a contract `sql` rule such as
        `WITH x AS (DELETE FROM t RETURNING *) SELECT count(*) FROM x` must not change the table.
        A missing table (no declared column in the file) is a catalog error, so a failure too.
        """
        try:
            self.con.begin()
            try:
                n = self.con.execute(sql, params).fetchone()[0]
            finally:
                self.con.rollback()
        except duckdb.Error as e:
            self.add("failed", check, column, f"query error: {_first_line(e)}", severity)
            return
        self.add("failed", check, column, f"{n} {what}", severity) if n else self.add("passed", check, column, "", severity)

def _dup_sql(table: str, cols: list[str]) -> str:
    keys = ", ".join(q(x) for x in cols)
    nonnull = " AND ".join(f"{q(x)} IS NOT NULL" for x in cols)  # a tuple holding a NULL is not a duplicate
    return f"SELECT count(*) FROM (SELECT 1 FROM {table} WHERE {nonnull} GROUP BY {keys} HAVING count(*) > 1)"

def run(c: Contract, path: str | None = None) -> list[Result]:
    con, file_types, type_problems = _open(c, path)
    table, k = q(c.object_name), _Checker(con)
    cast = CAST[c.server.format]
    for p in c.properties:
        _property(k, p, table, p.name in file_types, type_problems.get(p.name), cast)
    _primary_key(k, c, table, file_types)
    return k.results

def _property(k: _Checker, p: Property, table: str, present: bool, type_problem: str | None, cast: dict) -> None:
    n = p.name
    if not present:
        k.add("failed", "column present", n, "column not found")
        return
    k.add("passed", "column present", n)
    k.add("failed", "logicalType", n, type_problem) if type_problem else k.add("passed", "logicalType", n, p.logical_type)
    col = q(n)
    if p.required:
        k.count("required", n, f"SELECT count(*) FROM {table} WHERE {col} IS NULL", [], "NULL value(s)")
    if p.unique:
        k.count("unique", n, _dup_sql(table, [n]), [], "duplicated value(s)")
    if p.enum is not None:
        vals = [str(v) for v in p.enum] if p.logical_type == "string" else p.enum
        marks = ", ".join("?" * len(vals))
        k.count("enum", n, f"SELECT count(*) FROM {table} WHERE {col} IS NOT NULL AND {col} NOT IN ({marks})",
                vals, "value(s) outside the enum")
    wrap = f"CAST(? AS {cast[p.logical_type]})" if p.logical_type in ("date", "timestamp") else "?"
    bounds = {  # option -> violation predicate
        "minLength": f"length({col}) < ?", "maxLength": f"length({col}) > ?",
        "pattern": f"NOT regexp_matches({col}, ?)",  # a search, not a full match: same as datacontract-cli
        "minimum": f"{col} < {wrap}", "maximum": f"{col} > {wrap}",
        "exclusiveMinimum": f"{col} <= {wrap}", "exclusiveMaximum": f"{col} >= {wrap}",
    }
    for key, pred in bounds.items():
        if key in p.options:
            k.count(key, n, f"SELECT count(*) FROM {table} WHERE {col} IS NOT NULL AND {pred}",
                    [p.options[key]], f"value(s) violate {key} {p.options[key]}")

def _primary_key(k: _Checker, c: Contract, table: str, file_types: dict) -> None:
    members = sorted((p for p in c.properties if p.pk_position is not None), key=lambda p: p.pk_position)
    if any(m.name not in file_types for m in members):
        return  # the missing column already failed "column present"
    names = [m.name for m in members]
    if len(names) == 1:
        n = names[0]
        try:
            nulls = k.con.execute(f"SELECT count(*) FROM {table} WHERE {q(n)} IS NULL").fetchone()[0]
            dups = k.con.execute(_dup_sql(table, [n])).fetchone()[0]
        except duckdb.Error as e:
            k.add("failed", "primaryKey", n, f"query error: {_first_line(e)}")
            return
        bad = [f"{v} {w}" for v, w in ((nulls, "NULL value(s)"), (dups, "duplicated value(s)")) if v]
        k.add("failed", "primaryKey", n, ", ".join(bad)) if bad else k.add("passed", "primaryKey", n)
    elif names:
        for n in names:
            k.count("primaryKey", n, f"SELECT count(*) FROM {table} WHERE {q(n)} IS NULL", [], "NULL value(s)")
        # column=None: a joined name is ambiguous with a real column called `a,b`
        k.count("primaryKey", None, _dup_sql(table, names), [], f"duplicated key(s) over columns {names}")
