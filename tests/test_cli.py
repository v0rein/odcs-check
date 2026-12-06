"""Plain assert script: python tests/test_cli.py"""
import contextlib
import io
import os
import shutil
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests" / "fixtures"))
import make  # noqa: E402
from odcs_check import __version__, cli  # noqa: E402

CONTRACTS = ROOT / "tests" / "fixtures" / "contracts"
TMP = Path(tempfile.mkdtemp())
make.build()
os.chdir(ROOT)

def cmd(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = cli.main(list(argv))
        except SystemExit as e:  # argparse usage errors and --version
            code = e.code
    return code, out.getvalue(), err.getvalue()

def fx(name):
    return str(CONTRACTS / f"{name}.yaml")

def doc(name="required_ok"):
    return yaml.safe_load((CONTRACTS / f"{name}.yaml").read_text(encoding="utf-8"))

def write(d, name="c.yaml"):
    p = TMP / name
    p.write_text(yaml.safe_dump(d, sort_keys=False), encoding="utf-8")
    return str(p)

def test_exit_codes():
    assert cmd("test", fx("required_ok"))[0] == 0
    assert cmd("test", fx("required_bad"))[0] == 1
    d = doc()
    d["schema"][0]["properties"][0]["requird"] = True
    assert cmd("test", write(d))[0] == 2
    d = doc()
    d["servers"][0]["path"] = str(TMP / "nope.parquet")
    assert cmd("test", write(d))[0] == 2
    assert cmd("test", fx("required_ok"), "--path", str(TMP / "nope.parquet"))[0] == 2
    code, out, _ = cmd("test", fx("severity_warning_bad"))
    assert code == 0 and any(ln.startswith("warning  ") for ln in out.splitlines()), out

def test_output_lines():
    code, out, _ = cmd("test", fx("required_bad"))
    lines = out.splitlines()
    assert code == 1 and len(lines) >= 2
    for ln in lines[:-1]:
        parts = ln.split("  ", 3)
        assert parts[0] in ("passed", "failed", "warning", "not checked"), ln
        assert len(parts) >= 3 and parts[2], ln
    assert any(ln.startswith("failed  ") for ln in lines)
    n = len(lines) - 1
    f = sum(ln.startswith("failed  ") for ln in lines[:-1])
    assert lines[-1] == (f"odcs-check: {n} checks, {n - f} passed, {f} failed, 0 warnings — contract invalid"), lines[-1]
    code, out, _ = cmd("test", fx("required_ok"))
    assert code == 0 and out.splitlines()[-1].endswith("0 failed, 0 warnings — contract valid"), out

def test_column_dash_and_warning_count():
    code, out, _ = cmd("test", fx("severity_warning_bad"))
    assert out.splitlines()[-1].endswith("1 warnings — contract valid"), out
    code, out, _ = cmd("test", fx("dupvalues_schema_bad"))  # schema-level rule: no column
    assert code == 1 and any(ln.startswith("failed  ") and "  -  " in ln for ln in out.splitlines()), out

def test_contract_errors_listed():
    d = doc()
    d["servers"][0]["path"] = str(TMP / "nope.parquet")
    d["servers"][0]["type"] = "postgres"
    d["schema"][0]["properties"][0]["requird"] = True
    code, out, _ = cmd("test", write(d))
    assert code == 2
    assert "postgres" in out and "requird" in out, out
    assert "data error" not in out and "nope.parquet" not in out.replace("path", ""), out
    assert out.splitlines()[-1].endswith("contract invalid")

def test_path_override():
    d = doc("csv_ok")
    d["servers"][0]["path"] = str(TMP / "nope.csv")
    p = write(d)
    assert cmd("test", p)[0] == 2
    copy = TMP / "copy.csv"
    shutil.copy(ROOT / "tests" / "fixtures" / "build" / "csv_ok.csv", copy)
    assert cmd("test", p, "--path", str(copy))[0] == 0

def test_server_flag():
    d = doc("csv_ok")
    s = d["servers"][0]
    d["servers"] = [dict(s, server="csv"), dict(s, server="other")]
    p = write(d, "two.yaml")
    assert cmd("test", p)[0] == 2
    assert cmd("test", p, "--server", "csv")[0] == 0
    assert cmd("test", p, "--server", "nope")[0] == 2

def test_unexpected_exception_exits_2():
    orig = cli.run
    cli.run = lambda *a, **k: 1 / 0
    try:
        code, out, err = cmd("test", fx("required_ok"))
    finally:
        cli.run = orig
    assert code == 2 and "internal error: ZeroDivisionError" in err and len(err.splitlines()) == 1, err

def test_usage_and_version():
    assert cmd()[0] == 2
    assert cmd("test")[0] == 2
    code, out, _ = cmd("--version")
    assert code == 0 and out.strip() == __version__, out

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
