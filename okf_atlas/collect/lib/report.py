"""Run report and `atlas/log.md` entry (ADR 0007 decision 7, `schemas/log-format.md`).

Per type, a run sorts every observation and every existing entity in scope into:

* `created`: new entity file;
* `updated`: an existing entity whose data changed beyond the provenance
  refresh (a collected field, `status`, `unconfirmed`, `sources`, `aliases`);
* `unchanged`: an existing entity whose collected data is the same; only
  `verified`, `stale_after` and `generated` are refreshed;
* `moved`: an existing entity whose file moved (also counted in `updated`);
* `not_seen`: an entity in the run's scope that the source no longer shows.
  Reported, never modified or deleted (ADR 0007 decision 5);
* `collisions`: a slug or a move target already taken (ADR 0002 amendment);
  never resolved automatically;
* `duplicates`: existing entities that share a natural key; not written;
* `skipped`: observations not written, with the reason (missing required
  field, conflicting observations, provenance error);
* `unkeyed`: existing entities without a complete natural key, which no
  collector can match;
* `warnings`: anything else worth reading (an entity seen again after being
  decommissioned, an ID the collector would compute differently).

The text of the report may name natural keys (host names, account IDs): it is
for the admin's terminal and the merge request, not for a committed file. The
log entry holds counts only.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

LIST_FIELDS = ("created", "updated", "unchanged", "moved", "not_seen", "collisions",
               "duplicates", "skipped", "unkeyed", "warnings")


class TypeReport:
    def __init__(self, entity_type: str):
        self.type = entity_type
        for f in LIST_FIELDS:
            setattr(self, f, [])
        self.modified = 0   # existing files whose bytes change (log `updated`)

    def counts(self) -> dict:
        return {f: len(getattr(self, f)) for f in LIST_FIELDS}


class Report:
    def __init__(self, collector: str, actor: str, run_at: str, dry_run: bool = False):
        self.collector = collector
        self.actor = actor
        self.run_at = run_at
        self.dry_run = dry_run
        self.types: dict = {}

    def t(self, entity_type: str) -> TypeReport:
        if entity_type not in self.types:
            self.types[entity_type] = TypeReport(entity_type)
        return self.types[entity_type]

    def has_errors(self) -> bool:
        return any(r.collisions or r.duplicates or r.skipped for r in self.types.values())

    def summary(self) -> str:
        head = f"{self.collector} collection at {self.run_at}" + (" (dry run, nothing written)"
                                                                 if self.dry_run else "")
        lines = [head]
        for t in sorted(self.types):
            r = self.types[t]
            c = r.counts()
            lines.append(f"{t}: created {c['created']}, updated {c['updated']}, unchanged "
                         f"{c['unchanged']}, moved {c['moved']}, not seen {c['not_seen']}, "
                         f"collisions {c['collisions']}, duplicates {c['duplicates']}, "
                         f"skipped {c['skipped']}, unkeyed {c['unkeyed']}")
            for old, new in r.moved:
                lines.append(f"  moved: {old} -> {new} (old ID added to aliases)")
            for i in r.not_seen:
                lines.append(f"  not seen: {i} (set lifecycle: decommissioned by hand if gone)")
            for what, why in r.collisions:
                lines.append(f"  collision: {what}: {why}")
            for what, ids in r.duplicates:
                lines.append(f"  duplicate natural key {what}: {', '.join(ids)}")
            for what, why in r.skipped:
                lines.append(f"  skipped: {what}: {why}")
            for i in r.unkeyed:
                lines.append(f"  unkeyed: {i} (natural key incomplete, cannot be matched)")
            for w in r.warnings:
                lines.append(f"  warning: {w}")
        return "\n".join(lines)

    def log_entry(self, summary: str, scope: str = "all", decommissioned: Optional[dict] = None,
                  note: Optional[str] = None) -> str:
        """The run's bullet for `atlas/log.md`, in the format of schemas/log-format.md.

        `scope`: `all`, types (`repo`) or ID prefixes (`repo/example-group/`), comma-separated.
        `decommissioned`: {type: count} the admin decommissioned in the same merge
        request (a collector never does it itself)."""
        for v, what in ((summary, "summary"), (scope, "scope"), (note or "", "note")):
            if "\n" in v:
                raise ValueError(f"log {what} must be one line")
        dec = decommissioned or {}
        created = sum(len(r.created) for r in self.types.values())
        updated = sum(r.modified for r in self.types.values())
        by_type = []
        for t in sorted(set(self.types) | set(dec)):
            r = self.t(t)
            parts = (len(r.created), r.modified, int(dec.get(t, 0)))
            if any(parts):
                by_type.append(f"{t} {parts[0]}/{parts[1]}/{parts[2]}")
        auto = []
        totals = {f: sum(len(getattr(r, f)) for r in self.types.values()) for f in LIST_FIELDS}
        if totals["unchanged"]:
            auto.append(f"{totals['unchanged']} re-verified without change")
        if totals["moved"]:
            auto.append(f"{totals['moved']} moved, old ID kept in aliases")
        if totals["not_seen"]:
            auto.append(f"{totals['not_seen']} not found in the source, reported, not modified")
        for f, label in (("collisions", "slug collisions"), ("duplicates", "duplicate natural keys"),
                         ("skipped", "skipped"), ("unkeyed", "without a complete natural key")):
            if totals[f]:
                auto.append(f"{totals[f]} {label}")
        if note:
            auto.append(note)
        lines = [
            f"* **Collection**: {summary}",
            f"  * actor: {self.actor}",
            f"  * collector: {self.collector}",
            f"  * scope: {scope}",
            f"  * created: {created}",
            f"  * updated: {updated}",
            f"  * decommissioned: {sum(int(v) for v in dec.values())}",
        ]
        if by_type:
            lines.append(f"  * by_type: {', '.join(by_type)}")
        if auto:
            lines.append(f"  * note: {'; '.join(auto)}.")
        return "\n".join(lines)


_DAY = re.compile(r"^## (\d{4}-\d{2}-\d{2})$")


def append_log_entry(log_path, day: str, entry: str) -> str:
    """Insert `entry` under `## <day>` in `atlas/log.md`: newest day first, the
    newest run first within a day (schemas/log-format.md). Returns the new text
    and writes it. Older entries are never modified."""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        raise ValueError("day must be YYYY-MM-DD")
    p = Path(log_path)
    text = p.read_text(encoding="utf-8") if p.exists() else "# Atlas Update Log\n"
    lines = text.rstrip("\n").split("\n")
    entry_lines = entry.rstrip("\n").split("\n")
    for i, line in enumerate(lines):
        m = _DAY.match(line)
        if not m:
            continue
        if m.group(1) == day:
            lines[i + 1:i + 1] = entry_lines
            break
        if m.group(1) < day:
            lines[i:i] = [f"## {day}"] + entry_lines + [""]
            break
    else:
        lines += ["", f"## {day}"] + entry_lines
    new = "\n".join(lines) + "\n"
    p.write_text(new, encoding="utf-8")
    return new
