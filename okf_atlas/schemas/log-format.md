# Log entry format (`atlas/log.md`)

Defines what a collector run, a migration run or a hand-written change appends to `atlas/log.md` (ADR 0002 §7, ADR 0007 §7, ADR 0009 §4). The file is valid OKF v0.2 §9 content: date headings in `YYYY-MM-DD` form, newest first, entries under them. This definition lives in `schemas/` so that it is not read as an OKF concept.

## Layout

```markdown
# Atlas Update Log

## 2026-12-01
* **Collection**: <one-line summary>
  * actor: process:collect-gitlab
  * ...
```

- One `## YYYY-MM-DD` heading per day, newest day first, no empty days. The date is the day of the run.
- One top-level bullet per run (an `Edit` counts as one run), `* **<Kind>**: <summary>`, then indented sub-bullets `  * <key>: <value>`, one field per line, in the order of the table below.
- Several runs on the same day share one heading. Each run is its own bullet, the most recent run first (the order of the file is the order of the runs, newest on top).
- Log entries are append-only history. Never rewrite an old entry; correct it with a new one.
- No secrets, personal names, account numbers, IP addresses or local paths.

## Fields

| Field | Required | Values |
|---|---|---|
| `**Kind**` (bold word) | yes | `Collection`, `Migration` or `Edit` |
| summary (after the colon) | yes | One line of plain text. |
| `actor` | yes | Who produced the change, spec §7 notation (see below). |
| `collector` | Collection: yes | `gitlab`, `github`, `aws` or `ovh` (a folder of `collect/`, ADR 0007), among the `collectors` of `atlas.json`. Used by Collection only. |
| `source` | Migration: yes | What was migrated: one of `migration_sources` in `atlas.json`, for example `example-inventory` or `contract-2` (the move of `repo` entities to the forge key of export format 2.0). Used by Migration only. |
| `scope` | yes | `all`, or a comma-separated list of entity types (`repo`) or ID prefixes ending in `/` (`repo/example-group/`). |
| `created` | yes | Integer >= 0: entity files added. |
| `updated` | yes | Integer >= 0: existing entity files modified. |
| `decommissioned` | yes | Integer >= 0: entities set to `lifecycle: decommissioned` in this change. A collector only reports vanished resources (ADR 0007 §5), so this counts what the admin decommissioned in the same merge request. |
| `by_type` | no | Comma-separated `<type> <created>/<updated>/<decommissioned>`, for example `repo 3/120/0, service 0/4/0`. Types with all-zero counts may be omitted. |
| `note` | no | Free text, one line: anomalies, resources reported as not found, open questions. |

A collector or migration run that changes nothing is still logged, with all counts at 0. An `Edit` that changes no entity is not logged.

## Actor notation

Spec §7, as fixed by ADR 0004 and its 2026-11-13 amendment (roles only, no personal name or e-mail):

- `process:collect-<collector>`: a collector script (`process:collect-gitlab`).
- `process:migrate-<source>`: a migration script (`process:migrate-example-inventory`).
- `human:<role>`: a person acting by role (`human:atlas-admin`).
- `<producer>/<version>`: an AI agent, for example `claude-code/<model-version>`.

For a collector run `actor` is the script. The admin who runs it and opens the merge request is not named; the merge request records them.

## Collection, Migration or Edit

| | Collection | Migration | Edit |
|---|---|---|---|
| Kind | `Collection` | `Migration` | `Edit` |
| Origin | Live source, read-only (ADR 0007) | Existing content in another repo or vault | A person or an agent editing entities by hand |
| Identifies the origin with | `collector` | `source` | neither: the `sources` of each entity |
| Typical actor | `process:collect-<collector>` | `process:migrate-<source>`, `human:<role>` or an agent | `human:<role>` or an agent, never a `process:` actor |
| Repeated | Yes, normal path | Once per source (a source may span several runs) | One entry per merge or pull request, whatever the number of entities |
| `decommissioned` | Resources gone from the source | Normally 0 | Entities an admin retired in this change |

A request that holds a collection and hand-written changes has one entry of each kind. The `actor` of an `Edit` is who wrote the change; it is not a verification (ADR 0004).

## Parsing

Line by line with the standard library: `^## (\d{4}-\d{2}-\d{2})$` opens a day, `^\* \*\*(\w+)\*\*: (.*)$` opens a run, `^  \* (\w+): (.*)$` adds a field to the current run. Integers are `int(value)`. Any other line is ignored.

## Examples

Illustrative counts, not real runs.

```markdown
## 2026-12-02
* **Edit**: Filled the layout and build notes of two repositories.
  * actor: claude-code/example-model
  * scope: repo/example-group/
  * created: 0
  * updated: 2
  * decommissioned: 0

## 2026-12-01
* **Collection**: Refreshed GitLab repositories for the example-group group.
  * actor: process:collect-gitlab
  * collector: gitlab
  * scope: repo/example-group/
  * created: 3
  * updated: 120
  * decommissioned: 1
  * by_type: repo 3/120/1
  * note: 1 project transferred to another group; alias added.

## 2026-11-28
* **Migration**: Migrated the accounts table of the example inventory.
  * actor: process:migrate-example-inventory
  * source: example-inventory
  * scope: cloud-account
  * created: 40
  * updated: 0
  * decommissioned: 0
```
