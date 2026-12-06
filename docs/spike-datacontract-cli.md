# Spike: what datacontract-cli actually does

Date: 2026-12-06. Task 0 of `docs/plans/2026-12-03-odcs-check.md`. **Status: waiting for the user's approval at the gate** (sections 1 and 2).

Pinned tool: `datacontract-cli 1.2.12` (`datacontract-specification 1.2.3`, `open-data-contract-standard 3.2.0`, DuckDB 1.5.6, Python 3.11). Everything below was observed by running it (`spike/run_dcc.py` over 192 fixture contracts, plus one-off edge-case probes not kept in the repo) and by reading its source where a run could not show the rule. `tests/fixtures/expected.json` holds the per-case verdicts. Rerun `spike/run_dcc.py` to regenerate the raw per-check output (`spike/results.json`, gitignored).

Runs use `DCC_UTC=1` (DuckDB session timezone forced to UTC, which is what a CI runner has). See finding F4 for why that matters.

## 0. How dcc works (the one thing that explains most results)

For a Parquet or CSV server, dcc does **not** check the file against the contract. It builds a table with the *contract's* column types, then copies the file into it:

```
CREATE TABLE data ("id" BIGINT, ...)            -- types come from the contract
INSERT INTO data BY NAME (SELECT <columns present in both> FROM read_parquet/read_csv(path))
```

Consequences, each verified:

- A value that cannot be cast into the declared type fails the whole run (`Conversion Error`, exit 1). A value that *can* be cast passes silently, so a string column of `"1","2"` declared `integer` passes.
- Columns in the file but not in the contract are dropped. A `sql` rule that reads such a column fails.
- A contract column that is not in the file stays all-NULL, and `field_is_present` fails on it.
- Type checks (`field_type`) are **not run** for Parquet or CSV. dcc prints `warning: Checking types in parquet files is not supported yet` and exits 0.

Exit codes: dcc only ever exits `0` or `1`. It has no `2`. `1` covers a failed check, an invalid contract, an unreadable file, and a missing contract file alike. A run with warnings exits `0`. To tell them apart, `spike/run_dcc.py:verdict()` reads the JSON result: a failed `lint` check, a failed `general` check that is not a `Conversion Error`, or `result: error` becomes `error`; a failed check or a `Conversion Error` becomes `fail`.

## 1. Stricter than datacontract-cli

odcs-check runs these; dcc does not, or runs them looser. On the broken-data fixture below, odcs-check says `fail` and dcc says `pass`. Each goes on the README's "stricter" list and is excluded from parity on that fixture only.

| # | Stricter check | What dcc does | Broken-data fixture(s) |
|---|---|---|---|
| S1 | **`logicalType` family on the file's own column type**, Parquet and CSV (`string`=VARCHAR, `integer`=any integer width, `number`=any int/float/decimal, `boolean`, `date`=DATE, `timestamp`=TIMESTAMP or TIMESTAMPTZ) | No type check; it casts. A VARCHAR `"1"` in an `integer` column, a DOUBLE `1.5` in an `integer` column (rounded to 2), an INT `2` in a `boolean` column all pass | `type_string_bad`, `type_integer_bad`, `type_number_bad`, `type_boolean_bad`, `type_date_bad`, `type_timestamp_bad`, `type_integer_double_bad`, `csv_float_to_integer_bad` |
| S2 | **Column names match case-sensitively** | Presence matches case-insensitively, but the load does not: contract `ID` vs file `id` loads **zero rows**, so `required`/`unique`/`enum` pass vacuously and `rowCount` is the only thing that notices | `column_case_mismatch` |
| S3 | **`sql` rule must return exactly one row and one column** | Takes the first row, first column, ignores the rest | `sql_multirow_bad` |
| S4 | **`sql` rule result must be a number**, for every operator | `mustNotBe`/`mustBe` compare a string to a number with `!=`/`==`, so `SELECT 'abc'` with `mustNotBe: 0` passes. With `mustBeGreaterThan` it crashes (exit 1) | `sql_mustnotbe_nonnumber_bad` (and `sql_nonnumber_bad`, where both fail) |

dcc `fail` and odcs-check `fail` on the other 59 broken-data fixtures. There are no cases where odcs-check passes data that dcc fails (see F2: odcs-check has to *emulate* dcc's casts to guarantee that).

**Decision for the user:** S1 is a real design choice. Without it odcs-check would pass a VARCHAR column declared `integer`, exactly as dcc does, and `logicalType` would be decoration. With it, odcs-check can reject a file dcc accepts. I kept it because the spec already lists `logicalType` as a check and the goal is "never looser". Say if you want S1 dropped to match dcc exactly.

## 2. Dropped from subset (odcs-check exits 2, names the key, points to datacontract-cli)

Three reasons, in order of how little they cost:

**A. dcc rejects it as invalid contract syntax** (spec rule: drop, contracts must stay portable).

- A `logicalTypeOptions` key that does not belong to the type: `pattern`/`minLength`/`maxLength`/`format` on a non-string, `minimum`/`maximum`/`exclusive*`/`multipleOf` on a string, `uniqueItems`, `precision`/`scale`, `timezone` as a string. dcc lint: `Additional properties are not allowed`.
- `enum` written as plain strings (`enum: [a, b]`) or inside `logicalTypeOptions`. Only `enum: [{value: a}]` is valid.
- Duplicate property names; duplicate quality `id`s.
- A quality rule with no operator, `mustBeBetween` with other than 2 values, an unknown `metric`.
- Unknown top-level key; unknown key inside `slaProperties[]`.
- `apiVersion` outside `v3.0.0 .. v3.2.0` (v2.x and `v3.9.0` rejected), `kind` other than `DataContract`, missing `id`, `version`, `apiVersion` or `kind`.
- A server without `path`, or with `format: null`; a `schema` object without `properties`.

**B. dcc accepts it and silently does nothing.** odcs-check refuses instead of pretending (anti-goal: never skip a check).

| Contract content | dcc result |
|---|---|
| Unknown key nested in a property, object, server or quality rule (typo `requird`) | exit 0, one lint warning ("unknown fields are ignored... error in January 2027") |
| `logicalTypeOptions.format`, `.multipleOf` | accepted, never run |
| `type: custom` (engine soda) | exit 0, warning "no longer supported" |
| `rowCount` at property level, `nullValues`/`missingValues`/`invalidValues` at schema level | exit 0, warning "only supported at X level" |
| `invalidValues` with neither `validValues` nor `pattern` | exit 0, warning |
| `unit: percent` on `rowCount` or `duplicateValues` | exit 0, warning "has to be combined with nullValues..." |
| `unit: pct` or any other value that is not `rows`/`percent`/`percentage`/`%` | silently read as rows |
| Unknown key in `arguments` | ignored |
| Quality rule with neither `type` nor `metric` | ignored |
| `slaProperties` other than `freshness`/`retention` (`latency`, `availability`, ...) | ignored |
| Freshness SLA with no `element`, or an `element` naming an unknown object | the SLA is dropped, nothing runs |
| `format: PARQUET` (uppercase) | exit 0, warning "not yet supported" |
| A contract that ends up with zero checks | exit 0, "No checks were executed" |

**C. dcc runs it, but differently from the ODCS text, or in a way too unreliable to match.**

| Contract content | What dcc does | Fixture |
|---|---|---|
| `physicalType` (any) | **Never checked** on file servers. It replaces `logicalType` as the cast target, with its own vocabulary (`long`, `int`, `bigint`, `varchar`, ...). Values outside that vocabulary (`HUGEINT`, `UINTEGER`, `TIMESTAMP WITH TIME ZONE`, `WIDGET`) give a SQL parser error, exit 1 | `physicaltype_ok`, `physicaltype_bad`, `physicaltype_alias_unsupported`, `integer_physical_bigint_ok`, `physicaltype_unmapped_unsupported` |
| Freshness `unit` omitted | dcc assumes days. odcs-check requires an explicit unit | `freshness_unit_default_unsupported` |
| Freshness unit `m` | dcc: minutes. ODCS: ambiguous (months?). Refused | `freshness_unit_m_ambiguous` |
| Freshness unit `s`, `w`, `y` | dcc: failed check "Cannot evaluate" (exit 1) | `freshness_unit_seconds`, `freshness_unit_weeks` |
| Freshness `value` as ISO duration (`P2D`), string (`"2"`), float (`1.5` becomes 1), bool (`true` becomes 1), negative, or 0 | accepted/truncated/always-fails | `freshness_iso_unsupported`, `freshness_noninteger_unsupported` |
| Two freshness SLAs on one column | results collide on one key: the last evaluated overwrites the first, so `10 min` passing after `2 h` failing gives exit 0 | `freshness_two_slas_unsupported` |
| `retention` SLA | dcc runs a retention check (`min(col)` age) | `retention_unsupported` |
| `relationships` | dcc runs foreign-key checks | `relationships_unsupported` |
| `physicalName` on a property or object | changes which column/table dcc reads (object-level: `Could not read model`) | `physicalname_unsupported` |
| `customProperties` entries dcc acts on: `enum`, `additionalProperties` (closes the schema), `precision`, `scale`, any `*Type`, `physicalType`, `mapKeyType`... | extra checks or a different cast | `customprop_enum_unsupported`, `customprop_additional_properties_unsupported` |
| A rule with two operators | ANDed | `rule_two_operators_unsupported` |
| `minimum`+`exclusiveMinimum`, `maximum`+`exclusiveMaximum`, `exclusiveMinimum`+`exclusiveMaximum` on one property | `Duplicate column name ... in result set`, exit 1 | `exclusive_both_unsupported`, `exclusive_min_and_min_unsupported` |
| Non-numeric operator value (`mustBe: "2"`) | `2 == "2"` is false | |
| `sql` rule: placeholders other than `{object}`/`{property}` (`{table}`, `{column}`, `${object}`, `${VAR}`), `{property}` in a schema-level rule, more than one statement, anything other than one `SELECT`/`WITH` | dcc supports its own placeholder set; refuses non-reads | `sql_placeholder_table_unsupported`, `sql_multi_statement_unsupported` |
| Server `path` with a glob (`*`, `?`, `[`), a trailing `/`, or `{model}` | dcc reads every match or substitutes the schema name | `server_glob_unsupported` |
| Two `schema` objects | dcc runs both (spec already says exit 2) | `two_schema_unsupported` |
| `logicalType` `array`, `object`, `map`, `vector`, `time`, or a property with no type | dcc casts / errors | `logicaltype_array_unsupported`, `no_type_property_unsupported` |
| `severity` other than `error`/`warning` | dcc: `info warning warn low minor trivial` (any case) become warnings; **every other word is a hard failure** | `severity_info_bad`, `severity_critical_bad` |
| `--server` omitted with several servers | dcc silently uses the first (reversing the list changed the verdict) | spec already says `--server` required |

**Decision for the user, C: `physicalType`.** The spec's draft listed it as a check ("compared to the DuckDB column type"). dcc never checks it, and its own vocabulary is not DuckDB's. I dropped it. If you want it, it becomes a "stricter" check with a small alias table (`long`=BIGINT, `int`=INTEGER, ...), but any value outside dcc's vocabulary would still break the portability promise.

**Decision for the user, C: SLAs.** Only `freshness` is accepted. Every other `slaProperties` entry exits 2, including descriptive ones like `availability`, so no SLA can be mistaken for an enforced one. Say if you would rather let non-check SLAs through as describe-only.

### Still supported but must be spelled a particular way

- `enum: [{value: a}, {value: b}]` (not plain strings).
- Freshness `unit` in `d day days h hr hour hours min minute minutes` (the units where dcc and ODCS agree), `value` a positive integer, `element: <object>.<column>`.
- `unit` on a quality rule: `rows` or `percent`; `percent` only on `nullValues`, `missingValues`, `invalidValues`.

## 3. Findings the plan asked for

### F1. Accepted, ran, semantics

| Check | Accepted? | Runs? | Exact semantics (evidence: fixture) |
|---|---|---|---|
| column presence | yes | yes | `Required column 'x' is missing` (`presence_bad`). Names in the file but not in the contract are fine (`extra_column_ok`) |
| `logicalType` | yes | **no** (casts only) | see S1 and F2 |
| `required: true` | yes | yes | no NULLs; counts NULL only (`required_bad`) |
| `unique: true` | yes | yes | no duplicates among non-NULL values; NULLs never duplicate each other (`unique_nulls_ok`) |
| `primaryKey` single | yes | yes | not-null + unique. `primaryKeyPosition` not needed |
| `primaryKey` composite | yes | yes | each member not-null, plus the tuple unique. A tuple with any NULL member is excluded from the duplicate count (`pk_composite_ok/bad/null_bad`, `dupvalues_null_keys_ok`) |
| `enum` | yes (objects) | yes | invalid = non-NULL and not in list; NULLs never invalid; `null` entries dropped (`enum_bad`) |
| `minimum` / `maximum` | yes | yes | inclusive; invalid = non-NULL and out of range; numbers, dates, timestamps (`minimum_date_*`, `maximum_timestamp_*`) |
| `exclusiveMinimum/Maximum` | yes | yes | run as the inclusive check **plus** a `!=` check (two lines) (`exclusiveminimum_bad`) |
| `minLength` / `maxLength` | yes (string) | yes | `length()` in characters (`é` and `日本` count 1 and 2), NULL not invalid, whitespace counts (` x` is 2) |
| `pattern` | yes (string) | yes | **search, not full match**: `[0-9]{4}` matches `"12345"` (`pattern_unanchored_ok`); `^[0-9]{4}$` does not (`pattern_anchored_bad`). Case-sensitive. DuckDB RE2: `\w` works, lookahead errors (exit 1), `.` does not match newline |
| `nullValues` | yes | yes | count of NULLs |
| `missingValues` | yes | yes | count of rows that are NULL **or** in `arguments.missingValues`; NULL always counts |
| `invalidValues` | yes | yes | count of rows that are non-NULL and fail `validValues` and/or `pattern`; the two combine with AND, NULL never invalid |
| `duplicateValues` | yes | yes | **counts duplicated keys (groups), not extra rows and not rows in groups.** Values `1,1,1,2` give `1`; `1,1,2,2` give `2` (`dupcount_groups_ok/bad`). NULL keys excluded. Property level, or schema level with `arguments.properties` |
| `rowCount` | yes | yes | `count(*)`, schema level only |
| `unit: percent` | yes | yes | `round(count / all_rows * 100, 6)`. **Denominator is all rows, NULLs included.** 0 rows gives `0.0`, no division error (`percent_denominator_*`, `empty_*_ok`, `nullvalues_percent_empty`) |
| operators | yes | yes | `mustBeBetween` inclusive at both ends; `mustNotBeBetween` is its negation, so the boundary is inside (`op_mustNotBeBetween_boundary_bad`) |
| `type: sql` | yes | yes | `{object}`, `{property}` substituted with quoted identifiers; keeps first row first column; NULL or no rows gives fail (`sql_norows_bad`); single read-only statement only |
| `type: text` | yes | **no** | accepted, produces no check line (`text_ok`) |
| `severity: warning` | yes | yes | a broken rule reports `warning` and exit stays 0 (`severity_warning_bad`) |
| freshness | yes | yes | `max(column)` against now in UTC; **naive timestamps are read as UTC**; passes when age `<` limit (strict); a future value passes; an all-NULL column fails (`No timestamp value found`); DATE columns work (`freshness_*`) |

### F2. Typing (drives odcs-check's design)

dcc's cast targets for a file server, observed and read from `duckdb_type_converter.py` / `sql_type_converter.py`:

| `logicalType` | Parquet cast target | CSV cast target | Visible effect |
|---|---|---|---|
| `string` | VARCHAR | VARCHAR | CSV string columns keep the raw text (`1.50` stays `1.50`, `007` stays `007`) |
| `integer` | **INTEGER (32-bit)** | BIGINT | Parquet BIGINT value `3000000000` fails the run (`integer_int32_overflow_bad`). DOUBLE `1.5` rounds to 2 (`type_integer_double_bad`, `csv_float_to_integer_bad`) |
| `number` | **DECIMAL(18,3)** | DOUBLE | Parquet `0.0004` becomes `0.000`, so `exclusiveMinimum: 0` fails on it (`number_rounding_bad`); `1e16` errors. CSV is not rounded |
| `boolean` | BOOLEAN | BOOLEAN | |
| `date` | DATE | DATE | |
| `timestamp` | TIMESTAMPTZ | TIMESTAMP | Parquet naive timestamps are interpreted in the DuckDB **session timezone** (F4) |

Rule for odcs-check, so it is never looser: **cast each declared column to the same type before checking** (a failed cast is `fail`), and run every check on the cast values; expose only the declared columns in the view. That reproduces `integer_int32_overflow_bad`, `number_rounding_bad`, `type_integer_uncastable_bad`, `csv_type_bad` and `sql_extra_column_bad` for free. S1 sits on top of it.

How CSV columns are typed: DuckDB `read_csv` with its sniffer (delimiter, header, types auto-detected; `union_by_name=true`), then the cast above. Observed: delimiter and quoting auto-detected (`;` and `|` work, quoted commas work); UTF-8 BOM ok; Latin-1 fails (exit 1); empty field and quoted `""` are both NULL (`csv_empty_is_null_bad`, `csv_quoted_empty`); literal `NULL` is NULL; ragged rows make columns look missing; duplicate header names are accepted; values after the sniff sample that do not fit give a `Conversion Error` (`csv_late_bad_integer`); `1.0` in an `integer` column casts, `1.5` rounds; mixed date formats and `1,5` as a number fail.

### F3. Names, paths, identifiers (Review Focus 2 and 3)

- Column names with spaces and quotes (`kode bps`, `o'brien`) work. Object named `order` works. Object with a space works. Object with a quote fails in dcc (SQL parser error), odcs-check passes it (`object_name_quote_ok`).
- Server path with a space works. Path with a single quote fails in dcc (`path_quote_ok`), odcs-check passes it by parameter. Backslash and absolute Windows paths work. Paths are relative to the **current directory**, not the contract's folder (`cwd_relative_path`: from `tests/` the file is not found).
- Both quote cases are portability limits: dcc `error`, odcs-check `pass` (the only two cases where odcs-check is looser in outcome, and only because dcc cannot run the file at all). The parity job must treat dcc `error` as "no verdict" for these two.

### F4. Time zone

Parquet naive `TIMESTAMP` values are cast to `TIMESTAMPTZ` with the DuckDB session timezone. The first full run was on this machine (Asia/Jakarta, UTC+7); the same fixtures gave a different verdict than a UTC run for 4 cases (`freshness_unit_m_ambiguous`, `freshness_unit_minutes_ok`, `freshness_utc_basis_ok`, `maximum_timestamp_bad`). odcs-check must run `SET TimeZone='UTC'`. `spike/dcc_utc.py` pins dcc to UTC the same way (CI runners are UTC), and the parity job must do that too.

### F5. Exit codes (for the parity job and the README)

| Situation | dcc exit | dcc output (JSON `result`, check type) |
|---|---|---|
| all good | 0 | `passed` |
| warnings only | 0 | `warning` |
| data breaks a rule | 1 | `failed` |
| invalid contract (lint) | 1 | `failed` / `error`, `lint` or pydantic text |
| contract file missing | 1 | `error`, `lint` |
| data file missing / not Parquet | 1 | `failed`, `general` (`IO Error`, `No magic bytes`) |
| cast failure | 1 | `failed`, `general` (`Conversion Error`), reads as data broke contract |
| unknown `--server` | 1 | `failed`, `lint` |

### F6. Review Focus, in one line each

1. Empty Parquet and header-only CSV: every check runs; `rowCount mustBe 0` passes; percent over 0 rows is `0.0`; `rowCount mustBeGreaterThan 0` fails.
2. Identifiers: see F3.
3. Paths: see F3.
4. Freshness all-NULL fails; future passes; DATE works.
5. `pattern` is a search, not a full match.

## 4. Surprises

1. dcc does not check types on files; it casts (section 0). The "type check" the draft spec listed is stricter than dcc.
2. Case mismatch in a column name gives a **vacuous pass on zero rows** (S2).
3. `integer` means 32-bit and `number` means `DECIMAL(18,3)` for Parquet. A BIGINT value above 2,147,483,647, or a DOUBLE needing more than 3 decimals, makes dcc error out or round. The dogfood contracts (Task 5) must be written knowing this: use `physicalType`-free `integer` only for columns that fit 32 bits, or `string`.
4. Results depend on the machine's timezone (F4).
5. Two freshness SLAs on one column can hide a failure (dropped).
6. dcc has one exit code for everything that is wrong. odcs-check's `2` has no dcc equivalent; parity compares `pass` vs not-`pass`, and `fail` vs `fail`.
7. dcc 1.2.12 only *warns* on typos in nested keys and says it becomes an error in January 2027. A future dcc will agree with odcs-check's allowlist.
8. DuckDB versions differ between the two envs (odcs-check env 2.0.1, dcc env 1.5.6). CSV sniffing and casts can differ between versions; the parity job should install the same DuckDB in both.
9. Speed: about 3 s per contract; the 192-case run takes about 9 minutes, so the CI parity job should run it once per push, not per Python version.

## 5. Reproduce

```
conda env odcs-check     : C:\Users\dioni\miniconda3\envs\odcs-check\python.exe
conda env odcs-check-dcc : C:\Users\dioni\miniconda3\envs\odcs-check-dcc\python.exe

python spike\gen_contracts.py                # writes tests/fixtures/contracts/*.yaml (odcs-check env)
python tests\fixtures\make.py                # writes tests/fixtures/build/ (odcs-check env)
set DCC_UTC=1 & set PYTHONIOENCODING=utf-8
<dcc env>\python.exe spike\run_dcc.py        # all cases -> spike/results.json
python spike\write_expected.py               # -> tests/fixtures/expected.json (odcs-check env)
```

`expected.json` records `odcs-check` as the *intended* verdict (`INTENT` in `spike/gen_contracts.py`) and `dcc` as the observed one. Task 6's parity job reads both.
