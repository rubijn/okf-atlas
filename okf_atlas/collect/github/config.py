"""The atlas's own table for the GitHub collector: `collect/github/exclude.json`.

    {"$comment": "...",
     "repositories": [{"forge_id": 123456, "reason": "One line, no personal data."}]}

Optional: no file means nothing excluded. A repository listed here is never
collected; an existing entity of it is left untouched and not reported as not
seen. Strict: unknown keys, a non-integer or repeated ID, an empty reason are
errors, and the message names no value.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import NamedTuple

from okf_atlas.collect.lib import paths

EXCLUDE = "exclude.json"


class ConfigError(Exception):
    pass


class Config(NamedTuple):
    excluded: dict          # forge_id -> reason


EMPTY = Config({})


def load(folder=None) -> Config:
    d = Path(folder) if folder is not None else paths.tables_dir("github")
    path = d / EXCLUDE
    if not path.is_file():
        return EMPTY
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ConfigError(f"{EXCLUDE}: cannot be read as JSON") from None
    if not isinstance(data, dict) or set(data) - {"$comment", "repositories"}:
        raise ConfigError(f"{EXCLUDE}: expected the keys $comment and repositories")
    out = {}
    for i, e in enumerate(data.get("repositories") or []):
        if not isinstance(e, dict) or set(e) != {"forge_id", "reason"}:
            raise ConfigError(f"{EXCLUDE}: entry {i}: expected forge_id and reason")
        fid, reason = e["forge_id"], e["reason"]
        if not isinstance(fid, int) or isinstance(fid, bool) or fid <= 0 or fid in out:
            raise ConfigError(f"{EXCLUDE}: entry {i}: forge_id must be a positive integer, once")
        if not isinstance(reason, str) or not reason.strip():
            raise ConfigError(f"{EXCLUDE}: entry {i}: reason must be a non-empty string")
        out[fid] = reason
    return Config(out)
