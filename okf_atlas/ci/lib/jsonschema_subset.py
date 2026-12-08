"""Minimal JSON Schema 2020-12 evaluator for the atlas schemas.

Python standard library only (ADR 0009): the `jsonschema` package is not
available. This module implements exactly the subset that
`schemas/common.schema.json` declares in its `$comment`, and refuses every
other keyword instead of ignoring it, so that a schema change that relies on
an unimplemented keyword fails loudly rather than being silently unenforced.

API
---
    check_schema(schema, extensions, where="") -> [SchemaProblem]
        Static check of a schema: every keyword is supported, at a place where
        it is allowed, with a well-formed value. `extensions` maps each
        non-standard keyword the caller accepts (annotations such as
        `publishable`) to the set of places where it may appear.
    evaluate(schema, instance, resolve) -> [Issue]
        Validate an instance. `resolve(ref)` returns the schema a `$ref`
        names (or raises KeyError). Issues carry a field path
        (`verified[0].at`), the failing keyword and a message that never
        contains the instance value.
    SUPPORTED, ANNOTATIONS, TYPE_NAMES
    ROOT, PROPERTY, NESTED               # places, for `extensions`

Supported keywords
------------------
Annotations (no effect): `$schema`, `$comment`, `title`, `description`.
Assertions and applicators:
  * `type`: a name or a list of names among string, integer, boolean, array,
    object. A boolean is never an integer.
  * `enum`, `const`: JSON equality, type-strict (`true` is not `1`).
  * `pattern`: Python `re.search` (patterns are anchored explicitly).
  * `required`, `properties`.
  * `items`: a single schema applied to every element (the 2020-12 form).
  * `minItems`, `maxItems`.
  * `uniqueItems`: only the value `true`; two items equal under `enum`'s
    type-strict equality are a duplicate.
  * `unevaluatedProperties`: only the value `false`. A key is evaluated when
    a `properties` of the same schema object, or of a schema reached through
    `$ref` from it, lists it (2020-12 semantics restricted to this subset).
  * `$ref`: a reference the caller's `resolve` understands (here a schema
    file name such as `common.schema.json`); fragments are not supported.

When an instance has the wrong `type`, only the type issue is reported for
that node: the other keywords would only repeat it. A scalar where only an
array is allowed gets a message that says to write a list.
"""
from __future__ import annotations

import re
from typing import Any, Callable, NamedTuple

__all__ = ["ANNOTATIONS", "Issue", "NESTED", "PROPERTY", "ROOT", "SUPPORTED",
           "SchemaProblem", "TYPE_NAMES", "check_schema", "evaluate", "json_type"]

ROOT = "root"          # the schema document itself
PROPERTY = "property"  # a direct entry of the root's `properties`
NESTED = "nested"      # anything deeper (items, nested properties)

ANNOTATIONS = frozenset({"$schema", "$comment", "title", "description"})
SUPPORTED = frozenset({"type", "enum", "const", "pattern", "required", "properties",
                       "items", "minItems", "maxItems", "uniqueItems", "unevaluatedProperties",
                       "$ref"})
TYPE_NAMES = ("string", "integer", "boolean", "array", "object")


class SchemaProblem(NamedTuple):
    where: str     # JSON-pointer-like location in the schema ("/properties/tags/items")
    message: str


class Issue(NamedTuple):
    path: str      # field path in the instance ("" for the root, "verified[0].at")
    keyword: str   # failing keyword ("required", "enum", ...)
    message: str   # never contains the instance value


def json_type(value: Any) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _equal(a: Any, b: Any) -> bool:
    if json_type(a) != json_type(b):
        return False
    if isinstance(a, list):
        return len(a) == len(b) and all(_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_equal(a[k], b[k]) for k in a)
    return a == b


# ---------------------------------------------------------------------------
# Static check of a schema

def check_schema(schema: Any, extensions: dict, where: str = "") -> list:
    """Problems with a schema document (empty list when it is in the subset)."""
    out: list = []
    _check(schema, ROOT, where or "", extensions, out)
    return out


def _check(node: Any, place: str, where: str, ext: dict, out: list) -> None:
    loc = where or "/"
    if not isinstance(node, dict):
        out.append(SchemaProblem(loc, "a schema must be a JSON object (boolean schemas "
                                      "are not supported)"))
        return
    for key, value in node.items():
        here = f"{where}/{key}"
        if key in ANNOTATIONS:
            if key != "$schema" and not isinstance(value, str):
                out.append(SchemaProblem(here, f"{key} must be a string"))
            continue
        if key in ext:
            if place not in ext[key]:
                out.append(SchemaProblem(here, f"keyword {key!r} is not supported here "
                                               f"(allowed at: {', '.join(sorted(ext[key]))})"))
            continue
        if key not in SUPPORTED:
            out.append(SchemaProblem(here, f"unsupported keyword {key!r}: ci/lib/"
                                           "jsonschema_subset.py does not implement it"))
            continue
        if key == "type":
            names = value if isinstance(value, list) else [value]
            if not names or not all(isinstance(n, str) and n in TYPE_NAMES for n in names):
                out.append(SchemaProblem(here, "type must be one of, or a list of, "
                                               + ", ".join(TYPE_NAMES)))
        elif key == "enum":
            if not isinstance(value, list) or not value:
                out.append(SchemaProblem(here, "enum must be a non-empty list"))
        elif key == "pattern":
            if not isinstance(value, str):
                out.append(SchemaProblem(here, "pattern must be a string"))
            else:
                try:
                    re.compile(value)
                except re.error as e:
                    out.append(SchemaProblem(here, f"pattern does not compile: {e}"))
        elif key == "required":
            if not (isinstance(value, list) and all(isinstance(n, str) for n in value)):
                out.append(SchemaProblem(here, "required must be a list of strings"))
        elif key == "properties":
            if not isinstance(value, dict):
                out.append(SchemaProblem(here, "properties must be an object"))
                continue
            child_place = PROPERTY if place == ROOT else NESTED
            for name, sub in value.items():
                _check(sub, child_place, f"{here}/{name}", ext, out)
        elif key == "items":
            if isinstance(value, list):
                out.append(SchemaProblem(here, "the array form of items is not supported "
                                               "(use a single schema)"))
            else:
                _check(value, NESTED, here, ext, out)
        elif key in ("minItems", "maxItems"):
            if json_type(value) != "integer" or value < 0:
                out.append(SchemaProblem(here, f"{key} must be a non-negative integer"))
        elif key == "uniqueItems":
            if value is not True:
                out.append(SchemaProblem(here, "only uniqueItems: true is supported"))
        elif key == "unevaluatedProperties":
            if value is not False:
                out.append(SchemaProblem(here, "only unevaluatedProperties: false is supported"))
        elif key == "$ref":
            if not isinstance(value, str) or "#" in value:
                out.append(SchemaProblem(here, "$ref must name a schema file, without a "
                                               "fragment"))
        # const: any JSON value is acceptable.
    if "minItems" in node and "maxItems" in node:
        lo, hi = node["minItems"], node["maxItems"]
        if json_type(lo) == json_type(hi) == "integer" and lo > hi:
            out.append(SchemaProblem(loc, "minItems is greater than maxItems"))


# ---------------------------------------------------------------------------
# Evaluation

def _join(path: str, key: str) -> str:
    return key if not path else f"{path}.{key}"


def evaluate(schema: dict, instance: Any, resolve: Callable[[str], dict]) -> list:
    issues: list = []
    _eval(schema, instance, "", resolve, issues, 0)
    # The same failure can be reached twice (a property defined both in a type
    # schema and in the schema it references): report it once.
    seen, out = set(), []
    for i in issues:
        if i not in seen:
            seen.add(i)
            out.append(i)
    return out


def _eval(schema: dict, inst: Any, path: str, resolve, issues: list, depth: int) -> set:
    """Validate `inst` against `schema`; return the object keys it evaluated."""
    if depth > 32:
        raise RecursionError("$ref chain deeper than 32 levels")
    evaluated: set = set()

    if "type" in schema:
        allowed = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        actual = json_type(inst)
        if actual not in allowed:
            message = f"wrong type: expected {' or '.join(allowed)}, got {actual}"
            if allowed == ["array"] and actual in ("string", "integer", "boolean"):
                message += " (write a list, one item per line, even for a single value)"
            issues.append(Issue(path, "type", message))
            return evaluated

    if "$ref" in schema:
        try:
            target = resolve(schema["$ref"])
        except KeyError:
            issues.append(Issue(path, "$ref", f"cannot resolve $ref {schema['$ref']!r}"))
        else:
            evaluated |= _eval(target, inst, path, resolve, issues, depth + 1)

    if "const" in schema and not _equal(inst, schema["const"]):
        issues.append(Issue(path, "const", f"must be {schema['const']!r}"))

    if "enum" in schema and not any(_equal(inst, v) for v in schema["enum"]):
        values = ", ".join(str(v) for v in schema["enum"])
        issues.append(Issue(path, "enum", f"not one of the allowed values ({values})"))

    if "pattern" in schema and isinstance(inst, str):
        if not re.search(schema["pattern"], inst):
            issues.append(Issue(path, "pattern", "does not match the pattern of the schema"))

    if isinstance(inst, list):
        if "minItems" in schema and len(inst) < schema["minItems"]:
            issues.append(Issue(path, "minItems", f"needs at least {schema['minItems']} "
                                                  f"item(s), has {len(inst)}"))
        if "maxItems" in schema and len(inst) > schema["maxItems"]:
            issues.append(Issue(path, "maxItems", f"allows at most {schema['maxItems']} "
                                                  f"item(s), has {len(inst)}"))
        if schema.get("uniqueItems") is True:
            for i, item in enumerate(inst):
                if any(_equal(item, prev) for prev in inst[:i]):
                    issues.append(Issue(f"{path}[{i}]", "uniqueItems",
                                        "repeats an earlier item of the list"))
        if "items" in schema:
            for i, item in enumerate(inst):
                _eval(schema["items"], item, f"{path}[{i}]", resolve, issues, depth)

    if isinstance(inst, dict):
        for name in schema.get("required", ()):
            if name not in inst:
                issues.append(Issue(_join(path, name), "required", "required field is missing"))
        props = schema.get("properties", {})
        for key, value in inst.items():
            if key in props:
                evaluated.add(key)
                _eval(props[key], value, _join(path, key), resolve, issues, depth)
        if schema.get("unevaluatedProperties") is False:
            for key in inst:
                if key not in evaluated:
                    issues.append(Issue(_join(path, key), "unevaluatedProperties",
                                        "field not defined by the schema"))
            evaluated |= set(inst)
    return evaluated
