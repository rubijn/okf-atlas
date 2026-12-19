"""Files of the OKF bundle (`atlas/`) and of other derived trees (`index/`).

ADR 0002: an entity is any `.md` file under `atlas/` except the reserved
names `index.md` and `log.md` (at any level); its ID is the path under
`atlas/` without `.md`, and its type is the first path segment.

API
---
    entity_files(atlas_dir) -> [EntityFile]     # sorted by ID
    tree_files(root, hidden=False) -> [(posix relative path, Path)]   # sorted
    ID_PATTERN / ID_RE                          # the entity ID grammar

ID grammar (ADR 0002 §4 and its amendment; the same as the relation patterns
of the schemas): a type folder, then a slug of lowercase letters, digits and
hyphens; `repo/` IDs mirror a GitLab namespace and have two or more slug
segments. Doubled, leading or trailing hyphens are valid: they come from
converting GitLab paths (`_` and `.` become `-`). This module does not check
entity file names against it; `ci/validate.py` will (ADR 0009).

Names starting with `.` (`.DS_Store`, `.gitkeep`) and `__pycache__` are not
part of the bundle and are skipped unless `hidden=True`.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import NamedTuple

__all__ = ["ATLAS_KEY_PATTERN", "EntityFile", "ID_PATTERN", "ID_RE", "QUALIFIED_RE", "RESERVED",
           "entity_files", "split_target", "tree_files"]

RESERVED = frozenset({"index.md", "log.md"})
ID_PATTERN = (r"^(?:(?:alert|cloud-account|deployment|hosting-site|product|service|tool)"
              r"/[a-z0-9-]+|repo(?:/[a-z0-9-]+){2,})$")
ID_RE = re.compile(ID_PATTERN)
# A relation target in another atlas: `<atlas key>:<id>` (ADR 0012, amendment of 2026-12-20).
ATLAS_KEY_PATTERN = r"[a-z0-9]+(?:-[a-z0-9]+)*"
QUALIFIED_RE = re.compile(r"^(" + ATLAS_KEY_PATTERN + r"):(.+)$")


def split_target(value: str):
    """(atlas key, id) of a qualified relation target, (None, value) of a bare ID."""
    m = QUALIFIED_RE.match(value) if isinstance(value, str) else None
    return (m.group(1), m.group(2)) if m else (None, value)


class EntityFile(NamedTuple):
    id: str      # "repo/example-group/tools/fleetboard"
    folder: str  # first segment of the ID: the type the folder declares ("" at the root)
    path: Path


def tree_files(root, hidden: bool = False) -> list:
    root = Path(root)
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames
                             if d != "__pycache__" and (hidden or not d.startswith(".")))
        for name in filenames:
            if not hidden and name.startswith("."):
                continue
            p = Path(dirpath) / name
            out.append((p.relative_to(root).as_posix(), p))
    return sorted(out)


def entity_files(atlas_dir) -> list:
    out = []
    for rel, path in tree_files(atlas_dir):
        if not rel.endswith(".md") or rel.rsplit("/", 1)[-1] in RESERVED:
            continue
        eid = rel[: -len(".md")]
        folder = eid.split("/", 1)[0] if "/" in eid else ""
        out.append(EntityFile(eid, folder, path))
    return sorted(out)
