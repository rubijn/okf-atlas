"""Read and check `atlas.json`, the configuration of an atlas (ADR 0001, decision 7).

`atlas.json` sits at the atlas root and marks it (`ci/lib/root.py`). It holds
the values that differ from one atlas to another, which the tooling used to
hard-code: the default owner and AWS region, the collectors and migration
sources accepted in `atlas/log.md`, the forge hosts, the stale label, the
citation prefix and the review policy.

The check is strict: a missing or unknown key, or a value of the wrong
shape, is a `ConfigError`. Standard library only (ADR 0009).
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, NamedTuple, Optional

from okf_atlas.ci.lib import zones

FILE = "atlas.json"
VERSION = 1

_NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_HOST = re.compile(r"^[a-z0-9.-]+$")
_REGION = re.compile(r"^[a-z]{2}(?:-[a-z]+)+-\d$")
_FORGE_TYPES = ("gitlab", "github")
# `collect` takes the projects of personal (user) namespaces too: an explicit
# choice of an atlas of personal projects (ADR 0005, amendment of 2026-12-08).
# On a GitLab forge, `collect` needs `users`: the accounts whose projects are read.
_PERSONAL_NAMESPACES = ("skip", "collect")
_OWNER = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")   # a GitHub user or organisation login
_GL_NAME = r"[A-Za-z0-9_](?:[A-Za-z0-9_.-]*[A-Za-z0-9_])?"
_GL_GROUP = re.compile(rf"^{_GL_NAME}(?:/{_GL_NAME})*$")       # a GitLab group, full path
_GL_USER = re.compile(rf"^{_GL_NAME}$")                        # a GitLab username

_KEYS = {"atlas_config", "name", "citation_prefix", "forges", "defaults", "collectors",
         "migration_sources", "stale", "review", "zone", "cites"}
# Optional keys and their value when absent (ADR 0012, amendment of 2026-12-20).
_OPTIONAL = {"zone": None, "cites": {}}
_FORGE_KEYS = {"type", "host", "personal_namespaces"}
# GitLab only, both optional: the groups (with their subgroups) and the user accounts to read.
# With neither, every project the account sees on the host is read.
_GITLAB_KEYS = _FORGE_KEYS | {"groups", "users"}
# GitHub only: the owners to read, and whether private repositories are collected.
_GITHUB_KEYS = _FORGE_KEYS | {"owners", "include_private"}
_DEFAULT_KEYS = {"owner", "owner_source", "aws_region"}
_SOURCE_KEYS = {"id", "resource", "title"}


class ConfigError(Exception):
    """`atlas.json` is missing or malformed."""


class Forge(NamedTuple):
    type: str
    host: str
    personal_namespaces: str
    owners: tuple = ()             # GitHub: user and organisation logins to read
    include_private: bool = False  # GitHub: private repositories are collected too
    groups: tuple = ()             # GitLab: groups to read, full paths; subgroups included
    users: tuple = ()              # GitLab: usernames whose own projects are read


class Config(NamedTuple):
    root: Path
    name: str
    citation_prefix: str
    forges: dict                 # key -> Forge
    default_owner: str
    default_owner_source: dict   # a `sources` entry written with the default owner
    default_aws_region: str
    collectors: tuple            # values of `collector` in atlas/log.md
    migration_sources: tuple     # values of `source` in atlas/log.md
    stale_label: str
    second_admin: bool
    zone: Optional[zones.Zone] = None   # this atlas's zone; None when not declared
    cites: dict = {}                    # atlas key -> Zone, the atlases its relations may name


def _keys(where: str, obj: Any, keys: set) -> dict:
    if not isinstance(obj, dict):
        raise ConfigError(f"{where}: must be an object")
    missing, unknown = keys - obj.keys(), obj.keys() - keys
    if missing:
        raise ConfigError(f"{where}: missing key(s): {', '.join(sorted(missing))}")
    if unknown:
        raise ConfigError(f"{where}: unknown key(s): {', '.join(sorted(unknown))}")
    return obj


def _str(where: str, value: Any, pattern: re.Pattern = None) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{where}: must be a non-empty string")
    if pattern and not pattern.match(value):
        raise ConfigError(f"{where}: {value!r} does not match {pattern.pattern}")
    return value


def _names(where: str, value: Any) -> tuple:
    if not isinstance(value, list) or not value:
        raise ConfigError(f"{where}: must be a non-empty list")
    out = tuple(_str(f"{where}[{i}]", v, _NAME) for i, v in enumerate(value))
    if len(set(out)) != len(out):
        raise ConfigError(f"{where}: duplicate value")
    return out


def _distinct(where: str, value: Any, pattern: re.Pattern) -> tuple:
    """A list, possibly empty, of distinct names (compared without case)."""
    if not isinstance(value, list):
        raise ConfigError(f"{where}: must be a list")
    out = tuple(_str(f"{where}[{i}]", v, pattern) for i, v in enumerate(value))
    if len({v.lower() for v in out}) != len(out):
        raise ConfigError(f"{where}: duplicate value")
    return out


def parse(data: Any, root: Path) -> Config:
    """Check `data`, the parsed `atlas.json` of `root`, and return its values."""
    d = _keys(FILE, {**_OPTIONAL, **data} if isinstance(data, dict) else data, _KEYS)
    if d["atlas_config"] != VERSION or isinstance(d["atlas_config"], bool):
        raise ConfigError(f"{FILE}: atlas_config must be {VERSION}")
    forges = {}
    raw_forges = d["forges"]
    if not isinstance(raw_forges, dict) or not raw_forges:
        raise ConfigError(f"{FILE}: forges must be a non-empty object")
    for key, f in raw_forges.items():
        where = f"{FILE}: forges.{key}"
        _str(where, key, _NAME)
        ftype = f.get("type") if isinstance(f, dict) else None
        if ftype not in _FORGE_TYPES:
            raise ConfigError(f"{where}.type: must be one of {', '.join(_FORGE_TYPES)}")
        if ftype == "github":
            f = _keys(where, {"include_private": False, **f}, _GITHUB_KEYS)
        else:
            f = _keys(where, {"groups": [], "users": [], **f}, _GITLAB_KEYS)
        if f["personal_namespaces"] not in _PERSONAL_NAMESPACES:
            raise ConfigError(f"{where}.personal_namespaces: must be one of "
                              f"{', '.join(_PERSONAL_NAMESPACES)}")
        groups, users = (), ()
        if ftype == "gitlab":
            groups = _distinct(f"{where}.groups", f["groups"], _GL_GROUP)
            users = _distinct(f"{where}.users", f["users"], _GL_USER)
            if (f["personal_namespaces"] == "collect") != bool(users):
                raise ConfigError(f"{where}: personal_namespaces is collect exactly when users "
                                  "lists the accounts to read")
        owners = ()
        if ftype == "github":
            owners = tuple(_str(f"{where}.owners[{i}]", o, _OWNER)
                           for i, o in enumerate(f["owners"] if isinstance(f["owners"], list) else [None]))
            if not owners or len({o.lower() for o in owners}) != len(owners):
                raise ConfigError(f"{where}.owners: must be a non-empty list of distinct logins")
            if not isinstance(f["include_private"], bool):
                raise ConfigError(f"{where}.include_private: must be true or false")
        forges[key] = Forge(ftype, _str(f"{where}.host", f["host"], _HOST),
                            f["personal_namespaces"], owners, f.get("include_private", False),
                            groups, users)
    defaults = _keys(f"{FILE}: defaults", d["defaults"], _DEFAULT_KEYS)
    source = _keys(f"{FILE}: defaults.owner_source", defaults["owner_source"], _SOURCE_KEYS)
    for k in _SOURCE_KEYS:
        _str(f"{FILE}: defaults.owner_source.{k}", source[k])
    stale = _keys(f"{FILE}: stale", d["stale"], {"label"})
    review = _keys(f"{FILE}: review", d["review"], {"second_admin"})
    # Consumers build the citation prefix from the `atlas` key of the export,
    # which is the name (consumer contract 2, section 3).
    if d["citation_prefix"] != d["name"]:
        raise ConfigError(f"{FILE}: citation_prefix must equal name (consumer contract 2)")
    if not isinstance(review["second_admin"], bool):
        raise ConfigError(f"{FILE}: review.second_admin must be true or false")
    try:
        zone = zones.parse(f"{FILE}: zone", d["zone"]) if d["zone"] is not None else None
        if not isinstance(d["cites"], dict):
            raise zones.ZoneError(f"{FILE}: cites: must map atlas keys to zones")
        cites = {}
        for key, z in d["cites"].items():
            _str(f"{FILE}: cites", key, _NAME)
            if key == d["name"]:
                raise zones.ZoneError(f"{FILE}: cites.{key}: an atlas does not cite itself")
            cites[key] = zones.parse(f"{FILE}: cites.{key}", z)
    except zones.ZoneError as e:
        raise ConfigError(str(e)) from None
    if cites and zone is None:
        raise ConfigError(f"{FILE}: cites needs zone, the zone of this atlas")
    return Config(
        root=root,
        name=_str(f"{FILE}: name", d["name"], _NAME),
        citation_prefix=_str(f"{FILE}: citation_prefix", d["citation_prefix"], _NAME),
        forges=forges,
        default_owner=_str(f"{FILE}: defaults.owner", defaults["owner"], _NAME),
        default_owner_source=dict(source),
        default_aws_region=_str(f"{FILE}: defaults.aws_region", defaults["aws_region"], _REGION),
        collectors=_names(f"{FILE}: collectors", d["collectors"]),
        migration_sources=_names(f"{FILE}: migration_sources", d["migration_sources"]),
        stale_label=_str(f"{FILE}: stale.label", stale["label"]),
        second_admin=review["second_admin"],
        zone=zone,
        cites=cites,
    )


def load(root: Path) -> Config:
    """The configuration of the atlas at `root`."""
    path = Path(root) / FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"{path}: not found") from None
    except (OSError, ValueError) as e:
        raise ConfigError(f"{path}: {e}") from None
    return parse(data, Path(root))
