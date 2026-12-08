"""The OKF `status` an entity must carry (ADR 0003 amendments of 2026-11-13).

The rule, in this order:

* `deprecated` if and only if `lifecycle` is `decommissioned`;
* `stable` if `verified` holds at least one trusted actor (`human:<role>` or
  `process:collect-<collector>`) and `unconfirmed` is absent or empty;
* `draft` otherwise.

Entries by `process:migrate-<source>` or by an agent (`<agent>/<model>`) are
not trusted. A collector-verified entity that still lists a field in
`unconfirmed` (an `unknown` owner, a seeded guess) is therefore `draft`.

Shared by `ci/validate.py` (rule `draft-until-trusted-verification`) and the
collectors (`collect/lib/provenance.py`), so both apply one definition.
Standard library only, no import from the rest of `ci/lib`.

API
---
    expected_status(lifecycle, verified, unconfirmed) -> "draft" | "stable" | "deprecated"
    has_trusted_actor(verified) -> bool
    TRUSTED_ACTOR                       # compiled pattern of a trusted actor
"""
from __future__ import annotations

import re

__all__ = ["TRUSTED_ACTOR", "expected_status", "has_trusted_actor"]

TRUSTED_ACTOR = re.compile(r"^(?:human:|process:collect-)")


def has_trusted_actor(verified) -> bool:
    """True if any `verified` entry's `by` is `human:` or `process:collect-`."""
    if not isinstance(verified, list):
        return False
    return any(isinstance(v, dict) and isinstance(v.get("by"), str) and TRUSTED_ACTOR.match(v["by"])
               for v in verified)


def expected_status(lifecycle, verified, unconfirmed) -> str:
    """The status the rule gives for these three field values (each may be None)."""
    if lifecycle == "decommissioned":
        return "deprecated"
    if has_trusted_actor(verified) and not unconfirmed:
        return "stable"
    return "draft"
