#!/usr/bin/env python3
"""SessionStart hook of the plugin `atlas`: say when an atlas install is stale (okf-atlas ADR 0012).

Opt-in: prints nothing unless `OKF_ATLAS_HOME_HOOK=1` is set (in the shell, or in the `env` of
the Claude Code settings). Reads only `<home>/*/installed.json`; never downloads, never writes.
The home is `$OKF_ATLAS_HOME`, else `~/.config/okf-atlas`. An install is stale when its last
check (`checked_at`, else `installed_at`) is more than 7 days old. Exit 0 always.

Standard library only, Python 3.10+.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

STALE_AFTER = timedelta(days=7)


def stale_lines(home: Path, now: datetime) -> list[str]:
    lines = []
    for f in sorted(home.glob("*/installed.json")) if home.is_dir() else []:
        try:
            info = json.loads(f.read_text(encoding="utf-8"))
            stamp = info.get("checked_at") or info.get("installed_at")
            checked = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        except (OSError, ValueError, TypeError, AttributeError):
            lines.append(f"okf-atlas: {f.parent.name}: unreadable installed.json; run `atlas home status`.")
            continue
        if now - checked > STALE_AFTER:
            lines.append(f"okf-atlas: the {f.parent.name} atlas install was checked {(now - checked).days} "
                         "day(s) ago; answers from it may be out of date. Suggest `atlas home update`.")
    return lines


def main() -> int:
    if os.environ.get("OKF_ATLAS_HOME_HOOK") != "1":
        return 0
    home = Path(os.environ.get("OKF_ATLAS_HOME") or "~/.config/okf-atlas").expanduser()
    for line in stale_lines(home, datetime.now(timezone.utc)):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
