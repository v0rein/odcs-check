"""odcs-check test CONTRACT: exit 0 pass, 1 data broke the contract, 2 could not run the check."""
import argparse
import sys

from . import __version__
from .contract import ContractError, load
from .run import DataError, run


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="odcs-check", description="Check a Parquet or CSV file against an ODCS v3 contract.")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("test", help="run the contract's checks against its data file")
    t.add_argument("contract")
    t.add_argument("--server", help="server name, required when the contract has more than one")
    t.add_argument("--path", help="data file to check instead of the server's path")
    return ap


def _line(*parts: str) -> str:
    return "  ".join(" ".join(p.split()) for p in parts).rstrip()


def _test(args) -> int:
    try:
        c = load(args.contract, args.server)
    except ContractError as e:
        for p in e.problems:
            print(_line("contract error", p))
        print(f"odcs-check: {len(e.problems)} contract problem(s) — contract invalid")
        return 2
    try:
        results = run(c, args.path)
    except DataError as e:
        print(_line("data error", str(e)))
        print("odcs-check: data not readable — contract not checked")
        return 2
    for r in results:
        print(_line(r.status, r.check, r.column or "-", r.detail))
    n = lambda s: sum(r.status == s for r in results)  # noqa: E731
    skipped = f", {n('not checked')} not checked" if n("not checked") else ""
    ok = n("failed") == 0
    print(f"odcs-check: {len(results)} checks, {n('passed')} passed, {n('failed')} failed, "
          f"{n('warning')} warnings{skipped} — contract {'valid' if ok else 'invalid'}")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = _parser().parse_args(argv)  # bad usage: argparse exits 2 itself
    try:
        return _test(args)
    except Exception as e:  # noqa: BLE001 - exit 1 means "data broke the contract", never a bug
        print(f"odcs-check: internal error: {type(e).__name__}: {e}", file=sys.stderr)
        return 2
