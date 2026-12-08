"""Stale thresholds and the staleness test (ADR 0008), shared by every script.

Reads `schemas/stale-thresholds.json` strictly and answers "is this entity
stale?". Used by `ci/validate.py`, `ci/stale_issues.py` and the collectors
(`collect/lib/provenance.py`).

API
---
    load_thresholds(schemas_dir) -> dict[type_name, days]
    is_stale(stale_after, lifecycle, now) -> bool
    StaleError                      # a ValueError

File shape (nothing else is accepted):

    {"$comment": "<text>", "thresholds": {"<type>": <positive int>, ...}}

`$comment` is optional; `thresholds` holds exactly one entry per entity type,
the types being those of `schemas/<type>.schema.json`. An unknown type, a
missing type, an unknown top-level key, or a value that is not a positive
integer (booleans included) is an error.

`is_stale` (ADR 0008 section 2): `now >= stale_after`, and never for a
`decommissioned` entity (its `stale_after` is then not read). `stale_after` is an ISO 8601 timestamp with an offset;
anything else raises ValueError. `now` must be timezone-aware.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

from . import schema_home
from . import schemas as schema_lib

__all__ = ["StaleError", "THRESHOLDS_FILE", "is_stale", "load_thresholds"]

THRESHOLDS_FILE = "stale-thresholds.json"
_ALLOWED_KEYS = {"$comment", "thresholds"}
_OFFSET = re.compile(r"(Z|[+-][0-9]{2}:[0-9]{2})$")


class StaleError(ValueError):
    pass


def load_thresholds(schemas_dir) -> dict:
    root = Path(schemas_dir)
    path = root / THRESHOLDS_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as e:
        raise StaleError(f"{path}: cannot read stale thresholds: {e.strerror or e}") from None
    except ValueError as e:
        raise StaleError(f"{path}: not valid JSON: {e}") from None
    if not isinstance(data, dict):
        raise StaleError(f"{path}: expected a JSON object")
    unknown = sorted(set(data) - _ALLOWED_KEYS)
    if unknown:
        raise StaleError(f"{path}: unknown key(s) {unknown}; only $comment and thresholds")
    table = data.get("thresholds")
    if not isinstance(table, dict):
        raise StaleError(f"{path}: 'thresholds' must be an object of days per type")
    # Same rule as ci.lib.schemas.load, by file name only: a schema with its own
    # problem must not hide the thresholds (the validator reports it itself).
    types = {p.name[: -len(schema_lib.SUFFIX)]
             for p in schema_home.base_dir(root).glob("*" + schema_lib.SUFFIX)
             if p.name != schema_lib.COMMON}
    if not types:
        raise StaleError(f"{root}: no <type>{schema_lib.SUFFIX} file to take the types from")
    extra = sorted(set(table) - types)
    if extra:
        raise StaleError(f"{path}: unknown entity type(s) {extra}")
    missing = sorted(types - set(table))
    if missing:
        raise StaleError(f"{path}: no threshold for type(s) {missing}")
    out = {}
    for t in sorted(types):
        v = table[t]
        if isinstance(v, bool) or not isinstance(v, int) or v <= 0:
            raise StaleError(f"{path}: threshold of {t!r} must be a positive integer "
                             f"number of days, got {v!r}")
        out[t] = v
    return out


def _parse(stale_after) -> datetime:
    if not isinstance(stale_after, str) or not _OFFSET.search(stale_after):
        raise ValueError(f"stale_after must be an ISO 8601 timestamp with an offset, "
                         f"got {stale_after!r}")
    v = stale_after[:-1] + "+00:00" if stale_after.endswith("Z") else stale_after
    try:
        dt = datetime.fromisoformat(v)
    except ValueError:
        raise ValueError(f"stale_after is not a timestamp: {stale_after!r}") from None
    if dt.tzinfo is None:
        raise ValueError(f"stale_after has no offset: {stale_after!r}")
    return dt


def is_stale(stale_after: str, lifecycle, now: datetime) -> bool:
    if now.tzinfo is None:
        raise ValueError("now must carry a UTC offset")
    if lifecycle == "decommissioned":
        return False
    return now >= _parse(stale_after)
