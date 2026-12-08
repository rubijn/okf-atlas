#!/usr/bin/env python3
"""Refuse company literals in the tracked files of this repository.

okf-atlas is public; the atlases that use it are not. A list of literals that
must never appear here (company names, hosts, groups, account names) is kept
outside the repository and given to this script:

    python3 tools/literal_scan.py --file <list>     # one value per line, '#' comments
    COMPANY_LITERALS="$(cat <list>)" python3 tools/literal_scan.py

The CI reads the list from the `COMPANY_LITERALS` secret; the pre-push hook from
a file on the maintainer's workstation. A value matches case-insensitively as a
whole token: not preceded or followed by a letter, a digit or `_`. Author and
committer identities of the history are checked too. The report
names the file, the line and the position of the value in the list, never the
value itself, so a CI log does not leak it. Standard library only.

Exit codes: 0 nothing found, 1 literals found, 2 no list or unreadable list.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

ENV = "COMPANY_LITERALS"


def parse(text: str) -> list[str]:
    """The values of a list: one per line, blank lines and `#` comments skipped."""
    out = []
    for line in text.splitlines():
        value = line.strip()
        if value and not value.startswith("#"):
            out.append(value)
    return out


def compile_list(values: list[str]) -> list[re.Pattern]:
    return [re.compile(r"(?<![A-Za-z0-9_])" + re.escape(v) + r"(?![A-Za-z0-9_])", re.IGNORECASE)
            for v in values]


def tracked_files(root: Path) -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True, check=True)
    return [p for p in out.stdout.decode("utf-8").split("\0") if p]


def identities(root: Path) -> list[str]:
    """Every author and committer name and e-mail of the history, once each."""
    out = subprocess.run(["git", "log", "--all", "--format=%an%n%ae%n%cn%n%ce"], cwd=root,
                         capture_output=True)
    if out.returncode != 0:          # no commit yet
        return []
    return sorted(set(l for l in out.stdout.decode("utf-8", "replace").splitlines() if l))


def scan(root: Path, patterns: list[re.Pattern], files: list[str]) -> list[tuple[str, int, int]]:
    """[(file, line, position in the list from 1)] for every match."""
    hits = []
    for rel in files:
        path = root / rel
        if not path.is_file() or path.is_symlink():
            continue
        try:
            text = path.read_bytes().decode("utf-8", errors="replace")
        except OSError:
            continue
        for n, line in enumerate(text.splitlines(), start=1):
            for i, pat in enumerate(patterns, start=1):
                if pat.search(line):
                    hits.append((rel, n, i))
    return hits


def main(argv: list[str] | None = None, env: dict | None = None) -> int:
    env = os.environ if env is None else env
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--file", type=Path, help="the list of literals (default: $COMPANY_LITERALS)")
    ap.add_argument("--root", type=Path, default=Path.cwd(), help="repository root (default: .)")
    args = ap.parse_args(argv)
    if args.file:
        try:
            text = args.file.read_text(encoding="utf-8")
        except OSError as exc:
            print(f"literal scan: cannot read the list: {exc.strerror}", file=sys.stderr)
            return 2
    else:
        text = env.get(ENV, "")
    values = parse(text)
    if not values:
        print(f"literal scan: no list given (--file or ${ENV}); refusing to pass without one",
              file=sys.stderr)
        return 2
    patterns = compile_list(values)
    hits = scan(args.root, patterns, tracked_files(args.root))
    for rel, n, i in hits:
        print(f"{rel}:{n}: company literal #{i} of the list")
    # Commit metadata is published too: no company e-mail or name as author or committer.
    for k, ident in enumerate(identities(args.root), start=1):
        for i, pat in enumerate(patterns, start=1):
            if pat.search(ident):
                hits.append(("<git identity>", k, i))
                print(f"git history: an author or committer identity holds company literal #{i}")
    print(f"literal scan: {len(values)} literal(s), {len(hits)} match(es)")
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
