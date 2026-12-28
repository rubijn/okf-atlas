# collect/gitlab

Collector of `repo` entities from the GitLab API of the host named in `atlas.json` (`forges.gitlab.host`), every group (ADR 0007 and its amendment of 2026-11-13). Fields: [`fields.json`](fields.json). Data files: [`exclude.json`](exclude.json), [`not-person-names.json`](not-person-names.json), [`kind-by-group.json`](kind-by-group.json) (see [Data files](#data-files)). Shared library: [`../lib/README.md`](../lib/README.md). Run procedure, branch and merge request: [`../README.md`](../README.md).

## Prerequisites

- Python 3 (standard library only) and `glab`, logged in to the host with your own read-only token. The collector sets `GITLAB_HOST` for glab and never reads the token, glab's configuration or `.env`.
- An account that sees every project you want collected. With an administrator account, every project of the instance is listed.

## Which projects are read

By default, every project the account sees on the host: right for an instance that belongs to the organisation. On a shared host, list what to read in the forge entry of `atlas.json` (ADR 0001, amendment of 2026-12-12):

```json
"gitlab": {
  "type": "gitlab",
  "host": "gitlab.example.com",
  "groups": ["example-group", "other-group"],
  "users": ["example-user"],
  "personal_namespaces": "collect"
}
```

`groups` are read with their subgroups. `users` are the accounts whose own projects are read; `personal_namespaces` is `collect` exactly when `users` is not empty. With either list, "every group" below means those groups and users, the users of the host are not listed, and an entity outside them is not reported as not seen.

## Commands

Run from the repository root.

```bash
atlas collect gitlab --dry-run --group example-group   # one group, nothing written
atlas collect gitlab --dry-run                               # same as the line after; refuses to run on main
atlas collect gitlab --dry-run               # every group; computes and reports, writes nothing
atlas collect gitlab                         # every group; writes atlas/ and appends to atlas/log.md
atlas collect gitlab --group example-group        # one group and its subgroups
atlas collect gitlab --atlas <bundle>        # another bundle (a scratch copy under tmp/)
atlas collect gitlab --run-at 2026-11-13T10:00:00+00:00   # fixed run instant
```

Exit code: 0 when the report has no error, 1 when it has collisions, duplicate keys or skipped projects (read the report), 2 when a data file is invalid or GitLab could not be read (nothing written).

With `--group`, entities outside the group are not reported as not seen.

## API calls

All `GET`, through `glab api --method GET`; the endpoint is checked against an allow-list before the call. Offset pages of 100, ordered by ID.

| call | why |
|---|---|
| `projects?simple=true` (or `groups/<path>/projects?simple=true&include_subgroups=true&with_shared=false`) | every project |
| the same with `archived=true` | which projects are archived (`simple` omits the flag) |
| `users/<username>/projects?simple=true`, and the same with `archived=true` | the own projects of each user of the forge entry |
| `users?exclude_internal=true` | the person-name deny list for redaction; not called when the forge entry lists `groups` or `users`, with or without `--group` |

`simple=true` is on purpose: the full representation that an administrator receives carries the runner registration token and the import URL. Responses stay in memory; nothing is cached on disk.

## What it writes

- Collected at every run: `resource` (`web_url`), `forge` (always `gitlab`, the key of `forges` in `atlas.json` this collector reads, ADR 0011), `forge_id` (`id`), `default_branch`, `last_activity` (`last_activity_at`), `archived`. Source: `gl:<path_with_namespace>`.
- Seeded at creation only: `title` (`name`), `description`. `owner` starts as `unknown`. `kind` is deduced from the group through `kind-by-group.json` when a group matches, `unknown` otherwise. `lifecycle` starts as `legacy` for an archived project and `unknown` otherwise. Each of these is listed in `unconfirmed`, with one `# Open questions` bullet that says why.
- A project with no GitLab description gets the placeholder "GitLab repository <title>, with no description written yet.", listed in `unconfirmed`; its bullet says GitLab has no description and one must be written by hand. A description longer than 300 characters is cut and listed.
- `status` follows the rule of ADR 0003 (amendment of 2026-11-13): an entity with anything in `unconfirmed` is `draft`, even though the collector verified it. Every new entity is therefore `draft` (its `owner` is always `unknown`) until a person fills the open fields.

| field in `unconfirmed` | `# Open questions` bullet |
|---|---|
| `description`, no GitLab description | GitLab has no description for this project; the placeholder sentence must be replaced by a description written by hand |
| `description`, refused by redaction | refused by redaction rule `<rule>` and replaced by a placeholder; write a description |
| `description`, over 300 characters | longer than 300 characters and was cut; review it |
| `title`, empty or refused | the last segment of the project path was used instead (with the rule when refused) |
| `lifecycle`, archived project | archived in GitLab, so it starts as legacy; confirm it (only an admin sets decommissioned) |
| `kind`, from `kind-by-group.json` | deduced from the GitLab group `<group>`; confirm |
| `kind`, `owner`, `lifecycle` set to `unknown` | not given by the gitlab collector; set it by hand |

## What is skipped

| case | effect |
|---|---|
| project listed in `exclude.json` | not collected, counted as excluded (not an error); an existing entity with that `forge_id` (forge `gitlab`) is left untouched, not reported as not seen, and named in a warning by GitLab project ID only |
| project in a personal (user) namespace | not collected, counted; the user name is never printed. With `personal_namespaces: "collect"`, the projects of the listed `users` are collected and their username shows in IDs, URLs and the per-group counts |
| project pending deletion (`-deletion_scheduled-<id>` in its path) | not collected, counted |
| new empty project (no default branch; the field is required and has no `unknown` value) | not collected, counted; an existing entity keeps its value |
| description or title refused by redaction | a neutral value is seeded instead and listed in `unconfirmed`; the report gives the entity ID and the rule |
| ID, `resource`, `default_branch` or source refused by redaction | project skipped, reported as an error with its GitLab project ID, the field and the rule, never the value |
| two projects giving the same slug | reported as a collision (error); an admin picks the slugs |

A skipped project is never also reported as not seen: GitLab returned it. A project skipped on error appears once, in the skipped list. A project not collected for another reason (personal namespace, pending deletion) whose entity exists is left untouched and named in a warning by GitLab project ID only. Only an entity whose project GitLab no longer returns is not seen.

The person-name deny list is the display name and username of every non-bot user, plus personal namespace names, in memory only. An entry that names the organisation (a label of the host or a top-level group path) is left out, since it would refuse every URL, and so is an entry of `not-person-names.json`.

## Data files

Committed next to the collector, read by [`config.py`](config.py) (its docstring has the full format) and validated in full before any GitLab call: an unknown or missing key, a wrong type, a duplicate, or a value outside the allowed set stops the run (exit 2). Reasons are one line and pass the redaction rules: never a name, an e-mail or a path that holds a name. Edit them by merge request, like any other file.

| file | shape | effect |
|---|---|---|
| `exclude.json` | `{"projects": [{"gitlab_id": <int>, "reason": "<one line>"}]}` | the project is never collected (see the table above). For a project whose path would put personal data in an ID, when the fix cannot be made in GitLab. |
| `not-person-names.json` | `{"names": [{"name": "<lowercase-hyphenated>", "reason": "<one line>"}]}` | a deny-list entry equal to `name` (compared on lowercase alphanumeric runs: `Example_Packager` matches `example-packager`) is left out. Only service accounts and tool names, never a person's name. |
| `kind-by-group.json` | `{"groups": {"<lowercase group path>": "<repo kind>"}}` | a new entity whose GitLab path starts with `<group path>/` gets that `kind` (longest group path wins), listed in `unconfirmed`. The value must be in the `kind` enum of `schemas/repo.schema.json`, other than `unknown`. Never applied to an existing entity: `kind` is an initial field. |

A refused project (rule `person-name` on its ID) is settled in one of three ways: rename it in GitLab; if the matching account is a service account or a tool, add its name to `not-person-names.json`; otherwise add the project to `exclude.json`. Look up which account matched without printing it: the report gives the GitLab project ID, the field and the rule only.

The tables belong to the atlas, in `<atlas root>/collect/gitlab/`; the engine ships none.
