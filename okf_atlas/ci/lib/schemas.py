"""Field definitions of the atlas schemas, as the ci/ scripts need them.

Reads `schemas/common.schema.json` and every `schemas/<type>.schema.json`
(ADR 0003) and merges, per type, the top-level properties of both. It does not
validate entities (that is `ci/validate.py`, ADR 0009); it gives the field
names, their `publishable` marker (ADR 0005 rule 2) and the
`x-public-derived` fields.

API
---
    load(schemas_dir) -> dict[type_name, TypeSchema]
    resolve_path(data, "verified[0].at") -> value      # raises KeyError if absent
    schemas_digest(schemas_dir) -> "sha256:<hex>"
    SchemaError

A property is publishable only when every definition of it (common and type
schema) says `publishable: true`. A property without a boolean marker is a
SchemaError (rule `publishable-marked`).
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from . import schema_home
from typing import Any, NamedTuple

__all__ = ["Field", "SchemaError", "TypeSchema", "load", "resolve_path", "schemas_digest"]

COMMON = "common.schema.json"
SUFFIX = ".schema.json"


class SchemaError(ValueError):
    pass


class Field(NamedTuple):
    name: str
    publishable: bool
    relation: bool = False    # carries x-relation: its values are entity IDs


class TypeSchema(NamedTuple):
    name: str
    fields: dict      # field name -> Field (common and type properties merged)
    derived: tuple    # ({"name", "from", ...}, ...) from x-public-derived


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise SchemaError(f"{path}: cannot read schema: {e}") from None
    if not isinstance(data, dict) or not isinstance(data.get("properties"), dict):
        raise SchemaError(f"{path}: schema has no 'properties' object")
    return data


def _fields(path: Path, schema: dict) -> dict:
    out = {}
    for name, prop in schema["properties"].items():
        marker = prop.get("publishable") if isinstance(prop, dict) else None
        if not isinstance(marker, bool):
            raise SchemaError(f"{path}: property {name!r} has no boolean 'publishable' marker")
        out[name] = Field(name, marker, "x-relation" in prop)
    return out


def _derived(path: Path, schema: dict) -> list:
    items = schema.get("x-public-derived", [])
    if not isinstance(items, list):
        raise SchemaError(f"{path}: x-public-derived must be a list")
    for d in items:
        if not (isinstance(d, dict) and isinstance(d.get("name"), str)
                and isinstance(d.get("from"), str)):
            raise SchemaError(f"{path}: each x-public-derived entry needs 'name' and 'from'")
    return items


def load(schemas_dir) -> dict:
    root = schema_home.base_dir(schemas_dir)
    common_path = root / COMMON
    if not common_path.is_file():
        raise SchemaError(f"{common_path}: missing")
    common = _read(common_path)
    common_fields = _fields(common_path, common)
    common_derived = _derived(common_path, common)
    types = {}
    for path in sorted(root.glob("*" + SUFFIX)):
        if path.name == COMMON:
            continue
        name = path.name[: -len(SUFFIX)]
        schema = _read(path)
        const = schema["properties"].get("type", {}).get("const")
        if const is not None and const != name:
            raise SchemaError(f"{path}: properties.type.const is {const!r}, expected {name!r}")
        fields = dict(common_fields)
        for fname, f in _fields(path, schema).items():
            if fname in fields:
                f = Field(fname, fields[fname].publishable and f.publishable,
                          fields[fname].relation or f.relation)
            fields[fname] = f
        derived = tuple(common_derived) + tuple(_derived(path, schema))
        for d in derived:
            if d["name"] in fields:
                raise SchemaError(f"{path}: derived field {d['name']!r} collides with a property")
        types[name] = TypeSchema(name, fields, derived)
    if not types:
        raise SchemaError(f"{root}: no <type>{SUFFIX} file")
    return types


_PATH_TOKEN = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)|\[([0-9]+)\]|\.")


def resolve_path(data: Any, expr: str) -> Any:
    """Value at `name`, `name[0]`, `name[0].key` ... Raises KeyError when absent."""
    pos, value = 0, data
    while pos < len(expr):
        m = _PATH_TOKEN.match(expr, pos)
        if not m or m.end() == pos:
            raise SchemaError(f"unsupported path expression {expr!r}")
        if m.group(1) is not None:
            if not isinstance(value, dict) or m.group(1) not in value:
                raise KeyError(expr)
            value = value[m.group(1)]
        elif m.group(2) is not None:
            idx = int(m.group(2))
            if not isinstance(value, list) or idx >= len(value):
                raise KeyError(expr)
            value = value[idx]
        pos = m.end()
    return value


def schemas_digest(schemas_dir) -> str:
    """sha256 over `<file name>\\n<sha256 of the file>\\n` for every *.schema.json
    and for `overlay.json` when there is one, by name: the contract the atlas
    applies (ADR 0001, decision 8)."""
    h = hashlib.sha256()
    files = list(schema_home.base_dir(schemas_dir).glob("*" + SUFFIX))
    files += [p for p in (Path(schemas_dir) / "overlay.json",) if p.is_file()]
    for path in sorted(files, key=lambda p: p.name):
        h.update(f"{path.name}\n{hashlib.sha256(path.read_bytes()).hexdigest()}\n".encode())
    return "sha256:" + h.hexdigest()
