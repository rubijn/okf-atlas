"""Reader and checker for `atlas/log.md` (schemas/log-format.md).

Python standard library only (ADR 0009). The format is defined in
`schemas/log-format.md` (ADR 0002 §7, ADR 0007 §7, ADR 0009 §4): an optional
`# <title>` line, then `## YYYY-MM-DD` day headings, newest first, each
holding one or more runs:

    ## 2026-12-01
    * **Collection**: <one-line summary>
      * actor: process:collect-gitlab
      * collector: gitlab
      ...

API
---
    check(text, *, types, actor_pattern, roles) -> [(line, message)]
        Every problem, with its 1-based line number. An empty file, or a file
        holding only the title, is valid (no run yet). Messages never repeat a
        value from the file.
    parse(text) -> [Run]
        The runs, for callers that need them (no checking).

The parsing regexes are those of log-format.md "Parsing". Where that section
says "any other line is ignored", the checker is stricter: a non-blank line
that is not the title, a day heading, a run or one of its fields is reported,
because the format has no other kind of line.
"""
from __future__ import annotations

import re
from datetime import date
from typing import NamedTuple

__all__ = ["FIELDS", "KINDS", "Run", "check", "parse"]

KINDS = ("Collection", "Migration", "Edit")
# Field order of the log-format.md table; `collector` and `source` share a slot.
FIELDS = ("actor", "collector", "source", "scope", "created", "updated", "decommissioned",
          "by_type", "note")
_ORDER = {"actor": 0, "collector": 1, "source": 1, "scope": 2, "created": 3, "updated": 4,
          "decommissioned": 5, "by_type": 6, "note": 7}
_REQUIRED = ("actor", "scope", "created", "updated", "decommissioned")
_COUNTS = ("created", "updated", "decommissioned")

_DAY = re.compile(r"^## (\d{4}-\d{2}-\d{2})$")
_RUN = re.compile(r"^\* \*\*(\w+)\*\*: (.*)$")
_FIELD = re.compile(r"^  \* (\w+): (.*)$")
_TITLE = re.compile(r"^# \S")
_COUNT = re.compile(r"^(?:0|[1-9][0-9]*)$")
_BY_TYPE = re.compile(r"^([a-z-]+) ((?:0|[1-9][0-9]*))/((?:0|[1-9][0-9]*))/((?:0|[1-9][0-9]*))$")


class Run(NamedTuple):
    day: str
    line: int
    kind: str
    summary: str
    fields: dict      # name -> (line, value)


def parse(text: str) -> list:
    runs, day, current = [], None, None
    for no, line in enumerate(text.split("\n"), 1):
        m = _DAY.match(line)
        if m:
            day, current = m.group(1), None
            continue
        m = _RUN.match(line)
        if m:
            current = Run(day or "", no, m.group(1), m.group(2), {})
            runs.append(current)
            continue
        m = _FIELD.match(line)
        if m and current is not None and m.group(1) not in current.fields:
            current.fields[m.group(1)] = (no, m.group(2))
    return runs


def _real_date(s: str) -> bool:
    try:
        date.fromisoformat(s)
    except ValueError:
        return False
    return True


def check(text: str, *, types, actor_pattern: str, roles, collectors, sources) -> list:
    """Problems of `atlas/log.md`. `collectors` and `sources` are the values
    `collector` and `source` may take: `collectors` and `migration_sources`
    of `atlas.json` (ADR 0001, decision 7)."""
    problems: list = []
    add = problems.append
    actor_re = re.compile(actor_pattern)
    types = set(types)
    roles = set(roles)

    lines = text.split("\n")
    if "\r" in text:
        add((text.count("\n", 0, text.index("\r")) + 1, "CR line ending; use LF only"))
        return problems

    seen_title = False
    seen_content = False
    days: list = []            # (line, date string, number of runs)
    run = None                 # dict for the run being read
    runs: list = []

    def close_run():
        if run is None:
            return
        _check_run(run, add, actor_re, types, roles, collectors, sources)

    for no, line in enumerate(lines, 1):
        if line.strip() == "":
            continue
        if _TITLE.match(line) and not line.startswith("## "):
            if seen_title or seen_content:
                add((no, "only one '# <title>' line is allowed, before the first day"))
            seen_title = True
            continue
        m = _DAY.match(line)
        if m:
            close_run()
            run = None
            seen_content = True
            d = m.group(1)
            if not _real_date(d):
                add((no, "day heading is not a real date (YYYY-MM-DD)"))
            elif days and days[-1][1] is not None:
                prev = days[-1][1]
                if d == prev:
                    add((no, "day heading repeated; runs of one day share one heading"))
                elif d > prev:
                    add((no, "days are not newest first"))
            days.append([no, d if _real_date(d) else None, 0])
            continue
        m = _RUN.match(line)
        if m:
            close_run()
            seen_content = True
            run = {"line": no, "kind": m.group(1), "summary": m.group(2), "fields": {},
                   "last": -1}
            runs.append(run)
            if not days:
                add((no, "run before the first '## YYYY-MM-DD' heading"))
            else:
                days[-1][2] += 1
            if run["kind"] not in KINDS:
                add((no, f"run kind must be one of: {', '.join(KINDS)}"))
            if not run["summary"].strip():
                add((no, "run summary is empty"))
            continue
        m = _FIELD.match(line)
        if m:
            seen_content = True
            if run is None:
                add((no, "field line outside a run"))
                continue
            name, value = m.group(1), m.group(2)
            if name not in _ORDER:
                add((no, f"unknown field {name!r}; allowed: {', '.join(FIELDS)}"))
                continue
            if name in run["fields"]:
                add((no, f"field {name!r} repeated in the same run"))
                continue
            if _ORDER[name] < run["last"]:
                add((no, f"field {name!r} out of order; expected order: {', '.join(FIELDS)}"))
            run["last"] = max(run["last"], _ORDER[name])
            run["fields"][name] = (no, value)
            continue
        seen_content = True
        add((no, "line is not part of the log format (title, '## YYYY-MM-DD', "
                 "'* **Kind**: summary' or '  * field: value')"))
    close_run()

    for no, _d, count in days:
        if count == 0:
            add((no, "day heading with no run (no empty days)"))
    return sorted(problems)


def _check_run(run: dict, add, actor_re, types: set, roles: set, collectors, sources) -> None:
    no, kind, fields = run["line"], run["kind"], run["fields"]
    for name in _REQUIRED:
        if name not in fields:
            add((no, f"run is missing the required field {name!r}"))
    if kind == "Collection":
        if "collector" not in fields:
            add((no, "a Collection run needs a 'collector' field"))
        if "source" in fields:
            add((fields["source"][0], "'source' is not used by a Collection run"))
    elif kind == "Migration":
        if "source" not in fields:
            add((no, "a Migration run needs a 'source' field"))
        if "collector" in fields:
            add((fields["collector"][0], "'collector' is not used by a Migration run"))
    elif kind == "Edit":
        for name in ("collector", "source"):
            if name in fields:
                add((fields[name][0], f"{name!r} is not used by an Edit"))
        if fields.get("actor", (0, ""))[1].startswith("process:"):
            add((fields["actor"][0], "the actor of an Edit is human:<role> or <agent>/<model>"))

    for name, (line, value) in fields.items():
        if not value.strip():
            add((line, f"field {name!r} is empty"))
            continue
        if value != value.strip():
            add((line, f"field {name!r} has leading or trailing spaces"))
            value = value.strip()
        if name == "actor":
            if not actor_re.search(value):
                add((line, "actor is not one of human:<role>, process:collect-<collector>, "
                           "process:migrate-<source>, <agent>/<model>"))
            elif value.startswith("human:") and value[len("human:"):] not in roles:
                add((line, "actor role is not a code of schemas/vocab/roles.json"))
        elif name == "collector" and value not in collectors:
            add((line, f"collector must be one of: {', '.join(collectors)}"))
        elif name == "source" and value not in sources:
            add((line, f"source must be one of: {', '.join(sources)}"))
        elif name == "scope":
            _check_scope(value, line, add, types)
        elif name in _COUNTS and not _COUNT.match(value):
            add((line, f"{name} must be an integer >= 0"))
        elif name == "by_type":
            _check_by_type(value, line, add, types, fields)


def _check_scope(value: str, line: int, add, types: set) -> None:
    if value == "all":
        return
    for part in value.split(","):
        part = part.strip()
        if part in types:
            continue
        m = re.match(r"^([a-z-]+)((?:/[a-z0-9-]+)*)/$", part)
        if m and m.group(1) in types:
            continue
        add((line, "scope is 'all' or a comma-separated list of entity types and ID "
                   "prefixes ending in '/'"))
        return


def _check_by_type(value: str, line: int, add, types: set, fields: dict) -> None:
    totals = [0, 0, 0]
    seen = set()
    for part in value.split(","):
        m = _BY_TYPE.match(part.strip())
        if not m or m.group(1) not in types:
            add((line, "by_type is a comma-separated list of '<type> <created>/<updated>/"
                       "<decommissioned>'"))
            return
        if m.group(1) in seen:
            add((line, "by_type lists a type twice"))
            return
        seen.add(m.group(1))
        for k in range(3):
            totals[k] += int(m.group(k + 2))
    for k, name in enumerate(_COUNTS):
        if name in fields and _COUNT.match(fields[name][1].strip()):
            if int(fields[name][1]) != totals[k]:
                add((line, f"by_type {name} counts do not add up to the {name} field"))
