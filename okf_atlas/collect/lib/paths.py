"""Locations used by the collectors.

The atlas root is found from the working directory, or set by `--root`
(`set_root`), as for the `ci/` tools (ADR 0015, decision 9 step 1); its
`atlas.json` gives the values that differ between atlases (`config`, step 2). The
collectors' field declarations (`collect/<collector>/fields.json`) ship with the
engine: they are part of the shared contract. The tables that name what one
atlas excludes or renames (exclusions, neutral names, kinds by group) belong to
that atlas, in `<atlas root>/collect/<collector>/` (`tables_dir`).
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from okf_atlas.ci.lib import config as atlas_config
from okf_atlas.ci.lib import root as atlas_root
from okf_atlas.ci.lib.config import ConfigError  # noqa: F401  (re-exported for the collectors)
from okf_atlas.ci.lib.root import RootError  # noqa: F401  (re-exported for the collectors)

COLLECT_DIR = Path(__file__).resolve().parents[1]

_config: Optional[atlas_config.Config] = None


def set_root(path: Optional[Path]) -> Path:
    """Fix the atlas root: `path`, or the one found from the working directory,
    and read its `atlas.json`. Raises RootError or ConfigError."""
    global _config
    _config = atlas_root.find_config(Path(path) if path else None)
    return _config.root


def config() -> atlas_config.Config:
    """The configuration of the atlas root (`atlas.json`), read on first use."""
    if _config is None:
        set_root(None)
    return _config


def repo_root() -> Path:
    """The atlas root, found on first use."""
    return config().root


def atlas_dir() -> Path:
    return repo_root() / "atlas"


def schemas_dir() -> Path:
    return repo_root() / "schemas"


def tables_dir(collector: str) -> Path:
    """`<atlas root>/collect/<collector>/`: the atlas's own tables for a collector."""
    return repo_root() / "collect" / collector


def fields_file(collector: str) -> Path:
    """`collect/<collector>/fields.json`."""
    return COLLECT_DIR / collector / "fields.json"
