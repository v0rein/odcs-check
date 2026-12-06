"""Plain assert script: python tests/test_contract.py"""
import copy
import datetime as dt
import json
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from odcs_check.contract import Contract, ContractError, load  # noqa: E402

CONTRACTS = ROOT / "tests" / "fixtures" / "contracts"
TMP = Path(tempfile.mkdtemp())


def base(name="required_ok"):
    return yaml.safe_load((CONTRACTS / f"{name}.yaml").read_text(encoding="utf-8"))


def write(doc, name="c.yaml"):
    p = TMP / name
    p.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    return str(p)


def problems(doc, **kw):
    try:
        load(write(doc), **kw)
    except ContractError as e:
        return e.problems
    return None


def prop0(doc):
    return doc["schema"][0]["properties"][0]


def must_name(doc, *needles, **kw):
    ps = problems(doc, **kw)
    assert ps, f"expected ContractError for {needles}"
    text = "\n".join(ps)
    for n in needles:
        assert n in text, f"{n!r} not in {text!r}"
    return ps


def test_load_ok():
    c = load(str(CONTRACTS / "required_ok.yaml"))
    assert isinstance(c, Contract)
    assert c.object_name == "data" and c.server.format == "parquet"
    assert c.properties[0].required is True and c.properties[0].logical_type == "integer"


def test_unknown_key_exits_2():
    d = base()
    prop0(d)["requird"] = True
    must_name(d, "requird")


def test_all_problems_reported():
    d = base()
    d["apiVersion"] = "v2.2.0"
    d["kind"] = "Other"
    prop0(d)["requird"] = True
    ps = problems(d)
    assert len(ps) == 3, ps


def test_unsupported_check_named():
    S = "datacontract-cli"
    d = base(); prop0(d)["logicalType"] = "array"; must_name(d, "array", S)
    d = base(); prop0(d)["logicalType"] = "string"; prop0(d)["logicalTypeOptions"] = {"format": "email"}; must_name(d, "format", S)
    d = base(); prop0(d)["quality"] = [{"type": "custom", "engine": "soda", "implementation": "x"}]; must_name(d, "custom", S)
    d = base(); d["servers"][0]["type"] = "s3"; must_name(d, "s3", S)
    d = base(); d["schema"].append(copy.deepcopy(d["schema"][0])); must_name(d, "schema", S)
    d = base(); prop0(d)["quality"] = [{"metric": "nullValues", "mustBe": 0, "severity": "critical"}]; must_name(d, "critical", S)
    d = base(); d["slaProperties"] = [{"property": "latency", "value": 1, "unit": "d", "element": "data.id"}]; must_name(d, "latency", S)
    d = base(); prop0(d)["physicalType"] = "BIGINT"; must_name(d, "physicalType", S)


def test_describe_only_ignored():
    d = base()
    d["description"] = {"purpose": "x"}
    d["tags"] = ["a"]
    d["team"] = {"name": "t"}
    d["support"] = [{"channel": "c", "url": "u"}]
    d["customProperties"] = [{"property": "owner", "value": "me"}]
    p = prop0(d)
    p.update(description="d", tags=["t"], examples=[1, 2], customProperties=[{"property": "x", "value": 1}])
    d["schema"][0]["description"] = "obj"
    load(write(d))
    q = base("nullvalues_ok")
    prop0(q)["quality"][0].update(dimension="completeness", description="no nulls")
    load(write(q, "q.yaml"))


def test_customproperties_acted_on_rejected():
    for name in ("enum", "additionalProperties", "precision", "scale", "physicalType", "mapKeyType"):
        d = base()
        prop0(d)["customProperties"] = [{"property": name, "value": 1}]
        must_name(d, name, "datacontract-cli")


def test_required_top_level():
    for k in ("apiVersion", "kind", "id", "version"):
        d = base(); del d[k]
        must_name(d, k)
    d = base(); d["apiVersion"] = "v2.2.0"; must_name(d, "v2.2.0")
    d = base(); d["kind"] = "Other"; must_name(d, "Other")
    d = base(); d["apiVersion"] = "v3.9.0"; must_name(d, "v3.9.0")
    for v in ("v3.0.0", "v3.2.0"):
        d = base(); d["apiVersion"] = v; load(write(d))


def test_server_pick():
    d = base()
    assert load(write(d)).server.name == "local"
    d["servers"].append({"server": "csv", "type": "local", "format": "csv", "path": "x.csv"})
    must_name(d, "--server")
    assert load(write(d), server="csv").server.format == "csv"
    must_name(d, "nope", server="nope")


def test_server_path_rules():
    for bad in ("a/*.parquet", "a?.parquet", "a[1].parquet", "{model}.parquet", "dir/"):
        d = base(); d["servers"][0]["path"] = bad; must_name(d, "path")
    d = base(); d["servers"][0]["format"] = "PARQUET"; must_name(d, "PARQUET")


def test_metric_implies_library():
    d = base("nullvalues_ok")
    r = prop0(d)["quality"][0]
    r.pop("type")
    c = load(write(d))
    assert c.properties[0].quality[0].kind == "library" and c.properties[0].quality[0].metric == "nullValues"


def test_freshness_units():
    d = base("freshness_ok")
    sla = d["slaProperties"][0]
    want = {"d": dt.timedelta(days=2), "day": dt.timedelta(days=2), "days": dt.timedelta(days=2),
            "h": dt.timedelta(hours=2), "hr": dt.timedelta(hours=2), "hour": dt.timedelta(hours=2),
            "hours": dt.timedelta(hours=2), "min": dt.timedelta(minutes=2), "minute": dt.timedelta(minutes=2),
            "minutes": dt.timedelta(minutes=2)}
    for u, td in want.items():
        sla["unit"] = u
        sla["value"] = 2
        f = load(write(d)).freshness
        assert f.column == "ts" and f.max_age == td, (u, f)
    for u in ("m", "s", "w", "y", None):
        if u is None:
            sla.pop("unit", None)
        else:
            sla["unit"] = u
        must_name(d, "freshness")
    sla["unit"] = "d"
    for v in ("P2D", "2", 1.5, True, -1, 0):
        sla["value"] = v
        must_name(d, "positive integer")
    sla["value"] = 1
    sla["element"] = "nope.ts"; must_name(d, "element")
    sla["element"] = "data.zz"; must_name(d, "zz")
    del sla["element"]; must_name(d, "element")
    sla["element"] = "data.ts"
    d["slaProperties"].append(dict(sla)); must_name(d, "freshness entries")


def test_rule_checks():
    d = base("nullvalues_ok"); prop0(d)["quality"][0]["mustBeGreaterThan"] = 1; must_name(d, "exactly one operator")
    d = base("nullvalues_ok"); del prop0(d)["quality"][0]["mustBe"]; must_name(d, "exactly one operator")
    d = base("nullvalues_ok"); prop0(d)["quality"][0]["mustBe"] = "2"; must_name(d, "number")
    d = base("nullvalues_ok"); prop0(d)["quality"][0]["unit"] = "pct"; must_name(d, "pct")
    d = base("rowcount_ok"); d["schema"][0]["quality"][0]["unit"] = "percent"; must_name(d, "percent")
    d = base("rowcount_ok"); prop0(d)["quality"] = d["schema"][0].pop("quality"); must_name(d, "rowCount", "level")
    d = base("nullvalues_ok"); prop0(d)["quality"][0]["arguments"] = {"bogus": 1}; must_name(d, "bogus")
    d = base("invalid_validvalues_ok"); prop0(d)["quality"][0]["arguments"] = {}; must_name(d, "validValues")
    d = base("invalid_pattern_ok"); prop0(d)["quality"][0]["arguments"]["pattern"] = "("; must_name(d, "pattern")
    d = base("nullvalues_ok"); d["schema"][0]["quality"] = [{"description": "x", "mustBe": 0}]; must_name(d, "type")
    d = base("sql_schema_ok"); d["schema"][0]["quality"][0]["query"] = "SELECT 1; SELECT 2"; must_name(d, "one statement")
    d = base("sql_schema_ok"); d["schema"][0]["quality"][0]["query"] = "SELECT * FROM {table}"; must_name(d, "{table}")
    d = base("sql_schema_ok"); d["schema"][0]["quality"][0]["query"] = "DELETE FROM {object}"; must_name(d, "read-only")
    d = base("sql_schema_ok"); d["schema"][0]["quality"][0]["query"] = "SELECT {property}"; must_name(d, "{property}")
    d = base("text_ok"); r = d["schema"][0]["quality"][0]; assert load(write(d)).quality[0].kind == "text"


def test_property_checks():
    d = base("enum_ok"); prop0(d)["enum"] = ["a", "b"]; must_name(d, "enum")
    d = base(); d["schema"][0]["properties"].append(copy.deepcopy(prop0(d))); must_name(d, "duplicate property")
    d = base("minimum_ok"); prop0(d)["logicalTypeOptions"]["exclusiveMinimum"] = 0; must_name(d, "exclusiveMinimum")
    d = base("minimum_ok"); prop0(d)["logicalTypeOptions"] = {"pattern": "^1$"}; must_name(d, "pattern", "integer")
    d = base("minimum_ok"); prop0(d)["logicalTypeOptions"] = {"multipleOf": 2}; must_name(d, "multipleOf")
    d = base("pattern_ok"); prop0(d)["logicalTypeOptions"]["pattern"] = "(unclosed"; must_name(d, "pattern")
    d = base(); prop0(d).pop("logicalType"); must_name(d, "logicalType")
    d = base(); d["schema"][0]["physicalName"] = "x"; must_name(d, "physicalName")
    d = base(); prop0(d)["relationships"] = [{"type": "foreignKey", "to": "a.b"}]; must_name(d, "relationships")
    pk = load(str(CONTRACTS / "pk_composite_ok.yaml"))
    assert [p.pk_position for p in pk.properties] == [1, 2]


def test_yaml_problems():
    p = TMP / "bad.yaml"
    p.write_text("a: [1\n", encoding="utf-8")
    try:
        load(str(p)); assert False
    except ContractError as e:
        assert "YAML" in e.problems[0]
    p.write_text("id: a\nid: b\n", encoding="utf-8")
    try:
        load(str(p)); assert False
    except ContractError as e:
        assert "duplicate" in e.problems[0]
    try:
        load(str(TMP / "missing.yaml")); assert False
    except ContractError as e:
        assert "cannot read" in e.problems[0]


def test_fixture_corpus():
    """Every `error` case is rejected by load or by the data layer; every pass/fail case loads."""
    exp = json.loads((CONTRACTS.parent / "expected.json").read_text(encoding="utf-8"))
    assert len(exp) == 192, len(exp)
    wrong = []
    n_err = n_ok = 0
    for case, v in sorted(exp.items()):
        try:
            load(str(CONTRACTS / f"{case}.yaml"))
            loaded = True
        except ContractError:
            loaded = False
        if v["odcs-check"] == "error":
            n_err += 1
            if loaded and case not in DATA_LAYER_ERRORS:
                wrong.append(f"{case}: expected ContractError, loaded")
            if not loaded and case in DATA_LAYER_ERRORS:
                wrong.append(f"{case}: expected to load (data-layer error)")
        else:
            n_ok += 1
            if not loaded:
                wrong.append(f"{case}: expected to load, got ContractError")
    assert not wrong, "\n".join(wrong)
    print(f"  corpus: {n_err} error cases, {n_ok} pass/fail cases", file=sys.stderr)


# `error` verdicts that come from the data file, not the contract (Task 2 raises DataError).
DATA_LAYER_ERRORS = {"file_missing_bad", "file_garbage_bad"}

if __name__ == "__main__":
    tests = [f for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    failed = 0
    for t in tests:
        try:
            t()
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"FAIL {t.__name__}: {type(e).__name__}: {e}")
    print(f"{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)
