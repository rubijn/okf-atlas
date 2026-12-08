"""The schema overlay of an atlas: `schemas/overlay.json` (ADR 0001, decision 8).

The base schemas (`schemas/*.schema.json`) are the shared contract and hold
no value specific to one atlas. An atlas adds its own enum values in its
overlay, which every reader of the schemas merges in:

    {"overlay": 1,
     "enum": {"<type>.<field>": ["<value>", ...], ...}}

`<type>` is a type schema (or `common`), `<field>` a top-level property of it
that has an `enum`. An added value is inserted before `unknown` when the base
enum has it, else appended, so the base order is kept. A value already in the
base enum, an unknown type or field, or a field without an enum is an error.
No overlay file means no added value. Standard library only (ADR 0009).
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

FILE = "overlay.json"
VERSION = 1


class OverlayError(Exception):
    """`schemas/overlay.json` is malformed or does not fit the base schemas."""


def load(schemas_dir) -> dict:
    """{(type, field): (values, ...)} from `schemas_dir/overlay.json`; {} without one."""
    path = Path(schemas_dir) / FILE
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise OverlayError(f"{FILE}: {e}") from None
    if not isinstance(data, dict) or set(data) != {"overlay", "enum"}:
        raise OverlayError(f"{FILE}: expected exactly the keys 'overlay' and 'enum'")
    if data["overlay"] != VERSION or isinstance(data["overlay"], bool):
        raise OverlayError(f"{FILE}: overlay must be {VERSION}")
    if not isinstance(data["enum"], dict):
        raise OverlayError(f"{FILE}: enum must be an object")
    out = {}
    for key, values in data["enum"].items():
        t, dot, field = key.partition(".")
        if not dot or not t or not field or "." in field:
            raise OverlayError(f"{FILE}: enum key {key!r} must be '<type>.<field>'")
        if (not isinstance(values, list) or not values
                or not all(isinstance(v, str) and v for v in values)
                or len(set(values)) != len(values)):
            raise OverlayError(f"{FILE}: enum.{key} must be a non-empty list of distinct strings")
        out[(t, field)] = tuple(values)
    return out


def apply(schemas: dict, added: dict) -> dict:
    """A copy of `schemas` ({name: schema document}, `common` included) with the
    values of `added` (from `load`) merged into their enums."""
    out = {name: s for name, s in schemas.items()}
    for (t, field), values in sorted(added.items()):
        if t not in out:
            raise OverlayError(f"{FILE}: enum.{t}.{field}: no schema {t!r}")
        doc = out[t] = copy.deepcopy(out[t]) if out[t] is schemas[t] else out[t]
        prop = doc.get("properties", {}).get(field)
        if not isinstance(prop, dict):
            raise OverlayError(f"{FILE}: enum.{t}.{field}: no property {field!r} in {t}")
        enum = prop.get("enum")
        if not isinstance(enum, list):
            raise OverlayError(f"{FILE}: enum.{t}.{field}: the base property has no enum")
        for v in values:
            if v in enum:
                raise OverlayError(f"{FILE}: enum.{t}.{field}: {v!r} is already in the base enum")
            at = enum.index("unknown") if "unknown" in enum else len(enum)
            enum.insert(at, v)
    return out
