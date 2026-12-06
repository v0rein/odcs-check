# odcs-check — design

Date: 2026-12-03. Status: draft, awaiting approval.

## Intent

A small command-line tool that checks a Parquet or CSV file against a data contract and fails CI when the data breaks it. The contract format is a **subset of the Open Data Contract Standard (ODCS v3)**, the format `datacontract-cli` uses, so every contract written for odcs-check also runs unchanged in `datacontract-cli`.

Portfolio project #3. harga-pangan and bps-wilayah are public datasets; this one is a tool, and it shows what those two don't: a published Python package, a CLI with a stable exit-code contract, and CI that checks data from the consumer's side.

The honest pitch, which the README leads with: mature tools already do this (`datacontract-cli`, Soda Core v4, Great Expectations, Pandera). odcs-check is the light entry point: two dependencies, one command, local files only. When you outgrow it, the same contract runs in `datacontract-cli`.

## Why it's worth building despite prior art

- `datacontract-cli` covers 30+ data sources, pulls in ibis plus one extra per source, and documents the full ODCS. For "check this Parquet file in CI" that is a lot of tool.
- odcs-check's claim is narrow and provable: **same contract, same verdict, far less install.** The parity is checked in CI (below), not just asserted.
- It runs every day against two real public datasets (harga-pangan, bps-wilayah), so it is used for real, not just shown.

## Goals

1. `pip install odcs-check` installs exactly two runtime dependencies: `duckdb` and `PyYAML`. (stdlib has no YAML parser, and ODCS is YAML.)
2. `odcs-check test contract.yaml` checks the file named in the contract and exits `0` pass, `1` the data broke the contract, `2` the contract is invalid or uses something odcs-check doesn't support, or the file can't be read.
3. **Parity:** for every fixture contract and for every dogfood contract, odcs-check and pinned `datacontract-cli[duckdb]` agree on pass/fail, on both clean and deliberately broken data. Enforced by a CI job. **Exception, decided by the user:** where datacontract-cli does not run a check that odcs-check supports (or runs it differently from the ODCS text), odcs-check still checks it. Each such check is listed in the README as "stricter than datacontract-cli" and excluded from parity on its broken-data fixture only. So the claim is: every odcs-check contract is accepted by datacontract-cli unchanged; odcs-check's verdict is equal or stricter, never looser.
4. **Dogfood:** a scheduled workflow downloads the published Release files of harga-pangan and bps-wilayah and checks them against contracts kept in this repo. Its status shows as a badge in the README.
5. Published to PyPI via Trusted Publishing from a tagged GitHub Actions run. No PyPI token is stored anywhere.

## Non-goals (v1)

- Any data source other than local Parquet and CSV files. No S3, no HTTP URLs, no databases. (The dogfood workflow downloads the files first.)
- Generating a contract from a file (`datacontract import` does this).
- Full ODCS validation (team, pricing, roles, support channels and the like are read and ignored, see the subset rule below).
- HTML reports, JSON output, Slack or Telegram alerts.
- `custom` quality rules for Soda, Great Expectations and other engines.
- Python API stability. The CLI and its exit codes are the public interface; internals may change.

## Anti-goals (a failure even if it works)

- **Silently skipping a check.** If a contract contains a field that implies a check odcs-check can't run, odcs-check exits `2` naming the field and pointing to `datacontract-cli`. It never reports "pass" for a rule it ignored.
- **Looser than datacontract-cli.** odcs-check passing data that datacontract-cli fails is always a bug in odcs-check. The reverse is allowed only for checks on the README's "stricter" list.
- **Claiming parity beyond what the parity job checks.** The README states the supported subset exactly.
- Growing toward a full datacontract-cli clone. The supported subset grows only when the dogfood contracts need something.

## The supported subset

*Rewritten after the datacontract-cli spike (`docs/spike-datacontract-cli.md`, pinned `datacontract-cli 1.2.12`). Where the draft and the spike disagreed, the spike won. Pending the user's approval of the "stricter" and "dropped" lists in that doc.*

**The rule:** an **allowlist**. Every key odcs-check knows is in one of two lists in the code: *runs a check* or *describes only* (description, tags, businessName, classification, team, support, roles, price, authoritativeDefinitions, customProperties, examples, dimension, and the rest of ODCS's descriptive fields, enumerated explicitly). A key in neither list, including a typo like `requird`, exits `2` naming it. Silently ignoring an unknown key is how a check gets skipped, so it's never done. *(My call, from the builder check. The spike confirms why: datacontract-cli only warns on a nested typo and carries on.)* One exception to "describes only": `customProperties` is allowed only when no entry is one datacontract-cli acts on (`enum`, `additionalProperties`, `precision`, `scale`, `physicalType`, any `*Type`); such an entry exits `2`.

**How a file is read.** datacontract-cli does not check a file against the contract; it casts the file's columns into the contract's types and checks the result. odcs-check does the same, so it is never looser: each declared column is cast to the type below before any check runs, a cast that fails is a `fail`, and only declared columns are visible to `sql` rules. DuckDB session time zone is UTC.

| `logicalType` | Parquet cast | CSV cast |
|---|---|---|
| `string` | VARCHAR | VARCHAR (raw text kept) |
| `integer` | INTEGER (32-bit) | BIGINT |
| `number` | DECIMAL(18,3) | DOUBLE |
| `boolean` | BOOLEAN | BOOLEAN |
| `date` | DATE | DATE |
| `timestamp` | TIMESTAMPTZ (naive values read as UTC) | TIMESTAMP |

**Contract file**
- `apiVersion` (`v3.0.0` to `v3.2.0`; anything else exits `2`), `kind: DataContract`, `id`, `version`: required, as in ODCS. `status` is read and ignored.
- `servers`: odcs-check reads entries with `type: local`, `format: parquet | csv` (lowercase) and `path`. With more than one server, `--server NAME` picks one (datacontract-cli silently takes the first); with exactly one, it's used. Any other server type exits `2`.
- **The file path lives on the server**, as in ODCS and datacontract-cli; a schema object has no path. A path is resolved relative to the current directory, as datacontract-cli does. A path containing `*`, `?`, `[`, `{model}` or ending in `/` exits `2`. `--path FILE` overrides it, so one contract can check a file wherever CI downloaded it. *(My call.)*
- `schema`: exactly one object per contract; more than one exits `2`. `physicalName`, `relationships` and a missing `properties` list exit `2`. So `bridge.parquet` and `bridge.csv` share one contract with two servers (`parquet`, `csv`), and harga-pangan gets one contract per Release asset. *(My call.)*
- `severity` on a quality rule: `error` (or absent) fails the run; `warning` is reported but exit stays `0`. Any other value exits `2` (datacontract-cli treats `info`, `low` and others as warnings and everything else as an error; they are not portable). *(My call.)*

**Property checks** (on `schema[].properties[]`)
- presence of the column, matched **case-sensitively** (a column named in the contract but missing from the file fails). *Stricter than datacontract-cli.*
- `logicalType`: `string`, `integer`, `number`, `boolean`, `date`, `timestamp`; required on every property. The file's own column type must belong to the family (`integer` accepts all DuckDB integer widths, `number` any numeric, `timestamp` TIMESTAMP and TIMESTAMPTZ); a mismatch fails. *Stricter than datacontract-cli, which only casts.* Other logical types (`array`, `object`, `map`, `vector`, `time`) exit `2`.
- `physicalType`: **dropped**. datacontract-cli never checks it on files and changes the cast with its own vocabulary. Exits `2`.
- `required: true`: no NULLs.
- `unique: true`: no duplicate non-NULL values.
- `primaryKey: true`: every member has no NULLs; one member is unique alone, several are unique as a tuple (a tuple holding a NULL is not counted as a duplicate). `primaryKeyPosition` is read, not needed.
- `enum`: written `enum: [{value: a}, ...]` only (plain strings are invalid ODCS). Every non-NULL value is in the list.
- `logicalTypeOptions`, only the keys valid for the type:
  - numbers, dates, timestamps: `minimum`, `maximum` (inclusive), `exclusiveMinimum`, `exclusiveMaximum`. At most one lower and one upper bound per property; `minimum` plus `exclusiveMinimum` (or the upper pair) exits `2`, since datacontract-cli errors on it;
  - strings: `minLength`, `maxLength` (characters), `pattern` (**search**, not full match, as datacontract-cli does; DuckDB RE2 syntax; an invalid regex exits `2`).
  - every other option (`format`, `multipleOf`, `precision`, `scale`, `timezone`, array and object options) exits `2`; a key on the wrong type exits `2` (datacontract-cli rejects it as invalid).

**Quality rules** (`quality[]` at property or schema level)
- `type: library` (or `metric` set): `nullValues`, `missingValues`, `invalidValues`, `duplicateValues`, `rowCount`, each only at the level it is defined for: `rowCount` at schema level; `nullValues`, `missingValues`, `invalidValues` at property level; `duplicateValues` at property level, or schema level with `arguments.properties`. The wrong level exits `2`.
  - `missingValues`: counts NULL **and** the listed values (`arguments.missingValues`).
  - `invalidValues`: counts non-NULL values failing `validValues` and/or `pattern` (both given: must pass both). Neither given exits `2`.
  - `duplicateValues` counts **duplicated keys** (groups), not extra rows: `1,1,1,2` is `1`, `1,1,2,2` is `2`. NULL keys are excluded.
- `unit: rows` (default) or `percent`. `percent` only with `nullValues`, `missingValues`, `invalidValues`; it is `count / all rows * 100`, NULLs in the denominator, `0` for an empty file. Other unit values and `percent` elsewhere exit `2`.
- Exactly one of the eight ODCS operators per rule: `mustBe`, `mustNotBe`, `mustBeGreaterThan`, `mustBeGreaterOrEqualTo`, `mustBeLessThan`, `mustBeLessOrEqualTo`, `mustBeBetween` (inclusive), `mustNotBeBetween` (the exact negation). Zero or two operators exit `2`; a threshold that is not a number exits `2`.
- `type: sql`: one read-only `SELECT`/`WITH` statement with `{object}` and `{property}` (`{property}` only in a property-level rule) substituted with quoted identifiers. It must return **exactly one row and one column holding a number**, else `fail` (*stricter than datacontract-cli on a multi-row or non-numeric result*). Other placeholders (`{table}`, `{column}`, `${...}`) and several statements exit `2`.
- `type: text`: not executable by definition. Listed in the output as "not checked (text rule)", does not affect the exit code.
- `type: custom`, or a rule with neither `type` nor `metric`: exit `2`.

**Freshness**
- One `slaProperties` entry with `property: freshness`, a positive integer `value`, a `unit` (required) of `d | day | days | h | hr | hour | hours | min | minute | minutes`, and `element: <object>.<column>` naming this schema's column: fails when the newest value in that column is not strictly less than `value unit` before now (UTC); a future value passes; an all-NULL column fails. The column may be `date`, `timestamp` or a string datacontract-cli can cast. A second freshness entry on the same column exits `2` (datacontract-cli lets one overwrite the other).
- Dropped, exit `2`: `unit` omitted, `m` (minutes in datacontract-cli, ambiguous in ODCS), `s`, `w`, `y`, an ISO duration, a string, float, bool, zero or negative `value`, a missing or unknown `element`, `retention`, and every other `slaProperties` entry (`availability`, `latency`, ...), since none can be told apart from an enforced one.

**Where odcs-check is stricter than datacontract-cli** (README list; excluded from parity on the broken-data fixture only): column type family on the file's own type; case-sensitive column names; a `sql` rule returning more than one row or a non-number.

## How it runs

- DuckDB in-memory. The file is exposed as a view named after the schema object, so `sql` rules and `{object}` work. One query per check; output is one line per check (result, check, column, detail), then a summary line, matching datacontract-cli's style closely enough that a reader of one understands the other.
- Contract errors are reported before any data is read, all at once, not one at a time.
- `sql` rules run with the same trust as any script the user runs: the contract is authored by the user, not untrusted input. Documented in the README.

## Repository layout (proposed)

```
odcs_check/
  odcs_check/            # package: contract loader, checks, CLI
  contracts/
    harga-pangan/     # one contract per Release asset
    bps-wilayah/      # bridge.yaml
  tests/
    fixtures/         # small clean + broken Parquet/CSV files and contracts
    test_*.py         # plain assert scripts, as in harga-pangan and bps-wilayah
  .github/workflows/
    ci.yml            # tests on Python 3.10 and 3.13 + the parity job
    dogfood.yml       # daily: download both Releases, odcs-check test every contract
    publish.yml       # on tag v*: build, publish to PyPI via Trusted Publishing
  pyproject.toml
  README.md
```

## Approaches considered

| Approach | Trade-off | Outcome |
|---|---|---|
| A. Own minimal YAML format | Shortest to write and read; but a new format in a field that already has a standard, and it invites "why not ODCS?" | Rejected |
| **B. Subset of ODCS v3** | More verbose contracts; in exchange every contract is portable to datacontract-cli, and the tool answers "why not use an existing tool" honestly | **Chosen by the user** |
| C. A thin wrapper around datacontract-cli | Least code, but adds nothing and inherits its full install | Not proposed: defeats the point |

Within B, choices made with the user: the dogfood runs from this repo's own scheduled workflow against the *published* Release files of the two datasets, rather than replacing each pipeline's own `checks.py`. A consumer-side check catches what a producer-side check can't: a broken upload, a schema that changed between releases.

## Calls made by me (correct any)

- Name `odcs-check` (free on PyPI and GitHub as of 2026-12-03).
- Runtime dependencies: `duckdb` and `PyYAML` only. Python 3.10+.
- Tests as plain assert scripts, no pytest, matching the other two repos.
- Exit codes `0/1/2` with the same meaning as bps-wilayah's.
- Text output only; JSON output deferred until someone needs it.

## Order of work and the dogfood rule

- **First task is a spike** on pinned datacontract-cli: run every check in the subset against tiny fixtures and record what it actually does. The subset above is provisional until then. A check datacontract-cli rejects as invalid contract syntax is dropped from the subset (odcs-check contracts must stay portable); a check it accepts but doesn't run goes on the "stricter" list.
- **Dogfood parity:** the parity job also runs both tools on the real Release files (the dogfood contracts). Broken variants of the real data are not built from the 41 MB files; broken-data parity is covered by fixtures, one per check. *(My call.)*
- **If the real data breaks a sensible contract on the first run:** that's a finding, not a contract to loosen. It is investigated in the dataset's repo first. The contract may only be loosened when the data turns out to be right and the rule wrong, and the reason goes in a comment in the contract. The public repo isn't created until both datasets pass. *(My call.)*

## Left to the builder

- **Exact datacontract-cli semantics** for each supported check, found by running the pinned version, not by reading docs: how `duplicateValues` counts (extra rows, or all rows in a duplicate group), what the `percent` denominator is, whether freshness compares to UTC now, how CSV columns are typed. odcs-check matches whatever datacontract-cli actually does; the parity job is the referee.
- Which datacontract-cli version to pin, and how the parity job compares verdicts (exit code at minimum; per-check results if its output makes that practical).
- The concrete contracts for the harga-pangan and bps-wilayah files, written from the actual Release schemas. Thresholds must reflect real cadence: harga-pangan updates on weekdays, so its freshness allows a weekend plus a missed day; bps-wilayah changes about once a year.
- Fixture design for the broken-data cases, at least one per supported check.
- Module split inside `odcs_check/`.

## Requires the user

- A PyPI account, and registering odcs-check as a Trusted Publisher on pypi.org (a manual browser step; instructions will be given when publishing is ready).
- Approval before creating the public GitHub repo and before the first PyPI release, both outward-facing.
