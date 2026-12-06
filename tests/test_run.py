"""Plain assert script: python tests/test_run.py"""
import datetime as dt
import json
import shutil
import sys
import tempfile
from pathlib import Path

import duckdb
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests" / "fixtures"))
import make  # noqa: E402
from odcs_check import run as run_mod  # noqa: E402
from odcs_check.contract import ContractError, load  # noqa: E402
from odcs_check.run import DataError, Result, compare, run  # noqa: E402

CONTRACTS = ROOT / "tests" / "fixtures" / "contracts"
EXPECTED = json.loads((ROOT / "tests" / "fixtures" / "expected.json").read_text(encoding="utf-8"))
TMP = Path(tempfile.mkdtemp())
make.build()  # idempotent; paths in the fixture contracts are relative to the repo root
import os  # noqa: E402
os.chdir(ROOT)

def base(name="required_ok"):
    return yaml.safe_load((CONTRACTS / f"{name}.yaml").read_text(encoding="utf-8"))

def write(doc, name="c.yaml"):
    p = TMP / name
    p.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    return str(p)

def failed(results):
    return [r for r in results if r.status == "failed"]

def has_rules(c):
    return bool(c.quality or c.freshness or any(p.quality for p in c.properties))

def property_cases():
    """(case, Contract) for every corpus contract that loads and uses only Task 2 checks."""
    out = []
    for case in sorted(EXPECTED):
        try:
            c = load(str(CONTRACTS / f"{case}.yaml"))
        except ContractError:
            continue
        if not has_rules(c):
            out.append((case, c))
    return out

# the column each *_bad case breaks
BROKEN = {
    "column_case_mismatch": "ID", "csv_bad": "id", "csv_empty_is_null_bad": "v", "csv_float_to_integer_bad": "n",
    "csv_type_bad": "n", "enum_bad": "v", "exclusivemaximum_bad": "v", "exclusiveminimum_bad": "v",
    "idents_bad": "kode bps", "integer_int32_overflow_bad": "v", "maximum_bad": "v", "maximum_timestamp_bad": "v",
    "maxlength_bad": "v", "minimum_bad": "v", "minimum_date_bad": "v", "minlength_bad": "v",
    "number_rounding_bad": "v", "pattern_anchored_bad": "v", "pattern_bad": "v", "pk_composite_bad": None,
    "pk_composite_null_bad": "b", "pk_single_bad": "id", "presence_bad": "name", "required_bad": "id",
    "type_boolean_bad": "v", "type_date_bad": "v", "type_integer_bad": "v", "type_integer_double_bad": "v",
    "type_integer_uncastable_bad": "v", "type_number_bad": "v", "type_string_bad": "v",
    "type_timestamp_bad": "v", "unique_bad": "id",
}

def test_each_check_ok_and_bad():
    cases = property_cases()
    assert len(cases) >= 60, len(cases)
    wrong, n_bad = [], 0
    for case, c in cases:
        want = EXPECTED[case]["odcs-check"]
        try:
            rs = run(c)
        except DataError:
            got, rs = "error", []
        else:
            got = "fail" if failed(rs) else "pass"
        if got != want:
            wrong.append(f"{case}: got {got}, expected {want}")
        elif got == "fail":
            n_bad += 1
            cols = {r.column for r in failed(rs)}
            if BROKEN.get(case) not in cols:
                wrong.append(f"{case}: failed columns {cols}, expected {BROKEN.get(case)!r}")
        if case.endswith("_bad") and case not in BROKEN and want == "fail":
            wrong.append(f"{case}: no BROKEN entry")
    assert not wrong, "\n".join(wrong)
    assert n_bad == len(BROKEN), (n_bad, len(BROKEN))
    print(f"  corpus: {len(cases)} cases, {n_bad} broken-data cases", file=sys.stderr)

def test_data_layer_errors():  # the two fixtures that load cleanly but cannot be read
    for case in ("file_missing_bad", "file_garbage_bad"):
        c = load(str(CONTRACTS / f"{case}.yaml"))
        try:
            run(c)
            assert False, case
        except DataError as e:
            assert "cannot read" in str(e), str(e)

def test_missing_column():
    d = base("required_ok")
    d["schema"][0]["properties"][0].update(name="nope", unique=True, primaryKey=True)
    c = load(write(d))
    rs = run(c)
    f = failed(rs)
    assert len(f) == 1 and f[0].detail == "column not found" and f[0].column == "nope", rs
    assert all(r.column != "nope" or r.status == "failed" for r in rs)

def test_column_names_case_sensitive():
    rs = run(load(str(CONTRACTS / "column_case_mismatch.yaml")))  # contract ID, file id
    assert [r.detail for r in failed(rs)] == ["column not found"], rs

def test_type_family_uses_file_type():
    for case in ("type_integer_bad", "type_integer_uncastable_bad", "type_integer_double_bad", "csv_type_bad"):
        rs = run(load(str(CONTRACTS / f"{case}.yaml")))
        assert any(r.check == "logicalType" and r.status == "failed" for r in rs), (case, rs)
    # a CSV column that holds only empty values is untyped, not mistyped
    p = TMP / "allnull.csv"
    p.write_text("id,x\n1,\n2,\n", encoding="utf-8")
    d = base("csv_ok")
    d["schema"][0]["properties"] = [{"name": "x", "logicalType": "integer"}]
    rs = run(load(write(d)), path=str(p))
    assert not failed(rs), rs

def test_integer_accepts_widths():
    c = load(str(CONTRACTS / "type_integer_widths_ok.yaml"))  # TINYINT SMALLINT INTEGER BIGINT UBIGINT
    rs = run(c)
    assert not failed(rs) and sum(r.check == "logicalType" for r in rs) == 5, rs
    # Parquet cannot store a 128-bit integer (DuckDB writes HUGEINT as DOUBLE), so no file can carry it;
    # the family table still lists it for any other source.
    assert {"TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT"} <= run_mod.FAMILIES["integer"]

def test_composite_pk():
    ok = run(load(str(CONTRACTS / "pk_composite_ok.yaml")))  # `a` alone repeats
    assert not failed(ok), ok
    dup = failed(run(load(str(CONTRACTS / "pk_composite_bad.yaml"))))
    assert len(dup) == 1 and "duplicated" in dup[0].detail and dup[0].column is None, dup
    null = failed(run(load(str(CONTRACTS / "pk_composite_null_bad.yaml"))))
    assert [(r.column, r.detail) for r in null] == [("b", "1 NULL value(s)")], null

def test_identifiers_quoted():
    c = load(str(CONTRACTS / "idents_ok.yaml"))  # object `order`, columns `kode bps` and `o'brien`
    assert c.object_name == "order"
    rs = run(c)
    assert not failed(rs) and any(r.check == "unique" and r.column == "kode bps" for r in rs), rs
    d = base("idents_ok")  # the checks must really execute against those names
    d["schema"][0]["properties"][0]["logicalTypeOptions"] = {"maxLength": 1, "pattern": "^[a-z]$"}
    d["schema"][0]["properties"][0]["enum"] = [{"value": "a"}, {"value": "b"}]
    assert not failed(run(load(write(d))))

def test_path_parameterised():
    c = load(str(CONTRACTS / "path_quote_ok.yaml"))  # directory `it's a dir`
    assert not failed(run(c))
    spaced = load(str(CONTRACTS / "path_space_ok.yaml"))
    assert not failed(run(spaced))
    assert not failed(run(spaced, path=c.server.path))
    assert not failed(run(c, path=spaced.server.path))

def test_pattern_semantics():
    unanchored = run(load(str(CONTRACTS / "pattern_unanchored_ok.yaml")))  # [0-9]{4} on "12345": a search
    assert not failed(unanchored), unanchored
    anchored = failed(run(load(str(CONTRACTS / "pattern_anchored_bad.yaml"))))  # ^[0-9]{4}$
    assert [r.column for r in anchored] == ["v"], anchored

def test_csv_strings_stay_raw_and_bom_ok():
    assert not failed(run(load(str(CONTRACTS / "csv_leading_zero_ok.yaml"))))  # 0012 stays 0012
    p = TMP / "bom.csv"
    p.write_bytes(b"\xef\xbb\xbfid,name\n1,a\n2,b\n")
    assert not failed(run(load(str(CONTRACTS / "csv_ok.yaml")), path=str(p)))

def test_missing_file():
    for path in (str(TMP / "nope.parquet"), str(TMP / "nope.csv")):
        d = base("required_ok")
        if path.endswith("csv"):
            d["servers"][0]["format"] = "csv"
        try:
            run(load(write(d)), path=path)
            assert False, path
        except DataError as e:
            assert "cannot read" in str(e)
    d = base("required_ok")
    d["servers"][0]["path"] = str(TMP / "nope.parquet")
    try:
        run(load(write(d)))
        assert False
    except DataError:
        pass

def test_remote_path_rejected():
    for url in ("https://example.com/x.parquet", "s3://bucket/x.parquet", "http://localhost/x.csv"):
        d = base("required_ok")
        d["servers"][0]["path"] = url
        try:
            load(write(d))
            assert False, f"loader accepted {url}"
        except ContractError as e:
            assert "://" in "\n".join(e.problems) or "remote" in "\n".join(e.problems), e.problems
        try:  # --path / run(path=) skips the loader
            run(load(str(CONTRACTS / "required_ok.yaml")), path=url)
            assert False, f"run accepted {url}"
        except DataError as e:
            assert "remote" in str(e)

def test_session_utc_and_locked():
    seen = []
    real = duckdb.connect
    run_mod.duckdb.connect = lambda *a, **k: seen.append(real(*a, **k)) or seen[-1]
    try:
        run(load(str(CONTRACTS / "required_ok.yaml")))
    finally:
        run_mod.duckdb.connect = real
    con = seen[0]
    assert con.execute("SELECT current_setting('TimeZone')").fetchone()[0] == "UTC"
    # a contract's sql rule must not read other files, nor undo the lock
    for sql in ("SELECT * FROM read_csv('tests/fixtures/build/csv_ok.csv')",
                "SELECT * FROM read_text('LICENSE')", "SET enable_external_access=true",
                "COPY (SELECT 1) TO 'x.csv'", "SET TimeZone='Asia/Jakarta'"):
        try:
            con.execute(sql)
            assert False, f"allowed: {sql}"
        except duckdb.Error:
            pass
    assert con.execute('SELECT count(*) FROM "data"').fetchone()[0] == 4  # the cast table still reads

def test_compare():
    edges = [  # (op, threshold, value, expected)
        ("mustBe", 3, 3, True), ("mustBe", 3, 3.5, False),
        ("mustNotBe", 3, 3, False), ("mustNotBe", 3, 4, True),
        ("mustBeGreaterThan", 3, 3, False), ("mustBeGreaterThan", 3, 3.1, True),
        ("mustBeGreaterOrEqualTo", 3, 3, True), ("mustBeGreaterOrEqualTo", 3, 2.9, False),
        ("mustBeLessThan", 3, 3, False), ("mustBeLessThan", 3, 2.9, True),
        ("mustBeLessOrEqualTo", 3, 3, True), ("mustBeLessOrEqualTo", 3, 3.1, False),
        ("mustBeBetween", [0, 100], 0, True), ("mustBeBetween", [0, 100], 100, True),
        ("mustBeBetween", [0, 100], -0.1, False), ("mustBeBetween", [0, 100], 100.1, False),
        ("mustNotBeBetween", [0, 100], 0, False), ("mustNotBeBetween", [0, 100], 100, False),
        ("mustNotBeBetween", [0, 100], -1, True), ("mustNotBeBetween", [0, 100], 101, True),
    ]
    assert {e[0] for e in edges} == set(run_mod.OPS) and len(run_mod.OPS) == 8
    for op, t, v, want in edges:
        assert compare(v, op, t) is want, (op, t, v)
    for op in run_mod.OPS:  # NULL / non-number actual value: every operator fails, none raises
        t = [0, 10] if "Between" in op else 3
        for v in (None, "abc", True, [1]):
            assert compare(v, op, t) is False, (op, t, v)

def test_sql_rule_cannot_mutate():
    k = run_mod._Checker(None)
    con, _, _ = run_mod._open(load(str(CONTRACTS / "required_ok.yaml")), None)
    k.con = con
    before = con.execute('SELECT count(*) FROM "data"').fetchone()[0]
    assert before > 0
    k.count("sql", None, 'WITH x AS (DELETE FROM "data" RETURNING *) SELECT count(*) FROM x', [], "row(s)")
    assert con.execute('SELECT count(*) FROM "data"').fetchone()[0] == before
    k.count("sql", None, 'SELECT count(*) FROM no_such_table', [], "row(s)", "warning")  # error, not a raise
    assert k.results[-1].status == "failed" and k.results[-1].severity == "warning", k.results

def test_path_directory_rejected():
    d = TMP / "twofiles"
    d.mkdir(exist_ok=True)
    for n in ("a.parquet", "b.parquet"):
        shutil.copy(ROOT / "tests" / "fixtures" / "build" / "required_ok.parquet", d / n)
    c = load(str(CONTRACTS / "required_ok.yaml"))
    for path in (str(d), str(d) + "/", str(d) + "\\"):
        try:
            run(c, path=path)
            assert False, path
        except DataError as e:
            assert "directory" in str(e), str(e)

def test_array_column_not_number():
    p = TMP / "arr.parquet"
    duckdb.connect().execute(f"COPY (SELECT [1.5::DECIMAL(18,3)] AS v) TO '{p.as_posix()}' (FORMAT parquet)")
    d = base("required_ok")
    d["schema"][0]["properties"] = [{"name": "v", "logicalType": "number"}]
    rs = run(load(write(d)), path=str(p))
    assert any(r.check == "logicalType" and r.status == "failed" for r in rs), rs

def test_no_declared_column_in_file():
    d = base("required_ok")
    d["schema"][0]["properties"] = [{"name": "nope", "logicalType": "string"}]
    rs = run(load(write(d)))  # no cast table exists: must fail, not raise
    assert [r.detail for r in failed(rs)] == ["column not found"], rs

def test_result_shape():
    r = Result("passed", "required", "id", "")
    assert r.severity == "error"
    assert {x.status for x in run(load(str(CONTRACTS / "required_ok.yaml")))} == {"passed"}

# --- quality rules and freshness (Task 3) -----------------------------------------------------

def verdict(case):
    try:
        rs = run(load(str(CONTRACTS / f"{case}.yaml")))
    except DataError:
        return "error"
    return "fail" if failed(rs) else "pass"

def test_full_corpus():
    """Every corpus contract that loads agrees with expected.json['odcs-check']; freshness cases are time-relative."""
    wrong, ran = [], 0
    for case in sorted(EXPECTED):
        try:
            c = load(str(CONTRACTS / f"{case}.yaml"))
        except ContractError:
            continue
        ran += 1
        got = verdict(case)
        if got != EXPECTED[case]["odcs-check"]:
            wrong.append(f"{case}: got {got}, expected {EXPECTED[case]['odcs-check']}")
    assert not wrong, "\n".join(wrong)
    print(f"  full corpus: {ran} loadable cases, 0 mismatches", file=sys.stderr)

def test_library_metrics():
    for case in ("nullvalues", "missingvalues", "invalid_validvalues", "invalid_pattern", "dupvalues_prop",
                 "dupvalues_schema", "rowcount"):
        assert verdict(case + "_ok") == "pass", case
        assert verdict(case + "_bad") == "fail", case
    assert verdict("invalid_validvalues_and_pattern_bad") == "fail"
    assert verdict("dupcount_groups_ok") == "pass" and verdict("dupcount_groups_bad") == "fail"  # 1,1,1,2 is 1 key
    assert verdict("dupvalues_null_keys_ok") == "pass"
    for op in run_mod.OPS:
        for suffix in ("_ok", "_bad"):
            if (CONTRACTS / f"op_{op}{suffix}.yaml").exists():
                assert verdict(f"op_{op}{suffix}") == ("pass" if suffix == "_ok" else "fail"), op

def _rules_contract(values, rules, schema_rules=(), lt="integer", fmt="parquet"):
    """Contract over a fresh file holding column `v` = values, with property rules and schema rules."""
    ext = "parquet" if fmt == "parquet" else "csv"
    f = TMP / f"rules_{abs(hash(repr((values, lt, fmt))))}.{ext}"
    typ = {"integer": "BIGINT", "string": "VARCHAR", "number": "DOUBLE"}[lt]
    lits = ", ".join("(NULL)" if v is None else f"({v!r})" for v in values)
    sel = f"SELECT CAST(x AS {typ}) AS v FROM (VALUES {lits}) t(x)" if values else f"SELECT CAST(NULL AS {typ}) AS v WHERE false"
    duckdb.connect().execute(f"COPY ({sel}) TO '{f.as_posix()}' (FORMAT {fmt}{', HEADER true' if fmt == 'csv' else ''})")
    d = base("required_ok")
    d["servers"][0].update(format=fmt, path=str(f))
    d["schema"][0]["properties"] = [{"name": "v", "logicalType": lt, "quality": list(rules)}]
    if schema_rules:
        d["schema"][0]["quality"] = list(schema_rules)
    return load(write(d))

def _one(rs, check):
    (r,) = [r for r in rs if r.check == check]
    return r

def test_percent_unit():
    # 1 NULL in 4 rows: 25.0 percent (denominator: all rows, NULL included)
    rule = {"type": "library", "metric": "nullValues", "unit": "percent"}
    for op, t, want in (("mustBe", 25, "passed"), ("mustBeLessThan", 25, "failed"), ("mustBeLessOrEqualTo", 25.0, "passed")):
        rs = run(_rules_contract([1, 2, 3, None], [{**rule, op: t}]))
        assert _one(rs, "nullValues").status == want, (op, rs)
    r = _one(run(_rules_contract([1, 2, 3, None], [{**rule, "mustBe": 24}])), "nullValues")
    assert "25.0%" in r.detail, r
    # invalid percent: 1 invalid of 4 rows including one NULL = 25
    inv = {"type": "library", "metric": "invalidValues", "unit": "percent", "arguments": {"validValues": [1, 2]}, "mustBe": 25}
    assert _one(run(_rules_contract([1, 2, 9, None], [inv])), "invalidValues").status == "passed"

def test_empty_inputs():
    pct = {"type": "library", "metric": "nullValues", "unit": "percent", "mustBe": 0}
    for fmt in ("parquet", "csv"):
        c = _rules_contract([], [pct], [{"type": "library", "metric": "rowCount", "mustBe": 0}], fmt=fmt)
        rs = run(c)
        assert not failed(rs), (fmt, rs)
        c = _rules_contract([], [pct], [{"type": "library", "metric": "rowCount", "mustBeGreaterThan": 0}], fmt=fmt)
        assert [r.check for r in failed(run(c))] == ["rowCount"], fmt
    assert verdict("empty_parquet_ok") == verdict("empty_csv_ok") == "pass"
    assert verdict("empty_parquet_bad") == verdict("empty_csv_bad") == "fail"

def test_sql_rule():
    ok = {"type": "sql", "query": "SELECT count(*) FROM {object} WHERE {property} < 0", "mustBe": 0}
    assert _one(run(_rules_contract([1, 2], [ok])), "sql").status == "passed"
    assert _one(run(_rules_contract([1, -2], [ok])), "sql").status == "failed"
    for query, reason in (("SELECT v FROM {object} WHERE false", "no rows"),
                          ("SELECT v FROM {object}", "more than one row"),
                          ("SELECT 'abc'", "not a number"), ("SELECT NULL", "not a number"),
                          ("SELECT 1, 2", "2 columns"), ("SELECT count(*) FROM nope", "query error")):
        for op, t in (("mustBe", 0), ("mustNotBe", 5), ("mustBeGreaterThan", -1)):
            r = _one(run(_rules_contract([1, 2], [{"type": "sql", "query": query, op: t}])), "sql")
            assert r.status == "failed" and reason in r.detail, (query, op, r)
    # schema-level rule, identifiers quoted, rule cannot tamper with the data
    schema = {"type": "sql", "query": 'SELECT count(*) FROM {object}', "mustBe": 2}
    assert not failed(run(_rules_contract([1, 2], [], [schema])))
    evil = {"type": "sql", "query": "WITH x AS (DELETE FROM {object} RETURNING *) SELECT count(*) FROM x", "mustBe": 2}
    # duckdb >=2 parses the DML CTE, so it runs and is rolled back; duckdb 1.5 (the only one on py3.10)
    # rejects it at load ("A CTE needs a SELECT"). Both are safe: the data is never changed.
    try:
        rs = run(_rules_contract([1, 2], [], [evil, {"type": "library", "metric": "rowCount", "mustBe": 2}]))
        assert not failed(rs), rs  # the DELETE ran, was rolled back: rowCount still sees both rows
    except ContractError:
        assert duckdb.__version__ < "2", duckdb.__version__
    assert run(load(str(CONTRACTS / "idents_ok.yaml"))) and verdict("sql_property_ok") == "pass"
    assert verdict("sql_multirow_bad") == "fail" and verdict("sql_mustnotbe_nonnumber_bad") == "fail"

def test_missing_values_without_list():
    rule = {"type": "library", "metric": "missingValues", "mustBe": 1}
    assert _one(run(_rules_contract([1, None], [rule])), "missingValues").status == "passed"
    assert _one(run(_rules_contract([1, 2], [rule])), "missingValues").status == "failed"  # got 0, a miss, not an error
    assert "query error" not in _one(run(_rules_contract([1, 2], [rule])), "missingValues").detail

def test_text_rule():
    rs = run(_rules_contract([1], [{"type": "text", "description": "looks plausible"}]))
    r = _one(rs, "text")
    assert (r.status, r.detail) == ("not checked", "text rule"), r
    assert not failed(rs)

def test_severity_warning():
    rule = {"type": "library", "metric": "nullValues", "mustBe": 0, "severity": "warning"}
    r = _one(run(_rules_contract([1, None], [rule])), "nullValues")
    assert r.status == "warning" and r.severity == "warning", r
    assert not failed(run(_rules_contract([1, None], [rule])))
    assert _one(run(_rules_contract([1, 2], [rule])), "nullValues").status == "passed"
    sql = {"type": "sql", "query": "SELECT 'x'", "mustBe": 0, "severity": "warning"}  # even a malformed result
    assert _one(run(_rules_contract([1], [sql])), "sql").status == "warning"
    # an engine error is never downgraded: only a computed threshold miss follows severity (dcc: _evaluate only)
    bad = {"type": "sql", "query": "SELECT count(*) FROM nope", "mustBe": 1, "severity": "warning"}
    r = _one(run(_rules_contract([1], [bad])), "sql")
    assert r.status == "failed" and r.detail.startswith("query error"), r
    gone = {"type": "library", "metric": "nullValues", "mustBe": 0, "severity": "warning"}
    d = base("required_ok")
    d["schema"][0]["properties"] = [{"name": "nope", "logicalType": "integer", "quality": [gone]}]
    assert _one(run(load(write(d))), "nullValues").status == "failed"
    assert verdict("severity_warning_bad") == "pass" and verdict("severity_error_bad") == "fail"

def test_rule_on_missing_column():
    d = base("required_ok")
    d["schema"][0]["properties"] = [{"name": "nope", "logicalType": "integer", "quality": [
        {"type": "library", "metric": "nullValues", "mustBe": 0}]}]
    rs = run(load(write(d)))
    assert {r.detail for r in failed(rs)} == {"column not found", "column not found: nope"}, rs

def _fresh(values, value=2, unit="d", lt="timestamp"):
    f = TMP / f"fresh_{abs(hash(repr((values, lt))))}.parquet"
    typ = {"timestamp": "TIMESTAMP", "date": "DATE"}[lt]
    lits = ", ".join("(NULL)" if v is None else f"({v})" for v in values)
    duckdb.connect().execute(
        f"COPY (SELECT CAST(x AS {typ}) AS ts FROM (VALUES {lits}) t(x)) TO '{f.as_posix()}' (FORMAT parquet)")
    d = base("required_ok")
    d["servers"][0]["path"] = str(f)
    d["schema"][0]["properties"] = [{"name": "ts", "logicalType": lt}]
    d["slaProperties"] = [{"property": "freshness", "value": value, "unit": unit, "element": "data.ts"}]
    return _one(run(load(write(d))), "freshness")

def _fresh_string(text, max_min):
    f = TMP / f"fresh_str_{abs(hash(text))}.csv"
    f.write_text("ts" + chr(10) + text + chr(10), encoding="utf-8")
    d = base("required_ok")
    d["servers"][0].update(format="csv", path=str(f))
    d["schema"][0]["properties"] = [{"name": "ts", "logicalType": "string"}]
    d["slaProperties"] = [{"property": "freshness", "value": max_min, "unit": "min", "element": "data.ts"}]
    return _one(run(load(write(d))), "freshness")

def test_freshness_string_offset():
    # now+2h written at +07 is really now-5h: the offset must count, not be dropped
    t = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None, microsecond=0) + dt.timedelta(hours=2)
    r = _fresh_string(t.strftime("%Y-%m-%d %H:%M:%S") + "+07", 60)
    assert r.status == "failed", r
    t = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None, microsecond=0) - dt.timedelta(minutes=5)
    assert _fresh_string(t.strftime("%Y-%m-%d %H:%M:%S") + "+00", 60).status == "passed"

def test_freshness_exact_limit():
    fixed = dt.datetime(2026, 1, 1, 12, 0, 0)
    old, run_mod._now = run_mod._now, lambda: fixed
    try:
        assert _fresh(["TIMESTAMP '2026-01-01 10:00:00'"], 2, "h").status == "failed"  # age == limit
        assert _fresh(["TIMESTAMP '2026-01-01 10:00:00.000001'"], 2, "h").status == "passed"  # 1 microsecond under
    finally:
        run_mod._now = old

def test_freshness_unrepresentable_timestamp():
    r = _fresh(["TIMESTAMP '294000-01-01'"])
    assert r.status == "failed" and r.detail, r  # DuckDB hands back a str, not a datetime

NOW = "(now() AT TIME ZONE 'UTC')"

def test_freshness():
    assert _fresh([f"{NOW} - INTERVAL 1 DAY"]).status == "passed"
    r = _fresh([f"{NOW} - INTERVAL 3 DAY", f"{NOW} - INTERVAL 5 DAY"])
    assert r.status == "failed" and "newest value" in r.detail and "limit 2 days" in r.detail, r
    assert "UTC" in r.detail
    assert _fresh([None, None]).detail == "no non-null value"
    assert _fresh([None, None]).status == "failed"
    assert _fresh([f"{NOW} + INTERVAL 1 DAY", f"{NOW} - INTERVAL 9 DAY"]).status == "passed"  # future passes
    assert _fresh([f"CAST({NOW} AS DATE)"], lt="date").status == "passed"
    assert _fresh([f"CAST({NOW} AS DATE) - 10"], lt="date").status == "failed"
    # units and the strict boundary
    assert _fresh([f"{NOW} - INTERVAL 30 MINUTE"], 90, "min").status == "passed"
    assert _fresh([f"{NOW} - INTERVAL 30 MINUTE"], 10, "minutes").status == "failed"
    assert _fresh([f"{NOW} - INTERVAL 1 HOUR"], 2, "hours").status == "passed"
    assert _fresh([f"{NOW} - INTERVAL 3 HOUR"], 2, "h").status == "failed"
    assert _fresh([f"{NOW} - INTERVAL 2 HOUR"], 2, "hr").status == "failed"  # age == limit is not "less than"
    assert _fresh([f"{NOW} - INTERVAL 1 HOUR"], 1, "day").status == "passed"

if __name__ == "__main__":
    tests = [f for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    failed_n = 0
    for t in tests:
        try:
            t()
        except Exception as e:  # noqa: BLE001
            failed_n += 1
            print(f"FAIL {t.__name__}: {type(e).__name__}: {e}")
    print(f"{len(tests) - failed_n}/{len(tests)} passed")
    sys.exit(1 if failed_n else 0)
