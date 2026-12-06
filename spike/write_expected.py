"""Write tests/fixtures/expected.json from gen_contracts.INTENT (odcs-check) and spike/results.json (dcc, observed).

    python spike/write_expected.py     (odcs-check env)
Fails if a fixture contract has no observed dcc result, or the other way round.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "spike"))
sys.path.insert(0, str(ROOT / "tests" / "fixtures"))
import gen_contracts  # noqa: E402
import run_dcc  # noqa: E402

results = json.loads((ROOT / "spike" / "results.json").read_text(encoding="utf-8"))
cases = sorted(p.stem for p in (ROOT / "tests" / "fixtures" / "contracts").glob("*.yaml"))
missing = sorted(set(cases) ^ set(results)) + sorted(set(cases) ^ set(gen_contracts.INTENT))
if missing:
    raise SystemExit(f"case sets differ (contracts / results / INTENT): {missing}")
expected = {n: {"odcs-check": gen_contracts.INTENT[n], "dcc": run_dcc.verdict(results[n])} for n in cases}
(ROOT / "tests" / "fixtures" / "expected.json").write_text(json.dumps(expected, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
print(f"{len(expected)} cases -> tests/fixtures/expected.json", file=sys.stderr)
