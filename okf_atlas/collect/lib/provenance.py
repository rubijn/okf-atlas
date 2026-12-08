"""Provenance and freshness written by a collector (ADR 0004 and its amendments, ADR 0008).

* `verified`: a collector run is a verification (ADR 0007 decision 4 appends an
  entry at each run). If the newest entry is already this collector's, its
  `at` is refreshed instead of pushing a second entry by the same actor, so a
  `human:` check is not pushed out of the three kept entries (ADR 0004 §2) by
  repeated runs. Otherwise the new entry goes first. At most three are kept.
* `stale_after` = the run time + the type threshold (ADR 0004 §4).
* `generated` = `{by: <actor>, at: <run time>}`.
* `status`: the rule of `ci/lib/status.py` (ADR 0003 amendment of 2026-11-13),
  computed on the entity as it will be written: `deprecated` if and only if
  `lifecycle` is `decommissioned`; `stable` if `verified` holds a `human:` or
  `process:collect-` actor and `unconfirmed` is empty; `draft` otherwise. An
  entity a collector verified but whose `kind` is still `unknown` stays
  `draft`.
* `sources`: see `merge_sources`.

All timestamps of one run are the same instant (`Run(run_at=...)`), to the
second, with an explicit offset.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from okf_atlas.ci.lib import stale as stale_rule
from okf_atlas.ci.lib import status as status_rule
from okf_atlas.collect.lib import paths

MAX_VERIFIED = 3


class ProvenanceError(ValueError):
    pass


def run_time(at: datetime = None) -> datetime:
    """The run instant: `at` (must carry an offset) or now in UTC, to the second."""
    if at is None:
        at = datetime.now(timezone.utc)
    if at.tzinfo is None:
        raise ProvenanceError("run time needs an explicit UTC offset (ADR 0004)")
    return at.replace(microsecond=0)


def format_ts(at: datetime) -> str:
    return run_time(at).isoformat()


def parse_ts(value: str) -> datetime:
    v = value[:-1] + "+00:00" if value.endswith("Z") else value
    dt = datetime.fromisoformat(v)
    if dt.tzinfo is None:
        raise ProvenanceError("timestamp without offset in the file")
    return dt


def stale_days(entity_type: str, override=None, schemas_dir=None) -> int:
    """Threshold in days: `override` (an int, or a {type: int} mapping), else
    `schemas/stale-thresholds.json` (ADR 0008 section 1), read through
    `ci.lib.stale`."""
    if isinstance(override, int) and not isinstance(override, bool):
        return override
    if isinstance(override, dict) and entity_type in override:
        return int(override[entity_type])
    try:
        table = stale_rule.load_thresholds(schemas_dir or paths.schemas_dir())
    except stale_rule.StaleError as e:
        raise ProvenanceError(str(e)) from None
    if entity_type not in table:
        raise ProvenanceError(f"no stale threshold for type {entity_type!r}")
    return table[entity_type]


def stale_after(at: datetime, days: int) -> str:
    return format_ts(run_time(at) + timedelta(days=days))


def merge_verified(existing, actor: str, at: datetime) -> list:
    entries = [dict(e) for e in (existing or []) if isinstance(e, dict)]
    at = run_time(at)
    if entries and "at" in entries[0]:
        try:
            newest = parse_ts(str(entries[0]["at"]))
        except ValueError:
            raise ProvenanceError("verified[0].at is not a timestamp") from None
        if newest > at:
            raise ProvenanceError("the run time is older than the newest verification of the "
                                  "entity; rerun with a later --run-at")
    new = {"by": actor, "at": format_ts(at)}
    if entries and entries[0].get("by") == actor:
        entries[0] = new
    else:
        entries.insert(0, new)
    return entries[:MAX_VERIFIED]


def status_for(lifecycle, verified, unconfirmed) -> str:
    """`status` for the final `lifecycle`, `verified` and `unconfirmed` of the entity
    (hand-written `unconfirmed` entries included)."""
    return status_rule.expected_status(lifecycle, verified, unconfirmed)


def merge_sources(existing, emitted, prefix: str) -> list:
    """Merge the collector's source entries into the entity's `sources`.

    * Entries whose resource does not start with `prefix` (hand-written `user:`,
      `doc:`, or another collector's) are kept in place.
    * An existing entry with the same resource as an emitted one is updated in
      place: keys the collector sets win, the others (a hand-written `id` cited
      by a body footnote, a `title`) are kept.
    * An existing entry with the prefix that the run did not emit is dropped,
      unless it has an `id` (a body footnote may cite it).
    * Emitted entries not already present are appended, in emitted order.
    """
    emitted = [dict(e) for e in emitted]
    by_resource = {}
    for e in emitted:
        by_resource.setdefault(e["resource"], e)
    out, used = [], set()
    for e in existing or []:
        if not isinstance(e, dict):
            continue
        res = str(e.get("resource", ""))
        if not res.startswith(prefix):
            out.append(dict(e))
        elif res in by_resource:
            merged = dict(e)
            for k, v in by_resource[res].items():
                if not (k == "id" and "id" in e):  # keep the id a footnote may cite
                    merged[k] = v
            out.append(merged)
            used.add(res)
        elif "id" in e:
            out.append(dict(e))
    for e in emitted:
        if e["resource"] not in used:
            out.append(e)
            used.add(e["resource"])
    # sources[].id must stay unique (rule sources-id-unique): a collector id that
    # collides with one already present is dropped from the later entry.
    seen_ids = set()
    for e in out:
        if "id" in e:
            if e["id"] in seen_ids:
                del e["id"]
            else:
                seen_ids.add(e["id"])
    return out
