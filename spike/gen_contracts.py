"""Generate tests/fixtures/contracts/<case>.yaml for every fixture data file, plus INTENT.

    python spike/gen_contracts.py        (odcs-check env: needs PyYAML)

INTENT[case] is what *odcs-check* should say: pass / fail / error. The dcc side of
tests/fixtures/expected.json comes from observing datacontract-cli (spike/run_dcc.py --write-expected).
"""
from __future__ import annotations

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "tests" / "fixtures" / "contracts"
sys.path.insert(0, str(ROOT / "tests" / "fixtures"))
import make  # noqa: E402

OBJ = "data"


def p(name, lt=None, **kw):
    d = {"name": name}
    if lt:
        d["logicalType"] = lt
    d.update(kw)
    return d


def q(metric=None, **kw):
    d = {"type": "library", "metric": metric} if metric else {}
    d.update(kw)
    return d


def ev(*vals):
    return [{"value": v} for v in vals]


def sla_fresh(value, unit="d", obj=OBJ, col="ts", **kw):
    d = {"property": "freshness", "value": value, "element": f"{obj}.{col}"}
    if unit is not None:
        d["unit"] = unit
    d.update(kw)
    return d


# case -> dict(props=[...], quality=[...], sla=[...], obj=..., server=dict, top=dict, intent=...)
SPEC: dict[str, dict] = {}


def case(name, props=None, quality=None, sla=None, obj=OBJ, server=None, top=None, intent=None, schema_extra=None):
    SPEC[name] = dict(props=props or [], quality=quality, sla=sla, obj=obj, server=server or {}, top=top or {},
                      intent=intent, schema_extra=schema_extra or {})


V = "v"
# presence + types
case("presence_ok", [p("id", "integer"), p("name", "string")])
case("presence_bad", [p("id", "integer"), p("name", "string")])
for t in ["string", "integer", "number", "boolean", "date", "timestamp"]:
    case(f"type_{t}_ok", [p(V, t)])
    case(f"type_{t}_bad", [p(V, t)])
case("type_integer_uncastable_bad", [p(V, "integer")], intent="fail")
case("type_integer_widths_ok", [p(c, "integer") for c in "abcde"])
case("type_tz_timestamp_ok", [p(V, "timestamp")])
case("physicaltype_ok", [p(V, physicalType="BIGINT")], intent="error")
case("physicaltype_bad", [p(V, physicalType="BIGINT")], intent="error")
# required / unique / pk / enum
case("required_ok", [p("id", "integer", required=True)])
case("required_bad", [p("id", "integer", required=True)])
case("unique_ok", [p("id", "integer", unique=True)])
case("unique_bad", [p("id", "integer", unique=True)])
case("unique_nulls_ok", [p("id", "integer", unique=True)])
case("pk_single_ok", [p("id", "integer", primaryKey=True, primaryKeyPosition=1)])
case("pk_single_bad", [p("id", "integer", primaryKey=True, primaryKeyPosition=1)])
PK2 = lambda: [p("a", "integer", primaryKey=True, primaryKeyPosition=1), p("b", "string", primaryKey=True, primaryKeyPosition=2)]
case("pk_composite_ok", PK2())
case("pk_composite_bad", PK2())
case("pk_composite_null_bad", PK2())
case("enum_ok", [p(V, "string", enum=ev("a", "b"))])
case("enum_bad", [p(V, "string", enum=ev("a", "b"))])
# logicalTypeOptions
lto = lambda t, **o: [p(V, t, logicalTypeOptions=o)]
case("minimum_ok", lto("integer", minimum=5))
case("minimum_bad", lto("integer", minimum=5))
case("maximum_ok", lto("integer", maximum=10))
case("maximum_bad", lto("integer", maximum=10))
case("exclusiveminimum_ok", lto("integer", exclusiveMinimum=5))
case("exclusiveminimum_bad", lto("integer", exclusiveMinimum=5))
case("exclusivemaximum_ok", lto("integer", exclusiveMaximum=10))
case("exclusivemaximum_bad", lto("integer", exclusiveMaximum=10))
case("minimum_date_ok", lto("date", minimum="2026-01-02"))
case("minimum_date_bad", lto("date", minimum="2026-01-02"))
case("maximum_timestamp_ok", lto("timestamp", maximum="2026-01-02T00:00:00"))
case("maximum_timestamp_bad", lto("timestamp", maximum="2026-01-02T00:00:00"))
case("minlength_ok", lto("string", minLength=3))
case("minlength_bad", lto("string", minLength=3))
case("maxlength_ok", lto("string", maxLength=5))
case("maxlength_bad", lto("string", maxLength=5))
case("pattern_ok", lto("string", pattern="^[A-Z]{2}[0-9]{2}$"))
case("pattern_bad", lto("string", pattern="^[A-Z]{2}[0-9]{2}$"))
case("pattern_unanchored_ok", lto("string", pattern="[0-9]{4}"), intent="pass")
case("pattern_anchored_bad", lto("string", pattern="^[0-9]{4}$"), intent="fail")
# library metrics (rows)
case("nullvalues_ok", [p(V, "integer", quality=[q("nullValues", mustBe=0)])])
case("nullvalues_bad", [p(V, "integer", quality=[q("nullValues", mustBe=0)])])
mv = lambda **k: [p(V, "string", quality=[q("missingValues", arguments={"missingValues": ["N/A", ""]}, **k)])]
case("missingvalues_ok", mv(mustBe=0))
case("missingvalues_bad", mv(mustBe=0))
iv = lambda **k: [p(V, "string", quality=[q("invalidValues", arguments={"validValues": ["a", "b"]}, **k)])]
case("invalid_validvalues_ok", iv(mustBe=0))
case("invalid_validvalues_bad", iv(mustBe=0))
ip = lambda **k: [p(V, "string", quality=[q("invalidValues", arguments={"pattern": "^[A-Z]+$"}, **k)])]
case("invalid_pattern_ok", ip(mustBe=0))
case("invalid_pattern_bad", ip(mustBe=0))
case("dupvalues_prop_ok", [p(V, "integer", quality=[q("duplicateValues", mustBe=0)])])
case("dupvalues_prop_bad", [p(V, "integer", quality=[q("duplicateValues", mustBe=0)])])
ab = lambda: [p("a", "integer"), p("b", "string")]
DUP2 = [q("duplicateValues", arguments={"properties": ["a", "b"]}, mustBe=0)]
case("dupvalues_schema_ok", ab(), quality=DUP2)
case("dupvalues_schema_bad", ab(), quality=DUP2)
case("rowcount_ok", [p("id", "integer")], quality=[q("rowCount", mustBeGreaterThan=3)])
case("rowcount_bad", [p("id", "integer")], quality=[q("rowCount", mustBeGreaterThan=3)])
DG = [p("id", "integer", quality=[q("duplicateValues", mustBeLessOrEqualTo=1)])]
case("dupcount_groups_ok", DG)
case("dupcount_groups_bad", DG)
# percent
case("nullvalues_percent_ok", [p(V, "integer", quality=[q("nullValues", unit="percent", mustBeLessThan=30)])])
case("nullvalues_percent_bad", [p(V, "integer", quality=[q("nullValues", unit="percent", mustBeLessThan=30)])])
mvp = lambda: [p(V, "string", quality=[q("missingValues", unit="percent", arguments={"missingValues": ["N/A"]}, mustBeLessThan=30)])]
case("missingvalues_percent_ok", mvp())
case("missingvalues_percent_bad", mvp())
ivp = lambda: [p(V, "string", quality=[q("invalidValues", unit="percent", arguments={"validValues": ["a", "b"]}, mustBeLessThan=30)])]
case("invalid_percent_ok", ivp())
case("invalid_percent_bad", ivp())
case("percent_denominator_ok", ivp(), intent="pass")
case("percent_denominator_bad", ivp(), intent="fail")
case("percent_rowcount_unsupported", [p("id", "integer")], quality=[q("rowCount", unit="percent", mustBeLessThan=50)], intent="error")
case("percent_duplicate_unsupported", [p("id", "integer", quality=[q("duplicateValues", unit="percent", mustBeLessThan=50)])], intent="error")
# operators on rowCount of 4 rows
OPS = {
    "mustBe": (4, 5), "mustNotBe": (5, 4), "mustBeGreaterThan": (3, 4), "mustBeGreaterOrEqualTo": (4, 5),
    "mustBeLessThan": (5, 4), "mustBeLessOrEqualTo": (4, 3), "mustBeBetween": ([1, 4], [5, 10]),
    "mustNotBeBetween": ([5, 10], [1, 4]),
}
for op, (okv, badv) in OPS.items():
    case(f"op_{op}_ok", [p("id", "integer")], quality=[q("rowCount", **{op: okv})])
    case(f"op_{op}_bad", [p("id", "integer")], quality=[q("rowCount", **{op: badv})])
case("op_mustBeBetween_upper_ok", [p("id", "integer")], quality=[q("rowCount", mustBeBetween=[1, 4])])
case("op_mustNotBeBetween_boundary_bad", [p("id", "integer")], quality=[q("rowCount", mustNotBeBetween=[4, 10])], intent="fail")
# sql / text / custom
sqlp = lambda query: [p(V, "integer", quality=[{"type": "sql", "query": query, "mustBe": 0}])]
case("sql_property_ok", sqlp("SELECT count(*) FROM {object} WHERE {property} < 0"))
case("sql_property_bad", sqlp("SELECT count(*) FROM {object} WHERE {property} < 0"))
SQLS = [{"type": "sql", "query": "SELECT count(*) FROM {object} WHERE v < 0", "mustBe": 0}]
case("sql_schema_ok", [p(V, "integer")], quality=SQLS)
case("sql_schema_bad", [p(V, "integer")], quality=SQLS)
case("sql_nonnumber_bad", [p("id", "integer")], quality=[{"type": "sql", "query": "SELECT 'abc'", "mustBe": 0}], intent="fail")
case("sql_norows_bad", [p("id", "integer")], quality=[{"type": "sql", "query": "SELECT 1 WHERE false", "mustBe": 0}], intent="fail")
case("text_ok", [p("id", "integer")], quality=[{"type": "text", "description": "Every id was issued by the billing system."}], intent="pass")
case("custom_unsupported", [p("id", "integer")],
     quality=[{"type": "custom", "engine": "soda", "implementation": "checks for data:\n  - row_count > 0\n"}], intent="error")
# severity
nv = lambda sev: [p(V, "integer", quality=[q("nullValues", mustBe=0, severity=sev)])]
case("severity_warning_bad", nv("warning"), intent="pass")
case("severity_error_bad", nv("error"), intent="fail")
case("severity_critical_bad", nv("critical"), intent="error")
case("severity_info_bad", nv("info"), intent="error")
# unsupported syntax
case("logicaltype_array_unsupported", [p("id", "array", items={"logicalType": "string"})], intent="error")
case("lto_format_unsupported", lto("string", format="email"), intent="error")
case("lto_enum_unsupported", lto("string", enum=["a", "b"]), intent="error")
case("server_s3_unsupported", [p("id", "integer")], server={"type": "s3", "format": "parquet", "location": "s3://nope/x.parquet", "path": None}, intent="error")
case("two_schema_unsupported", [p("id", "integer")], intent="error", schema_extra={"second": True})
case("typo_unknown_key", [p("id", "integer", requird=True)], intent="error")
# freshness
fr = lambda *a, **k: dict(props=[p("ts", "timestamp")], sla=[sla_fresh(*a, **k)])
case("freshness_ok", **fr(2))
case("freshness_bad", **fr(2))
case("freshness_allnull_bad", **fr(2), intent="fail")
case("freshness_future_ok", **fr(2), intent="pass")
case("freshness_date_ok", props=[p("d", "date")], sla=[sla_fresh(2, col="d")])
case("freshness_date_bad", props=[p("d", "date")], sla=[sla_fresh(2, col="d")])
case("freshness_tz_ok", **fr(2))
case("freshness_utc_basis_ok", **fr(2, "h"))
case("freshness_unit_hours_ok", **fr(48, "h"))
case("freshness_unit_hours_bad", **fr(12, "h"))
case("freshness_unit_minutes_ok", **fr(90, "min"))
case("freshness_unit_minutes_bad", **fr(10, "min"))
case("freshness_unit_m_ambiguous", **fr(90, "m"), intent="error")  # ODCS `m` may mean months
case("freshness_unit_seconds", **fr(60, "s"), intent="error")
case("freshness_unit_weeks", **fr(1, "w"), intent="error")
case("freshness_unit_default_unsupported", **fr(2, None), intent="error")  # unit omitted: dcc assumes days; odcs-check requires it
case("freshness_unit_days_word_ok", **fr(2, "days"), intent="pass")
case("freshness_iso_unsupported", **fr("P2D", None), intent="error")
case("freshness_other_sla", props=[p("id", "integer")], sla=[{"property": "latency", "value": 1, "unit": "d", "element": f"{OBJ}.id"}], intent="error")
# csv
case("csv_ok", [p("id", "integer", required=True), p("name", "string")])
case("csv_bad", [p("id", "integer", required=True), p("name", "string")])
case("csv_type_ok", [p("n", "integer"), p("x", "number"), p("d", "date")])
case("csv_type_bad", [p("n", "integer")], intent="fail")
case("csv_leading_zero_ok", lto("string", pattern="^[0-9]{4}$") and [p("code", "string", logicalTypeOptions={"pattern": "^[0-9]{4}$"})], intent="pass")
case("csv_empty_is_null_bad", [p("v", "string", required=True), p("w", "string")], intent="fail")
case("csv_semicolon_ok", [p("a", "integer"), p("b", "string")], intent="pass")
# review focus
EMPTY_RC = [q("rowCount", mustBe=0)]
case("empty_parquet_ok", [p("id", "integer", quality=[q("nullValues", unit="percent", mustBeLessThan=5)])], quality=EMPTY_RC, intent="pass")
case("empty_parquet_bad", [p("id", "integer")], quality=[q("rowCount", mustBeGreaterThan=0)], intent="fail")
case("empty_csv_ok", [p("id", "integer", quality=[q("nullValues", unit="percent", mustBeLessThan=5)])], quality=EMPTY_RC, intent="pass")
case("empty_csv_bad", [p("id", "integer")], quality=[q("rowCount", mustBeGreaterThan=0)], intent="fail")
ID2 = lambda: [p("kode bps", "string", required=True, unique=True), p("o'brien", "integer", required=True)]
case("idents_ok", ID2(), obj="order", intent="pass")
case("idents_bad", ID2(), obj="order", intent="fail")
case("path_space_ok", [p("id", "integer", required=True)], intent="pass")
case("path_quote_ok", [p("id", "integer", required=True)], intent="pass")  # dcc: parser error on a quote in the path; odcs-check passes the path as a parameter
case("column_case_mismatch", [p("ID", "integer", required=True)], intent="fail")
case("extra_column_ok", [p("id", "integer")], intent="pass")
# unreadable / missing data
case("file_missing_bad", [p("id", "integer")], server={"path": "tests/fixtures/build/does_not_exist.parquet"}, intent="error")
case("file_garbage_bad", [p("id", "integer")], server={"path": "tests/fixtures/build/not_a_parquet.parquet"}, intent="error")

# --- findings from the spike probes ---------------------------------------------------------------
CPV = lambda k, v: {"property": k, "value": v}
case("integer_int32_overflow_bad", [p(V, "integer")], intent="fail")  # dcc casts integer -> INTEGER (32-bit) and errors out; odcs-check fails the same way
case("integer_physical_bigint_ok", [p(V, "integer", physicalType="BIGINT")], intent="error")
case("number_rounding_bad", lto("number", exclusiveMinimum=0), intent="fail")
case("physicaltype_alias_unsupported", [p(V, physicalType="long")], intent="error")
case("physicaltype_unmapped_unsupported", [p(V, physicalType="HUGEINT")], intent="error")
case("customprop_enum_unsupported", [p(V, "string", customProperties=[CPV("enum", ["a", "b"])])], intent="error")
case("customprop_additional_properties_unsupported", [p("id", "integer")], intent="error",
     schema_extra={"object": {"customProperties": [CPV("additionalProperties", False)]}})
case("physicalname_unsupported", [p("renamed", "integer", physicalName="id", required=True)], intent="error")
case("freshness_two_slas_unsupported", [p("ts", "timestamp")], sla=[sla_fresh(2, "h"), sla_fresh(10, "min")], intent="error")
case("freshness_element_unknown_object_unsupported", [p("ts", "timestamp")], sla=[sla_fresh(1, "d", obj="nope")], intent="error")
case("freshness_noninteger_unsupported", [p("ts", "timestamp")], sla=[sla_fresh(1.5, "d")], intent="error")
case("retention_unsupported", [p("ts", "timestamp")], sla=[{"property": "retention", "value": 1, "unit": "d", "element": f"{OBJ}.ts"}], intent="error")
case("rule_two_operators_unsupported", [p(V, "integer", quality=[q("nullValues", mustBeGreaterThan=5, mustBeLessThan=10)])], intent="error")
case("rule_wrong_level_unsupported", [p(V, "integer", quality=[q("rowCount", mustBe=4)])], intent="error")
case("rule_invalid_no_args_unsupported", [p(V, "string", quality=[q("invalidValues", mustBe=0)])], intent="error")
case("exclusive_both_unsupported", lto("integer", exclusiveMinimum=0, exclusiveMaximum=6), intent="error")
case("unit_pct_unsupported", [p(V, "integer", quality=[q("nullValues", unit="pct", mustBeLessThan=30)])], intent="error")
case("unknown_arguments_unsupported", [p(V, "integer", quality=[q("nullValues", mustBe=0, arguments={"bogus": 1})])], intent="error")
case("sql_mustnotbe_nonnumber_bad", [p("id", "integer")], quality=[{"type": "sql", "query": "SELECT 'abc'", "mustNotBe": 0}], intent="fail")
case("sql_multi_statement_unsupported", [p("id", "integer")], quality=[{"type": "sql", "query": "SELECT 1; SELECT 2", "mustBe": 1}], intent="error")
case("sql_extra_column_bad", [p("id", "integer")], quality=[{"type": "sql", "query": "SELECT count(*) FROM {object} WHERE extra > 5", "mustBe": 0}], intent="fail")
case("apiversion_unsupported", [p("id", "integer")], top={"apiVersion": "v3.9.0"}, intent="error")
case("no_type_property_unsupported", [p("id")], intent="error")
case("quality_no_type_unsupported", [p("id", "integer")], quality=[{"description": "x", "mustBe": 0}], intent="error")
case("format_uppercase_unsupported", [p("id", "integer")], server={"format": "PARQUET"}, intent="error")
case("dupvalues_null_keys_ok", ab(), quality=DUP2, intent="pass")
case("enum_plain_strings_unsupported", [p(V, "string", enum=["a", "b"])], intent="error")
case("lto_wrong_type_unsupported", [p("id", "integer", logicalTypeOptions={"pattern": "^1$"})], intent="error")
case("csv_float_to_integer_bad", [p("n", "integer")], intent="fail")
case("type_integer_double_bad", [p(V, "integer")], intent="fail")
case("lto_multipleof_unsupported", lto("integer", multipleOf=2), intent="error")
case("no_checks_unsupported", [], intent="error")
case("duplicate_property_unsupported", [p("id", "integer"), p("id", "integer")], intent="error")
case("exclusive_min_and_min_unsupported", lto("integer", minimum=1, exclusiveMinimum=0), intent="error")
case("sql_multirow_bad", [p("id", "integer")], quality=[{"type": "sql", "query": "SELECT id FROM {object}", "mustBe": 1}], intent="fail")
case("freshness_no_element_unsupported", [p("ts", "timestamp")], sla=[{"property": "freshness", "value": 1, "unit": "d"}], intent="error")
case("object_name_quote_ok", [p("id", "integer", required=True)], obj="o'x", intent="pass")  # dcc: parser error on a quote in the object name; odcs-check quotes identifiers
case("server_glob_unsupported", [p("id", "integer", required=True)], server={"path": "tests/fixtures/build/server_glob_*.parquet"}, intent="error")
case("relationships_unsupported", [p("id", "integer", relationships=[{"type": "foreignKey", "to": "other.id"}])], intent="error")
case("invalid_validvalues_and_pattern_bad", [p(V, "string", quality=[q("invalidValues", arguments={"validValues": ["a", "zz"], "pattern": "^[a-z]$"}, mustBe=0)])], intent="fail")
case("sql_placeholder_table_unsupported", [p("id", "integer")], quality=[{"type": "sql", "query": "SELECT count(*) FROM {table}", "mustBe": 4}], intent="error")

SUBDIRS = {"path_space_ok": "a dir", "path_quote_ok": "it's a dir"}


def intent(name: str, s: dict) -> str:
    if s["intent"]:
        return s["intent"]
    if name.endswith("_ok"):
        return "pass"
    if name.endswith("_bad"):
        return "fail"
    raise SystemExit(f"no intent for {name}")


def render(name: str, s: dict) -> dict:
    ext = make.CASES[name][0] if name in make.CASES else "parquet"
    sub = SUBDIRS.get(name, "")
    default_path = f"tests/fixtures/build/{sub + '/' if sub else ''}{name}.{ext}"
    server = {"server": "local", "type": "local", "format": ext, "path": default_path}
    server.update(s["server"])
    server = {k: v for k, v in server.items() if v is not None}
    if server["type"] == "s3":
        server["server"] = "s3"
    obj = {"name": s["obj"], "properties": s["props"]}
    if s["quality"]:
        obj["quality"] = s["quality"]
    obj.update(s["schema_extra"].get("object", {}))
    schema = [obj]
    if s["schema_extra"].get("second"):
        schema.append({"name": "other", "properties": [p("id", "integer")]})
    doc = {"apiVersion": "v3.1.0", "kind": "DataContract", "id": f"odcs-check-fixture-{name.replace('_', '-')}",
           "version": "1.0.0", "status": "active", "servers": [server], "schema": schema}
    if s["sla"]:
        doc["slaProperties"] = s["sla"]
    doc.update(s["top"])
    return doc


def main() -> dict:
    missing = sorted(set(make.CASES) - set(SPEC)) + sorted(set(SPEC) - set(make.CASES))
    # cases with no data file by design
    missing = [m for m in missing if m not in ("file_missing_bad", "file_garbage_bad")]
    if missing:
        raise SystemExit(f"fixture/contract mismatch: {missing}")
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("*.yaml"):
        old.unlink()
    for name, s in SPEC.items():
        (OUT / f"{name}.yaml").write_text(yaml.safe_dump(render(name, s), sort_keys=False, allow_unicode=True), encoding="utf-8")
    return {n: intent(n, s) for n, s in SPEC.items()}


INTENT = {n: intent(n, s) for n, s in SPEC.items()}

if __name__ == "__main__":
    main()
    print(f"wrote {len(SPEC)} contracts to {OUT}", file=sys.stderr)
