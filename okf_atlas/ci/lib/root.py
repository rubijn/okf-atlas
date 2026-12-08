"""Find the root of the atlas a command works on (ADR 0015, decision 9 step 1).

The root is the folder that holds `atlas.json`, the atlas configuration
(ADR 0015, step 2). It is given with `--root`, or found from the working
directory and its parents. The tooling does not assume that it sits inside
the atlas it works on.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

MARKER = Path("atlas.json")
ENV = "OKF_ATLAS_ROOT"   # the atlas root, when neither --root nor a start folder is given


class RootError(Exception):
    """No atlas root was found, or the given folder is not one."""


def is_root(path: Path) -> bool:
    return (path / MARKER).is_file()


def find_root(explicit: Optional[Path] = None, start: Optional[Path] = None) -> Path:
    """The atlas root: `explicit` if given, else `$OKF_ATLAS_ROOT` when neither is
    given, else the first of `start` (default: the working directory) and its
    parents that holds `atlas.json`."""
    if explicit is None and start is None and os.environ.get(ENV):
        explicit = Path(os.environ[ENV])
    if explicit is not None:
        path = Path(explicit).resolve()
        if not is_root(path):
            raise RootError(f"{explicit}: not an atlas root (no {MARKER.as_posix()})")
        return path
    here = Path(start or Path.cwd()).resolve()
    for path in (here, *here.parents):
        if is_root(path):
            return path
    raise RootError(f"no atlas root at or above {here} (no {MARKER.as_posix()}); "
                    "run from inside an atlas or pass --root")


def find_config(explicit: Optional[Path] = None, start: Optional[Path] = None):
    """The checked configuration (`ci/lib/config.py`) of the atlas `find_root` finds."""
    from . import config
    return config.load(find_root(explicit, start))
