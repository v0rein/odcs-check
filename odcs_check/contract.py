"""Load an ODCS v3 contract, validate it against an allowlist, return a typed Contract.

Every key is either CHECK (odcs-check runs it) or DESCRIBE (read, ignored). Anything else is a
problem, never silently skipped. All problems are collected and raised once as ContractError.
Subset rules: docs/specs/2026-12-03-odcs-check-design.md, evidence: docs/spike-datacontract-cli.md.
"""
from __future__ import annotations

import datetime as dt
import math
import re
from collections import Counter
from dataclasses import dataclass
from itertools import count
from typing import Any

import duckdb
import yaml

SUFFIX = "(not supported by odcs-check; use datacontract-cli)"


class ContractError(Exception):
    def __init__(self, problems: list[str]):
        self.problems = list(problems)
        super().__init__("\n".join(self.problems))


@dataclass(frozen=True)
class Server:
    name: str
    format: str  # "parquet" | "csv"
    path: str


@dataclass(frozen=True)
class Rule:
    id: str | None
    kind: str  # "library" | "sql" | "text"
    metric: str | None
    args: dict
    op: str | None
    threshold: float | int | list | None
    unit: str  # "rows" | "percent"
    severity: str  # "error" | "warning"
    query: str | None
    description: str | None
    property: str | None  # None = schema level


@dataclass(frozen=True)
class Property:
    name: str
    logical_type: str | None
    physical_type: str | None  # always None: physicalType is dropped from the subset
    required: bool
    unique: bool
    pk_position: int | None  # not None = member of the primary key
    enum: list | None
    options: dict
    quality: list[Rule]


@dataclass(frozen=True)
class Freshness:
    column: str
    max_age: dt.timedelta


@dataclass(frozen=True)
class Contract:
    id: str
    version: str
    object_name: str
    server: Server
    properties: list[Property]
    quality: list[Rule]
    freshness: Freshness | None


# --- allowlists -------------------------------------------------------------------------------
OPERATORS = ("mustBe", "mustNotBe", "mustBeGreaterThan", "mustBeGreaterOrEqualTo", "mustBeLessThan",
             "mustBeLessOrEqualTo", "mustBeBetween", "mustNotBeBetween")

TOP_CHECK = frozenset({"apiVersion", "kind", "id", "version", "servers", "schema", "slaProperties"})
TOP_DESCRIBE = frozenset({"status", "name", "description", "tags", "team", "support", "roles", "price",
                          "authoritativeDefinitions", "customProperties", "domain", "dataProduct", "tenant",
                          "contractCreatedTs"})
SERVER_CHECK = frozenset({"server", "type", "format", "path"})
SERVER_DESCRIBE = frozenset({"id", "description", "environment", "roles", "customProperties"})
OBJECT_CHECK = frozenset({"name", "properties", "quality"})
OBJECT_DESCRIBE = frozenset({"id", "businessName", "description", "tags", "authoritativeDefinitions",
                             "customProperties", "dataGranularityDescription", "deprecated", "synonyms"})
PROPERTY_CHECK = frozenset({"name", "logicalType", "required", "unique", "primaryKey", "primaryKeyPosition",
                            "enum", "logicalTypeOptions", "quality"})
PROPERTY_DESCRIBE = frozenset({"id", "businessName", "description", "tags", "authoritativeDefinitions",
                               "customProperties", "classification", "criticalDataElement", "deprecated",
                               "encryptedName", "examples", "semanticType", "synonyms",
                               "transformDescription", "transformLogic", "transformSourceObjects"})
RULE_CHECK = frozenset({"type", "metric", "arguments", "unit", "severity", "query", *OPERATORS})
RULE_DESCRIBE = frozenset({"id", "name", "description", "dimension", "tags", "businessImpact",
                           "authoritativeDefinitions", "customProperties", "method", "schedule", "scheduler"})
SLA_CHECK = frozenset({"property", "value", "unit", "element"})
SLA_DESCRIBE = frozenset({"id", "description", "driver", "schedule", "scheduler", "authoritativeDefinitions",
                          "customProperties"})
ENUM_ENTRY_KEYS = frozenset({"value", "label", "id", "description"})

LEVELS = {
    "top": (TOP_CHECK, TOP_DESCRIBE), "server": (SERVER_CHECK, SERVER_DESCRIBE),
    "object": (OBJECT_CHECK, OBJECT_DESCRIBE), "property": (PROPERTY_CHECK, PROPERTY_DESCRIBE),
    "rule": (RULE_CHECK, RULE_DESCRIBE), "sla": (SLA_CHECK, SLA_DESCRIBE),
}
# Real ODCS keys that imply a check or a read odcs-check does not do.
KNOWN_UNSUPPORTED = {
    "top": {"slaDefaultElement"},
    "object": {"physicalName", "physicalType", "relationships", "logicalType"},
    "property": {"physicalName", "physicalType", "relationships", "items", "properties", "map",
                 "partitioned", "partitionKeyPosition"},
    "rule": {"rule", "engine", "implementation"},
}

API_VERSIONS = frozenset({"v3.0.0", "v3.0.1", "v3.0.2", "v3.1.0", "v3.2.0"})
LOGICAL_TYPES = frozenset({"string", "integer", "number", "boolean", "date", "timestamp"})
LTO_KEYS = {
    "string": {"minLength", "maxLength", "pattern"},
    "integer": {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"},
    "number": {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"},
    "date": {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"},
    "timestamp": {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"},
    "boolean": set(),
}
# metric -> levels it is defined for
METRIC_LEVELS = {"nullValues": {"property"}, "missingValues": {"property"}, "invalidValues": {"property"},
                 "duplicateValues": {"property", "schema"}, "rowCount": {"schema"}}
PERCENT_METRICS = {"nullValues", "missingValues", "invalidValues"}
FRESHNESS_UNITS = {
    **dict.fromkeys(("d", "day", "days"), "days"),
    **dict.fromkeys(("h", "hr", "hour", "hours"), "hours"),
    **dict.fromkeys(("min", "minute", "minutes"), "minutes"),
}
CUSTOM_PROPERTY_ACTED_ON = {"enum", "additionalproperties", "precision", "scale", "physicaltype"}
PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")

_con = None


def _engine_error(sql: str, param: str) -> str | None:
    """Run a probe on the module's DuckDB connection; the engine's message, or None if it accepts `param`."""
    global _con
    if _con is None:
        _con = duckdb.connect()
    try:
        _con.execute(sql, [param])
    except duckdb.Error as e:
        return str(e).splitlines()[0]
    return None

def _regex_error(pattern: str) -> str | None:
    return _engine_error("SELECT regexp_matches('', ?)", pattern)

def _temporal_error(kind: str, v: str) -> str | None:  # kind: "DATE" | "TIMESTAMP"
    return _engine_error(f"SELECT CAST(? AS {kind})", v)


class _Loader(yaml.SafeLoader):
    """safe_load that rejects duplicate mapping keys (the last one would silently win).

    ponytail: YAML merge keys (`<<`) are not supported; they end up reported as an odd unknown/unhashable key.
    """


def _mapping(loader, node, deep=False):
    seen = set()
    for k, _ in node.value:
        key = loader.construct_object(k, deep=True)
        if key in seen:
            raise yaml.constructor.ConstructorError(None, None, f"duplicate key {key!r}", k.start_mark)
        seen.add(key)
    return yaml.SafeLoader.construct_mapping(loader, node, deep)


_Loader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping)


def _num(v) -> bool:
    """finite int/float (not bool); `.nan` and `.inf` are not thresholds."""
    return _int(v) or (isinstance(v, float) and math.isfinite(v))

def _scalar(v) -> bool:
    return isinstance(v, str) or _num(v)


def _int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


class _Walker:
    def __init__(self):
        self.problems: list[str] = []
        self.rule_ids: set[str] = set()
        self.pk_used: set[int] = set()  # primaryKeyPosition values taken (explicit ones are added up front)

    def bad(self, msg: str):
        self.problems.append(msg)

    def keys(self, d: dict, level: str, where: str):
        check, describe = LEVELS[level]
        for k in d:
            if k in check or k in describe:
                continue
            if k in KNOWN_UNSUPPORTED.get(level, ()):
                self.bad(f"{where}: key '{k}' {SUFFIX}")
            else:
                self.bad(f"{where}: unknown key '{k}' (typo? odcs-check never ignores a key it does not know)")
        if "customProperties" in d:
            self.custom_properties(d["customProperties"], where)

    def custom_properties(self, cp, where):
        if not isinstance(cp, list):
            self.bad(f"{where}: customProperties must be a list")
            return
        for i, e in enumerate(cp):
            name = e.get("property") if isinstance(e, dict) else None
            if not isinstance(name, str):
                self.bad(f"{where}.customProperties[{i}]: must be a mapping with a 'property' name")
                continue
            low = name.lower()
            if low in CUSTOM_PROPERTY_ACTED_ON or low.endswith("type"):
                self.bad(f"{where}.customProperties[{i}]: '{name}' changes what datacontract-cli checks {SUFFIX}")

    # --- servers ----------------------------------------------------------------------------
    def servers(self, servers, pick: str | None) -> Server | None:
        if not isinstance(servers, list) or not servers:
            self.bad("servers: must be a non-empty list")
            return None
        parsed: dict[str, Server] = {}
        for i, s in enumerate(servers):
            where = f"servers[{i}]"
            if not isinstance(s, dict):
                self.bad(f"{where}: must be a mapping")
                continue
            self.keys(s, "server", where)
            name, typ, fmt, path = s.get("server"), s.get("type"), s.get("format"), s.get("path")
            ok = True
            if not isinstance(name, str) or not name:
                self.bad(f"{where}: 'server' (the name) is required")
                ok = False
            if typ != "local":
                self.bad(f"{where}: type {typ!r} {SUFFIX}; only 'local' is supported")
                ok = False
            if fmt not in ("parquet", "csv"):
                self.bad(f"{where}: format {fmt!r} must be lowercase 'parquet' or 'csv' {SUFFIX}")
                ok = False
            if not isinstance(path, str) or not path:
                self.bad(f"{where}: 'path' is required")
                ok = False
            elif "://" in path:
                self.bad(f"{where}: path {path!r} is a remote URL {SUFFIX}; only local files")
                ok = False
            elif any(c in path for c in "*?[") or "{model}" in path or path.endswith(("/", "\\")):
                self.bad(f"{where}: path {path!r} is a glob, directory or template {SUFFIX}")
                ok = False
            if ok:
                if name in parsed:
                    self.bad(f"{where}: duplicate server name {name!r}")
                else:
                    parsed[name] = Server(name, fmt, path)
        if pick is None:
            if len(servers) > 1:
                self.bad("servers: several servers, choose one with --server NAME")
                return None
            return next(iter(parsed.values()), None)
        if pick not in parsed:
            self.bad(f"servers: no valid server named {pick!r}")
            return None
        return parsed[pick]

    # --- properties -------------------------------------------------------------------------
    def options(self, lt: str | None, opts, where) -> dict:
        if not isinstance(opts, dict):
            self.bad(f"{where}: logicalTypeOptions must be a mapping")
            return {}
        out: dict = {}
        for k, v in opts.items():
            if lt is None:
                continue
            if k not in LTO_KEYS[lt]:
                self.bad(f"{where}: logicalTypeOptions.{k} is not supported for logicalType '{lt}' {SUFFIX}")
            elif k in ("minLength", "maxLength"):
                if _int(v) and v >= 0:
                    out[k] = v
                else:
                    self.bad(f"{where}: logicalTypeOptions.{k} must be a non-negative integer")
            elif k == "pattern":
                err = _regex_error(v) if isinstance(v, str) else "must be a string"
                if err:
                    self.bad(f"{where}: logicalTypeOptions.pattern invalid: {err}")
                else:
                    out[k] = v
            elif lt in ("date", "timestamp"):
                if isinstance(v, dt.date):  # unquoted YAML date/timestamp (datetime is a date)
                    v = v.isoformat()
                kind = lt.upper()
                err = _temporal_error(kind, v) if isinstance(v, str) else f"must be an ISO {lt} string"
                if err:
                    self.bad(f"{where}: logicalTypeOptions.{k} {v!r} is not a valid {lt}: {err}")
                else:
                    out[k] = v
            elif _num(v):
                out[k] = v
            else:
                self.bad(f"{where}: logicalTypeOptions.{k} must be a number")
        if "minimum" in opts and "exclusiveMinimum" in opts:
            self.bad(f"{where}: minimum and exclusiveMinimum together {SUFFIX}")
        if "maximum" in opts and "exclusiveMaximum" in opts:
            self.bad(f"{where}: maximum and exclusiveMaximum together {SUFFIX}")
        if "exclusiveMinimum" in opts and "exclusiveMaximum" in opts:
            self.bad(f"{where}: exclusiveMinimum and exclusiveMaximum together {SUFFIX}")
        return out

    def enum(self, e, where) -> list | None:
        if not isinstance(e, list) or not e:
            self.bad(f"{where}: enum must be a non-empty list of {{value: ...}} entries")
            return None
        vals = []
        for i, item in enumerate(e):
            if not isinstance(item, dict) or "value" not in item:
                self.bad(f"{where}: enum[{i}] must be written {{value: ...}} (plain values are invalid ODCS)")
                continue
            for k in item:
                if k not in ENUM_ENTRY_KEYS:
                    self.bad(f"{where}: enum[{i}] unknown key '{k}'")
            v = item["value"]
            if v is None:
                continue  # dcc drops null entries
            if isinstance(v, str) or _num(v):
                vals.append(v)
            else:
                self.bad(f"{where}: enum[{i}].value must be a string or number")
        if not vals:
            self.bad(f"{where}: enum has no non-null values")
            return None
        return vals

    def prop(self, p, i, names: list[str]) -> Property | None:
        where = f"schema[0].properties[{i}]"
        if not isinstance(p, dict):
            self.bad(f"{where}: must be a mapping")
            return None
        name = p.get("name")
        if not isinstance(name, str) or not name:
            self.bad(f"{where}: 'name' is required")
            return None
        where = f"{where} '{name}'"
        self.keys(p, "property", where)
        lt = p.get("logicalType")
        if "logicalType" not in p or lt is None:
            self.bad(f"{where}: logicalType is required")
            lt = None
        elif not isinstance(lt, str) or lt not in LOGICAL_TYPES:
            self.bad(f"{where}: logicalType {lt!r} {SUFFIX}; supported: {', '.join(sorted(LOGICAL_TYPES))}")
            lt = None
        flags = {}
        for k in ("required", "unique", "primaryKey"):
            v = p.get(k, False)
            if not isinstance(v, bool):
                self.bad(f"{where}: {k} must be true or false")
                v = False
            flags[k] = v
        pos = p.get("primaryKeyPosition")
        pk_position = None
        if pos is not None and not _int(pos):
            self.bad(f"{where}: primaryKeyPosition must be an integer")
        elif pos is not None and not flags["primaryKey"]:
            self.bad(f"{where}: primaryKeyPosition without primaryKey: true")
        elif flags["primaryKey"]:
            if pos is not None and pos <= 0:
                self.bad(f"{where}: primaryKeyPosition must be 1 or more")
            elif pos is None:  # no position: first free one, declaration order
                pos = next(n for n in count(1) if n not in self.pk_used)
                self.pk_used.add(pos)
            pk_position = pos
        opts = self.options(lt, p["logicalTypeOptions"], where) if "logicalTypeOptions" in p else {}
        enum = self.enum(p["enum"], where) if "enum" in p else None
        quality = self.quality(p.get("quality"), where, name, names, "property") if "quality" in p else []
        return Property(name, lt, None, flags["required"], flags["unique"], pk_position, enum, opts, quality)

    # --- quality ----------------------------------------------------------------------------
    def quality(self, q, where, prop: str | None, names: list[str], level: str) -> list[Rule]:
        if not isinstance(q, list):
            self.bad(f"{where}: quality must be a list")
            return []
        out = []
        for i, r in enumerate(q):
            rule = self.rule(r, f"{where}.quality[{i}]", prop, names, level)
            if rule:
                out.append(rule)
        return out

    def rule(self, r, where, prop, names, level) -> Rule | None:
        if not isinstance(r, dict):
            self.bad(f"{where}: must be a mapping")
            return None
        typ = r.get("type")
        if typ == "custom":
            self.bad(f"{where}: type 'custom' {SUFFIX}")
            return None
        self.keys(r, "rule", where)
        rid = r.get("id")
        if rid is not None:
            if not isinstance(rid, str):
                self.bad(f"{where}: id must be a string")
            elif rid in self.rule_ids:
                self.bad(f"{where}: duplicate quality id {rid!r}")
            else:
                self.rule_ids.add(rid)
        if typ is None:
            typ = "library" if "metric" in r else None
        if typ not in ("library", "sql", "text"):
            self.bad(f"{where}: needs type library, sql or text (or a metric); got {r.get('type')!r} {SUFFIX}")
            return None
        severity = r.get("severity", "error")
        if severity not in ("error", "warning"):
            self.bad(f"{where}: severity {severity!r} {SUFFIX}; use error or warning")
            severity = "error"
        desc = r.get("description")
        if desc is not None and not isinstance(desc, str):
            self.bad(f"{where}: description must be a string")
            desc = None
        base = dict(id=rid if isinstance(rid, str) else None, severity=severity, description=desc, property=prop)
        if typ == "text":
            for k in ("metric", "arguments", "unit", "query", *OPERATORS):
                if k in r:
                    self.bad(f"{where}: key '{k}' makes no sense on a text rule {SUFFIX}")
            return Rule(kind="text", metric=None, args={}, op=None, threshold=None, unit="rows", query=None, **base)

        unit = r.get("unit", "rows")
        if unit not in ("rows", "percent"):
            self.bad(f"{where}: unit {unit!r} {SUFFIX}; use rows or percent")
            unit = "rows"
        ops = [k for k in OPERATORS if k in r]
        op = threshold = None
        if len(ops) != 1:
            self.bad(f"{where}: needs exactly one operator ({', '.join(OPERATORS)}); got {len(ops)}")
        else:
            op, threshold = ops[0], r[ops[0]]
            if op.endswith("Between"):
                good = isinstance(threshold, list) and len(threshold) == 2 and all(_num(x) for x in threshold)
                if not good:
                    self.bad(f"{where}: {op} needs a list of two numbers")
            elif not _num(threshold):
                self.bad(f"{where}: {op} needs a number, got {threshold!r}")

        if typ == "sql":
            for k in ("metric", "arguments"):
                if k in r:
                    self.bad(f"{where}: key '{k}' makes no sense on a sql rule {SUFFIX}")
            if unit == "percent":
                self.bad(f"{where}: unit percent on a sql rule {SUFFIX}")
            query = r.get("query")
            if not isinstance(query, str) or not query.strip():
                self.bad(f"{where}: sql rule needs a query")
                query = None
            else:
                self.sql(query, where, prop is not None)
            return Rule(kind="sql", metric=None, args={}, op=op, threshold=threshold, unit=unit, query=query, **base)

        if "query" in r:
            self.bad(f"{where}: key 'query' makes no sense on a library rule {SUFFIX}")
        metric = r.get("metric")
        args = r.get("arguments", {})
        if not isinstance(metric, str) or metric not in METRIC_LEVELS:
            self.bad(f"{where}: metric {metric!r} {SUFFIX}; supported: {', '.join(METRIC_LEVELS)}")
            return None
        if level not in METRIC_LEVELS[metric]:
            self.bad(f"{where}: metric {metric} is not defined at {level} level {SUFFIX}")
        if unit == "percent" and metric not in PERCENT_METRICS:
            self.bad(f"{where}: unit percent is not supported on {metric} {SUFFIX}")
        if not isinstance(args, dict):
            self.bad(f"{where}: arguments must be a mapping")
            args = {}
        self.arguments(metric, level, args, where, names)
        return Rule(kind="library", metric=metric, args=dict(args), op=op, threshold=threshold, unit=unit,
                    query=None, **base)

    def arguments(self, metric, level, args, where, names):
        allowed = {"missingValues": {"missingValues"}, "invalidValues": {"validValues", "pattern"},
                   "duplicateValues": {"properties"} if level == "schema" else set()}.get(metric, set())
        for k in args:
            if k not in allowed:
                self.bad(f"{where}: arguments.{k} is not supported for {metric} at {level} level {SUFFIX}")
        for k in ("missingValues", "validValues"):
            if k in args and k in allowed:
                v = args[k]
                if not (isinstance(v, list) and v):
                    self.bad(f"{where}: arguments.{k} must be a non-empty list")
                elif not all(_scalar(x) for x in v):
                    self.bad(f"{where}: arguments.{k} entries must be strings or numbers")
        if metric == "invalidValues":
            if "validValues" not in args and "pattern" not in args:
                self.bad(f"{where}: invalidValues needs arguments.validValues or arguments.pattern")
            if "pattern" in args:
                err = _regex_error(args["pattern"]) if isinstance(args["pattern"], str) else "must be a string"
                if err:
                    self.bad(f"{where}: arguments.pattern invalid: {err}")
        if metric == "duplicateValues" and level == "schema":
            props = args.get("properties")
            if not (isinstance(props, list) and props and all(isinstance(x, str) for x in props)):
                self.bad(f"{where}: schema-level duplicateValues needs arguments.properties (list of names)")
            else:
                for x in props:
                    if x not in names:
                        self.bad(f"{where}: arguments.properties names unknown property {x!r}")

    def sql(self, query: str, where: str, has_property: bool):
        if "${" in query:
            self.bad(f"{where}: placeholder '${{...}}' {SUFFIX}")
        for name in PLACEHOLDER.findall(query):
            if name not in ("object", "property"):
                self.bad(f"{where}: placeholder '{{{name}}}' {SUFFIX}; only {{object}} and {{property}}")
            elif name == "property" and not has_property:
                self.bad(f"{where}: {{property}} in a schema-level rule")
        probe = query.replace("{object}", '"o"').replace("{property}", '"p"')
        try:
            stmts = duckdb.extract_statements(probe)
        except duckdb.Error as e:
            self.bad(f"{where}: query is not valid SQL: {str(e).splitlines()[0]}")
            return
        if len(stmts) != 1:
            self.bad(f"{where}: query must be exactly one statement, got {len(stmts)} {SUFFIX}")
        elif str(stmts[0].type).rsplit(".", 1)[-1] != "SELECT":
            self.bad(f"{where}: query must be a read-only SELECT or WITH {SUFFIX}")

    # --- freshness --------------------------------------------------------------------------
    def freshness(self, sla, obj: str, columns: list[str]) -> Freshness | None:
        if not isinstance(sla, list):
            self.bad("slaProperties: must be a list")
            return None
        found: list[Freshness] = []
        for i, e in enumerate(sla):
            where = f"slaProperties[{i}]"
            if not isinstance(e, dict):
                self.bad(f"{where}: must be a mapping")
                continue
            self.keys(e, "sla", where)
            if e.get("property") != "freshness":
                self.bad(f"{where}: property {e.get('property')!r} {SUFFIX}; only 'freshness' is supported")
                continue
            ok = True
            value, unit, element = e.get("value"), e.get("unit"), e.get("element")
            if not _int(value) or value <= 0:
                self.bad(f"{where}: freshness value must be a positive integer, got {value!r}")
                ok = False
            if not isinstance(unit, str) or unit not in FRESHNESS_UNITS:
                self.bad(f"{where}: freshness unit {unit!r} {SUFFIX}; use d/day/days, h/hr/hour/hours, "
                         "min/minute/minutes")
                ok = False
            col = None
            if not isinstance(element, str) or not element.startswith(obj + "."):
                self.bad(f"{where}: element must be '{obj}.<column>', got {element!r}")
                ok = False
            else:
                col = element[len(obj) + 1:]
                if col not in columns:
                    self.bad(f"{where}: element names unknown column {col!r}")
                    ok = False
            if ok:
                try:
                    found.append(Freshness(col, dt.timedelta(**{FRESHNESS_UNITS[unit]: value})))
                except OverflowError:
                    self.bad(f"{where}: freshness value {value!r} is too large")
        if len(found) > 1:
            self.bad(f"slaProperties: {len(found)} freshness entries; only one is supported {SUFFIX}")
            return None
        return found[0] if found else None


def load(path: str, server: str | None = None) -> Contract:
    w = _Walker()
    try:
        with open(path, encoding="utf-8") as f:
            doc = yaml.load(f, Loader=_Loader)
    except OSError as e:
        raise ContractError([f"cannot read contract: {e}"]) from None
    except (yaml.YAMLError, ValueError, TypeError) as e:  # ValueError: bad UTF-8, 2024-02-30; TypeError: list key
        raise ContractError([f"invalid YAML: {str(e).replace(chr(10), ' ')}"]) from None
    if not isinstance(doc, dict):
        raise ContractError(["contract must be a YAML mapping"])

    w.keys(doc, "top", "contract")
    if not isinstance(doc.get("apiVersion"), str) or doc["apiVersion"] not in API_VERSIONS:
        w.bad(f"apiVersion {doc.get('apiVersion')!r} {SUFFIX}; supported: v3.0.0 to v3.2.0")
    if doc.get("kind") != "DataContract":
        w.bad(f"kind must be 'DataContract', got {doc.get('kind')!r}")
    for k in ("id", "version"):
        if not isinstance(doc.get(k), str) or not doc[k]:
            w.bad(f"{k} is required and must be a string (quote it in YAML)")

    srv = w.servers(doc["servers"], server) if "servers" in doc else (w.bad("servers: required") or None)

    obj_name, props, quality, fresh = "", [], [], None
    schema = doc.get("schema")
    if not isinstance(schema, list) or not schema:
        w.bad("schema: must be a list with exactly one object")
    else:
        if len(schema) > 1:
            w.bad(f"schema: {len(schema)} objects, exactly one allowed {SUFFIX}")
        obj = schema[0]
        if not isinstance(obj, dict):
            w.bad("schema[0]: must be a mapping")
        else:
            w.keys(obj, "object", "schema[0]")
            obj_name = obj.get("name")
            if not isinstance(obj_name, str) or not obj_name:
                w.bad("schema[0]: 'name' is required")
                obj_name = ""
            plist = obj.get("properties")
            if not isinstance(plist, list) or not plist:
                w.bad("schema[0]: 'properties' must be a non-empty list")
                plist = []
            names = [p["name"] for p in plist if isinstance(p, dict) and isinstance(p.get("name"), str)]
            by_fold: dict[str, list[str]] = {}
            for n in names:  # DuckDB identifiers are case-insensitive: `id` and `ID` cannot both be columns
                by_fold.setdefault(n.casefold(), []).append(n)
            for group in by_fold.values():
                if len(group) > 1:
                    w.bad(f"schema[0]: duplicate property names {', '.join(map(repr, group))} "
                          "(compared case-insensitively, like DuckDB column names)")
            explicit = [p["primaryKeyPosition"] for p in plist if isinstance(p, dict)
                        and p.get("primaryKey") is True and _int(p.get("primaryKeyPosition"))
                        and p["primaryKeyPosition"] > 0]
            for n, c in sorted(Counter(explicit).items()):
                if c > 1:
                    w.bad(f"schema[0]: primaryKeyPosition {n} used by {c} properties")
            w.pk_used.update(explicit)
            props = [x for i, p in enumerate(plist) if (x := w.prop(p, i, names))]
            if "quality" in obj:
                quality = w.quality(obj["quality"], "schema[0]", None, names, "schema")
            if "slaProperties" in doc:
                fresh = w.freshness(doc["slaProperties"], obj_name, names)

    if w.problems:
        raise ContractError(w.problems)
    return Contract(doc["id"], doc["version"], obj_name, srv, props, quality, fresh)
