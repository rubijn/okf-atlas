"""`atlas`: the one command of okf-atlas.

    atlas [--root DIR] validate [...]       entities against the schemas (ci/validate.py)
    atlas [--root DIR] check [...]          the same as validate
    atlas [--root DIR] scan [...]           secrets, Vault links, local paths, personal e-mails
    atlas [--root DIR] index [--check]      build or check index/ and the index.md files
    atlas [--root DIR] exports --version V  private and public export archives
    atlas [--root DIR] value-guard [...]    no IP address or account number in a public build
    atlas [--root DIR] stale [...]          the stale-entity issues (--dry-run to look only)
    atlas [--root DIR] next-version [...]   the next export version
    atlas [--root DIR] collect gitlab|github|aws|ovh [...]   a collector (an admin's workstation only)
    atlas engine-path                       the folder of the installed engine (schemas/, collect/)
    atlas home install|update|status|lookup|uninstall [...]  the atlas home of this machine (ADR 0012)

The atlas is the folder that holds `atlas.json`: `--root`, else `$OKF_ATLAS_ROOT`,
else the working directory or one of its parents. `atlas engine-path` and `atlas home` need
no atlas; `atlas home` works on the home ($OKF_ATLAS_HOME, else ~/.config/okf-atlas). Each
other sub-command runs from the atlas root and keeps its own options (`atlas <command> --help`).
"""
from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

from okf_atlas.ci.lib import root as atlas_root

COMMANDS = {
    "validate": "okf_atlas.ci.validate",
    "check": "okf_atlas.ci.validate",     # the same checks, under the name ADR 0012 uses
    "scan": "okf_atlas.ci.scan_secrets",
    "index": "okf_atlas.ci.build_index",
    "exports": "okf_atlas.ci.build_exports",
    "value-guard": "okf_atlas.ci.value_guard",
    "stale": "okf_atlas.ci.stale_issues",
    "next-version": "okf_atlas.ci.next_version",
}
COLLECTORS = {
    "gitlab": "okf_atlas.collect.gitlab.collector",
    "github": "okf_atlas.collect.github.collector",
    "aws": "okf_atlas.collect.aws.collector",
    "ovh": "okf_atlas.collect.ovh.collector",
}


def usage(code: int) -> int:
    print(__doc__.strip(), file=sys.stderr if code else sys.stdout)
    return code


def main(argv: list | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    root = None
    if argv[:1] == ["--root"]:
        if len(argv) < 2:
            return usage(2)
        root, argv = Path(argv[1]), argv[2:]
    elif argv and argv[0].startswith("--root="):
        root, argv = Path(argv[0].split("=", 1)[1]), argv[1:]
    if not argv or argv[0] in ("-h", "--help"):
        return usage(0 if argv else 2)
    command, rest = argv[0], argv[1:]
    if command == "engine-path":      # `import okf_atlas` fails outside a uv or pipx environment
        if rest:
            print("atlas engine-path: takes no argument", file=sys.stderr)
            return 2
        print(Path(__file__).resolve().parent)
        return 0
    if command == "home":
        if root is not None:          # the clone whose local-repos.json `install` may move
            os.environ[atlas_root.ENV] = str(root.resolve())
        from okf_atlas.home import cli as home_cli
        return home_cli.main(rest)
    if command == "collect":
        if not rest or rest[0] not in COLLECTORS:
            print(f"atlas collect: one of {', '.join(COLLECTORS)}", file=sys.stderr)
            return 2
        module, rest = COLLECTORS[rest[0]], rest[1:]
    elif command in COMMANDS:
        module = COMMANDS[command]
    else:
        print(f"atlas: unknown command {command!r}", file=sys.stderr)
        return usage(2)
    try:
        found = atlas_root.find_root(root)
    except atlas_root.RootError as e:
        print(f"atlas: {e}", file=sys.stderr)
        return 2
    # Every tool then finds the same atlas, whatever its own defaults.
    os.environ[atlas_root.ENV] = str(found)
    os.chdir(found)
    return int(importlib.import_module(module).main(rest) or 0)


if __name__ == "__main__":
    sys.exit(main())
