# `local-repos.json` and how the script reads the atlas

## The file

One per atlas and per machine (okf-atlas ADR 0010, decision 2, amended by ADR 0012):

- **installed atlas**: `<home>/<atlas>/local-repos.json`, where `<home>` is `$OKF_ATLAS_HOME`,
  else `~/.config/okf-atlas`, and `<atlas>` the atlas key. The script refuses to write it when
  the home sits inside a Git working tree.
- **atlas not installed**: at the atlas root, the folder that holds `atlas.json`, git-ignored.
  If that root file is the pointer `{"$moved_to": "<path>"}` that `atlas home install` leaves
  when it moves the file, the script reads and writes the path it names.

```json
{
  "repo/example-group/portal/cabin-portal-api": [
    "/path/to/cabin-portal-api",
    "/path/to/another-checkout"
  ],
  "repo/example-group/tools/fleetboard": "/path/to/fleetboard"
}
```

- Key: a `repo` entity ID, the file path under `atlas/` without `.md`.
- Value: the clone root, absolute, as `git rev-parse --show-toplevel` gives it. A list when
  several checkouts exist; the first is canonical. A list of one is written as a string.
- Written with sorted keys, 2-space indent, UTF-8, final newline, through a temp file and an
  atomic rename. Any manual formatting is lost on the next write.

Before any write to a root file, and again before it prints a dry run, the script refuses
unless `git check-ignore` says `local-repos.json` is ignored at the atlas root and Git does not
track it. `resolve` and `check` only warn.

## Finding the atlas

An atlas is any folder that holds `atlas.json` (ADR 0001), or an atlas installed in the atlas
home (ADR 0012). First match wins:

1. `--atlas <key or dir>`. A key of an installed atlas selects the home copy; otherwise the
   folder must hold `atlas.json`, or the script refuses.
2. `$OKF_ATLAS_ROOT`, the same variable the engine reads. Same check.
3. The current directory or one of its parents.
4. The nearest `context.json` upwards (a project's list of linked repositories). Each
   dependency's `local` is resolved: `${VAR}` from that project's `.env` (then the process
   environment), relative to that project's root, `~` expanded. Only those variables are read.
   The dependency whose folder holds `atlas.json` is the atlas. If several do, the script
   refuses: pass `--atlas`. If none does, it refuses and names the dependencies whose
   variable is not set. Only the nearest `context.json` counts.
5. The only atlas installed in the home. With several installed, it refuses: pass `--atlas`.
6. Otherwise it refuses: ask the user, then pass `--atlas`.

A clone found by steps 1 to 4 whose `name` (in `atlas.json`) is installed in the home uses the
home copy: the file and the catalogue below come from the home.

## What it reads in the atlas

From an installed atlas, the same files in `<home>/<atlas>/current/` (the installed export):
`index/catalog.jsonl` and `index/names.json` for a private install; `catalogue.json` (names,
from IDs, slugs, titles and aliases) and `entities/repo.json` (the `resource` of each repo) for
a public one. `atlas.json` is read only when a clone was found too.

From an atlas clone:

- `atlas.json`: only the `forges` table, for each forge its `type` and `host`. Every forge
  host is a known host; a `github` forge's host gets the GitHub URL rules below.
- `index/catalog.jsonl`: the `repo` lines, their `fields.resource` (the project's forge URL)
  and the set of all IDs. Missing file: refuses, `atlas index` has not run. A line that is not
  JSON: refuses, run `atlas index --check`. Empty file: every mode says the atlas has no repo
  entity yet and writes nothing.
- `index/names.json`: name, slug, ID and alias lookup. A name is normalised the way
  `atlas index` does (NFKC, case-folded, runs of anything but letters, digits and `/`
  become `-`). Several `repo` hits: the script refuses as ambiguous; ask for the full ID.

It never reads entity files, the atlas body, `.env` values other than the variables above,
or anything outside the atlas and the clones it checks.

## Remote matching

A remote and a `resource` match when their normalised forms are equal. This works for any
forge host, GitLab or GitHub:

- scp-style SSH (`git@host:group/p.git`), `ssh://`, `https://`, `http://`, `git://` all
  reduce to `host/group/sub/project`;
- user, credentials and port dropped; `.git` suffix, trailing `/`, and a GitLab `/-/...` page
  suffix removed; lowercased;
- on `github.com`, and on the host of every forge of type `github` in `atlas.json`, the path
  is cut to `owner/project`, so a `/tree/...` or `/blob/...` page URL still matches.

A local-path or `file://` remote never matches. All remotes are tried, `origin` first, so a
fork whose `upstream` is the atlas project still matches.

When nothing matches, the reason is one of:

| Reason | Meaning |
| --- | --- |
| `no remote` | The clone has no remote at all. |
| `host not in the atlas` | The remote's host is neither the host of a `resource` nor a forge of `atlas.json`. |
| `no entity (... would be repo/...)` | Known host, no entity: not collected yet, or a personal namespace. |
| `former path of <id>` | The remote's path gives the ID of an alias: the project was transferred or renamed. Fix the remote first. |
| `matches several entities` | Two entities share a `resource`; `atlas validate` should flag it. |

## `scan`

Walks the folder up to `--max-depth` (default 4) levels, without following symlinks. A
directory holding `.git` (directory or file, so worktrees count) is a clone and is not
descended into. Skipped by name: `.git`, `node_modules`, `tmp`, `vendor`, `vendors`,
`third_party`, `third-party`, `.venv`, `venv`, `__pycache__`, `.tox`, `.cache`, `.terraform`,
`.terragrunt-cache`, `dist`, `build`, `target`, `Pods`, `bower_components`, `.idea`, `.vscode`.

Output groups: new entries, extra checkouts of an entity already recorded, the count already
recorded, and the clones not added with their reason. With `--write`, the new entries and
extra checkouts (filtered by `--only` / `--skip`) are written; clones not added never are.

## `check`

For each entry, in ID order:

- entity: still a `repo` entity in the catalog; if not, an alias in `names.json` that leads
  to exactly one entity is proposed as the new ID (skipped when the catalog is empty);
- each path: exists, is still a Git repository root, has a remote matching the entity's
  `resource`.

Problems come with `fix:` lines, `add` and `remove` commands to run (after confirmation) with
`--write`. Exit 1 when any entry has a problem.
