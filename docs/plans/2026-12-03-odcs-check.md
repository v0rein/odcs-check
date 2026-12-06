# odcs-check Implementation Plan

> **For agentic workers:** Implement task-by-task in order; tick each checkbox (`- [ ]`) and commit when its task passes.

**Goal:** Ship `odcs-check`, a two-dependency CLI that checks a local Parquet or CSV file against a subset of ODCS v3 and exits `0/1/2`. Its verdicts must never be looser than `datacontract-cli`'s, and it is dogfooded daily on the harga-pangan and bps-wilayah Releases.

**Architecture:**
- `odcs_check/contract.py` loads and validates a contract against an allowlist and returns a typed `Contract`, or raises `ContractError` listing every problem.
- `odcs_check/run.py` exposes the file to DuckDB as a view named after the schema object and runs one query per check, returning `Result`s.
- `odcs_check/cli.py` prints the results and maps them to an exit code.
- A parity harness runs `odcs-check` and pinned `datacontract-cli` over the same fixtures and dogfood contracts.

**Tech Stack:**
- Python ≥ 3.10 (dev in conda env `odcs-check`, Python 3.12).
- `duckdb`, `PyYAML`.
- GitHub Actions; PyPI Trusted Publishing.
- `datacontract-cli[duckdb,parquet]` in a separate env (`odcs-check-dcc`, Python 3.11) for the spike and parity only. It is never a odcs-check dependency.

**Spec:** `docs/specs/2026-12-03-odcs-check-design.md`

## Global Constraints

- **Runtime dependencies:** exactly `duckdb` and `PyYAML`. Python 3.10+. No other runtime deps.
- **Exit codes:**
  - `0`: pass.
  - `1`: the data broke the contract.
  - `2`: one of the following:
    - the contract is invalid;
    - the contract uses something unsupported;
    - the file can't be read.
- **Allowlist:** every key is either *runs a check* or *describes only*. Any other key exits `2` naming it. Never silently ignore a key.
- **Parity rule:**
  - odcs-check passing data that datacontract-cli fails is always a bug.
  - odcs-check failing data that datacontract-cli passes is allowed only for checks on the README's "stricter than datacontract-cli" list.
- **Data sources:** local files only. `servers[].type: local`, `format: parquet | csv`, path on the server, resolved relative to CWD, overridable with `--path`.
- **Schema objects:** exactly one per contract.
- **Severity:**
  - `error` or absent: the rule fails the run.
  - `warning`: the rule is reported, but the exit code stays `0`.
  - Anything else: exit `2`.
- **Text rules:** `type: text` is printed as `not checked (text rule)` and never affects the exit code.
- **Tests:** plain assert scripts run as `python tests/test_x.py`, ending `N/N passed`. No pytest.
- **Python env:** call `C:\Users\dioni\miniconda3\envs\odcs-check\python.exe` directly, never `conda run`, and set `PYTHONIOENCODING=utf-8`. Vault: `C:\claude\Conventions\Python env via Miniconda.md`.
- **Commits:** NO `Co-Authored-By` trailer, NO "Generated with Claude Code" footer (`C:\claude\Conventions\Commit tanpa trailer AI.md`). `.impeccable/` is always gitignored.
- **Outward-facing steps need user approval first:** creating the public GitHub repo, the first PyPI release, and PyPI Trusted Publisher registration (which the user does manually).
- **Language:** README, code and commits in English.

## Review Focus

1. **An empty file, or a CSV with only a header.**
   - Row count is `0`, every check still runs, nothing crashes.
   - `unit: percent` over 0 rows is `0`, never a ZeroDivisionError.
   - Test in Task 3.
2. **An object or column name that is a SQL keyword or contains a space or quote** (`order`, `kode bps`, `o'brien`).
   - Every check quotes identifiers.
   - The presence check matches the exact name.
   - Test in Task 2.
3. **A file path with spaces, a single quote, or Windows backslashes.**
   - The path is passed to DuckDB as a parameter, never spliced into SQL.
   - Test in Task 2.
4. **A freshness column that is entirely NULL, or holds future timestamps.**
   - All NULL: fails with detail `no non-null value`.
   - A future value counts as fresh.
   - Test in Task 3.
5. **An unanchored `pattern`** (`[0-9]{4}` against `"12345"`).
   - The match semantics (full match or search) are whatever the spike shows datacontract-cli does, pinned by a test.
   - Test in Task 2.

---

### Task 0: Repo scaffold + datacontract-cli spike

The subset in the spec is provisional until this task records what pinned datacontract-cli actually does.

**Files:**
- Create: `pyproject.toml`, `odcs_check/__init__.py` (`__version__ = "0.1.0"`), `.gitignore`, `LICENSE` (MIT), `environment.yml`
- Create: `tests/fixtures/make.py`, `tests/fixtures/contracts/*.yaml`, `spike/run_dcc.py`
- Create: `docs/spike-datacontract-cli.md`
- Modify: `docs/specs/2026-12-03-odcs-check-design.md`, only the "supported subset" section, to match the findings

**Interfaces:**
- Produces:
  - `tests/fixtures/make.py: build(out: Path = FIX_BUILD) -> Path`. It writes every fixture data file into `tests/fixtures/build/` (gitignored) using DuckDB `COPY`. It is deterministic and idempotent.
  - Fixture contracts: `tests/fixtures/contracts/<case>.yaml`, where `<case>` is `<check>_ok` or `<check>_bad`. Each contract's server `path` is `tests/fixtures/build/<case>.<ext>`.
  - `tests/fixtures/expected.json`: `{"<case>": {"odcs-check": "pass"|"fail"|"error", "dcc": "pass"|"fail"|"error"}}`.

- [ ] **Step 1: Scaffold the repo.**
  - Run `git init`.
  - `.gitignore`: `__pycache__/`, `*.egg-info/`, `dist/`, `build/`, `tests/fixtures/build/`, `data/`, `.impeccable/`.
  - `pyproject.toml`:
    - build backend `setuptools`, name `odcs-check`, `requires-python = ">=3.10"`;
    - dependencies `["duckdb>=1.1", "PyYAML>=6"]`;
    - script `odcs-check = "odcs_check.cli:main"`;
    - license MIT.
  - `environment.yml`: conda-forge, `python=3.12`, `python-duckdb`, `pyyaml`.

- [ ] **Step 2: Create both envs.**
  - `conda env create -f environment.yml`.
  - Separately: `conda create -n odcs-check-dcc python=3.11`, then `<env>\python.exe -m pip install "datacontract-cli[duckdb,parquet]"`. Record the exact installed version.
  - Expected: `<odcs-check-dcc>\Scripts\datacontract.exe --version` prints a version.

- [ ] **Step 3: Write fixtures.**
  - One `_ok`/`_bad` pair per check in the spec's subset:
    - presence; each `logicalType`; `physicalType`; `required`; `unique`; composite `primaryKey`; `enum`;
    - each `logicalTypeOptions` key; each library metric in rows and in percent; each of the 8 operators;
    - `sql` with `{object}`/`{property}`; `text`; freshness (`slaProperties`);
    - `severity: warning`; CSV input.
  - Plus the Review Focus inputs: empty file, header-only CSV, keyword/space/quote identifiers, path with a space and a quote, all-NULL freshness column, future timestamp, anchored and unanchored `pattern`.
  - Each `_bad` breaks exactly one rule.

- [ ] **Step 4: Write `spike/run_dcc.py` and run every fixture through datacontract-cli.**
  - The script runs `datacontract test <contract>` per case and records the exit code plus the per-check result lines.
  - Run: `<odcs-check-dcc>\python.exe spike/run_dcc.py`.
  - Expected: a table printed for every case.

- [ ] **Step 5: Write `docs/spike-datacontract-cli.md`.** Record for each check:
  - **accepted / rejected as syntax.** Rejected checks leave the subset, so odcs-check exits `2` on them.
  - **runs / ignored.** Ignored checks go on the stricter list.
  - The exact semantics, at least:
    - `duplicateValues`: does it count extra rows or all rows in a duplicate group?
    - `percent`: what is the denominator, and do NULLs count?
    - freshness: compared to UTC now? which units are accepted (`d`, `h`, ...)?
    - `pattern`: full match or search?
    - how CSV columns are typed;
    - case sensitivity of column names;
    - its exit codes for an invalid contract and an unreadable file.
  - Fill `tests/fixtures/expected.json`.
  - Then edit the spec's subset section to match.

- [ ] **Step 6: Commit.**
  ```bash
  git add -A && git commit -m "chore: scaffold, fixtures, datacontract-cli spike findings"
  ```

**Gate:** show the user the spike doc's stricter list and any dropped checks before Task 1. Dropping a check changes what ships.

---

### Task 1: Contract loader with allowlist

**Files:**
- Create: `odcs_check/contract.py`
- Test: `tests/test_contract.py`

**Interfaces:**
- Consumes: fixture contracts from Task 0.
- Produces (all frozen dataclasses):
  ```python
  class ContractError(Exception): problems: list[str]      # every problem, not just the first
  Server(name: str, format: str, path: str)                # format in {"parquet", "csv"}
  Rule(id: str | None, kind: str, metric: str | None, args: dict, op: str | None,
       threshold: float | int | list | None, unit: str, severity: str,
       query: str | None, description: str | None, property: str | None)
       # kind in {"library", "sql", "text"}; unit in {"rows", "percent"}; property None = schema level
  Property(name: str, logical_type: str | None, physical_type: str | None, required: bool,
           unique: bool, pk_position: int | None, enum: list | None, options: dict, quality: list[Rule])
  Freshness(column: str, max_age: datetime.timedelta)
  Contract(id: str, version: str, object_name: str, server: Server, properties: list[Property],
           quality: list[Rule], freshness: Freshness | None)
  def load(path: str, server: str | None = None) -> Contract
  ```

- [ ] **Step 1: Write failing tests in `tests/test_contract.py`.**
  - `test_load_ok`: the `required_ok` fixture loads. `c.object_name`, `c.server.format == "parquet"`, and `c.properties[0].required is True`.
  - `test_unknown_key_exits_2`: a contract with `requird: true` raises `ContractError`, and some entry of `.problems` contains `requird`.
  - `test_all_problems_reported`: a contract with 3 distinct problems gives `len(e.problems) == 3`.
  - `test_unsupported_check_named`: each of the following raises `ContractError` whose message names the key and contains `datacontract-cli`:
    - `logicalType: array`;
    - `logicalTypeOptions: {format: email}`;
    - `type: custom`;
    - `servers[0].type: s3`;
    - two schema objects;
    - `severity: critical`;
    - an SLA property other than `freshness`.
  - `test_describe_only_ignored`: `description`, `tags`, `team`, `support`, `customProperties`, `dimension` and `examples` load without error.
  - `test_required_top_level`: a missing `apiVersion`, `kind`, `id` or `version` is a problem. So are `apiVersion: v2.2.0` and `kind: Other`.
  - `test_server_pick`:
    - one server is picked automatically;
    - with two servers and `server=None`, `ContractError` mentions `--server`;
    - `server="csv"` picks that one;
    - an unknown name is an error.
  - `test_metric_implies_library`: a rule with `metric` and no `type` has `kind == "library"`.
  - `test_freshness_units`: the units accepted are exactly those the spike recorded. `max_age` is a correct `timedelta`, and any other unit is a problem.

- [ ] **Step 2: Run the tests.**
  Run: `python tests/test_contract.py`. Expected: FAIL, import error.

- [ ] **Step 3: Implement `load` in `odcs_check/contract.py`.**
  - Use `yaml.safe_load`.
  - Two explicit module-level frozensets per level (top, server, object, property, rule, sla): `CHECK_KEYS` and `DESCRIBE_KEYS`.
  - Walk the tree, collect every problem, and raise once at the end.
  - Every unsupported-check message ends with `"(not supported by odcs-check; use datacontract-cli)"`.

- [ ] **Step 4: Run the tests.**
  Expected: `N/N passed`.

- [ ] **Step 5: Commit.**
  `feat: contract loader with allowlist validation`

---

### Task 2: Schema and property checks

**Files:**
- Create: `odcs_check/run.py`
- Test: `tests/test_run.py`

**Interfaces:**
- Consumes: `Contract`, `Property` and `Rule` from Task 1, plus `make.build()`.
- Produces:
  ```python
  class DataError(Exception): ...            # file missing/unreadable -> CLI exit 2
  Result(status: str, check: str, column: str | None, detail: str, severity: str = "error")
       # status in {"passed", "failed", "warning", "not checked"}
  def run(c: Contract, path: str | None = None) -> list[Result]   # path overrides c.server.path
  def compare(value: float, op: str, threshold) -> bool           # all 8 ODCS operators
  ```

- [ ] **Step 1: Write failing tests in `tests/test_run.py`.**
  - `test_each_check_ok_and_bad`: for every property-check case in `expected.json`, `_ok` gives no `failed` result and `_bad` gives at least one `failed` result whose `column` is the broken column.
  - `test_missing_column`: a contract column that is absent from the file gives one `failed` result with detail `column not found`. The other checks on that column are skipped, not crashed.
  - `test_integer_accepts_widths`: `logicalType: integer` passes on TINYINT, SMALLINT, INTEGER, BIGINT and HUGEINT columns.
  - `test_composite_pk`:
    - `(a,b)` unique per row passes even when `a` alone repeats;
    - a duplicate `(a,b)` fails;
    - a NULL in `b` fails.
  - `test_identifiers_quoted` (Review Focus 2): object `order`, columns `kode bps` and `o'brien`. Every check runs, with no SQL error.
  - `test_path_parameterised` (Review Focus 3): the file lives in a directory named `it's a dir`. Both `run(c)` and `run(c, path=...)` work.
  - `test_pattern_semantics` (Review Focus 5): `[0-9]{4}` on `"12345"` gives whatever the spike recorded, and `^[0-9]{4}$` fails.
  - `test_missing_file`: a nonexistent path raises `DataError`.
  - `test_compare`: each of the 8 operators is checked at its boundary. `mustBeBetween: [0, 100]` is inclusive at both ends if the spike says so, exclusive otherwise.

- [ ] **Step 2: Run the tests.**
  Expected: FAIL.

- [ ] **Step 3: Implement `run` with the property checks.**
  - Open `duckdb.connect()` in memory.
  - Build the relation with `con.read_parquet(path)` or `con.read_csv(path)`. CSV options follow the spike's findings.
  - Register it with `.create_view(object_name)`, so the path is never spliced into SQL.
  - Get column types from `DESCRIBE`.
  - Quote identifiers with `'"' + name.replace('"', '""') + '"'`.
  - Run one aggregate query per check.
  - Map logical types to DuckDB type families in a single dict.

- [ ] **Step 4: Run the tests.**
  Expected: `N/N passed`.

- [ ] **Step 5: Commit.**
  `feat: schema and property checks on DuckDB`

---

### Task 3: Quality rules and freshness

**Files:**
- Modify: `odcs_check/run.py`
- Test: `tests/test_run.py` (add tests)

**Interfaces:**
- Consumes: `run`, `compare` and `Result` from Task 2.
- Produces: no new names. `run` now also evaluates `c.quality`, every `Property.quality`, and `c.freshness`.

- [ ] **Step 1: Write failing tests.**
  - `test_library_metrics`: `nullValues`, `missingValues` (with `arguments.missingValues`), `invalidValues` (`validValues` and `pattern`), `duplicateValues` (property level, and schema level with `arguments.properties`) and `rowCount` each pass on `_ok` and fail on `_bad`. Duplicate counting follows the spike.
  - `test_percent_unit`: 1 NULL in 4 rows is `25.0` percent, with the denominator the spike recorded.
  - `test_empty_inputs` (Review Focus 1): an empty Parquet file and a header-only CSV give `rowCount == 0` and percent metrics of `0`, with no exception. `rowCount mustBeGreaterThan: 0` fails.
  - `test_sql_rule`: `SELECT count(*) FROM {object} WHERE {property} < 0` with `mustBe: 0` passes on `_ok` and fails on `_bad`. A query that returns zero rows or a non-number gives `failed` with that reason.
  - `test_text_rule`: the rule gives `status == "not checked"` and detail `text rule`.
  - `test_severity_warning`: a broken rule with `severity: warning` gives `status == "warning"`, never `failed`.
  - `test_freshness` (Review Focus 4):
    - newest value 1 day ago with `max_age` 2 days passes;
    - 3 days ago fails, and the detail names the newest value and the limit;
    - an all-NULL column fails with `no non-null value`;
    - a future timestamp passes;
    - a DATE column works as well as a TIMESTAMP column.

- [ ] **Step 2: Run the tests.**
  Expected: the new tests FAIL.

- [ ] **Step 3: Implement the quality rules and freshness in `run.py`.**
  - One function per metric, each returning a number. All of them go through `compare`.
  - For SQL rules, substitute `{object}` and `{property}` with quoted identifiers.
  - Compare freshness against `datetime.now(timezone.utc)`.

- [ ] **Step 4: Run all suites.**
  Expected: `test_contract` and `test_run` both `N/N passed`.

- [ ] **Step 5: Commit.**
  `feat: ODCS library, sql, text rules and freshness`

---

### Task 4: CLI

**Files:**
- Create: `odcs_check/cli.py`, `odcs_check/__main__.py` (`raise SystemExit(main())`)
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: `load`, `ContractError`, `run`, `DataError` and `Result`.
- Produces: `main(argv: list[str] | None = None) -> int`.
  - Command: `odcs-check test CONTRACT [--server NAME] [--path FILE]`.
  - `odcs-check --version` prints `__version__`.

- [ ] **Step 1: Write failing tests in `tests/test_cli.py`.**
  - Call `main([...])` and capture stdout.
  - `test_exit_codes`:
    - `0` on `required_ok`;
    - `1` on `required_bad`;
    - `2` on a contract with `requird`;
    - `2` on a missing data file;
    - `0` when only a `severity: warning` rule fails.
  - `test_output_lines`:
    - one line per result, as `<status>  <check>  <column or ->  <detail>`;
    - the last line is `odcs-check: N checks, P passed, F failed, W warnings — contract valid|invalid`.
  - `test_contract_errors_listed`: exit `2`; stdout lists every problem and reads no data. Make the data path nonexistent and confirm no `DataError` is reported.
  - `test_path_override`: `--path` pointing at a copy of the file passes.
  - `test_server_flag`: a two-server contract without `--server` exits `2`; with `--server csv` it exits `0`.

- [ ] **Step 2: Run the tests.**
  Expected: FAIL.

- [ ] **Step 3: Implement `main`.**
  - Use `argparse`.
  - Exit codes:
    - `ContractError`: exit `2`, after printing every problem.
    - `DataError`: exit `2`.
    - Any `failed` result: exit `1`.
    - Otherwise: exit `0`.
  - Force stdout to UTF-8 with `sys.stdout.reconfigure(encoding="utf-8")` when supported.

- [ ] **Step 4: Run all suites. Then `pip install -e .` and run `odcs-check test tests/fixtures/contracts/required_ok.yaml`.**
  Expected: all suites `N/N passed`, and the command exits `0`.

- [ ] **Step 5: Commit.**
  `feat: odcs-check test CLI with 0/1/2 exit codes`

---

### Task 5: Dogfood contracts

**Files:**
- Create: `contracts/harga-pangan/{price,spread,dim_commodity,dim_region,price_revision,run_log}.yaml`
- Create: `contracts/bps-wilayah/{bridge,run_log}.yaml`. `bridge.yaml` has two servers, `parquet` and `csv`.
- Create: `scripts/fetch-releases.sh`. It downloads both `data` Releases into `data/<repo>/` with `gh release download`.

**Interfaces:**
- Consumes: the `odcs-check` CLI.
- Produces: contracts whose server `path` is `data/<repo>/<asset>`, so `scripts/fetch-releases.sh && odcs-check test contracts/...` works from the repo root.

- [ ] **Step 1: Read the real schemas.**
  - Download the files and run `DESCRIBE` plus basic profiling (row counts, NULL counts, key uniqueness, max date) in DuckDB for every asset.
  - Read each dataset's documented invariants:
    - `D:\Portofolio\bps-wilayah\README.md`: schema, PK `(level, kode_bps)`, `kode_kmd` NULL allowed, lengths per level;
    - the harga-pangan README and spec.

- [ ] **Step 2: Write the contracts.**
  - Encode the documented invariants: types, required columns, primary keys, enums such as `level` and `tier`, code-length patterns, and row-count floors.
  - Freshness:
    - harga-pangan `price`: newest `date` within **4 days**, which covers a weekend plus one missed weekday run;
    - bps-wilayah `bridge`: `last_seen` within **400 days**, since the source changes about yearly.
  - Every threshold carries a YAML comment giving its reason.

- [ ] **Step 3: Run every contract.**
  Run `odcs-check test` on each contract, and on both servers of `bridge.yaml`.
  Expected: exit `0` everywhere.
  - Any failure is a finding (spec, "dogfood rule"). Investigate it against the dataset repo.
  - Loosen a rule only if the data is right and the rule is wrong, with a YAML comment giving the reason.
  - Report real data defects to the user. Do not loosen the rule to hide them.

- [ ] **Step 4: Run every dogfood contract through datacontract-cli too.**
  Run `<odcs-check-dcc>\Scripts\datacontract.exe test <contract> [--server csv]`.
  Expected: the contract is accepted (not a syntax error) and passes, the portability claim.

- [ ] **Step 5: Commit.**
  `feat: dogfood contracts for harga-pangan and bps-wilayah`

---

### Task 6: Parity harness + CI

**Files:**
- Create: `tests/parity.py`, `.github/workflows/ci.yml`

**Interfaces:**
- Consumes: `expected.json`, fixture contracts, dogfood contracts, and the `datacontract` executable path from env `DATACONTRACT` (default `datacontract`).
- Produces: `python tests/parity.py [--dogfood]`. It exits non-zero on any disagreement that is not allowed.

- [ ] **Step 1: Write `tests/parity.py`.**
  - For each fixture case, run both tools and reduce each to `pass` / `fail` / `error` (from the exit code; the error code comes from the spike).
  - It fails when any of these holds:
    - odcs-check gives `pass` where dcc gives `fail`, which is always a bug;
    - either tool disagrees with `expected.json`;
    - odcs-check gives `fail` where dcc gives `pass` and the case's check is not in `STRICTER`.
  - `STRICTER` is one module-level dict `{check_name: reason}` built from the spike doc.
  - `--dogfood` also runs every `contracts/**.yaml` through both tools and requires both to `pass`.
  - Print one line per case and a summary.

- [ ] **Step 2: Run it locally.**
  Run: `DATACONTRACT=<odcs-check-dcc>/Scripts/datacontract.exe python tests/parity.py --dogfood`.
  Expected: `parity: N cases, 0 disagreements`.

- [ ] **Step 3: Write `ci.yml`.** Trigger: push and PR.
  - Job `test`: matrix Python `3.10` and `3.13`; `pip install -e .`; run all 3 test scripts.
  - Job `parity`: Python 3.11; pip install the pinned `datacontract-cli[duckdb,parquet]==<version from Task 0>` and `-e .`; run `scripts/fetch-releases.sh` with `GH_TOKEN: ${{ github.token }}`; run `python tests/parity.py --dogfood`.
  - Permissions `contents: read`, `persist-credentials: false`.
  - Use current major versions of `actions/checkout` and `actions/setup-python` (not the Node-20 ones flagged deprecated in bps-wilayah).

- [ ] **Step 4: Commit.**
  `ci: tests on 3.10/3.13 and datacontract-cli parity`

---

### Task 7: Dogfood workflow, publish workflow, README

**Files:**
- Create: `.github/workflows/dogfood.yml`, `.github/workflows/publish.yml`, `README.md`

**Interfaces:**
- Consumes: `scripts/fetch-releases.sh`, the contracts, and the CLI.

- [ ] **Step 1: Write `dogfood.yml`.**
  - Trigger: cron `0 6 * * *` plus `workflow_dispatch`.
  - Install `-e .`, fetch both Releases, and run `odcs-check test` on every contract (both `bridge` servers included).
  - Fail the job if any contract exits non-zero. The README badge shows this workflow's status.

- [ ] **Step 2: Write `publish.yml`.**
  - Trigger: push of tag `v*`.
  - Build with `python -m build`.
  - Publish with `pypa/gh-action-pypi-publish` in environment `pypi` with `permissions: id-token: write`. No token secret.
  - Add a step that fails the run if the tag is not `v` + `odcs_check.__version__`.

- [ ] **Step 3: Write `README.md`.**
  - Open with the honest pitch from the spec: what odcs-check is, that `datacontract-cli`, Soda Core, GX and Pandera exist, and when to use them instead.
  - Then:
    - install: `pip install odcs-check`;
    - a 20-line contract example plus `odcs-check test`, with its output;
    - exit codes;
    - the exact supported subset as a table: check, ODCS key, notes;
    - the "stricter than datacontract-cli" list with reasons (from `STRICTER`);
    - "what's rejected and why";
    - the dogfood section with both badges and links to the two datasets;
    - development commands;
    - license.
  - Write it in plain language, in the style of the bps-wilayah README.

- [ ] **Step 4: Verify locally.**
  - `python -m build && twine check dist/*`: expected `PASSED`.
  - Install the wheel in a fresh venv and run `odcs-check --version`.
  - Run `pip show odcs-check` in that venv: expected `Requires: duckdb, PyYAML` and nothing else.

- [ ] **Step 5: Commit.**
  `docs: README; ci: daily dogfood and PyPI trusted publishing`

- [ ] **Step 6: Outward steps, each only after explicit user approval.**
  1. `gh repo create v0rein/odcs-check --public --source . --push`.
  2. Confirm CI and dogfood are green on GitHub.
  3. The user registers the Trusted Publisher on pypi.org (repo `v0rein/odcs-check`, workflow `publish.yml`, environment `pypi`).
  4. Tag `v0.1.0` and push.
  5. Confirm `pip install odcs-check` from PyPI works in a fresh venv.
