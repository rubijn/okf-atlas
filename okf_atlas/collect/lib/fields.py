"""Collected-field declarations, `collect/<collector>/fields.json` (ADR 0007 decision 4).

Format::

    {
      "$comment": "free text, ignored",
      "collector": "gitlab",                  # the folder name under collect/
      "actor": "process:collect-gitlab",      # verified[].by and generated.by
      "source_prefix": "gl:",                 # every sources[].resource written starts with it
      "types": {
        "repo": {
          "$comment": "free text, ignored",
          "natural_key": ["forge", "forge_id"],  # match key (ADR 0007 decision 3), subset of collected
          "collected": ["resource", "forge", "forge_id", "default_branch", ...],
          "initial": ["title", "description", "kind", ...],
          "move_on_id_change": true           # optional, default false
        }
      }
    }

* `collected`: fields the collector owns. Rewritten at every run from the
  source; a hand edit is overwritten (entity writing guide §2.6).
* `initial`: fields the collector may seed when it CREATES an entity (a required
  field needs a first value). Afterwards they are hand-written: on an existing
  entity they are ignored, never written.
* Anything else is hand-written: the writer refuses it in a collected dict and
  never touches it in a file.
* The library owns `type`, `status`, `aliases` (only to append a former ID),
  `unconfirmed` (only to drop collected fields or list seeded `unknown` values),
  `verified`, `sources`, `stale_after` and `generated`; they cannot be declared.
* `move_on_id_change`: when the ID the collector computes for a matched entity
  differs from its current ID, the file moves and the old ID goes to `aliases`
  (a transferred GitLab project). Otherwise the entity keeps its ID whatever
  the source says (slugs never change for cosmetic reasons, ADR 0002 §5).
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import NamedTuple

from . import paths, schema

LIB_OWNED = frozenset({"type", "status", "aliases", "unconfirmed", "verified", "sources",
                       "stale_after", "generated"})
SOURCE_PREFIXES = ("gl:", "gh:", "aws:", "ovh:")
_TOP_KEYS = {"$comment", "collector", "actor", "source_prefix", "types"}
_TYPE_KEYS = {"$comment", "natural_key", "collected", "initial", "move_on_id_change"}


class DeclarationError(ValueError):
    pass


class TypeDecl(NamedTuple):
    type: str
    natural_key: tuple
    collected: tuple
    initial: tuple
    move_on_id_change: bool

    def allowed(self) -> frozenset:
        return frozenset(self.collected) | frozenset(self.initial)


class Declaration(NamedTuple):
    collector: str
    actor: str
    source_prefix: str
    types: dict  # type -> TypeDecl

    def type(self, entity_type: str) -> TypeDecl:
        if entity_type not in self.types:
            raise DeclarationError(f"collector {self.collector!r} declares no fields for "
                                   f"type {entity_type!r}")
        return self.types[entity_type]


def problems(raw: dict, schemas_dir=None, folder: str = None) -> list:
    """Every problem of a fields.json content, [] when valid."""
    out = []
    if not isinstance(raw, dict):
        return ["fields.json must hold a JSON object"]
    for k in raw:
        if k not in _TOP_KEYS:
            out.append(f"unknown top-level key {k!r}")
    collector = raw.get("collector")
    if not isinstance(collector, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", collector):
        out.append("collector must be a lowercase name")
    elif folder is not None and collector != folder:
        out.append(f"collector {collector!r} does not match its folder {folder!r}")
    if raw.get("actor") != f"process:collect-{collector}":
        out.append("actor must be process:collect-<collector> (ADR 0004 amendment)")
    if raw.get("source_prefix") not in SOURCE_PREFIXES:
        out.append(f"source_prefix must be one of {SOURCE_PREFIXES} (ADR 0004 §3)")
    types = raw.get("types")
    if not isinstance(types, dict) or not types:
        return out + ["types must be a non-empty object"]
    known = schema.load(schemas_dir)
    for t, decl in types.items():
        if t not in known:
            out.append(f"{t}: not an entity type with a schema")
            continue
        if not isinstance(decl, dict):
            out.append(f"{t}: must be an object")
            continue
        info = known[t]
        for k in decl:
            if k not in _TYPE_KEYS:
                out.append(f"{t}: unknown key {k!r}")
        lists = {}
        for k in ("natural_key", "collected", "initial"):
            v = decl.get(k, [] if k == "initial" else None)
            if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
                out.append(f"{t}.{k}: must be a list of field names")
                v = []
            if len(set(v)) != len(v):
                out.append(f"{t}.{k}: duplicate field")
            lists[k] = v
            for f in v:
                if not info.has(f):
                    out.append(f"{t}.{k}: {f!r} is not a property of schemas/{t}.schema.json "
                               "or common.schema.json")
                elif f in LIB_OWNED:
                    out.append(f"{t}.{k}: {f!r} is written by the library, not declared")
        if not lists["natural_key"]:
            out.append(f"{t}.natural_key: must name at least one field")
        for f in lists["natural_key"]:
            if f not in lists["collected"]:
                out.append(f"{t}.natural_key: {f!r} must also be collected")
        for f in set(lists["collected"]) & set(lists["initial"]):
            out.append(f"{t}: {f!r} is both collected and initial")
        if not isinstance(decl.get("move_on_id_change", False), bool):
            out.append(f"{t}.move_on_id_change: must be true or false")
    return out


def load(collector: str, path=None, schemas_dir=None) -> Declaration:
    """Read and check `collect/<collector>/fields.json`."""
    p = Path(path) if path else paths.fields_file(collector)
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise DeclarationError(f"{p.name} of {collector}: cannot read: {e}") from None
    errs = problems(raw, schemas_dir, folder=collector)
    if errs:
        raise DeclarationError(f"fields.json of {collector}: " + "; ".join(errs))
    types = {
        t: TypeDecl(t, tuple(d["natural_key"]), tuple(d["collected"]),
                    tuple(d.get("initial", [])), bool(d.get("move_on_id_change", False)))
        for t, d in raw["types"].items()
    }
    return Declaration(raw["collector"], raw["actor"], raw["source_prefix"], types)
