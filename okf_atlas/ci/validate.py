#!/usr/bin/env python3
"""Validate the atlas bundle against the schemas (ADR 0007 §9, ADR 0009 §5).

Usage:
    atlas validate [--atlas atlas] [--schemas schemas] [--strict]
                           [--format text|json] [--max-per-rule N]
                           [--examples] [--now TIMESTAMP]

  --atlas         the OKF bundle to validate (default: atlas/ of this repository).
  --schemas       the schema folder (default: schemas/ of this repository).
  --strict        warnings fail too (exit 1).
  --format        text (default) or json.
  --max-per-rule  text output only: print at most N warnings per rule, then one
                  "… and M more" line for that rule (default 10; 0 prints all).
                  Errors are never capped; --format json always lists every
                  finding.
  --examples      validate the fictional entities of schemas/examples/ instead
                  of a bundle (the default --atlas becomes schemas/examples).
                  See "Examples mode" below.
  --now           instant used for "stale_after has passed" (default: the
                  clock); ISO 8601 with an offset. For reproducible runs and tests.

Exit status: 0 no error (warnings allowed); 1 at least one error, or at least
one warning with --strict; 2 usage error or unreadable input (missing folder,
schema or vocabulary file that is not valid JSON, unreadable thresholds).
The cap changes what is printed, never the exit status or the counts.

Text output: one line per finding, sorted,
    <severity> <entity-id or file>: <field>: <message> [<rule-id>]
with warnings capped per rule (--max-per-rule): the first N of a rule in sorted
order are printed and the rest are counted on a line
    … and <M> more warning(s) [<rule-id>] (...)
then a count per rule that has findings (`summary rule <rule-id>: ...`, always
complete), a count per type, and the total. A finding never prints a field
value from an entity (a value could be a secret); it names the field, the list
index or the body line, and the rule. Entity IDs, schema field names and schema
enum values are printed.

What is checked
---------------
1. Bundle structure (ADR 0002, OKF v0.2): `index.md` at the root declares
   `okf_version: "0.2"`; `log.md` exists and follows schemas/log-format.md
   (`ci/lib/atlas_log.py`); every other `.md` file except the reserved
   `index.md` / `log.md` (reserved at any level: the root and per-type
   indexes that `ci/build_index.py` generates, and any deeper one) is an
   entity whose ID is its path without `.md`, matches `lib.bundle.ID_PATTERN`,
   and sits in a folder that has a `<type>.schema.json`. IDs are unique by
   construction (they are file paths). An `index.md` below the root is not
   read at all: its links are written by the index script, not by people
   (`build_index.py` refuses a hand-written one).
2. The frontmatter parses with `ci/lib/frontmatter.py`.
3. Schema conformance: the type schema, which `$ref`s common.schema.json,
   evaluated by `ci/lib/jsonschema_subset.py`. The schemas themselves are
   checked first: unsupported keyword, `publishable` marker, `x-vocab` file,
   `x-relation` list, `x-rules` entries (an unknown rule id is an error).
4. `x-vocab`, 5. `x-relation`, 6. every `x-rules` entry: see RULES below.
7. Body links (ADR 0002 §6): bundle-absolute `/type/slug.md` links must
   resolve to an entity (to an alias: warning); wikilinks, relative links and
   `<citation_prefix>:` citations (`atlas.json`) and the bare `atlas:` of
   contract 1 are errors. Fenced and inline code is skipped. A link to
   an index is valid when the file exists; a link to the root index
   (`/index.md`) or to a type index (`/repo/index.md`) is also valid when the
   folder exists, since `ci/build_index.py` writes those there. A deeper
   `index.md` and `log.md` need the file.
8. Local filesystem paths and secrets are NOT checked here: `ci/scan_secrets.py`
   (`atlas scan`) already scans `atlas/` for them (rule `local-path`, ADR 0010).
9. Index freshness (ADR 0009 §1) is NOT checked here: it is
   `atlas index --check` (`atlas index --check`), its own CI job.

Orphans (ADR 0009 §5)
---------------------
"Entities nothing points to, where the type expects a parent". Relations are
stored on the child side only (ADR 0003 §5), so an orphan is found from the
other entities' relation fields. The table is declarative, in the type
schemas' `x-rules`: rule `orphan-no-parent` (an entity whose optional parent
relation, the `x-relation` fields among `fields`, is empty) and rule
`orphan-no-child` (a container nothing points to). Both read:
  * `inbound`: the `<type>.<field>` relations that count as pointing to the
    entity (a relation written to an alias of the entity counts too; a
    relation from the entity to itself does not). Required and non-empty for
    `orphan-no-child`; optional for `orphan-no-parent`, whose parent is stored
    on the entity itself (`repo.part_of`: no type lists repositories);
  * `exempt`: field -> values that exempt the entity (decommissioned, an
    archived repo, a saas tool, a network-link service...).
The schema check verifies that each `inbound` entry is an `x-relation` field
whose targets include the type, and that `exempt` names fields of `fields`;
a malformed table is a `schema-rule` error and that rule is not run.
Types with no orphan rule: `deployment` and `alert` have required parents, so
they cannot be orphans. Not run in --examples mode (no bundle to look in).

Unwatched production deployments
--------------------------------
Rule `prod-deployment-unwatched` (deployment schema, warning): a deployment
whose `environment` is `prod` (PROD_ENVIRONMENT; the schema check verifies
the value is in the field's enum) and that is not decommissioned needs an
alert that is not decommissioned whose `watches` names the deployment, or
names the service or tool in the deployment's `of` (an alert on a service or
a tool covers its deployments). Relations written to an alias count. Its
semantics are in code, not in the schema entry (no `inbound` / `exempt`).
Not run in --examples mode.

Rules declared in the schemas but not run per entity
----------------------------------------------------
  publishable-marked: checked on the schema files while loading them.
  public-unconfirmed-filtered: an export rule. `ci/build_exports.py` enforces
  it by dropping from the public `unconfirmed` every name that is not a
  publishable field; it is a transformation, not something an entity can get
  wrong, so this validator only accepts the declaration (RULES kind "export").

Rules that are not in the schemas
---------------------------------
  stale-after-passed (warning): `now >= stale_after` on an entity that is not
  decommissioned (ADR 0008 §2). Staleness is ADR 0008's scheduled job and
  stale entities are still exported, so it never fails without --strict.
  Pending a decision.

Examples mode (--examples)
--------------------------
schemas/examples/ holds loose fictional entities (`repo.md`, `tool.md`...),
not a bundle. With --examples every `*.md` directly in the folder except
README.md is validated with these relaxations, and only these:
  * no `index.md` / `log.md` checks; files have no ID, so findings name the
    file, the schema is chosen from the `type` field, and the ID, slug and
    `type-matches-folder` checks are skipped;
  * a vocabulary code starting with `example-` is accepted (the examples'
    README: "the `example-*` codes exist nowhere"); real codes are still
    checked against schemas/vocab/;
  * relation targets, body links and the account named by an `aws:` source
    are not looked up (the examples link to entities that are assumed to
    exist); they must still be well-formed IDs of an allowed type.
The engine's tests run it (tests/ci/test_validate.py) so the examples stay valid.

Python standard library only (ADR 0009).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, NamedTuple, Optional

CI = Path(__file__).resolve().parent
from okf_atlas.ci.lib import atlas_log, bundle, frontmatter  # noqa: E402
from okf_atlas.ci.lib import config as atlas_config  # noqa: E402
from okf_atlas.ci.lib import overlay as schema_overlay  # noqa: E402
from okf_atlas.ci.lib import root as atlas_root  # noqa: E402
from okf_atlas.ci.lib import schema_home  # noqa: E402
from okf_atlas.ci.lib import stale  # noqa: E402
from okf_atlas.ci.lib import status as status_rule  # noqa: E402
from okf_atlas.ci.lib import zones as zones_lib  # noqa: E402
from okf_atlas.ci.lib import jsonschema_subset as js  # noqa: E402

ERROR, WARNING = "error", "warning"
COMMON = "common.schema.json"
SUFFIX = ".schema.json"
EXAMPLE_CODE_PREFIX = "example-"
OKF_VERSION = "0.2"

# Non-standard keywords the schemas may carry, and where (jsonschema_subset places).
EXTENSIONS = {
    "publishable": {js.PROPERTY},
    "x-vocab": {js.PROPERTY},
    "x-relation": {js.PROPERTY},
    "x-rules": {js.ROOT},
    "x-public-derived": {js.ROOT},
}

# How `natural-key-unique` reads its `fields`, per type. "each": no two entities
# share any one of the fields; "together": no two share all of them, when all
# are set; a tuple of field groups: no two share all the fields of any one
# group (each group a subset of `fields`). A schema declaring the rule on
# another type is an error until its semantics are added here.
NATURAL_KEY_MODE = {"repo": (("resource",), ("forge", "forge_id")),   # ADR 0011 §2
                    "cloud-account": "each", "deployment": "together"}

# Keys of an x-rules entry, and the extra keys some rules take.
RULE_KEYS = {"id", "severity", "fields", "source", "description"}
ORPHAN_RULES = ("orphan-no-parent", "orphan-no-child")
RULE_EXTRA_KEYS = {rid: {"inbound", "exempt"} for rid in ORPHAN_RULES}

# Rule prod-deployment-unwatched: the deployment type it applies to and the
# value of its `environment` enum that means production.
UNWATCHED_RULE = "prod-deployment-unwatched"
UNWATCHED_TYPE = "deployment"
PROD_ENVIRONMENT = "prod"

# A property whose pattern starts with this is a date or timestamp field
# (rule timestamps-are-real-instants reads the field list from the schemas).
DATE_PATTERN_PREFIX = "^[0-9]{4}-[0-9]{2}-[0-9]{2}"
DEFAULT_MAX_PER_RULE = 10

_TIMESTAMP = re.compile(r"^([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})"
                        r"(?:\.([0-9]+))?(Z|([+-])([0-9]{2}):([0-9]{2}))$")
_DATE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
_TWELVE_DIGITS = re.compile(r"[0-9]{12}")
_USER_SOURCE = re.compile(r"^user:([0-9]{4}-[0-9]{2}-[0-9]{2})$")


class LoadError(Exception):
    """Unreadable input: exit 2."""


class Finding(NamedTuple):
    severity: str
    subject: str     # entity ID, or file (atlas/log.md, schemas/x.schema.json, examples/x.md)
    field: str       # field path, "body", "frontmatter" or "-"
    rule: str
    message: str
    group: str       # entity type for the summary; "" for a file that is not an entity

    def text(self) -> str:
        return f"{self.severity} {self.subject}: {self.field}: {self.message} [{self.rule}]"


class Entity:
    def __init__(self, eid, subject, folder, path):
        self.id: Optional[str] = eid          # None in examples mode
        self.subject: str = subject
        self.folder: Optional[str] = folder   # first ID segment; None in examples mode
        self.path: Path = path
        self.type: Optional[str] = None       # schema type used to validate it
        self.data: Optional[dict] = None      # None when the frontmatter did not parse
        self.body: str = ""
        self.body_line: int = 1


# ---------------------------------------------------------------------------
# Schemas

class Schemas:
    """The schema set, the vocabularies and the thresholds, with their own problems."""

    def __init__(self, schemas_dir: Path):
        self.dir = schemas_dir
        self.label = schemas_dir.name or str(schemas_dir)
        self.problems: list = []          # Finding
        if not schemas_dir.is_dir():
            raise LoadError(f"{schemas_dir}: no such schema folder")
        base = schema_home.base_dir(schemas_dir)   # the engine's, unless the atlas holds a copy
        common_path = base / COMMON
        if not common_path.is_file():
            raise LoadError(f"{common_path}: missing")
        self.common = self._read(common_path)
        self.types: dict = {}
        for path in sorted(base.glob("*" + SUFFIX)):
            if path.name != COMMON:
                self.types[path.name[: -len(SUFFIX)]] = self._read(path)
        if not self.types:
            raise LoadError(f"{base}: no <type>{SUFFIX} file")
        # The atlas's own enum values (schemas/overlay.json, ADR 0001, decision 8).
        try:
            merged = schema_overlay.apply({"common": self.common, **self.types},
                                          schema_overlay.load(schemas_dir))
        except schema_overlay.OverlayError as e:
            raise LoadError(str(e)) from None
        self.common = merged.pop("common")
        self.types = merged
        self.files = {COMMON: self.common, **{t + SUFFIX: s for t, s in self.types.items()}}
        self.vocab: dict = {}
        self.broken_rules: set = set()   # (type, rule id) declared wrongly: not run
        self._check_documents()
        self.props = {t: self._merged_props(t) for t in self.types}
        self.required = {t: set(self.common.get("required", [])) | set(s.get("required", []))
                         for t, s in self.types.items()}
        self.rules = {t: self._rules_for(t) for t in self.types}
        self.date_paths = {t: _date_paths(self.props[t]) for t in self.types}
        self.actor_pattern = (self.common.get("properties", {}).get("verified", {})
                              .get("items", {}).get("properties", {}).get("by", {})
                              .get("pattern", r"^$"))
        try:
            self.thresholds = stale.load_thresholds(self.dir)
        except stale.StaleError as e:
            raise LoadError(str(e)) from None

    def _read(self, path: Path) -> dict:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise LoadError(f"{path}: cannot read schema: {e}") from None
        if not isinstance(data, dict):
            raise LoadError(f"{path}: a schema must be a JSON object")
        return data

    def problem(self, file: str, where: str, rule: str, message: str) -> None:
        self.problems.append(Finding(ERROR, f"{self.label}/{file}", where or "-", rule,
                                     message, ""))

    def resolve(self, ref: str) -> dict:
        if ref in self.files:
            return self.files[ref]
        raise KeyError(ref)

    def vocab_codes(self, stem: str) -> Optional[set]:
        if stem not in self.vocab:
            path = self.dir / "vocab" / f"{stem}.json"
            if not path.is_file():
                self.vocab[stem] = None
            else:
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError) as e:
                    raise LoadError(f"{path}: cannot read vocabulary: {e}") from None
                self.vocab[stem] = self._vocab_codes(stem, data)
        return self.vocab[stem]

    def _vocab_codes(self, stem: str, data: Any) -> set:
        file = f"vocab/{stem}.json"
        values = data.get("values") if isinstance(data, dict) else None
        if not isinstance(values, list):
            self.problem(file, "values", "vocab-file", "a vocabulary is an object with a "
                                                       "'values' list (schemas/vocab/README.md)")
            return set()
        codes = []
        for i, v in enumerate(values):
            if not (isinstance(v, dict) and isinstance(v.get("code"), str)
                    and isinstance(v.get("label"), str)):
                self.problem(file, f"values[{i}]", "vocab-file",
                             "each value needs a string code and label")
                continue
            if set(v) - {"code", "label", "note"}:
                self.problem(file, f"values[{i}]", "vocab-file",
                             "keys other than code, label and note")
            codes.append(v["code"])
        if len(set(codes)) != len(codes):
            self.problem(file, "values", "vocab-file", "duplicate code")
        if codes != sorted(codes):
            self.problem(file, "values", "vocab-file", "values are not sorted by code")
        if "unknown" in codes:
            self.problem(file, "values", "vocab-file", "unknown must not be listed; the "
                                                       "validator accepts it for required fields")
        return set(codes)

    # -- static checks of the schema documents ------------------------------

    def _check_documents(self) -> None:
        for file, schema in self.files.items():
            for p in js.check_schema(schema, EXTENSIONS):
                self.problem(file, p.where, "schema-keyword", p.message)
            if file != COMMON:
                if schema.get("$ref") != COMMON:
                    self.problem(file, "/$ref", "schema-keyword",
                                 f"a type schema must $ref {COMMON}")
                const = schema.get("properties", {}).get("type", {}).get("const")
                if const != file[: -len(SUFFIX)]:
                    self.problem(file, "/properties/type/const", "schema-keyword",
                                 "must equal the type name of the file")
            elif "$ref" in schema:
                self.problem(file, "/$ref", "schema-keyword", f"{COMMON} must not use $ref")
            props = schema.get("properties", {})
            if not isinstance(props, dict):
                continue
            for name, prop in props.items():
                if not isinstance(prop, dict):
                    continue
                where = f"/properties/{name}"
                # Rule publishable-marked (ADR 0005 §2).
                if not isinstance(prop.get("publishable"), bool):
                    self.problem(file, where, "publishable-marked",
                                 "property has no boolean publishable marker")
                if "x-vocab" in prop:
                    stem = prop["x-vocab"]
                    if not isinstance(stem, str) or not re.match(r"^[a-z0-9-]+$", stem):
                        self.problem(file, where + "/x-vocab", "schema-keyword",
                                     "x-vocab is the stem of a schemas/vocab/ file")
                    elif self.vocab_codes(stem) is None:
                        self.problem(file, where + "/x-vocab", "schema-keyword",
                                     f"schemas/vocab/{stem}.json does not exist")
                if "x-relation" in prop:
                    rel = prop["x-relation"]
                    ok = rel == "*" or (isinstance(rel, list) and rel and all(
                        isinstance(t, str) and t in self.types for t in rel))
                    if not ok:
                        self.problem(file, where + "/x-relation", "schema-keyword",
                                     'x-relation is "*" or a non-empty list of entity types')
            self._check_rules(file, schema)

    def _check_rules(self, file: str, schema: dict) -> None:
        rules = schema.get("x-rules", [])
        if not isinstance(rules, list):
            self.problem(file, "/x-rules", "schema-rule", "x-rules must be a list")
            return
        own = set(schema.get("properties", {})) | set(self.common.get("properties", {}))
        seen = set()
        common_ids = ({r.get("id") for r in self.common.get("x-rules", []) if isinstance(r, dict)}
                      if file != COMMON else set())
        tname = file[: -len(SUFFIX)]
        for i, r in enumerate(rules):
            where = f"/x-rules/{i}"
            rid = r.get("id") if isinstance(r, dict) else None
            extra = RULE_EXTRA_KEYS.get(rid, set()) if isinstance(rid, str) else set()
            if not isinstance(r, dict) or not RULE_KEYS <= set(r) or set(r) - RULE_KEYS - extra:
                self.problem(file, where, "schema-rule", "an x-rules entry has exactly the keys "
                                                         "id, severity, fields, source, description"
                             + (f" (and optionally {', '.join(sorted(extra))})" if extra else ""))
                continue
            if not isinstance(rid, str) or rid not in RULES:
                self.problem(file, where, "schema-rule", f"unknown rule id {rid!r}: "
                                                         "ci/validate.py does not implement it")
                continue
            if rid in seen or rid in common_ids:
                self.problem(file, where, "schema-rule", f"rule {rid!r} declared twice for "
                                                         "the same type")
            seen.add(rid)
            if r["severity"] not in (ERROR, WARNING):
                self.problem(file, where, "schema-rule", "severity is error or warning")
            fields = r["fields"]
            if not (isinstance(fields, list) and fields
                    and all(f == "*" or f in own for f in fields)):
                self.problem(file, where, "schema-rule",
                             'fields lists "*" or property names of the schema')
            if rid == "natural-key-unique" and file != COMMON and tname not in NATURAL_KEY_MODE:
                self.problem(file, where, "schema-rule", f"natural-key-unique on {tname}: "
                             "add its semantics to NATURAL_KEY_MODE in ci/validate.py")
            if RULES[rid][0] == "type" and file == COMMON:
                self.problem(file, where, "schema-rule", f"rule {rid!r} applies to a type "
                                                         "schema only")
            elif rid in ORPHAN_RULES:
                for message in self._orphan_rule_problems(tname, r):
                    self.problem(file, where, "schema-rule", message)
                    self.broken_rules.add((tname, rid))
            elif rid == UNWATCHED_RULE:
                for message in self._unwatched_rule_problems(tname):
                    self.problem(file, where, "schema-rule", message)
                    self.broken_rules.add((tname, rid))

    def _unwatched_rule_problems(self, tname: str):
        """prod-deployment-unwatched: on the deployment schema, whose environment
        enum holds the production value, with an alert type that can watch it."""
        if tname != UNWATCHED_TYPE:
            yield f"{UNWATCHED_RULE} applies to the {UNWATCHED_TYPE} schema only"
            return
        env = self.types[tname].get("properties", {}).get("environment")
        enum = env.get("enum") if isinstance(env, dict) else None
        if not (isinstance(enum, list) and PROD_ENVIRONMENT in enum):
            yield (f"{UNWATCHED_RULE} needs {PROD_ENVIRONMENT!r} in the enum of environment "
                   "(PROD_ENVIRONMENT in ci/validate.py)")
        watches = self.types.get("alert", {}).get("properties", {}).get("watches")
        targets = watches.get("x-relation") if isinstance(watches, dict) else None
        if not (targets == "*" or (isinstance(targets, list) and tname in targets)):
            yield f"{UNWATCHED_RULE} needs alert.watches, an x-relation that can name a {tname}"

    def _orphan_rule_problems(self, tname: str, r: dict):
        """The orphan table of one type schema (ADR 0009 §5): inbound and exempt."""
        props = {**self.common.get("properties", {}), **self.types[tname].get("properties", {})}
        fields = r["fields"] if isinstance(r["fields"], list) else []
        inbound = r.get("inbound", [])
        if not isinstance(inbound, list) or (r["id"] == "orphan-no-child" and not inbound):
            yield "inbound is a list of <type>.<field> (non-empty for orphan-no-child)"
            inbound = []
        for item in inbound:
            src_type, _dot, src_field = item.partition(".") if isinstance(item, str) else ("", "", "")
            src = {**self.common.get("properties", {}),
                   **self.types.get(src_type, {}).get("properties", {})}.get(src_field)
            targets = src.get("x-relation") if isinstance(src, dict) else None
            if src_type not in self.types or targets is None:
                yield f"inbound {item!r} is not an x-relation field of a type schema"
            elif targets != "*" and tname not in targets:
                yield f"inbound {item!r} cannot point to a {tname}"
        if r["id"] == "orphan-no-parent" and not any(
                isinstance(props.get(f), dict) and "x-relation" in props[f] for f in fields):
            yield "orphan-no-parent lists at least one x-relation field (the parent) in fields"
        exempt = r.get("exempt", {})
        if not isinstance(exempt, dict):
            yield "exempt is an object: field -> list of values"
            return
        for name, values in exempt.items():
            if name not in fields:
                yield f"exempt field {name!r} is not listed in fields"
            if not (isinstance(values, list) and values
                    and all(isinstance(x, (str, bool, int)) for x in values)):
                yield f"exempt {name!r} is a non-empty list of scalar values"
                continue
            enum = props.get(name, {}).get("enum") if isinstance(props.get(name), dict) else None
            if isinstance(enum, list) and any(x not in enum for x in values):
                yield f"exempt {name!r} lists a value outside the field's enum"

    def _merged_props(self, tname: str) -> dict:
        out = {}
        for name, prop in self.common.get("properties", {}).items():
            out[name] = dict(prop) if isinstance(prop, dict) else {}
        for name, prop in self.types[tname].get("properties", {}).items():
            if isinstance(prop, dict):
                merged = dict(out.get(name, {}))
                merged.update(prop)
                out[name] = merged
        return out

    def _rules_for(self, tname: str) -> dict:
        out = {}
        for src in (self.common, self.types[tname]):
            for r in src.get("x-rules", []) if isinstance(src.get("x-rules"), list) else []:
                if (isinstance(r, dict) and r.get("id") in RULES and r.get("id") not in out
                        and (tname, r.get("id")) not in self.broken_rules):
                    sev = r.get("severity")
                    out[r["id"]] = {**r, "severity": sev if sev in (ERROR, WARNING) else ERROR}
        return out


# ---------------------------------------------------------------------------
# Helpers

def parse_instant(value: Any):
    """(shape_ok, datetime or None). shape_ok is False when the value is not an
    ISO 8601 timestamp with an offset; datetime is None when it has the shape
    but is not a real instant (month 13, 25:00, offset +24:00...)."""
    if not isinstance(value, str):
        return False, None
    m = _TIMESTAMP.match(value)
    if not m:
        return False, None
    y, mo, d, hh, mi, ss, frac, z, sign, oh, om = m.groups()
    try:
        if z == "Z":
            tz = timezone.utc
        else:
            if int(oh) > 23 or int(om) > 59:
                return True, None
            delta = timedelta(hours=int(oh), minutes=int(om))
            tz = timezone(-delta if sign == "-" else delta)
        micro = int((frac or "0")[:6].ljust(6, "0"))
        return True, datetime(int(y), int(mo), int(d), int(hh), int(mi), int(ss), micro, tz)
    except ValueError:
        return True, None


def _real_date(value: str) -> bool:
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        return False
    return True


def _values(value: Any, field: str):
    """(path, string) for a string or each string item of a list."""
    if isinstance(value, str):
        yield field, value
    elif isinstance(value, list):
        for i, v in enumerate(value):
            if isinstance(v, str):
                yield f"{field}[{i}]", v


def _date_paths(props: dict) -> list:
    """Paths of the date and timestamp fields of a type: every property, nested
    ones included, whose pattern starts with DATE_PATTERN_PREFIX. A path is a
    tuple of property names, with "[]" for "each item of the array"."""
    out = []

    def walk(schema, path):
        if not isinstance(schema, dict):
            return
        pattern = schema.get("pattern")
        if isinstance(pattern, str) and pattern.startswith(DATE_PATTERN_PREFIX):
            out.append(path)
        nested = schema.get("properties")
        if isinstance(nested, dict):
            for name, sub in nested.items():
                walk(sub, path + (name,))
        walk(schema.get("items"), path + ("[]",))

    for name, prop in props.items():
        walk(prop, (name,))
    return sorted(out)


def _at_path(data: Any, path: tuple, label: str = ""):
    """(label, value) for each value of `data` at `path` (see _date_paths)."""
    if not path:
        yield label, data
        return
    head, rest = path[0], path[1:]
    if head == "[]":
        if isinstance(data, list):
            for i, x in enumerate(data):
                yield from _at_path(x, rest, f"{label}[{i}]")
    elif isinstance(data, dict) and head in data:
        yield from _at_path(data[head], rest, f"{label}.{head}" if label else head)


def _is_set(value: Any) -> bool:
    return value not in (None, "", [], {})


def _strip_code(body: str) -> list:
    """Body lines with fenced code blocks blanked and inline code spans removed."""
    out, fence = [], None
    for line in body.split("\n"):
        m = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
        if fence:
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence):
                fence = None
            out.append("")
            continue
        if m:
            fence = m.group(1)
            out.append("")
            continue
        out.append(re.sub(r"(`+)(?:(?!\1).)+?\1", lambda s: " " * len(s.group(0)), line))
    return out


_LINK = re.compile(r"\[(?:[^\[\]]|\[[^\[\]]*\])*\]\(\s*(<[^>]*>|[^\s)]*)")
_REF_DEF = re.compile(r"^ {0,3}\[([^\]^][^\]]*)\]:\s*(\S+)")
_WIKILINK = re.compile(r"\[\[[^\]\n]*\]\]")
_FOOTNOTE = re.compile(r"\[\^([^\]\s]+)\]")
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")


# ---------------------------------------------------------------------------
# Validator

class Validator:
    def __init__(self, atlas_dir: Path, schemas: Schemas, examples: bool, now: datetime,
                 config: atlas_config.Config):
        self.atlas = atlas_dir
        self.config = config
        self.label = atlas_dir.name or str(atlas_dir)
        self.s = schemas
        self.examples = examples
        self.now = now
        self.findings: list = list(schemas.problems)
        self.entities: list = []
        self.by_id: dict = {}
        self.alias_of: dict = {}          # alias -> [entity]
        self.account_names: set = set()

    # -- reporting -----------------------------------------------------------

    def add(self, severity, subject, field, rule, message, group=""):
        self.findings.append(Finding(severity, subject, field or "-", rule, message, group))

    def flag(self, e: Entity, rule: str, field: str, message: str, severity=None):
        sev = severity or self.s.rules[e.type][rule]["severity"]
        self.add(sev, e.subject, field, rule, message, e.type or e.folder or "")

    def file_finding(self, rel: str, field: str, rule: str, message: str, severity=ERROR):
        self.add(severity, f"{self.label}/{rel}", field, rule, message, "")

    # -- discovery -----------------------------------------------------------

    def run(self) -> list:
        if not self.atlas.is_dir():
            raise LoadError(f"{self.atlas}: no such folder")
        if self.examples:
            files = sorted(p for p in self.atlas.glob("*.md")
                           if p.is_file() and p.name not in {"README.md", *bundle.RESERVED})
            for p in files:
                self.entities.append(Entity(None, f"{self.label}/{p.name}", None, p))
        else:
            self.check_root_index()
            self.check_log()
            for ef in bundle.entity_files(self.atlas):
                e = Entity(ef.id, ef.id, ef.folder, ef.path)
                self.entities.append(e)
                self.by_id[ef.id] = e
        for e in self.entities:
            self.load(e)
        self.index_entities()
        for e in self.entities:
            if e.data is not None and e.type is not None:
                self.check_entity(e)
        self.check_cross()
        return self.findings

    def check_root_index(self) -> None:
        path = self.atlas / "index.md"
        if not path.is_file():
            self.file_finding("index.md", "-", "okf-version", "missing: the bundle root "
                              f"index.md declares okf_version: \"{OKF_VERSION}\"")
            return
        try:
            doc = frontmatter.read_file(path)
        except frontmatter.FrontmatterError as e:
            self.file_finding("index.md", "frontmatter", "frontmatter", self._fm_message(e))
            return
        if doc.data.get("okf_version") != OKF_VERSION:
            self.file_finding("index.md", "okf_version", "okf-version",
                              f"must be the string \"{OKF_VERSION}\" (ADR 0002 §1)")

    def check_log(self) -> None:
        path = self.atlas / "log.md"
        if not path.is_file():
            self.file_finding("log.md", "-", "log-format", "missing (ADR 0002 §7)")
            return
        try:
            text = path.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            self.file_finding("log.md", "-", "log-format", "not readable as UTF-8")
            return
        roles = self.s.vocab_codes("roles") or set()
        for line, msg in atlas_log.check(text, types=self.s.types,
                                         actor_pattern=self.s.actor_pattern, roles=roles,
                                         collectors=self.config.collectors,
                                         sources=self.config.migration_sources):
            self.file_finding("log.md", f"line {line}", "log-format", msg)

    def _fm_message(self, err: frontmatter.FrontmatterError) -> str:
        """The reader's message, with quoted values redacted (they may be secrets)."""
        names = set()
        for props in self.s.props.values():
            names |= set(props)
        names.add("okf_version")

        def redact(m):
            inner = m.group(0)[1:-1]
            if inner in names or len(inner) <= 3:
                return m.group(0)
            return m.group(0)[0] + inner[:4] + "…" + m.group(0)[0]
        msg = re.sub(r"'[^']*'|\"[^\"]*\"", redact, err.message)
        return f"line {err.line}: {msg}" if err.line else msg

    def load(self, e: Entity) -> None:
        if not self.examples:
            if not bundle.ID_RE.match(e.id):
                self.add(ERROR, e.subject, "-", "entity-id",
                         "the path is not a valid entity ID: a type folder, then lowercase "
                         "letters, digits and hyphens; repo/ IDs have two or more segments "
                         "(ADR 0002 §4)", e.folder or "")
            if e.folder in self.s.types:
                e.type = e.folder
            else:
                self.add(ERROR, e.subject, "-", "entity-type-folder",
                         "the file is not in a type folder with a schema "
                         f"({', '.join(sorted(self.s.types))})", "")
        try:
            doc = frontmatter.read_file(e.path)
        except frontmatter.FrontmatterError as err:
            self.add(ERROR, e.subject, "frontmatter", "frontmatter", self._fm_message(err),
                     e.type or "")
            return
        e.data, e.body, e.body_line = doc.data, doc.body, doc.body_line
        if self.examples:
            t = e.data.get("type")
            if isinstance(t, str) and t in self.s.types:
                e.type = t
            else:
                self.add(ERROR, e.subject, "type", "entity-type-folder",
                         "type is missing or has no schema; it selects the schema in "
                         "--examples mode", "")

    def index_entities(self) -> None:
        for e in self.entities:
            if e.data is None:
                continue
            aliases = e.data.get("aliases")
            for _p, a in _values(aliases if isinstance(aliases, list) else None, "aliases"):
                self.alias_of.setdefault(a, []).append(e)
            if e.type == "cloud-account":
                if e.id:
                    self.account_names.add(e.id.split("/", 1)[1])
                name = e.data.get("account_name")
                if isinstance(name, str):
                    self.account_names.add(name.lower())

    # -- per entity ----------------------------------------------------------

    def check_entity(self, e: Entity) -> None:
        schema = self.s.types[e.type]
        for issue in js.evaluate(schema, e.data, self.s.resolve):
            self.add(ERROR, e.subject, issue.path or "-", f"schema-{issue.keyword}",
                     issue.message, e.type)
        for rid, rule in self.s.rules[e.type].items():
            kind, fn = RULES[rid]
            if kind in ("entity", "type") and fn is not None:
                for field, message in fn(self, e):
                    self.flag(e, rid, field, message)
        self.check_stale_passed(e)
        self.check_body(e)

    def check_stale_passed(self, e: Entity) -> None:
        ok, at = parse_instant(e.data.get("stale_after"))
        if ok and at is not None and stale.is_stale(e.data["stale_after"],
                                                    e.data.get("lifecycle"), self.now):
            self.flag(e, "stale-after-passed", "stale_after",
                      "has passed: the entity is due for re-verification (ADR 0008)",
                      severity=WARNING)

    def check_body(self, e: Entity) -> None:
        for offset, line in enumerate(_strip_code(e.body)):
            no = e.body_line + offset
            where = f"body line {no}"
            for _m in _WIKILINK.finditer(line):
                self.add(ERROR, e.subject, where, "link-wikilink",
                         "wikilink; use a bundle-absolute Markdown link [text](/type/slug.md) "
                         "(ADR 0002 §6)", e.type)
            targets = [m.group(1) for m in _LINK.finditer(line)]
            m = _REF_DEF.match(line)
            if m:
                targets.append(m.group(2))
            for t in targets:
                self.check_link(e, where, t.strip("<>"))

    def check_link(self, e: Entity, where: str, target: str) -> None:
        def err(rule, message, severity=ERROR):
            self.add(severity, e.subject, where, rule, message, e.type)

        if target.startswith("#") or target.startswith("//"):
            return
        if _SCHEME.match(target):
            prefix = self.config.citation_prefix + ":"
            if target.lower().startswith(prefix) or target.lower().startswith("atlas:"):
                # `atlas:` is the citation of contract 1, ambiguous since ADR 0011 §3.
                err("link-atlas-citation", f"{prefix}<id> is how consumer repos cite entities; "
                                           "inside the atlas link /type/slug.md")
            return
        if not target.startswith("/"):
            err("link-relative", "relative or empty link; use a bundle-absolute link "
                                 "/type/slug.md (ADR 0002 §6)")
            return
        path = re.split(r"[#?]", target, maxsplit=1)[0]
        if not path.endswith(".md"):
            err("link-not-entity", "bundle-absolute link that is not to a .md file of the bundle")
            return
        tid = path[1:-3]
        name = path.rsplit("/", 1)[-1]
        if name in bundle.RESERVED:
            if self.examples:
                return
            rel = path[1:]
            inside = not {"..", "."} & set(rel.split("/"))
            exists = inside and (self.atlas / rel).is_file()
            if name == "index.md" and inside and not exists and rel.count("/") <= 1:
                # ci/build_index.py generates the root index and one index per
                # type folder that has entities (their freshness is its --check),
                # so a link to the index of an existing type folder is valid
                # before the index is rebuilt. A deeper index.md must exist.
                exists = (self.atlas / rel[: -len("index.md")]).is_dir()
            if not exists:
                err("link-target-missing", "link to an index or log file that does not exist")
            return
        if self.examples:
            if not bundle.ID_RE.match(tid):
                err("link-not-entity", "link target is not a well-formed entity ID")
            return
        if tid in self.by_id:
            return
        if tid in self.alias_of:
            err("link-to-alias", "link to an alias; link the entity's current ID "
                                 f"({', '.join(sorted(x.subject for x in self.alias_of[tid]))})",
                WARNING)
            return
        err("link-target-missing", "no entity file for this link target")

    # -- cross-entity ----------------------------------------------------------

    def check_cross(self) -> None:
        valid = [e for e in self.entities if e.data is not None and e.type is not None]
        # alias-no-collision
        for e in valid:
            if "alias-no-collision" not in self.s.rules[e.type]:
                continue
            aliases = e.data.get("aliases")
            own = set()
            for path, a in _values(aliases if isinstance(aliases, list) else None, "aliases"):
                if a in own:
                    self.flag(e, "alias-no-collision", path,
                              "repeats an earlier alias of the same entity")
                    continue
                own.add(a)
                if e.id is not None and a == e.id:
                    self.flag(e, "alias-no-collision", path, "equals the entity's own ID")
                    continue
                target = self.by_id.get(a)
                if target is not None and target is not e:
                    self.flag(e, "alias-no-collision", path,
                              f"equals the ID of another entity ({target.subject})")
                others = sorted({x.subject for x in self.alias_of.get(a, []) if x is not e})
                if others:
                    self.flag(e, "alias-no-collision", path,
                              f"is also an alias of {', '.join(others)}")
        # natural-key-unique
        for tname, mode in NATURAL_KEY_MODE.items():
            if tname not in self.s.rules or "natural-key-unique" not in self.s.rules[tname]:
                continue
            fields = self.s.rules[tname]["natural-key-unique"]["fields"]
            group = [e for e in valid if e.type == tname]
            if mode == "each":
                keys = [(f,) for f in fields]
            elif mode == "together":
                keys = [tuple(fields)]
            else:
                keys = [g for g in mode if set(g) <= set(fields)]
            for key in keys:
                seen: dict = {}
                for e in group:
                    vals = [e.data.get(f) for f in key]
                    if any(v is None or isinstance(v, (list, dict)) for v in vals):
                        continue
                    seen.setdefault(tuple(json.dumps(v) for v in vals), []).append(e)
                for dupes in seen.values():
                    if len(dupes) < 2:
                        continue
                    for e in dupes:
                        others = ", ".join(sorted(x.subject for x in dupes if x is not e))
                        self.flag(e, "natural-key-unique", "+".join(key),
                                  f"natural key shared with {others}")
        if not self.examples:
            self.check_orphans(valid)
            self.check_unwatched(valid)

    def resolve(self, target: Any) -> Optional[str]:
        """The entity ID a relation value names: itself, or the one entity that
        carries it as an alias; None when it names no entity."""
        if not isinstance(target, str):
            return None
        if target in self.by_id:
            return target
        if len(self.alias_of.get(target, [])) == 1:
            return self.alias_of[target][0].id
        return None

    def check_unwatched(self, valid: list) -> None:
        """Rule prod-deployment-unwatched: a production deployment with no alert
        on it, nor on the service or tool it runs."""
        watched = set()
        for a in valid:
            if a.type == "alert" and a.data.get("lifecycle") != "decommissioned":
                tid = self.resolve(a.data.get("watches"))
                if tid is not None:
                    watched.add(tid)
        for e in valid:
            if (UNWATCHED_RULE not in self.s.rules[e.type]
                    or e.data.get("environment") != PROD_ENVIRONMENT
                    or e.data.get("lifecycle") == "decommissioned"):
                continue
            if e.id in watched or self.resolve(e.data.get("of")) in watched:
                continue
            self.flag(e, UNWATCHED_RULE, "-",
                      f"{PROD_ENVIRONMENT} deployment that no alert watches, neither directly "
                      "nor through the service or tool in of (alert.watches)")

    def check_orphans(self, valid: list) -> None:
        """Rules orphan-no-parent and orphan-no-child (ADR 0009 §5); the table
        (inbound relations, exempt values) is in the type schemas' x-rules."""
        pointed: dict = {}            # entity ID -> {"<type>.<field>"} pointing to it
        for e in valid:
            for field, prop in self.s.props[e.type].items():
                if "x-relation" not in prop or field not in e.data:
                    continue
                for _path, target in _values(e.data[field], field):
                    tid = self.resolve(target)
                    if tid is None:
                        continue
                    if tid != e.id:
                        pointed.setdefault(tid, set()).add(f"{e.type}.{field}")
        for e in valid:
            for rid in ORPHAN_RULES:
                rule = self.s.rules[e.type].get(rid)
                if rule is None:
                    continue
                exempt = rule.get("exempt") if isinstance(rule.get("exempt"), dict) else {}
                if any(isinstance(vals, list) and e.data.get(f) in vals
                       for f, vals in exempt.items()):
                    continue
                inbound = [x for x in rule.get("inbound", []) if isinstance(x, str)]
                if pointed.get(e.id, set()) & set(inbound):
                    continue
                via = " or ".join(inbound)
                if rid == "orphan-no-parent":
                    parents = [f for f in rule["fields"] if "x-relation" in
                               self.s.props[e.type].get(f, {})]
                    if any(_is_set(e.data.get(f)) for f in parents):
                        continue
                    pointer = f" and nothing points to the entity through {via}" if inbound else ""
                    self.flag(e, rid, "+".join(parents),
                              f"is not set{pointer}: it is attached to nothing (orphan)")
                else:
                    self.flag(e, rid, "-", f"nothing points to the entity through {via} "
                                           "(orphan)")


# ---------------------------------------------------------------------------
# x-rules implementations. Each yields (field, message); the severity comes
# from the schema.

def r_type_matches_folder(v, e):
    t = e.data.get("type")
    if not v.examples and isinstance(t, str) and t != e.folder:
        yield "type", "differs from the entity's folder (ADR 0002 §3-4)"


def r_status_deprecated(v, e):
    st, lc = e.data.get("status"), e.data.get("lifecycle")
    if isinstance(st, str) and isinstance(lc, str) and (st == "deprecated") != (lc == "decommissioned"):
        yield "status", "is deprecated if and only if lifecycle is decommissioned"


def r_decom_on_when(v, e):
    if e.data.get("lifecycle") == "decommissioned" and "decommissioned_on" not in e.data:
        yield "decommissioned_on", "is required when lifecycle is decommissioned"


def r_decom_on_only_when(v, e):
    if "decommissioned_on" in e.data and e.data.get("lifecycle") != "decommissioned":
        yield "decommissioned_on", "is set while lifecycle is not decommissioned"


def _unconfirmed(e) -> list:
    u = e.data.get("unconfirmed")
    return u if isinstance(u, list) else []


def r_unknown_listed(v, e):
    # Every top-level field, whatever its type in the schema: enums, owner and
    # the free-text fields that accept unknown (hosting-site.operator,
    # deployment.deployed_by, ADR 0003 amendment of 2026-11-14). A free-text
    # field may be a list, so a list holding the item unknown counts too.
    listed = set(x for x in _unconfirmed(e) if isinstance(x, str))
    for k, val in e.data.items():
        unknown = val == "unknown" or (isinstance(val, list) and "unknown" in val)
        if unknown and k not in listed:
            yield k, "is unknown but not listed in unconfirmed"


def r_unconfirmed_names_field(v, e):
    props = v.s.props[e.type]
    for i, name in enumerate(_unconfirmed(e)):
        if isinstance(name, str) and name not in props:
            yield f"unconfirmed[{i}]", f"is not a field of the {e.type} schema"


def r_owner_unknown(v, e):
    if e.data.get("owner") == "unknown":
        yield "owner", "is unknown"


def r_unconfirmed_reported(v, e):
    names = [x for x in _unconfirmed(e) if isinstance(x, str)]
    if names:
        yield "unconfirmed", f"{len(names)} field(s) to confirm: {', '.join(names)}"


def _code_ok(v, stem, value) -> bool:
    codes = v.s.vocab_codes(stem)
    if codes is None:
        return True          # reported once on the schema
    return value in codes or (v.examples and value.startswith(EXAMPLE_CODE_PREFIX))


def r_vocab(v, e):
    for field, prop in v.s.props[e.type].items():
        stem = prop.get("x-vocab")
        if not isinstance(stem, str) or field not in e.data:
            continue
        value = e.data[field]
        if isinstance(value, str) and value == "unknown" and field in v.s.required[e.type]:
            continue
        for path, code in _values(value, field):
            if not _code_ok(v, stem, code):
                yield path, f"not a code of schemas/vocab/{stem}.json"


def _relations(v, e):
    for field, prop in v.s.props[e.type].items():
        allowed = prop.get("x-relation")
        if allowed is None or field not in e.data:
            continue
        for path, target in _values(e.data[field], field):
            yield path, target, allowed


def r_relation_exists(v, e):
    for path, target, _allowed in _relations(v, e):
        if bundle.split_target(target)[0] is not None:
            continue         # another atlas: relation-cross-atlas checks it
        if v.examples:
            if not bundle.ID_RE.match(target):
                yield path, "is not a well-formed entity ID"
            continue
        if target in v.by_id:
            continue
        if target in v.alias_of:
            yield path, "points to an alias; use the entity's current ID"
        else:
            yield path, "no entity with this ID"


def r_relation_type(v, e):
    # Defence in depth (see the rule's description in common.schema.json): every
    # x-relation property also has a pattern that admits only the allowed type
    # prefixes, so today a wrong type is first a schema-pattern error and this
    # rule repeats it, naming the allowed types. It is the only check left if a
    # pattern is relaxed or removed (tested in test_validate.py).
    for path, target, allowed in _relations(v, e):
        key, target = bundle.split_target(target)
        if allowed == "*" or not bundle.ID_RE.match(target):
            continue
        if key is None and not v.examples and target not in v.by_id:
            continue         # relation-target-exists reports it
        ttype = target.split("/", 1)[0]
        if ttype not in allowed:
            yield path, f"points to a {ttype}; allowed: {', '.join(allowed)}"


def r_relation_cross_atlas(v, e):
    # ADR 0012, amendment of 2026-12-20: a relation target `<atlas>:<id>` names an entity of
    # another atlas. That atlas must be declared in `cites` of atlas.json with its zone, and
    # its facts must be allowed to flow into the zone of this atlas. Its existence is not
    # checked here: the other atlas is not read.
    cfg = v.config
    for path, target, _allowed in _relations(v, e):
        key, eid = bundle.split_target(target)
        if key is None:
            continue
        if not bundle.ID_RE.match(eid):
            yield path, f"{target!r}: the part after `{key}:` is not a well-formed entity ID"
        elif v.examples or cfg is None:
            continue
        elif key == cfg.name:
            yield path, f"{target!r} names this atlas; write the bare ID {eid}"
        elif key not in cfg.cites:
            yield path, (f"{target!r}: atlas {key!r} is not declared in cites of atlas.json "
                         "(its zone is needed to check the flow)")
        elif cfg.zone is None:
            yield path, f"{target!r}: this atlas declares no zone in atlas.json"
        elif not zones_lib.may_flow(cfg.cites[key], cfg.zone):
            yield path, (f"{target!r}: facts of {key} in zone {cfg.cites[key].text()} may not "
                         f"flow into this atlas's zone {cfg.zone.text()}")


def _verified(e) -> list:
    vs = e.data.get("verified")
    return [x for x in vs if isinstance(x, dict)] if isinstance(vs, list) else []


def r_draft_until_trusted(v, e):
    # deprecated <-> decommissioned is rule status-deprecated-iff-decommissioned.
    st = e.data.get("status")
    if e.data.get("lifecycle") == "decommissioned" or st not in ("draft", "stable"):
        return
    trusted = status_rule.has_trusted_actor(_verified(e))
    pending = len(_unconfirmed(e))
    expected = status_rule.expected_status(e.data.get("lifecycle"), _verified(e), _unconfirmed(e))
    if st == expected:
        return
    if expected == "stable":
        yield "status", ("is draft although verified holds a human: or process:collect- entry "
                         "and unconfirmed is empty; expected stable")
    elif not trusted:
        yield "status", ("is stable although verified holds no human: or process:collect- "
                         "entry; expected draft")
    else:
        yield "status", (f"is stable although unconfirmed lists {pending} field(s); "
                         "expected draft")


def r_real_instants(v, e):
    # The date and timestamp fields come from the schemas (Schemas.date_paths);
    # a value of the wrong shape is a schema-pattern error, reported there.
    for spec in v.s.date_paths[e.type]:
        for path, value in _at_path(e.data, spec):
            if not isinstance(value, str):
                continue
            if _DATE.match(value):
                if not _real_date(value):
                    yield path, "is not a real calendar date"
                continue
            ok, dt = parse_instant(value)
            if ok and dt is None:
                yield path, "is not a real calendar instant"
    for i, s in _sources(e):
        m = _USER_SOURCE.match(s.get("resource", "")) if isinstance(s.get("resource"), str) else None
        if m and not _real_date(m.group(1)):
            yield f"sources[{i}].resource", "user: date is not a real calendar date"


def _actors(e):
    for i, x in enumerate(_verified(e)):
        if isinstance(x.get("by"), str):
            yield f"verified[{i}].by", x["by"]
    gen = e.data.get("generated")
    if isinstance(gen, dict) and isinstance(gen.get("by"), str):
        yield "generated.by", gen["by"]


def r_role_in_vocab(v, e):
    for path, actor in _actors(e):
        if actor.startswith("human:") and not _code_ok(v, "roles", actor[len("human:"):]):
            yield path, "role is not a code of schemas/vocab/roles.json"


def _verified_instants(e) -> list:
    return [parse_instant(x.get("at"))[1] for x in _verified(e)]


def r_newest_first(v, e):
    ats = _verified_instants(e)
    if ats and all(a is not None for a in ats):
        for i in range(len(ats) - 1):
            if ats[i] < ats[i + 1]:
                yield f"verified[{i + 1}].at", "is newer than the entry before it; keep verified newest first"
                return


def _stale_and_newest(e):
    ats = _verified_instants(e)
    newest = ats[0] if ats else None
    stale = parse_instant(e.data.get("stale_after"))[1]
    return stale, newest


def r_stale_within(v, e):
    stale, newest = _stale_and_newest(e)
    days = v.s.thresholds.get(e.type)
    if stale and newest and days and stale > newest + timedelta(days=days):
        yield "stale_after", (f"is later than verified[0].at plus the {e.type} threshold "
                              f"({days} days, ADR 0008)")


def r_stale_after_verification(v, e):
    stale, newest = _stale_and_newest(e)
    if stale and newest and stale <= newest:
        yield "stale_after", "is not later than verified[0].at"


def _sources(e) -> list:
    s = e.data.get("sources")
    return [(i, x) for i, x in enumerate(s) if isinstance(x, dict)] if isinstance(s, list) else []


def r_sources_no_account_id(v, e):
    for i, s in _sources(e):
        res = s.get("resource")
        if not isinstance(res, str):
            continue
        if _TWELVE_DIGITS.search(res):
            yield f"sources[{i}].resource", ("contains a run of 12 digits (an AWS account ID); "
                                             "name the account instead (ADR 0004 §3)")
        if res.startswith("aws:") and not v.examples:
            account = res[len("aws:"):].split("/", 1)[0]
            if account not in v.account_names:
                yield f"sources[{i}].resource", ("aws: source does not name a cloud-account "
                                                 "entity (its slug or account_name); a personal "
                                                 "profile name is not allowed (ADR 0004 §3)")


def r_sources_id_unique(v, e):
    seen = set()
    for i, s in _sources(e):
        sid = s.get("id")
        if isinstance(sid, str):
            if sid in seen:
                yield f"sources[{i}].id", "repeats the id of an earlier sources entry"
            seen.add(sid)


def r_footnotes(v, e):
    ids = {s.get("id") for _i, s in _sources(e)}
    for offset, line in enumerate(_strip_code(e.body)):
        for m in _FOOTNOTE.finditer(line):
            if m.group(1) not in ids:
                yield f"body line {e.body_line + offset}", "footnote label is not the id of a sources entry"


def r_generated_not_human(v, e):
    gen = e.data.get("generated")
    if isinstance(gen, dict) and isinstance(gen.get("by"), str) and gen["by"].startswith("human:"):
        yield "generated.by", "is a human: actor; generated is set only by a collector, script or agent"


def r_account_or_site(v, e):
    if "account" not in e.data and "site" not in e.data:
        yield "account", "one of account and site is required"


def r_not_both(v, e):
    if "account" in e.data and "site" in e.data:
        yield "site", "account and site are both set; a deployment is in exactly one place"


def r_env_differs(v, e):
    acc = v.by_id.get(e.data.get("account")) if isinstance(e.data.get("account"), str) else None
    if acc is None or acc.data is None or acc.type != "cloud-account":
        return
    mine, theirs = e.data.get("environment"), acc.data.get("environment")
    if (isinstance(mine, str) and isinstance(theirs, str) and "unknown" not in (mine, theirs)
            and mine != theirs):
        yield "environment", (f"is {mine} while the account {acc.subject} is {theirs} "
                              "(allowed, reported only: ADR 0003 amendment 5)")


# rule id -> (kind, function). kinds: "entity" (common rules, per entity),
# "type" (type-schema rules, per entity; with no function, whole bundle in
# Validator.check_cross), "cross" (common rules over the whole bundle, in
# Validator.check_cross), "schema" (on the schema files, in Schemas),
# "export" (not an entity check: ci/build_exports.py applies it to the public
# export, so the validator only accepts the declaration and never runs it).
RULES = {
    "type-matches-folder": ("entity", r_type_matches_folder),
    "status-deprecated-iff-decommissioned": ("entity", r_status_deprecated),
    "decommissioned-on-when-decommissioned": ("entity", r_decom_on_when),
    "decommissioned-on-only-when-decommissioned": ("entity", r_decom_on_only_when),
    "unknown-listed-in-unconfirmed": ("entity", r_unknown_listed),
    "unconfirmed-names-schema-field": ("entity", r_unconfirmed_names_field),
    "owner-unknown-reported": ("entity", r_owner_unknown),
    "unconfirmed-non-empty-reported": ("entity", r_unconfirmed_reported),
    "vocab-code-exists": ("entity", r_vocab),
    "relation-target-exists": ("entity", r_relation_exists),
    "relation-target-type": ("entity", r_relation_type),
    "relation-cross-atlas": ("entity", r_relation_cross_atlas),
    "alias-no-collision": ("cross", None),
    "draft-until-trusted-verification": ("entity", r_draft_until_trusted),
    "timestamps-are-real-instants": ("entity", r_real_instants),
    "verified-role-in-vocab": ("entity", r_role_in_vocab),
    "verified-newest-first": ("entity", r_newest_first),
    "stale-after-within-threshold": ("entity", r_stale_within),
    "stale-after-after-verification": ("entity", r_stale_after_verification),
    "sources-resource-no-account-id": ("entity", r_sources_no_account_id),
    "sources-id-unique": ("entity", r_sources_id_unique),
    "footnote-labels-match-source-ids": ("entity", r_footnotes),
    "generated-by-not-human": ("entity", r_generated_not_human),
    "publishable-marked": ("schema", None),
    "public-unconfirmed-filtered": ("export", None),
    "deployment-account-or-site": ("type", r_account_or_site),
    "deployment-not-both-account-and-site": ("type", r_not_both),
    "environment-differs-from-account": ("type", r_env_differs),
    "natural-key-unique": ("type", None),   # cross-entity, Validator.check_cross
    "orphan-no-parent": ("type", None),     # cross-entity, Validator.check_orphans
    "orphan-no-child": ("type", None),      # cross-entity, Validator.check_orphans
    UNWATCHED_RULE: ("type", None),         # cross-entity, Validator.check_unwatched
}


# ---------------------------------------------------------------------------
# Output

def summarise(findings: list, entities: list, types) -> dict:
    out = {t: {"entities": 0, "errors": 0, "warnings": 0} for t in sorted(types)}
    files = {"errors": 0, "warnings": 0}
    for e in entities:
        key = e.type or e.folder
        if key in out:
            out[key]["entities"] += 1
    rules: dict = {}
    for f in findings:
        key = "errors" if f.severity == ERROR else "warnings"
        out.get(f.group, files)[key] += 1
        rules.setdefault(f.rule, {"errors": 0, "warnings": 0})[key] += 1
    total = {"entities": len(entities),
             "errors": sum(1 for f in findings if f.severity == ERROR),
             "warnings": sum(1 for f in findings if f.severity == WARNING)}
    return {"types": out, "files": files, "rules": dict(sorted(rules.items())), "total": total}


def text_lines(findings: list, max_per_rule: int) -> list:
    """Finding lines, warnings capped at max_per_rule per rule (0: no cap),
    followed by one "… and N more" line per capped rule. Errors are never capped."""
    lines, shown, hidden = [], {}, {}
    for f in findings:
        if f.severity == WARNING and max_per_rule > 0:
            if shown.get(f.rule, 0) >= max_per_rule:
                hidden[f.rule] = hidden.get(f.rule, 0) + 1
                continue
            shown[f.rule] = shown.get(f.rule, 0) + 1
        lines.append(f.text())
    for rule, n in sorted(hidden.items()):
        lines.append(f"… and {n} more warning(s) [{rule}] (all of them: --format json "
                     "or --max-per-rule 0)")
    return lines


def exit_code(findings: list, strict: bool) -> int:
    if any(f.severity == ERROR for f in findings):
        return 1
    if strict and findings:
        return 1
    return 0


def validate(atlas_dir, schemas_dir, *, examples=False, now=None, config=None):
    """(findings sorted, summary). Raises LoadError on unreadable input.
    `config`: the atlas configuration; default, the one found from the working
    directory (raises RootError or ConfigError when there is none)."""
    config = config or atlas_root.find_config()
    schemas = Schemas(Path(schemas_dir))
    now = now or datetime.now(timezone.utc)
    v = Validator(Path(atlas_dir), schemas, examples, now, config)
    findings = sorted(set(v.run()), key=lambda f: (f.text(), f.group))
    return findings, summarise(findings, v.entities, schemas.types)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--atlas", type=Path, default=None,
                    help="bundle to validate (default: atlas/, or schemas/examples/ with --examples)")
    ap.add_argument("--schemas", type=Path, default=None,
                    help="schemas folder (default: schemas/ of the atlas root)")
    ap.add_argument("--root", type=Path, default=None,
                    help="atlas root (default: the working directory or the first parent "
                         "that holds atlas.json)")
    ap.add_argument("--strict", action="store_true", help="warnings fail too")
    ap.add_argument("--format", choices=("text", "json"), default="text")
    ap.add_argument("--max-per-rule", type=int, default=DEFAULT_MAX_PER_RULE, metavar="N",
                    help="text output: print at most N warnings per rule (0: all); errors "
                         f"are never capped (default {DEFAULT_MAX_PER_RULE})")
    ap.add_argument("--examples", action="store_true",
                    help="validate loose fictional entities (schemas/examples/) with relaxed lookups")
    ap.add_argument("--now", default=None, help="instant for the stale check (ISO 8601 with offset)")
    try:
        args = ap.parse_args(argv)
    except SystemExit as e:
        return 0 if e.code == 0 else 2
    if args.max_per_rule < 0:
        print("error: --max-per-rule must be 0 or more", file=sys.stderr)
        return 2
    try:
        config = atlas_root.find_config(args.root)
    except (atlas_root.RootError, atlas_config.ConfigError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    root = config.root
    schemas_dir = args.schemas or root / "schemas"
    examples_dir = (root / "schemas" / "examples" if (root / "schemas" / "examples").is_dir()
                    else schema_home.BASE_DIR / "examples")
    atlas = args.atlas or (examples_dir if args.examples else root / "atlas")
    now = None
    if args.now:
        ok, now = parse_instant(args.now)
        if now is None:
            print("error: --now must be an ISO 8601 timestamp with an offset", file=sys.stderr)
            return 2
    try:
        findings, summary = validate(atlas, schemas_dir, examples=args.examples, now=now,
                                     config=config)
    except LoadError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    differ = schema_home.differing_copies(schemas_dir)
    if differ:
        print(f"error: {schemas_dir}: {', '.join(differ)} differ from the engine's base schemas; "
              "an atlas keeps only overlay.json, vocab/ and stale-thresholds.json "
              "(its own enum values go to overlay.json)", file=sys.stderr)
        return 2
    code = exit_code(findings, args.strict)
    if args.format == "json":
        print(json.dumps({
            "findings": [{"severity": f.severity, "subject": f.subject, "field": f.field,
                          "rule": f.rule, "message": f.message} for f in findings],
            "summary": summary, "strict": args.strict, "exit": code,
        }, indent=2, sort_keys=True))
        return code
    for line in text_lines(findings, args.max_per_rule):
        print(line)
    for rule, c in summary["rules"].items():
        print(f"summary rule {rule}: {c['errors']} errors, {c['warnings']} warnings")
    for t, c in summary["types"].items():
        print(f"summary {t}: {c['entities']} entities, {c['errors']} errors, "
              f"{c['warnings']} warnings")
    fc = summary["files"]
    print(f"summary files: {fc['errors']} errors, {fc['warnings']} warnings")
    tc = summary["total"]
    note = " (--strict: warnings fail)" if args.strict and tc["warnings"] else ""
    print(f"total: {tc['entities']} entities, {tc['errors']} errors, {tc['warnings']} warnings{note}")
    return code


if __name__ == "__main__":
    sys.exit(main())
