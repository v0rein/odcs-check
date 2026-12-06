"""Build every fixture data file into tests/fixtures/build/ (gitignored).

    python tests/fixtures/make.py

`build()` is idempotent. Data is deterministic except the freshness cases, which are
written relative to the current UTC time (so they stay "1 day old" whenever they run).
"""
from __future__ import annotations

import sys
from pathlib import Path

import duckdb

FIX = Path(__file__).resolve().parent
FIX_BUILD = FIX / "build"


class Raw(str):
    """A SQL expression emitted as-is inside a VALUES row."""


def lit(v) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, Raw):
        return str(v)
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    return "'" + str(v).replace("'", "''") + "'"


def sel(cols: list[tuple[str, str]], rows: list[tuple]) -> str:
    """SELECT with every cell cast to its declared DuckDB type. Zero rows -> typed empty result."""
    casts = ", ".join(
        f'CAST(c{i} AS {t}) AS "{n.replace(chr(34), chr(34) * 2)}"' for i, (n, t) in enumerate(cols)
    )
    if not rows:
        return f"SELECT {casts} FROM (SELECT {', '.join(f'NULL AS c{i}' for i in range(len(cols)))}) WHERE false"
    values = ", ".join("(" + ", ".join(lit(c) for c in r) + ")" for r in rows)
    return f"SELECT {casts} FROM (VALUES {values}) v({', '.join(f'c{i}' for i in range(len(cols)))})"


NOW_UTC = "(now() AT TIME ZONE 'UTC')"  # naive TIMESTAMP holding the UTC wall clock


def ago(interval: str) -> Raw:
    return Raw(f"({NOW_UTC} - INTERVAL {interval})")


def ahead(interval: str) -> Raw:
    return Raw(f"({NOW_UTC} + INTERVAL {interval})")


BIG, VC, DBL, BOOL, DT, TS = "BIGINT", "VARCHAR", "DOUBLE", "BOOLEAN", "DATE", "TIMESTAMP"
ID = [("id", BIG)]
ID4 = [(1,), (2,), (3,), (4,)]

# case -> (ext, select-sql, subdir). subdir is relative to build/; "" = build/ itself.
CASES: dict[str, tuple[str, str, str]] = {}


def add(case: str, cols, rows, ext: str = "parquet", subdir: str = "") -> None:
    CASES[case] = (ext, sel(cols, rows), subdir)


# --- presence + types ------------------------------------------------------------------------
add("presence_ok", [("id", BIG), ("name", VC)], [(1, "a"), (2, "b"), (3, "c")])
add("presence_bad", [("id", BIG)], [(1,), (2,), (3,)])  # contract also names `name`
for t, ok_type, ok_vals, bad_type, bad_vals in [
    ("string", VC, ["a", "b", "c"], BIG, [1, 2, 3]),
    ("integer", BIG, [1, 2, 3], VC, ["1", "2", "3"]),  # castable on purpose: isolates "type not checked"
    ("number", DBL, [1.5, 2.5, 3.5], VC, ["1.5", "2.5", "3.5"]),
    ("boolean", BOOL, [True, False, True], VC, ["true", "false", "true"]),
    ("date", DT, ["2026-01-01", "2026-01-02", "2026-01-03"], VC, ["2026-01-01", "2026-01-02", "2026-01-03"]),
    ("timestamp", TS, ["2026-01-01 00:00:00", "2026-01-02 00:00:00", "2026-01-03 00:00:00"], VC,
     ["2026-01-01 00:00:00", "2026-01-02 00:00:00", "2026-01-03 00:00:00"]),
]:
    add(f"type_{t}_ok", [("v", ok_type)], [(x,) for x in ok_vals])
    add(f"type_{t}_bad", [("v", bad_type)], [(x,) for x in bad_vals])
add("type_integer_uncastable_bad", [("v", VC)], [("1",), ("abc",), ("3",)])
add("type_integer_widths_ok", [("a", "TINYINT"), ("b", "SMALLINT"), ("c", "INTEGER"), ("d", "BIGINT"), ("e", "UBIGINT")],
    [(1, 2, 3, 4, 5), (6, 7, 8, 9, 10)])
add("type_tz_timestamp_ok", [("v", "TIMESTAMPTZ")], [("2026-01-01 00:00:00+00",), ("2026-01-02 00:00:00+00",)])
add("physicaltype_ok", [("v", BIG)], [(1,), (2,), (3,)])
add("physicaltype_bad", [("v", "INTEGER")], [(1,), (2,), (3,)])  # contract says physicalType BIGINT

# --- required / unique / primaryKey / enum ----------------------------------------------------
add("required_ok", [("id", BIG)], ID4)
add("required_bad", [("id", BIG)], [(1,), (None,), (3,), (4,)])
add("unique_ok", [("id", BIG)], ID4)
add("unique_bad", [("id", BIG)], [(1,), (2,), (2,), (4,)])
add("unique_nulls_ok", [("id", BIG)], [(1,), (None,), (None,), (4,)])  # NULLs are not duplicates
add("pk_single_ok", [("id", BIG)], ID4)
add("pk_single_bad", [("id", BIG)], [(1,), (2,), (2,), (4,)])
add("pk_composite_ok", [("a", BIG), ("b", VC)], [(1, "x"), (1, "y"), (2, "x"), (2, "y")])  # `a` alone repeats
add("pk_composite_bad", [("a", BIG), ("b", VC)], [(1, "x"), (1, "y"), (2, "x"), (2, "x")])
add("pk_composite_null_bad", [("a", BIG), ("b", VC)], [(1, "x"), (1, "y"), (2, "x"), (2, None)])
add("enum_ok", [("v", VC)], [("a",), ("b",), ("a",), (None,)])
add("enum_bad", [("v", VC)], [("a",), ("b",), ("z",), (None,)])

# --- logicalTypeOptions -----------------------------------------------------------------------
add("minimum_ok", [("v", BIG)], [(5,), (6,), (10,)])
add("minimum_bad", [("v", BIG)], [(4,), (6,), (10,)])  # contract: minimum 5
add("maximum_ok", [("v", BIG)], [(5,), (6,), (10,)])
add("maximum_bad", [("v", BIG)], [(5,), (6,), (11,)])  # contract: maximum 10
add("exclusiveminimum_ok", [("v", BIG)], [(6,), (7,), (10,)])
add("exclusiveminimum_bad", [("v", BIG)], [(5,), (7,), (10,)])  # contract: exclusiveMinimum 5
add("exclusivemaximum_ok", [("v", BIG)], [(5,), (6,), (9,)])
add("exclusivemaximum_bad", [("v", BIG)], [(5,), (6,), (10,)])  # contract: exclusiveMaximum 10
add("minimum_date_ok", [("v", DT)], [("2026-01-02",), ("2026-01-03",)])
add("minimum_date_bad", [("v", DT)], [("2026-01-01",), ("2026-01-03",)])  # contract: minimum 2026-01-02
add("maximum_timestamp_ok", [("v", TS)], [("2026-01-01 00:00:00",), ("2026-01-02 00:00:00",)])
add("maximum_timestamp_bad", [("v", TS)], [("2026-01-01 00:00:00",), ("2026-01-02 00:00:01",)])  # maximum 2026-01-02 00:00:00
add("minlength_ok", [("v", VC)], [("abc",), ("abcd",), (None,)])
add("minlength_bad", [("v", VC)], [("abc",), ("ab",), (None,)])  # minLength 3
add("maxlength_ok", [("v", VC)], [("abc",), ("abcde",), (None,)])
add("maxlength_bad", [("v", VC)], [("abc",), ("abcdef",), (None,)])  # maxLength 5
add("pattern_ok", [("v", VC)], [("AB12",), ("CD34",), (None,)])
add("pattern_bad", [("v", VC)], [("AB12",), ("cd34",), (None,)])  # ^[A-Z]{2}[0-9]{2}$
add("pattern_unanchored_ok", [("v", VC)], [("12345",), ("0000",)])  # [0-9]{4} searched, not full-matched
add("pattern_anchored_bad", [("v", VC)], [("12345",), ("0000",)])  # ^[0-9]{4}$ rejects "12345"

# --- library metrics: rows --------------------------------------------------------------------
add("nullvalues_ok", [("v", BIG)], ID4)
add("nullvalues_bad", [("v", BIG)], [(1,), (None,), (3,), (4,)])  # nullValues mustBe 0
add("missingvalues_ok", [("v", VC)], [("a",), ("b",), ("c",), ("d",)])
add("missingvalues_bad", [("v", VC)], [("a",), ("N/A",), ("c",), (None,)])  # missingValues ['N/A',''] mustBe 0
add("invalid_validvalues_ok", [("v", VC)], [("a",), ("b",), ("a",), (None,)])
add("invalid_validvalues_bad", [("v", VC)], [("a",), ("b",), ("z",), (None,)])
add("invalid_pattern_ok", [("v", VC)], [("AB",), ("CD",), (None,)])
add("invalid_pattern_bad", [("v", VC)], [("AB",), ("cd",), (None,)])  # pattern ^[A-Z]+$
add("dupvalues_prop_ok", [("v", BIG)], ID4)
add("dupvalues_prop_bad", [("v", BIG)], [(1,), (2,), (2,), (4,)])
add("dupvalues_schema_ok", [("a", BIG), ("b", VC)], [(1, "x"), (1, "y"), (2, "x"), (2, "y")])
add("dupvalues_schema_bad", [("a", BIG), ("b", VC)], [(1, "x"), (1, "y"), (2, "x"), (2, "x")])
add("rowcount_ok", ID, ID4)
add("rowcount_bad", ID, [(1,), (2,)])  # rowCount mustBeGreaterThan 3
# duplicate counting: values 1,1,1,2 -> 1 duplicated key, 2 extra rows, 3 rows in the group
add("dupcount_groups_ok", ID, [(1,), (1,), (1,), (2,)])  # mustBeLessOrEqualTo 1
add("dupcount_groups_bad", ID, [(1,), (1,), (2,), (2,)])  # 2 duplicated keys, same rule

# --- library metrics: percent -----------------------------------------------------------------
add("nullvalues_percent_ok", [("v", BIG)], [(1,), (None,), (3,), (4,)])  # 25% < 30
add("nullvalues_percent_bad", [("v", BIG)], [(1,), (None,), (None,), (4,)])  # 50% < 30 fails
add("missingvalues_percent_ok", [("v", VC)], [("a",), ("N/A",), ("c",), ("d",)])  # 25%
add("missingvalues_percent_bad", [("v", VC)], [("a",), ("N/A",), ("N/A",), ("d",)])  # 50%
add("invalid_percent_ok", [("v", VC)], [("a",), ("b",), ("z",), ("a",)])  # 25% invalid
add("invalid_percent_bad", [("v", VC)], [("a",), ("b",), ("z",), ("y",)])  # 50% invalid
# 4 rows: a, NULL, a, z -> 1 invalid. denominator all rows = 25% (pass <30); non-null rows = 33.3% (fail)
add("percent_denominator_ok", [("v", VC)], [("a",), (None,), ("a",), ("z",)])
add("percent_denominator_bad", [("v", VC)], [("a",), (None,), ("z",), ("z",)])  # 2/4 = 50%
add("percent_rowcount_unsupported", ID, ID4)
add("percent_duplicate_unsupported", ID, ID4)

# --- the eight operators, all on rowCount of a 4-row file --------------------------------------
for op in ["mustBe", "mustNotBe", "mustBeGreaterThan", "mustBeGreaterOrEqualTo",
           "mustBeLessThan", "mustBeLessOrEqualTo", "mustBeBetween", "mustNotBeBetween"]:
    add(f"op_{op}_ok", ID, ID4)
    add(f"op_{op}_bad", ID, ID4)

add("op_mustBeBetween_upper_ok", ID, ID4)  # [1, 4] inclusive at the top
add("op_mustNotBeBetween_boundary_bad", ID, ID4)  # [4, 10] -> 4 is on the edge

# --- sql / text / custom ----------------------------------------------------------------------
add("sql_property_ok", [("v", BIG)], [(0,), (1,), (2,)])
add("sql_property_bad", [("v", BIG)], [(0,), (-1,), (2,)])
add("sql_schema_ok", [("v", BIG)], [(0,), (1,), (2,)])
add("sql_schema_bad", [("v", BIG)], [(0,), (-1,), (2,)])
add("sql_nonnumber_bad", ID, ID4)
add("sql_norows_bad", ID, ID4)
add("text_ok", ID, ID4)
add("custom_unsupported", ID, ID4)

# --- severity -----------------------------------------------------------------------------------
add("severity_warning_bad", [("v", BIG)], [(1,), (None,), (3,)])  # nullValues mustBe 0, severity warning
add("severity_error_bad", [("v", BIG)], [(1,), (None,), (3,)])  # same rule, severity error
add("severity_critical_bad", [("v", BIG)], [(1,), (None,), (3,)])  # severity critical (outside odcs-check's set)

add("logicaltype_array_unsupported", ID, ID4)
add("lto_format_unsupported", [("v", VC)], [("a@b.c",)])
add("lto_enum_unsupported", [("v", VC)], [("a",), ("b",)])
add("server_s3_unsupported", ID, ID4)
add("two_schema_unsupported", ID, ID4)
add("typo_unknown_key", ID, ID4)
add("severity_info_bad", [("v", BIG)], [(1,), (None,), (3,)])  # severity info: dcc treats as warning
add("freshness_unit_days_word_ok", [("ts", TS)], [(ago("1 DAY"),)])  # unit `days`

# --- freshness (relative to now, UTC) ---------------------------------------------------------
add("freshness_ok", [("ts", TS)], [(ago("2 HOURS"),), (ago("1 DAY"),)])  # newest 2h, limit 2 days
add("freshness_bad", [("ts", TS)], [(ago("3 DAYS"),), (ago("4 DAYS"),)])  # newest 3d, limit 2 days
add("freshness_allnull_bad", [("ts", TS)], [(None,), (None,)])
add("freshness_future_ok", [("ts", TS)], [(ahead("1 DAY"),), (ago("5 DAYS"),)])
add("freshness_date_ok", [("d", DT)], [(Raw(f"CAST({NOW_UTC} AS DATE)"),), (Raw(f"CAST({NOW_UTC} AS DATE) - 1"),)])
add("freshness_date_bad", [("d", DT)], [(Raw(f"CAST({NOW_UTC} AS DATE) - 10"),)])  # limit 2 days
add("freshness_tz_ok", [("ts", "TIMESTAMPTZ")], [(Raw("now() - INTERVAL 1 DAY"),)])
add("freshness_utc_basis_ok", [("ts", TS)], [(ago("1 HOUR"),)])  # limit 2h; passes only if naive == UTC wall clock
add("freshness_unit_hours_ok", [("ts", TS)], [(ago("1 DAY"),)])  # limit 48 hours
add("freshness_unit_hours_bad", [("ts", TS)], [(ago("1 DAY"),)])  # limit 12 hours
add("freshness_unit_minutes_ok", [("ts", TS)], [(ago("30 MINUTES"),)])  # limit 90 minutes
add("freshness_unit_minutes_bad", [("ts", TS)], [(ago("30 MINUTES"),)])  # limit 10 minutes
add("freshness_unit_seconds", [("ts", TS)], [(ago("10 SECONDS"),)])  # unit s
add("freshness_unit_m_ambiguous", [("ts", TS)], [(ago("30 MINUTES"),)])  # unit m
add("freshness_unit_weeks", [("ts", TS)], [(ago("1 DAY"),)])  # unit w
add("freshness_unit_default_unsupported", [("ts", TS)], [(ago("1 DAY"),)])  # no unit, value 2 (-> days)
add("freshness_iso_unsupported", [("ts", TS)], [(ago("1 DAY"),)])  # value P2D
add("freshness_other_sla", ID, ID4)  # slaProperties property: latency

# --- csv --------------------------------------------------------------------------------------
add("csv_ok", [("id", BIG), ("name", VC)], [(1, "a"), (2, "b"), (3, "c")], ext="csv")
add("csv_bad", [("id", BIG), ("name", VC)], [(1, "a"), (None, "b"), (3, "c")], ext="csv")  # id required
add("csv_type_ok", [("n", BIG), ("x", DBL), ("d", DT)], [(1, 1.5, "2026-01-01"), (2, 2.5, "2026-01-02")], ext="csv")
add("csv_type_bad", [("n", VC)], [("1",), ("abc",), ("3",)], ext="csv")  # `abc` in a column declared integer
add("csv_leading_zero_ok", [("code", VC)], [("0012",), ("0345",)], ext="csv")  # string pattern ^[0-9]{4}$
add("csv_empty_is_null_bad", [("v", VC), ("w", VC)], [("a", "x"), (None, "y")], ext="csv")  # empty field -> NULL?
add("csv_semicolon_ok", [("a", BIG), ("b", VC)], [(1, "x"), (2, "y")], ext="csv")  # raw text rewritten below

# --- Review Focus inputs ------------------------------------------------------------------------
add("empty_parquet_ok", [("id", BIG)], [])
add("empty_parquet_bad", [("id", BIG)], [])  # rowCount mustBeGreaterThan 0
add("empty_csv_ok", [("id", BIG)], [], ext="csv")  # header only
add("empty_csv_bad", [("id", BIG)], [], ext="csv")
add("idents_ok", [("kode bps", VC), ("o'brien", BIG)], [("a", 1), ("b", 2)])  # object named `order`
add("idents_bad", [("kode bps", VC), ("o'brien", BIG)], [("a", 1), (None, 2)])
add("path_space_ok", ID, ID4, subdir="a dir")
add("path_quote_ok", ID, ID4, subdir="it's a dir")
add("column_case_mismatch", [("id", BIG)], ID4)  # contract names it `ID`
add("extra_column_ok", [("id", BIG), ("extra", VC)], [(1, "x"), (2, "y")])  # file has a column the contract omits


# --- findings from the spike probes (see docs/spike-datacontract-cli.md) -------------------------
add("integer_int32_overflow_bad", [("v", BIG)], [(3000000000,), (1,)])  # logicalType integer, no physicalType -> dcc casts to INT32
add("integer_physical_bigint_ok", [("v", BIG)], [(3000000000,), (1,)])  # same data, physicalType BIGINT -> fine
add("number_rounding_bad", [("v", DBL)], [(0.0004,), (1.0,)])  # dcc casts number -> DECIMAL(18,3): 0.0004 becomes 0.000
add("physicaltype_alias_unsupported", [("v", BIG)], [(1,), (2,)])  # physicalType `long` == BIGINT
add("physicaltype_unmapped_unsupported", [("v", "HUGEINT")], [(1,), (2,)])  # dcc cannot map HUGEINT -> parser error
add("customprop_enum_unsupported", [("v", VC)], [("a",), ("z",)])
add("customprop_additional_properties_unsupported", [("id", BIG), ("extra", VC)], [(1, "x")])
add("physicalname_unsupported", ID, ID4)
add("freshness_two_slas_unsupported", [("ts", TS)], [(ago("1 HOUR"),)])
add("freshness_element_unknown_object_unsupported", [("ts", TS)], [(ago("40 DAYS"),)])
add("freshness_noninteger_unsupported", [("ts", TS)], [(ago("30 HOURS"),)])  # 1.5 d = 36 h would pass; dcc truncates to 1 d and fails
add("retention_unsupported", [("ts", TS)], [(ago("40 DAYS"),)])
add("rule_two_operators_unsupported", [("v", BIG)], [(1,), (None,), (3,)])
add("rule_wrong_level_unsupported", [("v", BIG)], ID4)
add("rule_invalid_no_args_unsupported", [("v", VC)], [("a",), ("z",)])
add("exclusive_both_unsupported", [("v", BIG)], [(1,), (3,), (5,)])
add("unit_pct_unsupported", [("v", BIG)], [(1,), (None,), (3,), (4,)])
add("unknown_arguments_unsupported", [("v", BIG)], [(1,), (2,)])
add("sql_mustnotbe_nonnumber_bad", ID, ID4)
add("sql_multi_statement_unsupported", ID, ID4)
add("sql_extra_column_bad", [("id", BIG), ("extra", BIG)], [(1, 1), (2, 2)])  # data is fine; the rule names a column the contract does not declare
add("apiversion_unsupported", ID, ID4)
add("no_type_property_unsupported", ID, ID4)
add("quality_no_type_unsupported", ID, ID4)
add("format_uppercase_unsupported", ID, ID4)
add("dupvalues_null_keys_ok", [("a", BIG), ("b", VC)], [(1, "x"), (1, None), (1, None)])
add("enum_plain_strings_unsupported", [("v", VC)], [("a",), ("z",)])
add("lto_wrong_type_unsupported", ID, ID4)
add("csv_float_to_integer_bad", [("n", VC)], [("1.0",), ("2.5",)], ext="csv")  # dcc sniffs DOUBLE and rounds into BIGINT: passes
add("type_integer_double_bad", [("v", DBL)], [(1.5,), (2.4,)])  # DOUBLE column declared integer: dcc rounds, passes
add("lto_multipleof_unsupported", [("v", BIG)], [(1,), (3,)])  # dcc accepts multipleOf and never checks it
add("no_checks_unsupported", ID, ID4)  # contract that runs zero checks: dcc exits 0
add("duplicate_property_unsupported", ID, ID4)  # dcc lint rejects duplicate property names
add("exclusive_min_and_min_unsupported", [("v", BIG)], [(2,), (3,)])  # dcc errors: duplicate check key
add("sql_multirow_bad", ID, ID4)  # dcc reads only first row/first column of the result
add("freshness_no_element_unsupported", [("ts", TS)], [(ago("40 DAYS"),)])  # dcc silently drops a freshness SLA with no element
add("object_name_quote_ok", ID, ID4)  # schema object name containing a quote: dcc parser error
add("server_glob_unsupported", ID, ID4)  # server path is a glob: dcc reads every match
add("relationships_unsupported", ID, ID4)  # dcc runs foreign-key checks
add("invalid_validvalues_and_pattern_bad", [("v", VC)], [("a",), ("z",)])  # validValues [a, zz] AND pattern ^[a-z]$: dcc ANDs them
add("sql_placeholder_table_unsupported", ID, ID4)  # {table} is a dcc placeholder, not an odcs-check one

def build(out: Path = FIX_BUILD) -> Path:
    out = Path(out)
    con = duckdb.connect()
    for case, (ext, sql, subdir) in CASES.items():
        d = out / subdir if subdir else out
        d.mkdir(parents=True, exist_ok=True)
        f = d / f"{case}.{ext}"
        fmt = "(FORMAT parquet)" if ext == "parquet" else "(FORMAT csv, HEADER true)"
        if case == "csv_semicolon_ok":
            fmt = "(FORMAT csv, HEADER true, DELIMITER ';')"
        con.execute(f"COPY ({sql}) TO ? {fmt}", [str(f)])  # path is a parameter, never spliced
    # one data file that is not valid parquet/csv content, for the unreadable-file probe
    (out / "not_a_parquet.parquet").write_bytes(b"this is not parquet")
    return out


if __name__ == "__main__":
    print(f"built {len(CASES)} fixtures into {build()}", file=sys.stderr)
