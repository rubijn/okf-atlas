"""Where the type schemas come from (ADR 0001, decisions 4 and 5).

The type schemas (`common.schema.json` and one `<type>.schema.json` per entity
type) are the shared contract: they ship with the engine, in
`okf_atlas/schemas/`. An atlas's own `schemas/` folder holds only what is its
own: `overlay.json`, `vocab/` and `stale-thresholds.json`.

An atlas folder that still holds `common.schema.json` is read as a complete
schema set (an atlas moving to the engine keeps its copies for one cycle, and
tests use edited copies). `differing_copies` tells which of those copies are not
the engine's; `atlas validate` refuses them, so no atlas value hides in a base
schema.
"""
from __future__ import annotations

from pathlib import Path

COMMON = "common.schema.json"
SUFFIX = ".schema.json"
BASE_DIR = Path(__file__).resolve().parents[2] / "schemas"


def base_dir(schemas_dir) -> Path:
    """The folder to read the type schemas from: the atlas's `schemas_dir` when it
    holds `common.schema.json`, else the engine's base schemas."""
    d = Path(schemas_dir)
    return d if (d / COMMON).is_file() else BASE_DIR


def differing_copies(schemas_dir) -> list:
    """File names of the type schemas in the atlas's `schemas_dir` that are not
    byte-identical to the engine's, or that the engine does not define."""
    d = Path(schemas_dir)
    if not d.is_dir() or d.resolve() == BASE_DIR.resolve():
        return []
    out = []
    for path in sorted(d.glob("*" + SUFFIX)):
        base = BASE_DIR / path.name
        if not base.is_file() or base.read_bytes() != path.read_bytes():
            out.append(path.name)
    return out
