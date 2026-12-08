#!/usr/bin/env python3
"""Compute the next export version `YYYY.MM.DD.N` (ADR 0006 section 1).

    next_version.py [--today YYYY-MM-DD] [--previous VERSION | --counter N]

Two modes, both print one version on stdout:

  --counter N      N is a monotonic number supplied by the caller (the CI pipeline IID).
                   Prints <today>.N. Needs no read access to the bucket. This is the mode
                   the publish job of the CI fragment (docs/ci-fragment.md) uses. N does not restart at 1 each day; versions still
                   sort by (date, N) and are unique.
  --previous V     V is the previous version (read from private/latest.json), or "" for
                   none. Same date as today: N+1. Older date: <today>.1.
                   Needs read access to private/latest.json.
  (neither)        Same as --previous "": <today>.1.

Clock skew rule: if the previous version's date is in the future relative to today, the
date is kept and N is incremented, so the version never goes backwards.

Today is the current UTC date unless --today is given (tests). A malformed previous
version, an impossible date or a counter below 1 exits 2 with a message on stderr.
Standard library only.
"""
import argparse
import datetime
import re
import sys

VERSION_RE = re.compile(r"^(\d{4})\.(\d{2})\.(\d{2})\.([1-9]\d{0,8})$")


def parse_version(text):
    """Return (date, n) or raise ValueError."""
    m = VERSION_RE.fullmatch(text or "")
    if not m:
        raise ValueError(f"malformed version {text!r}, expected YYYY.MM.DD.N (N >= 1)")
    y, mo, d, n = (int(g) for g in m.groups())
    try:
        return datetime.date(y, mo, d), n
    except ValueError:
        raise ValueError(f"malformed version {text!r}: not a calendar date") from None


def fmt(date, n):
    return f"{date:%Y.%m.%d}.{n}"


def next_version(today, previous=None):
    """today: datetime.date. previous: version string, "" or None."""
    if not previous:
        return fmt(today, 1)
    pdate, pn = parse_version(previous)
    if pdate < today:
        return fmt(today, 1)
    return fmt(pdate, pn + 1)  # same day, or previous in the future: never go backwards


def counter_version(today, counter):
    if not isinstance(counter, int) or isinstance(counter, bool) or counter < 1:
        raise ValueError(f"counter must be an integer >= 1, got {counter!r}")
    return fmt(today, counter)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--today", help="override today's date (YYYY-MM-DD, UTC)")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--previous", help="previous version, or empty for none")
    g.add_argument("--counter", help="monotonic integer used as N (pipeline IID)")
    a = ap.parse_args(argv)
    try:
        if a.today:
            today = datetime.date.fromisoformat(a.today)
        else:
            today = datetime.datetime.now(datetime.timezone.utc).date()
        if a.counter is not None:
            if not re.fullmatch(r"[0-9]{1,9}", a.counter):
                raise ValueError(f"counter must be an integer >= 1, got {a.counter!r}")
            out = counter_version(today, int(a.counter))
        else:
            out = next_version(today, a.previous)
    except ValueError as e:
        print(f"next_version.py: {e}", file=sys.stderr)
        return 2
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
