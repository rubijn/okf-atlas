"""Zones of atlases and the flow rule (ADR 0012, amendment of 2026-12-20).

A zone is a name, a rank (an integer, higher is more restricted) and an optional side. A fact
may flow from zone A to zone B only if rank(A) <= rank(B), and A has no side or has the side of
B. Standard library only.
"""
from __future__ import annotations

import re
from typing import Any, Iterable, NamedTuple, Optional

_NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
KEYS = {"name", "rank", "side"}


class ZoneError(ValueError):
    """A zone object is malformed."""


class Zone(NamedTuple):
    name: str
    rank: int
    side: Optional[str] = None

    def as_dict(self) -> dict:
        d = {"name": self.name, "rank": self.rank}
        if self.side is not None:
            d["side"] = self.side
        return d

    def text(self) -> str:
        return f"{self.name} (rank {self.rank}" + (f", side {self.side})" if self.side else ", no side)")


def parse(where: str, obj: Any) -> Zone:
    """`{"name": ..., "rank": ..., "side": ...}` (side optional) as a Zone."""
    if not isinstance(obj, dict):
        raise ZoneError(f"{where}: must be an object with name, rank and optionally side")
    unknown = set(obj) - KEYS
    if unknown or not {"name", "rank"} <= set(obj):
        raise ZoneError(f"{where}: keys are name, rank and optionally side")
    name, rank, side = obj["name"], obj["rank"], obj.get("side")
    if not isinstance(name, str) or not _NAME.match(name):
        raise ZoneError(f"{where}.name: lowercase letters, digits and hyphens")
    if not isinstance(rank, int) or isinstance(rank, bool) or rank < 0:
        raise ZoneError(f"{where}.rank: a non-negative integer (higher is more restricted)")
    if side is not None and (not isinstance(side, str) or not _NAME.match(side)):
        raise ZoneError(f"{where}.side: lowercase letters, digits and hyphens")
    return Zone(name, rank, side)


def may_flow(src: Zone, dst: Zone) -> bool:
    """Whether a fact of zone `src` may be written in zone `dst`."""
    return src.rank <= dst.rank and (src.side is None or src.side == dst.side)


def most_restricted(zones: Iterable[Zone]) -> Optional[Zone]:
    """The highest rank; on a tie a zone with a side before one without, then by name."""
    zs = [z for z in zones if z is not None]
    if not zs:
        return None
    return max(zs, key=lambda z: (z.rank, z.side is not None, z.side or "", z.name))


def all_flow(srcs: Iterable[Zone], dst: Zone) -> bool:
    """Whether facts drawn from every zone of `srcs` together may be written in `dst`."""
    return all(may_flow(s, dst) for s in srcs)
