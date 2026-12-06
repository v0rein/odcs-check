# odcs-check

[![ci](https://github.com/v0rein/odcs-check/actions/workflows/ci.yml/badge.svg)](https://github.com/v0rein/odcs-check/actions/workflows/ci.yml)
[![dogfood](https://github.com/v0rein/odcs-check/actions/workflows/dogfood.yml/badge.svg)](https://github.com/v0rein/odcs-check/actions/workflows/dogfood.yml)

Check a Parquet or CSV file against a data contract, and fail CI when the data breaks it. Two dependencies (`duckdb`, `PyYAML`), one command, local files only.

The contract is a **subset of ODCS v3** (Open Data Contract Standard), the format `datacontract-cli` uses. Every contract odcs-check accepts also runs unchanged in `datacontract-cli`.

## Use something else if

Mature tools already do this, and do more:

- **[datacontract-cli](https://github.com/datacontract/datacontract-cli)**: the reference tool for ODCS. 30+ data sources, full spec, many exports. Use it when your data is in a warehouse, S3 or Kafka, or you need the whole standard. It pulls in a lot more to install.
- **[Soda Core](https://github.com/sodadata/soda-core)**: its own check language, many sources. Licensed ELv2 since 2026; read the licence before you depend on it.
- **[Great Expectations Core](https://github.com/great-expectations/great_expectations)**: expectation suites and data docs, for teams that want a framework.
- **[Pandera](https://github.com/unionai-oss/pandera)**: schemas as Python code, for checking DataFrames inside a pipeline.

odcs-check is for one narrow job: "check this Parquet or CSV file in CI", with a contract you can hand to `datacontract-cli` later. If that is not your job, use one of the above.

## Install

```bash
pip install odcs-check
```

Python 3.10+. DuckDB resolves to 1.5.x on Python 3.10 and 2.x on 3.11+; both are tested.

## Try it

`orders.csv`:

```csv
order_id,status,amount
1,paid,120000
2,paid,45000
3,refunded,45000
2,shipped,-5
```

`orders.yaml`:

```yaml
apiVersion: v3.1.0
kind: DataContract
id: orders
version: 1.0.0
servers:
  - {server: local, type: local, format: csv, path: orders.csv}
schema:
  - name: orders
    properties:
      - name: order_id
        logicalType: integer
        required: true
        unique: true
      - name: status
        logicalType: string
        enum: [{value: paid}, {value: refunded}]
      - name: amount
        logicalType: integer
        logicalTypeOptions: {minimum: 0}
```

```console
$ odcs-check test orders.yaml
passed  column present  order_id
passed  logicalType  order_id  integer
passed  required  order_id
failed  unique  order_id  1 duplicated value(s)
passed  column present  status
passed  logicalType  status  string
failed  enum  status  1 value(s) outside the enum
passed  column present  amount
passed  logicalType  amount  integer
failed  minimum  amount  1 value(s) violate minimum 0
odcs-check: 10 checks, 7 passed, 3 failed, 0 warnings — contract invalid
$ echo $?
1
```

Options: `--server NAME` (required when the contract lists more than one server), `--path FILE` (check this file instead of the server's `path`, for a file CI downloaded elsewhere). Paths are relative to the current directory, as in `datacontract-cli`.

### Exit codes

| Code | Meaning |
|---|---|
| `0` | every check passed (warnings allowed) |
| `1` | the data broke the contract |
| `2` | the contract is invalid or uses something odcs-check does not support, or the file cannot be read |

**odcs-check never skips a check silently.** A key it does not know, including a typo, exits `2` and names the key:

```console
$ odcs-check test typo.yaml
contract error  schema[0].properties[0] 'order_id': unknown key 'requird' (typo? odcs-check never ignores a key it does not know)
odcs-check: 1 contract problem(s) — contract invalid
$ echo $?
2
```

`datacontract-cli` only warns on a typo nested in a property and carries on, so the check is quietly gone.

## What it checks

Everything else exits `2`.

| Check | ODCS key | Notes |
|---|---|---|
| column present | `schema[].properties[].name` | case-sensitive; extra columns in the file are fine |
| type | `logicalType` | `string`, `integer`, `number`, `boolean`, `date`, `timestamp`; required on every property |
| not null | `required: true` | |
| unique | `unique: true` | NULLs never count as duplicates |
| primary key | `primaryKey: true` | not null + unique; several members are unique as a tuple |
| allowed values | `enum: [{value: a}]` | object form only; plain strings are invalid ODCS |
| range | `logicalTypeOptions.minimum`, `maximum`, `exclusiveMinimum`, `exclusiveMaximum` | numbers, dates, timestamps; at most one lower and one upper bound |
| length | `logicalTypeOptions.minLength`, `maxLength` | strings, in characters |
| regex | `logicalTypeOptions.pattern` | a **search**, not a full match (anchor with `^...$`); DuckDB RE2 syntax |
| quality metrics | `quality[]`: `nullValues`, `missingValues`, `invalidValues`, `duplicateValues`, `rowCount` | `unit: rows` or `percent` (percent only on the first three); `duplicateValues` counts duplicated keys, not extra rows |
| operators | `mustBe`, `mustNotBe`, `mustBeGreaterThan`, `mustBeGreaterOrEqualTo`, `mustBeLessThan`, `mustBeLessOrEqualTo`, `mustBeBetween`, `mustNotBeBetween` | exactly one per rule; between is inclusive |
| custom SQL | `quality[]` with `type: sql`, `query` | one read-only `SELECT`/`WITH`; `{object}`, `{property}` placeholders; must return one row, one number |
| freshness | `slaProperties` with `property: freshness`, `value`, `unit`, `element` | newest value must be younger than the limit, in UTC; `unit` is required |
| severity | `severity: warning` on a rule | reported, exit stays `0`; `error` is the default |
| text rules | `type: text` | listed as "not checked", does not affect the exit code |

Descriptive fields (`description`, `tags`, `team`, `support`, `customProperties` and the rest of ODCS's documentation keys) are read and ignored.

### How a file is read

Like `datacontract-cli`, odcs-check does not compare the file to the contract; it casts each declared column to the contract's type and checks the result. A cast that fails is a `fail`. Only declared columns are visible to `sql` rules. DuckDB runs in UTC.

| `logicalType` | Parquet cast | CSV cast |
|---|---|---|
| `string` | VARCHAR | VARCHAR (raw text kept) |
| `integer` | INTEGER (32-bit) | BIGINT |
| `number` | DECIMAL(18,3) | DOUBLE |
| `boolean` | BOOLEAN | BOOLEAN |
| `date` | DATE | DATE |
| `timestamp` | TIMESTAMPTZ (naive values read as UTC) | TIMESTAMP |

So a Parquet `BIGINT` above 2,147,483,647 fails an `integer` column, and `0.0004` in a `number` column becomes `0.000`. That is `datacontract-cli`'s behaviour too; odcs-check matches it so it is never looser.

## Stricter than datacontract-cli

The claim is "equal or stricter, never looser". Three checks are stricter, because `datacontract-cli` skips them or runs them loosely:

1. **Type family on the file's own column type.** `datacontract-cli` only casts, so a text column of `"1","2"` declared `integer` passes there. odcs-check fails it: `integer` accepts any integer width, `number` any numeric, `timestamp` TIMESTAMP or TIMESTAMPTZ.
2. **Case-sensitive column names.** Contract `ID` against file `id`: `datacontract-cli` loads zero rows, so `required` and `unique` pass on nothing. odcs-check reports the missing column.
3. **`sql` rules must return exactly one row and one number.** `datacontract-cli` takes the first cell of the first row and compares anything, so `SELECT 'abc'` with `mustNotBe: 0` passes there.

## What is rejected, and why

Anything in this list exits `2` and names the key. Three reasons, from [the spike](docs/spike-datacontract-cli.md):

- **`datacontract-cli` rejects it as invalid.** For example a `logicalTypeOptions` key on the wrong type (`pattern` on a number), `enum: [a, b]` as plain strings, an unknown top-level key, `apiVersion` outside `v3.0.0` to `v3.2.0`. Contracts must stay portable.
- **`datacontract-cli` accepts it and does nothing.** `logicalTypeOptions.format` and `multipleOf`, `type: custom`, a metric at the wrong level, `unit: pct` (silently read as rows), any `slaProperties` entry other than freshness. odcs-check refuses rather than pretend it ran.
- **`datacontract-cli` runs it differently from the ODCS text, or unreliably.**
  - `physicalType` is never checked on files and changes the cast with its own vocabulary.
  - Freshness `unit` omitted (it assumes days) or `m` (minutes there, ambiguous in ODCS).
  - Two freshness rules on one column overwrite each other.
  - `retention`, `relationships` and `physicalName`.
  - A `severity` other than `error`/`warning`; `datacontract-cli` turns `info` and `low` into warnings and every other word into a failure.
  - Several `schema` objects, a server `path` with a glob, and several servers with no `--server`; `datacontract-cli` silently takes the first.
  - `logicalType: array`, `object`, `map`, `vector`, `time`.

The full list, with the fixture for each, is in [`docs/spike-datacontract-cli.md`](docs/spike-datacontract-cli.md) section 2.

## Parity with datacontract-cli

CI runs every fixture contract (clean and deliberately broken data) and every dogfood contract through odcs-check and through `datacontract-cli[duckdb]==1.2.12`. It fails if odcs-check passes where `datacontract-cli` fails, or fails where it passes on a check not on the stricter list above. The last run, measured:

```console
$ python tests/parity.py --dogfood
...
parity: 201 cases, 0 disagreements
```

It takes about 3 minutes (`datacontract-cli` needs ~3 s per contract). Two fixtures with a quote in an object name or path pass in odcs-check but error in `datacontract-cli`, which cannot run them at all; parity treats that as no verdict.

This covers the subset above and nothing more. It is a parity test on these fixtures, not a proof for every contract.

## Dogfood

A scheduled workflow downloads the published files of two real datasets and checks them against the contracts in [`contracts/`](contracts/), every day at 06:00 UTC. A red badge means a dataset changed under its contract or odcs-check broke.

[![dogfood](https://github.com/v0rein/odcs-check/actions/workflows/dogfood.yml/badge.svg)](https://github.com/v0rein/odcs-check/actions/workflows/dogfood.yml)

| Dataset | Contracts |
|---|---|
| [harga-pangan](https://github.com/v0rein/harga-pangan): PIHPS food prices, daily | [`contracts/harga-pangan/`](contracts/harga-pangan/): 6 files |
| [bps-wilayah](https://github.com/v0rein/bps-wilayah): BPS to Kemendagri region codes | [`contracts/bps-wilayah/`](contracts/bps-wilayah/): 2 files; `bridge.yaml` runs twice, `--server parquet` and `--server csv` |

**It found something.** 120 rows in harga-pangan's `price.parquet` have `price_idr` above Rp 1,000,000/kg. The largest: com_9 (producer tier, Bengkulu) at 12,000,000 from 2021-06-28 to 2021-10-19, then 120,000 the next day. That looks like a x100 typo at the source. harga-pangan keeps source values untouched, so the rule is `severity: warning`, not an error:

```console
$ odcs-check test contracts/harga-pangan/price.yaml
...
warning  sql  -  got 120, expected mustBe 0
passed  freshness  date
odcs-check: 43 checks, 42 passed, 0 failed, 1 warnings — contract valid
$ echo $?
0
```

The rule becomes an error once the dataset flags or corrects those rows.

## Development

```bash
conda env create -f environment.yml
conda activate odcs-check
pip install -e .
python tests/test_contract.py
python tests/test_run.py
python tests/test_cli.py
```

Tests are plain assert scripts, no pytest. Parity needs `datacontract-cli` in a second environment, plus the dataset files (`scripts/fetch-releases.sh`, needs an authenticated `gh`):

```bash
pip install "datacontract-cli[duckdb,parquet]==1.2.12"   # in its own env
DATACONTRACT=/path/to/env/bin/datacontract python tests/parity.py --dogfood
```

Release: bump `odcs_check.__version__`, push a tag `v<version>`. [`publish.yml`](.github/workflows/publish.yml) checks the tag matches, builds, and publishes to PyPI by Trusted Publishing; no token is stored.

`sql` rules run with the same trust as any script you run. Do not point odcs-check at a contract you did not write.

Design: [`docs/specs/2026-12-03-odcs-check-design.md`](docs/specs/2026-12-03-odcs-check-design.md). Plan: [`docs/plans/2026-12-03-odcs-check.md`](docs/plans/2026-12-03-odcs-check.md). What `datacontract-cli` actually does: [`docs/spike-datacontract-cli.md`](docs/spike-datacontract-cli.md).

## License

MIT.
