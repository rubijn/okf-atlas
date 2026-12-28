---
name: repo-onboard
description: Add a new forge repository (GitLab or GitHub) to an okf-atlas atlas in one pass - collect its `repo` entity with the forge collector, fill its hand-written fields and body, mark the repositories it replaces, update the entities it touches, run the checks and prepare the merge or pull request, asking before any commit, push or request. Use when the user says a repository was created, moved in, or replaces others and the atlas must follow ("add repo X to the atlas", "X replaces Y and Z", "onboard this repository").
argument-hint: "<forge path or local clone> [replaces <repo> ...]"
---

# repo-onboard

Brings one new forge repository into an atlas and ends with a merge request (GitLab) or a pull request (GitHub), ready for review. This file holds only the order of the steps. The rules are in the atlas's own agent instructions and in the engine's writing guide: read them first (step 0).

Arguments: `$ARGUMENTS`. The first is the repository, as a forge path (`example-group/tools/fleetboard`, `example-org/fleetboard`) or a local clone. `replaces <repo> ...` names the repositories it supersedes, by entity ID, name or alias.

**Nothing leaves the machine without the user's yes.** Before each commit, push and merge or pull request: show the diff summary, the exact command and the message or description, then ask. A refusal stops that step; report what is left.

## 0. Resolve

1. **The atlas.** The folder that holds `atlas.json` (engine ADR 0001, decision 6): an `--atlas`/`--root` argument, else `$OKF_ATLAS_ROOT`, else the working directory or its first parent that holds `atlas.json`, else the nearest `context.json` upward with a linked repository whose local folder holds `atlas.json` (a `${VAR}` value is read from the environment, else from the `.env` next to that `context.json`: one variable, nothing else). None or several: stop and ask. Work from the atlas root.
2. **The rules.** Read the atlas's `AGENTS.md` or `CLAUDE.md`, if present. Find the folder of the installed engine with `atlas engine-path` (`python3 -m okf_atlas engine-path` when `atlas` is not on PATH; both fail: the engine is missing or older than 0.3.2, stop and say so) and read `entity-writing-guide.md`, `repo.schema.json` and `log-format.md` in its `schemas/` folder.
3. **The forge.** From `atlas.json` read the `forges` table. The repository's host picks the forge entry; its `type` picks the collector (`gitlab` or `github`) and the CLI (`glab` or `gh`). A host that is not in `forges`: stop and say so. The atlas repository's own `origin` remote picks the CLI for the merge or pull request of step 5; it may differ from the repository's forge.
4. **A local clone was given.** Read its `origin` remote for the forge path. Read its `AGENTS.md` / `CLAUDE.md` first and obey them. The clone is read-only: never read `.env`, `*.pem`, `*.tfvars`, a Terraform state or plan, or a folder its `.gitignore` marks as raw data; never run a build, deploy or `terraform` command there; never fetch, pull or check out. A tracked document may hold personal names or e-mails: cite the file, never copy them.
5. **Only a forge path was given.** Ask `/atlas:repos resolve` for a clone. No clone: say so and read files through the forge API, `GET` only (`glab api --method GET …`, `gh api --method GET …`).
6. **The clone is on another branch than the default one, or has local commits**: cite only files that exist on the default branch (`git diff origin/<default> --stat`).
7. **Replaced repositories.** Look up every `replaces` name in `index/names.json`. A name with no entity: stop and ask.
8. **Parents and neighbours.** The `part_of` of the replaced repositories, and the entities that link to them (`index/relations.jsonl`, then a search for their `/repo/....md` link in `atlas/`).

## 1. Collect (commit 1)

A `repo` entity comes from a forge collector, never from a hand-written file (engine ADR 0007).

```bash
git fetch origin
DEFAULT=$(git symbolic-ref --short refs/remotes/origin/HEAD | sed 's|^origin/||')
git switch --no-track -c feat/atlas-<project> origin/$DEFAULT
```

Then the collector, dry run first. GitLab: when the forge entry of `atlas.json` lists `groups` or `users`, run it without `--group`, since the entry already sets what is read; otherwise give the top-level group of the repository. GitHub: give the owner.

```bash
# GitLab, the forge entry lists `groups` or `users`
atlas collect gitlab --dry-run                              # must report: created 1, no error
atlas collect gitlab
# GitLab, the forge entry lists neither
atlas collect gitlab --group <top-level group> --dry-run    # must report: created 1, no error
atlas collect gitlab --group <top-level group>
# GitHub
atlas collect github --owner <owner> --dry-run              # must report: created 1, no error
atlas collect github --owner <owner>

atlas index && atlas validate && atlas scan && atlas index --check
```

- The branch `feat/atlas-<project>` already exists on `origin`, or `index/names.json` already knows the project: the work is done or under review. Report the merge or pull request and stop.
- The dry run reports `created 0`: the project is outside the `groups` and `users` of the forge entry, excluded, empty (no default branch), in a personal namespace that the forge entry skips, a fork or a private repository the GitHub entry does not collect, or the token cannot see it. Report which, and stop.
- The run refreshes other entities of its scope: that is normal. Keep them in this commit.
- Show the run report and the diff summary, then ask. On yes, commit the entities, `atlas/log.md` and the index together: `feat(atlas): collect the <project> repository`.

## 2. Fill the hand-written part of the new entity

The collector seeds `title` and `description` (a placeholder when the forge has none), and `kind`, `lifecycle` as `unknown` or deduced, and `owner` as the default team of `atlas.json` (engine ADR 0003, amendment of 2026-11-19). Replace what a source supports:

- `title` (the project name, as its README writes it), `description` (one sentence, publishable: no host name, IP or account number, engine ADR 0005), `kind`, `lifecycle`, `part_of`, `language`, `stack`, `ci`, `prod_ref`, `secret_refs` (names only; a CI variable is a secret when it is masked or marked secret). `tags`: only a code of the atlas's `schemas/vocab/tags.json`; when the repository replaces others, their component tag.
- Body: `# Layout`, `# Build and run`, `# Resources`, `# Known limits`, `# Observations`, `# Open questions` (writing guide §3.1), each fact with a footnote to a `sources[].id` of the form `gl:<project-path>:<file>` or `gh:<owner>/<repo>:<file>` (engine ADR 0004).
- Remove from `unconfirmed`, and from `# Open questions`, each field you filled from a source. `owner` stays the default team unless a source names another team, never a person.
- Add one `verified` entry signed `claude-code/<model>`, with the model you really are (newest first, at most three), and set `stale_after` to that time plus the `repo` threshold of `schemas/stale-thresholds.json`. Never sign `human:` (engine ADR 0004). `status` follows from the fields (engine ADR 0003).
- Never touch the collected fields: `resource`, `forge`, `forge_id`, `default_branch`, `last_activity`, `archived`, `generated`.

The plugin's agent `repo-to-atlas` (subagent type `atlas:repo-to-atlas`) does this step. Give it the clone, the atlas root, the one entity ID, and the "never read" list of step 0, and tell it not to commit, not to write `atlas/log.md` (step 5 does) and not to rebuild the index. Its own rules win where they differ from this list: it wraps the sections it writes in `repo-to-atlas` comment markers, and it may keep a deduced field (`kind`, `description`) in `unconfirmed` for a person to confirm. Review its output against the list above, fill the fields it leaves to you (`lifecycle`, `part_of`, `tags`, `prod_ref`), then go on.

## 3. Mark the replaced repositories

The schema has no "replaced by" field. On each replaced `repo` entity:

| State of the old repository | Write |
|---|---|
| Frozen or unused, the forge project still exists and is not archived | `lifecycle: legacy`; remove `lifecycle` from `unconfirmed` and its `# Open questions` bullet |
| Archived or deleted, and an admin confirms it is retired | `lifecycle: decommissioned`, `status: deprecated`, `decommissioned_on: YYYY-MM-DD` (writing guide §2.7) |

- In both cases add a dated `# Observations` bullet that links the successor (`/repo/<path>.md`) and says what state the old repository is in. Create the heading if absent, after `# Known limits` and before `# Open questions`. Date the bullet with the date the source gives for the replacement, else today.
- Its source: one `sources` entry with `id: successor`, `gl:<new-project-path>:<file>` or `gh:<owner>/<repo>:<file>`, the file that states the replacement (README, agent instructions or migration document), and a footnote on the bullet.
- The successor's documentation saying it replaces the old repository is enough for `legacy`. Say in the bullet which steps the source marks as done (frozen, state released) and which it does not (archived).
- Keep the file, its `aliases` and its `part_of`. Leave the rest of the body as it is. Add no `verified` entry and do not move `stale_after`: one field was checked, not the entity.
- `decommissioned` is an admin decision (engine ADR 0007, decision 5): ask the user before writing it. When in doubt, `legacy`.

## 4. Update the entities it touches

- **Each parent `tool` or `service`**: the `# Layout` bullets that name the old repositories now name the new one. Replace the `sources` that pointed at files of the old repositories with files of the new one, each with an `id`. Rewrite the facts those files supported from the new files, each bullet footnoted to its new source; a fact read from a folder of files cites the folder. Delete the `# Known limits` and `# Open questions` bullets that the change settles; a bullet settled in part keeps its open part; a bullet that is false for another reason is listed in the request description, not deleted. Add a `verified` entry signed as in step 2 and move `stale_after` by the type's threshold of `schemas/stale-thresholds.json`.
- **The `cloud-account` or `hosting-site`** where the repository creates account-level resources (state bucket, CI roles, users): on that entity, one `# Resources` bullet per kind of resource, each linking the repository and footnoted to the file that declares it. Write "declared by" unless a source says it was applied. Where a resource name embeds an account number, write `<account ID>` in its place. No `verified` entry for these bullets.
- **Collected fields stay as they are**: every field listed as `collected` in the engine's `collect/*/fields.json` (engine ADR 0007, decision 4). Compare them with what the new repository declares and list the differences in the request description: the next collection refreshes them.
- Entities that only mention an old repository under a `## Related` sub-heading: leave them.
- The `index.md` files and `index/` also name the old repositories: they change only through `atlas index` in step 5 (engine ADR 0009).

## 5. Check, commit, merge or pull request

```bash
atlas index && atlas validate && atlas scan && atlas index --check
```

- All checks must pass. Fix the cause, not the check.
- `atlas/log.md`: the collector wrote its own entry in step 1. Add one `Edit` entry for all the hand-written changes of steps 2 to 4, as `log-format.md` defines it, with the actor `claude-code/<model>`, before you run the checks.

Then, one confirmation each, in this order:

1. **Commit 2.** Show `git status` and `git diff --stat` of `atlas/` and `index/`, and the message `feat(atlas): record <project> ...`. On yes: `git add -A atlas index && git commit`.
2. **Push.** Run `git status -sb`: the branch must not track the default branch. Push with an explicit refspec, never a bare `git push`:

   ```bash
   git push -u origin feat/atlas-<project>:refs/heads/feat/atlas-<project>
   ```

3. **Merge or pull request**, with the CLI of the atlas repository's forge, against its default branch:

   ```bash
   glab mr create --source-branch feat/atlas-<project> --target-branch "$DEFAULT" --title "..." --description "..."
   gh pr create --head feat/atlas-<project> --base "$DEFAULT" --title "..." --body "..."
   ```

   Description: the collector, its scope and counts, the not-seen list and the collisions (or "none"); then the hand-written changes, entity by entity; then what was left out and why. No local path, secret or personal name in it (engine ADR 0005, ADR 0010).

- Never merge it. Collector output is reviewed in the request (engine ADR 0007, decision 7); when `review.second_admin` in `atlas.json` is `true`, another admin reviews it.
- Then offer to register the clone with `/atlas:repos add`, when a clone exists. Never write its path anywhere else.

## Report to the user

The merge or pull request link (or the step where the user stopped), the entities created and changed, each value left `unknown` or in `unconfirmed`, each collected field that waits for its next collection, and each step skipped with its reason.
