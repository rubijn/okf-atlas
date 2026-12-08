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
from typing import Any, NamedTuple

FILE = "atlas.json"
VERSION = 1

_NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_HOST = re.compile(r"^[a-z0-9.-]+$")
_REGION = re.compile(r"^[a-z]{2}(?:-[a-z]+)+-\d$")
_FORGE_TYPES = ("gitlab",)
_PERSONAL_NAMESPACES = ("skip",)  # "collect" (an atlas of personal projects) is not built yet

_KEYS = {"atlas_config", "name", "citation_prefix", "forges", "defaults", "collectors",
         "migration_sources", "stale", "review"}
_FORGE_KEYS = {"type", "host", "personal_namespaces"}
_DEFAULT_KEYS = {"owner", "owner_source", "aws_region"}
_SOURCE_KEYS = {"id", "resource", "title"}


class ConfigError(Exception):
    """`atlas.json` is missing or malformed."""


class Forge(NamedTuple):
    type: str
    host: str
    personal_namespaces: str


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


def parse(data: Any, root: Path) -> Config:
    """Check `data`, the parsed `atlas.json` of `root`, and return its values."""
    d = _keys(FILE, data, _KEYS)
    if d["atlas_config"] != VERSION or isinstance(d["atlas_config"], bool):
        raise ConfigError(f"{FILE}: atlas_config must be {VERSION}")
    forges = {}
    raw_forges = d["forges"]
    if not isinstance(raw_forges, dict) or not raw_forges:
        raise ConfigError(f"{FILE}: forges must be a non-empty object")
    for key, f in raw_forges.items():
        where = f"{FILE}: forges.{key}"
        _str(where, key, _NAME)
        f = _keys(where, f, _FORGE_KEYS)
        if f["type"] not in _FORGE_TYPES:
            raise ConfigError(f"{where}.type: must be one of {', '.join(_FORGE_TYPES)}")
        if f["personal_namespaces"] not in _PERSONAL_NAMESPACES:
            raise ConfigError(f"{where}.personal_namespaces: must be one of "
                              f"{', '.join(_PERSONAL_NAMESPACES)}")
        forges[key] = Forge(f["type"], _str(f"{where}.host", f["host"], _HOST),
                            f["personal_namespaces"])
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
