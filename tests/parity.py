"""Run odcs-check and datacontract-cli on every fixture and compare. Exit 1 on any disagreement.

    DATACONTRACT=<path to datacontract> python tests/parity.py [--dogfood]

Each fixture contract in tests/fixtures/expected.json is reduced, per tool, to pass / fail / error.
A disagreement is any of:
  - odcs-check passes where dcc fails (always a bug);
  - either tool's verdict differs from expected.json;
  - odcs-check fails where dcc passes, and a failed check is not in STRICTER.
--dogfood also runs every contracts/**.yaml (every server) through both tools; both must pass.
dcc runs through spike/dcc_utc.py (DuckDB session timezone pinned to UTC), in the env that owns DATACONTRACT.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "spike"), str(ROOT / "tests" / "fixtures")]
import make  # noqa: E402
import run_dcc  # noqa: E402

# Checks where odcs-check is deliberately stricter than datacontract-cli (docs/spike-datacontract-cli.md, section 1).
STRICTER = {
    "logicalType": "S1: the column's logicalType must match the file's own column type; dcc only casts",
    "column present": "S2: column names match case-sensitively; dcc matches loosely, loads zero rows and passes vacuously",
    "sql": "S3/S4: a sql rule must return exactly one row and one number; dcc takes the first cell and compares anything",
}

def _dcc_python() -> str:
    exe = shutil.which(os.environ.get("DATACONTRACT", "datacontract"))
    if exe:
        here = Path(exe).resolve().parent
        for d in (here, here.parent):
            for name in ("python.exe", "python"):
                if (d / name).is_file():
                    return str(d / name)
    return sys.executable

run_dcc.CMD = [_dcc_python(), str(ROOT / "spike" / "dcc_utc.py")]

def odcs(contract: Path, server: str | None = None) -> tuple[str, list[str]]:
    cmd = [sys.executable, "-m", "odcs_check", "test", str(contract)] + (["--server", server] if server else [])
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=ROOT,
                       env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    failed = [ln.split("  ")[1] for ln in p.stdout.splitlines() if ln.startswith("failed  ")]
    return {0: "pass", 1: "fail"}.get(p.returncode, "error"), failed

def dcc(contract: Path, server: str | None = None) -> str:
    return run_dcc.verdict(run_dcc.run_one(contract, ["--server", server] if server else ()))

def fixture_case(item):
    name, exp = item
    contract = ROOT / "tests" / "fixtures" / "contracts" / f"{name}.yaml"
    o, failed = odcs(contract)
    d = dcc(contract)
    bad, note = [], ""
    if o == "pass" and d == "fail":
        bad.append("odcs-check passes where dcc fails")
    if o != exp["odcs-check"] or d != exp["dcc"]:
        bad.append(f"expected odcs-check={exp['odcs-check']} dcc={exp['dcc']}")
    if o == "fail" and d == "pass":
        loose = [c for c in failed if c not in STRICTER]
        if loose:
            bad.append(f"odcs-check fails where dcc passes on non-STRICTER check {loose}")
        else:
            note = "allowed: stricter (" + ", ".join(sorted(set(failed))) + ")"
    if d == "error" and o == "pass" and not bad:
        note = "allowed: dcc cannot run this file (quote in name/path), no verdict"
    return name, o, d, bad, note

def dogfood_cases():
    for f in sorted((ROOT / "contracts").rglob("*.yaml")):
        servers = [s["server"] for s in yaml.safe_load(f.read_text(encoding="utf-8")).get("servers", [])]
        for s in servers if len(servers) > 1 else [None]:
            yield f, s

def dogfood_case(item):
    f, s = item
    label = f"{f.relative_to(ROOT).as_posix()}" + (f" --server {s}" if s else "")
    (o, _), d = odcs(f, s), dcc(f, s)
    return label, o, d, [] if o == d == "pass" else ["dogfood must pass in both tools"], ""

def main() -> int:
    t0 = time.time()
    make.build()  # freshness fixtures are written relative to now
    expected = json.loads((ROOT / "tests" / "fixtures" / "expected.json").read_text(encoding="utf-8"))
    on_disk = {p.stem for p in (ROOT / "tests" / "fixtures" / "contracts").glob("*.yaml")}
    problems = [f"contract and expected.json differ: {sorted(on_disk ^ set(expected))}"] if on_disk != set(expected) else []
    jobs = [(fixture_case, i) for i in sorted(expected.items())]
    if "--dogfood" in sys.argv[1:]:
        jobs += [(dogfood_case, i) for i in dogfood_cases()]
    n_bad = len(problems)
    for p in problems:
        print("DISAGREE", p)
    with ThreadPoolExecutor(max_workers=min(4, os.cpu_count() or 1)) as ex:
        for name, o, d, bad, note in ex.map(lambda j: j[0](j[1]), jobs):
            n_bad += bool(bad)
            print(f"{'DISAGREE' if bad else 'ok      '} {name}: odcs-check={o} dcc={d} {'; '.join(bad) or note}".rstrip(), flush=True)
    print(f"parity: {len(jobs)} cases, {n_bad} disagreements ({time.time() - t0:.0f}s)")
    return 1 if n_bad else 0

if __name__ == "__main__":
    sys.exit(main())
