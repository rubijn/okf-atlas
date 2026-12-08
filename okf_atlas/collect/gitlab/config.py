"""The GitLab collector's committed data files (ADR 0007 amendment of 2026-11-13).

Three JSON files next to this module, each validated in full at load: a file
that does not have the shape below stops the run before any GitLab call
(`ConfigError`, exit 2). Duplicate keys, unknown keys and wrong types are
errors; nothing is ignored silently.

`exclude.json`: GitLab projects never collected::

    {"$comment": "...",
     "projects": [{"gitlab_id": 35, "reason": "One line, no personal data."}]}

  * `gitlab_id`: positive integer, unique in the list;
  * `reason`: one non-empty line. It is committed: never a name, a path that
    holds a name, an e-mail or a secret (checked with the redaction rules).
  An excluded project is counted as excluded (not an error) and never
  observed. An existing entity with an excluded `gitlab_id` is left untouched
  and is not reported as not seen; the run warns by GitLab project ID only.

`not-person-names.json`: GitLab account names that are not persons::

    {"$comment": "...",
     "names": [{"name": "example-packager", "reason": "Service account of a tool."}]}

  * `name`: lowercase letters and digits in hyphen-separated runs, unique. An
    entry of the person-name deny list (display name or username of a GitLab
    account, personal namespace) whose lowercase alphanumeric runs joined by
    hyphens equal `name` is left out of the list (`Example_Packager`,
    `example packager` and `example-packager` all match `example-packager`);
  * `reason`: one non-empty line, as above.
  Only service accounts and tool names belong here, never a person's name.

`kind-by-group.json`: `repo.kind` deduced from the GitLab group::

    {"$comment": "...",
     "groups": {"terraform": "iac", "example-group/charts": "chart"}}

  * key: a group path, lowercase, segments separated by `/`, no leading or
    trailing `/`. It matches a project whose lowercased `path_with_namespace`
    starts with `<key>/`; the longest matching key wins;
  * value: a value of the `kind` enum of `schemas/repo.schema.json`, other
    than `unknown`.
  Applied only when the collector creates the entity (`kind` is an initial
  field); the field stays listed in `unconfirmed` (a deduction, not a fact).
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import NamedTuple, Optional

from okf_atlas.collect.lib import paths, redact, schema

EXCLUDE = "exclude.json"
NOT_PERSONS = "not-person-names.json"
KIND_BY_GROUP = "kind-by-group.json"

_NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_GROUP = re.compile(r"^[a-z0-9_.-]+(?:/[a-z0-9_.-]+)*$")


class ConfigError(ValueError):
    pass


class Config(NamedTuple):
    excluded: dict          # gitlab_id -> reason
    not_persons: frozenset  # normalised account names that are not persons
    kind_by_group: dict     # lowercase group path -> repo.kind value

    def kind_for(self, path_with_namespace: str) -> Optional[tuple]:
        """(group key, kind) of the longest group key containing the project, or None."""
        path = str(path_with_namespace or "").lower()
        best = None
        for group, kind in self.kind_by_group.items():
            if path.startswith(group + "/") and (best is None or len(group) > len(best[0])):
                best = (group, kind)
        return best


EMPTY = Config({}, frozenset(), {})


def norm_name(name: str) -> str:
    """Lowercase alphanumeric runs joined by hyphens: `Example_Packager` -> `example-packager`."""
    return "-".join(re.findall(r"[a-z0-9]+", str(name).lower()))


def _pairs(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise ConfigError(f"duplicate key {k!r}")
        out[k] = v
    return out


def _read(path: Path) -> dict:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as e:
        raise ConfigError(f"{path.name}: cannot be read ({e.strerror})") from None
    try:
        data = json.loads(text, object_pairs_hook=_pairs)
    except ConfigError as e:
        raise ConfigError(f"{path.name}: {e}") from None
    except ValueError as e:
        raise ConfigError(f"{path.name}: not valid JSON (line {getattr(e, 'lineno', '?')})") from None
    if not isinstance(data, dict):
        raise ConfigError(f"{path.name}: the top level must be an object")
    return data


def _keys(name: str, where: str, obj, required: set, optional: set = frozenset({"$comment"})):
    if not isinstance(obj, dict):
        raise ConfigError(f"{name}: {where} must be an object")
    missing = sorted(required - set(obj))
    extra = sorted(set(obj) - required - optional)
    if missing or extra:
        raise ConfigError(f"{name}: {where} must have the keys {sorted(required)}"
                          + (f" (and optionally {sorted(optional)})" if optional else "")
                          + (f"; missing {missing}" if missing else "")
                          + (f"; unknown {extra}" if extra else ""))
    if "$comment" in obj and not isinstance(obj["$comment"], str):
        raise ConfigError(f"{name}: {where}.$comment must be a string")


def _reason(name: str, where: str, value) -> str:
    if not isinstance(value, str) or not value.strip() or "\n" in value or "\r" in value:
        raise ConfigError(f"{name}: {where}.reason must be one non-empty line")
    rule = redact.check_string(value)
    if rule:
        raise ConfigError(f"{name}: {where}.reason refused by redaction rule {rule}")
    return value.strip()


def load_excluded(path: Path) -> dict:
    name = path.name
    data = _read(path)
    _keys(name, "the top level", data, {"projects"})
    if not isinstance(data["projects"], list):
        raise ConfigError(f"{name}: projects must be a list")
    out = {}
    for i, e in enumerate(data["projects"]):
        where = f"projects[{i}]"
        _keys(name, where, e, {"gitlab_id", "reason"}, frozenset())
        gid = e["gitlab_id"]
        if not isinstance(gid, int) or isinstance(gid, bool) or gid <= 0:
            raise ConfigError(f"{name}: {where}.gitlab_id must be a positive integer")
        if gid in out:
            raise ConfigError(f"{name}: {where}.gitlab_id {gid} is listed twice")
        out[gid] = _reason(name, where, e["reason"])
    return out


def load_not_persons(path: Path) -> frozenset:
    name = path.name
    data = _read(path)
    _keys(name, "the top level", data, {"names"})
    if not isinstance(data["names"], list):
        raise ConfigError(f"{name}: names must be a list")
    out = set()
    for i, e in enumerate(data["names"]):
        where = f"names[{i}]"
        _keys(name, where, e, {"name", "reason"}, frozenset())
        n = e["name"]
        if not isinstance(n, str) or not _NAME.match(n):
            raise ConfigError(f"{name}: {where}.name must be lowercase letters and digits in "
                              "hyphen-separated runs")
        if n in out:
            raise ConfigError(f"{name}: {where}.name is listed twice")
        _reason(name, where, e["reason"])
        out.add(n)
    return frozenset(out)


def load_kind_by_group(path: Path, schemas_dir=None) -> dict:
    name = path.name
    data = _read(path)
    _keys(name, "the top level", data, {"groups"})
    groups = data["groups"]
    if not isinstance(groups, dict):
        raise ConfigError(f"{name}: groups must be an object")
    kinds = [k for k in (schema.type_info("repo", schemas_dir).enum("kind") or []) if k != "unknown"]
    out = {}
    for g, kind in groups.items():
        if not _GROUP.match(g):
            raise ConfigError(f"{name}: group key {g!r} must be a lowercase group path "
                              "without leading or trailing /")
        if kind not in kinds:
            raise ConfigError(f"{name}: groups[{g!r}] must be one of the repo kind values "
                              f"{kinds} (schemas/repo.schema.json)")
        out[g] = kind
    return out


def load(folder=None, schemas_dir=None) -> Config:
    """The three files of `folder` (default: the atlas's `collect/gitlab/`)."""
    d = Path(folder) if folder is not None else paths.tables_dir("gitlab")
    return Config(load_excluded(d / EXCLUDE), load_not_persons(d / NOT_PERSONS),
                  load_kind_by_group(d / KIND_BY_GROUP, schemas_dir))
