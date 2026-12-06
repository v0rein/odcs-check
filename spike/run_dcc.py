"""Run every fixture contract through datacontract-cli, record exit code + per-check results.

Run from the repo root with the odcs-check-dcc env's python:
    python spike/run_dcc.py [case ...]        # default: every tests/fixtures/contracts/*.yaml
Writes spike/results.json and prints one table per case.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONTRACTS = ROOT / "tests" / "fixtures" / "contracts"
EXE = Path(sys.executable).parent / "Scripts" / "datacontract.exe"
if not EXE.exists():
    EXE = Path(sys.executable).parent / "datacontract"
# DCC_UTC=1: run through spike/dcc_utc.py so DuckDB's session timezone is UTC (what CI has)
CMD = [sys.executable, str(ROOT / "spike" / "dcc_utc.py")] if os.environ.get("DCC_UTC") else [str(EXE)]
OUT_NAME = os.environ.get("DCC_OUT", "results.json")


def run_one(contract: Path, extra=(), cwd=None) -> dict:
    env = dict(os.environ, NO_COLOR="1", TERM="dumb", COLUMNS="250", PYTHONIOENCODING="utf-8")
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "r.json"
        p = subprocess.run(
            [*CMD, "test", str(contract), "--output", str(out), "--output-format", "json", *extra],
            capture_output=True, text=True, encoding="utf-8", env=env, cwd=cwd or ROOT,
        )
        res = {"exit": p.returncode, "result": None, "checks": [], "stdout": p.stdout[-1500:], "stderr": p.stderr[-800:]}
        if out.exists():
            j = json.loads(out.read_text(encoding="utf-8"))
            res["result"] = j["result"]
            res["checks"] = [
                {"type": c["type"], "result": c["result"], "name": c["name"], "field": c.get("field"), "reason": c.get("reason")}
                for c in j["checks"]
            ]
    return res


def verdict(r: dict) -> str:
    """Reduce a datacontract-cli run to pass / fail / error. It only ever exits 0 or 1 (never 2).

    exit 0 -> pass (warnings included).
    exit 1 -> fail when it says the data is wrong: a failed check, or the file would not convert into the
              declared types (`general` check, reason starts `Conversion Error`).
    exit 1 -> error for everything that is not about the data: lint/pydantic (invalid contract),
              unreadable or missing file, connection error, DuckDB parser error from an odd name.
    """
    if r["exit"] == 0:
        return "pass"
    if r["exit"] == 1:
        if r["result"] == "error":
            return "error"
        for c in r["checks"]:
            if c["result"] in ("failed", "error") and c["type"] == "lint":
                return "error"
            if c["result"] == "failed" and c["type"] == "general" and not (c["reason"] or "").startswith("Conversion Error"):
                return "error"
        if r["result"] == "failed":
            return "fail"
    return "error"

def main() -> None:
    names = sys.argv[1:] or sorted(p.stem for p in CONTRACTS.glob("*.yaml"))
    out_file = ROOT / "spike" / OUT_NAME
    results = json.loads(out_file.read_text(encoding="utf-8")) if sys.argv[1:] and out_file.exists() else {}
    for n in names:
        r = run_one(CONTRACTS / f"{n}.yaml")
        r["verdict"] = verdict(r)
        results[n] = r
        print(f"== {n}: exit={r['exit']} result={r['result']} verdict={r['verdict']}")
        for c in r["checks"]:
            print(f"   {str(c['result']):<8} {str(c['type']):<26} {str(c['field'] or '-'):<10} {(c['reason'] or '')[:110]}")
        if not r["checks"]:
            print("   (no checks) " + r["stdout"].strip().replace("\n", " | ")[-300:])
    out_file.write_text(json.dumps(results, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"\n{len(results)} cases -> spike/{OUT_NAME}")


if __name__ == "__main__":
    main()
