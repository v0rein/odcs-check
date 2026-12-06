"""Launch `datacontract` with every DuckDB connection pinned to TimeZone=UTC (CI runners are UTC).

dcc loads naive Parquet timestamps into TIMESTAMPTZ using the *session* timezone, so on a
non-UTC machine freshness/timestamp results shift. Usage: python dcc_utc.py test <contract> ...
"""
import sys

import duckdb

_orig = duckdb.connect

def _connect(*a, **k):
    con = _orig(*a, **k)
    con.execute("SET TimeZone='UTC'")
    return con

duckdb.connect = _connect
from datacontract.cli import app  # noqa: E402

sys.argv[0] = "datacontract"
app()
