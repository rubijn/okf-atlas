"""What the collectors need from `schemas/*.schema.json` (ADR 0003).

Reads `common.schema.json` and one `<type>.schema.json` per type and gives, per
type: the merged properties, the required fields, the canonical key order of
`schemas/entity-writing-guide.md` §2.2, the `publishable` markers (ADR 0005),
and a check of one value against the JSON Schema subset described in the
`$comment` of `common.schema.json`. It is not the validator (`ci/validate.py`,
ADR 0009): it lets the writer refuse a malformed collected value before the
file is written. Messages never contain the value.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, NamedTuple

from okf_atlas.ci.lib import overlay
from okf_atlas.ci.lib import schema_home

from . import paths

COMMON = "common.schema.json"
SUFFIX = ".schema.json"

# entity-writing-guide.md §2.2. Group 3 (the type's fields) comes from the
# order of the properties in the type schema, which follows ADR 0003 §3.
ORDER_HEAD = ("type", "title", "description", "resource", "tags",
              "status", "lifecycle", "decommissioned_on", "owner", "aliases",
              "on_call", "regulatory")
ORDER_TAIL = ("unconfirmed", "verified", "sources", "stale_after", "generated")


class SchemaError(ValueError):
    pass


class TypeInfo(NamedTuple):
    name: str
    props: dict       # field -> list of property schemas (common first, then type)
    required: tuple   # required fields, common then type
    order: tuple      # canonical key order for this type
    publishable: dict  # field -> bool (True only if every definition says so)

    def has(self, field: str) -> bool:
        return field in self.props

    def enum(self, field: str):
        """The enum of a field (intersection of its definitions), or None."""
        values = None
        for p in self.props.get(field, ()):
            if "enum" in p:
                values = list(p["enum"]) if values is None else [v for v in values if v in p["enum"]]
        return values

    def check(self, field: str, value: Any) -> list:
        """Problems of `value` for `field`, as messages without the value."""
        if field not in self.props:
            return [f"{field}: not a property of the {self.name} schema"]
        out = []
        for p in self.props[field]:
            out += _check(p, value, field)
        return out


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise SchemaError(f"{path.name}: cannot read schema: {e}") from None
    if not isinstance(data.get("properties"), dict):
        raise SchemaError(f"{path.name}: no 'properties' object")
    return data


@lru_cache(maxsize=8)
def _load(schemas_dir: str) -> dict:
    root = Path(schemas_dir)
    base = schema_home.base_dir(root)   # the engine's, unless the atlas holds a copy
    docs = {"common": _read(base / COMMON)}
    for path in sorted(base.glob("*" + SUFFIX)):
        if path.name != COMMON:
            docs[path.name[: -len(SUFFIX)]] = _read(path)
    # The atlas's own enum values (schemas/overlay.json, ADR 0001, decision 8).
    try:
        docs = overlay.apply(docs, overlay.load(root))
    except overlay.OverlayError as e:
        raise SchemaError(str(e)) from None
    common = docs.pop("common")
    types = {}
    for name, schema in docs.items():
        path = root / (name + SUFFIX)
        props: dict = {}
        for src in (common, schema):
            for fname, prop in src["properties"].items():
                props.setdefault(fname, []).append(prop)
        publishable = {}
        for fname, defs in props.items():
            marks = [d.get("publishable") for d in defs]
            if not all(isinstance(m, bool) for m in marks):
                raise SchemaError(f"{path.name}: property {fname!r} has no boolean publishable marker")
            publishable[fname] = all(marks)
        required = tuple(common.get("required", [])) + tuple(
            f for f in schema.get("required", []) if f not in common.get("required", []))
        type_fields = [f for f in schema["properties"] if f not in ORDER_HEAD and f not in ORDER_TAIL]
        order = ORDER_HEAD + tuple(type_fields) + ORDER_TAIL
        missing = [f for f in props if f not in order]
        if missing:
            raise SchemaError(f"{path.name}: properties outside the key order: {missing}")
        types[name] = TypeInfo(name, props, required, order, publishable)
    if not types:
        raise SchemaError(f"no <type>{SUFFIX} in the schemas folder")
    return types


def load(schemas_dir=None) -> dict:
    """{type name: TypeInfo} for every type schema."""
    return _load(str(Path(schemas_dir or paths.schemas_dir()).resolve()))


def type_info(entity_type: str, schemas_dir=None) -> TypeInfo:
    types = load(schemas_dir)
    if entity_type not in types:
        raise SchemaError(f"unknown entity type {entity_type!r}")
    return types[entity_type]


# -- value check (subset of JSON Schema 2020-12 used by the atlas) -------------

_JSON_TYPES = {
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "array": lambda v: isinstance(v, list),
    "object": lambda v: isinstance(v, dict),
}


def _check(schema: dict, value: Any, where: str) -> list:
    out = []
    t = schema.get("type")
    if t is not None:
        names = [t] if isinstance(t, str) else list(t)
        if not any(_JSON_TYPES[n](value) for n in names):
            return [f"{where}: expected {' or '.join(names)}"]
    if "const" in schema and value != schema["const"]:
        out.append(f"{where}: must equal the schema constant")
    if "enum" in schema and value not in schema["enum"]:
        out.append(f"{where}: not one of the schema enum values")
    if "pattern" in schema and isinstance(value, str) and not re.search(schema["pattern"], value):
        out.append(f"{where}: does not match the schema pattern")
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            out.append(f"{where}: fewer than {schema['minItems']} items")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            out.append(f"{where}: more than {schema['maxItems']} items")
        if schema.get("uniqueItems") is True:
            for i, item in enumerate(value):
                if any(json.dumps(item, sort_keys=True) == json.dumps(prev, sort_keys=True)
                       for prev in value[:i]):
                    out.append(f"{where}[{i}]: repeats an earlier item")
        if isinstance(schema.get("items"), dict):
            for i, item in enumerate(value):
                out += _check(schema["items"], item, f"{where}[{i}]")
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for req in schema.get("required", []):
            if req not in value:
                out.append(f"{where}: missing key {req!r}")
        for k, v in value.items():
            if k in props:
                out += _check(props[k], v, f"{where}.{k}")
            elif schema.get("unevaluatedProperties") is False:
                out.append(f"{where}: key {k!r} not allowed")
    return out
