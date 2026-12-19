---
name: repos
description: Find the local clone of an atlas repo entity, or the atlas entity of a local clone, through the per-machine local-repos.json (in the atlas home when the atlas is installed there), and add, remove, scan or check its entries. Use when you need the code of a repository the atlas names (a repo/... ID, an atlas citation, a repo name), when the user asks which atlas entity a checkout is, or when the user runs /atlas:repos resolve, add, remove, scan or check.
argument-hint: resolve|add|remove|scan|check [args]
allowed-tools: ["Read", "AskUserQuestion", "Bash(python3 ${CLAUDE_PLUGIN_ROOT}/skills/repos/scripts/atlas_repos.py:*)"]
---

Map the `repo` entities of an atlas to clones on this machine (okf-atlas ADR 0010, ADR 0012).
The map is `local-repos.json`, per machine, never committed:

- when the atlas is installed in the atlas home (`atlas home install`), it is
  `<home>/<atlas>/local-repos.json` (`$OKF_ATLAS_HOME`, else `~/.config/okf-atlas/`) and the
  repo entities come from the installed export, so every mode works from any folder;
- otherwise it is `local-repos.json` at the atlas root, the folder that holds `atlas.json`,
  git-ignored.

The script's first lines say which atlas and which file it uses. Read
`references/local-repos.md` before a write, or when the script's output surprises you.

Every operation goes through the bundled script. Never edit `local-repos.json` by hand:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/skills/repos/scripts/atlas_repos.py" [--atlas <dir>] <mode> ...
```

The script finds the atlas itself, first match wins: `--atlas` (an installed atlas key, or an
atlas clone), then `$OKF_ATLAS_ROOT`, then the current directory or a parent holding
`atlas.json`, then the linked repository of the nearest `context.json` whose folder holds
`atlas.json` (`${VAR}` read from that project's `.env`), then the only atlas installed in the
home. A clone whose atlas is installed uses the home copy. When it finds none, or several,
ask the user which atlas and pass `--atlas`. Never guess a path.

`$ARGUMENTS` starts with the mode. No mode, or another word: ask which one, and stop.

## Modes

| Mode | Command | Writes |
| --- | --- | --- |
| resolve | `resolve <id\|name\|path>` | never |
| add | `add <id\|name> <path> [--canonical]` | with `--write` |
| remove | `remove <id\|name> [<path>]` | with `--write` |
| scan | `scan <dir> [--max-depth N] [--only ID]... [--skip ID]...` | with `--write` |
| check | `check` | never |

- **resolve**: an ID, title, slug or former ID gives the recorded path(s), canonical first.
  A path (any directory inside a clone) gives the entity its remote matches and the entry it is
  recorded under. Use the path it prints. Report a `(missing)` path; do not use it.
- **add / remove**: `add` checks that the path is a Git repo with a remote that matches the
  entity's `resource` (GitLab or GitHub, https or ssh), and refuses otherwise. A second
  checkout of an entity is appended; `--canonical` puts it first. `remove` without a path
  drops the whole entry.
- **scan**: only on a folder the user named. Never pick one yourself, never scan `~` or `/`.
- **check**: lists stale entries with `fix:` lines (as `add` / `remove` commands).

## Writing

1. Run the command **without** `--write`. It prints the change, or why it refuses.
2. Show it and ask the user to confirm. For `scan`, show the proposed entries and the clones it
   did not add, and ask which entries to keep: all, or a subset passed as `--only` / `--skip`.
   For `check`, show the `fix:` lines as one numbered list.
3. Only after a yes, run the same command again with `--write` (one `add` / `remove` per
   accepted `check` fix, in the order printed).

## When it refuses

Say why, in one line, and stop. In particular:

- **Index not found**: tell the user to run `atlas index` in the atlas.
- **No repo entity yet**: the catalog has no `repo` entity. Nothing can be mapped until a
  forge collector (`atlas collect gitlab` or `atlas collect github`, ADR 0007) or a migration
  has written `repo` entities.
- **Still at the atlas root and is not read**: the atlas is installed in the home, but an old
  root file was never moved. Suggest `atlas home install <source>` again, which offers the move.
- **Inside the Git working tree**: the home sits in a Git repository; tell the user to set
  `$OKF_ATLAS_HOME` elsewhere and install again.
- **Not git-ignored**: tell the user to add `local-repos.json` to the atlas's `.gitignore`.
  Do not edit that file yourself.
- **Former path of**: the clone's remote points at the old forge path of a repo. Suggest
  `git remote set-url origin <new url>` to the user; do not run it.
- **Several atlases**: the nearest `context.json` links more than one, or several are installed
  in the home. Ask which, then pass `--atlas` (a key of the home, or a path).

## Never

- Write a local path into the atlas (`atlas/`, `index/`, an entity or any committed file), or
  `local-repos.json` anywhere but the home folder of the atlas or, when it is not installed,
  the atlas root. The script enforces the second.
- Edit anything else in the atlas home (the installed export is read-only).
- Commit, stage, fetch or pull anything, in the atlas or in a clone.
- Read `.env` values other than the one variable of a linked repository, or `*.pem` and
  similar files in a clone.
- Print a raw Git remote URL: it may hold a token. The script prints normalised remotes only.
