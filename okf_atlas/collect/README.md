# collect/

Role (ADR 0001): tooling. Collectors that produce and refresh entities under `atlas/`. The decisions are in ADR 0007. This file is the procedure for an admin, or an AI agent assisting one, about to run a collection.

**Three collectors exist**: GitLab (see [`gitlab/README.md`](gitlab/README.md)), AWS for `cloud-account` and for the refresh of the `alert` entities from the CloudWatch alarms (see [`aws/README.md`](aws/README.md)), and OVH for the `hosting-site` entities of the OVH and SoYouStart dedicated servers (see [`ovh/README.md`](ovh/README.md); written on 2026-11-15, not run against the APIs yet). The shared library (`lib/`) and the field declarations (`fields.json`) exist; the AWS collector for deployments is not written. Steps that need a script say "not built yet". Do not invent a command: write the step in words, or wait for the script. See [Status](#status).

## Rules (ADR 0007)

1. A collector runs on an admin's workstation, with that admin's own access. **Never in CI.** The CI has no read access to the infrastructure.
2. A collector is **read-only** against the infrastructure.
3. Collectors are committed scripts: Python standard library plus the vendor CLIs. One folder per source (`gitlab/`, `aws/`, `ovh/`), shared code in `lib/`.
4. The output is a **merge request**, reviewed by **another admin**. Never commit to `main`.
5. **Re-collection is the normal path.** There is no "already processed" ledger. Every run refreshes every entity in its scope.
6. `repo` entities come from the GitLab API, never from local clones.

## Access prerequisites

Credentials stay in the admin's own session. Never put one in a file of this repo, in `.env.example` or in a merge request.

| Source | What you need | Notes |
|---|---|---|
| GitLab (the host of `forges.gitlab` in `atlas.json`) | A personal access token with read-only scope, used with `GET` calls only. `glab` installed and logged in to that host. | The collector covers all groups of the host. |
| AWS | An SSO login on the admin's workstation. About 40 accounts. Listing the accounts needs the organisation root profile. | Read-only permission sets, applied and checked on 2026-11-18: `AtlasCollectOrg` on the management account (accounts collection) and `AtlasCollectRead` on the six accounts that hold CloudWatch alerts (alarms collection). Profiles and checks: [`aws/permission-sets-runbook.md`](aws/permission-sets-runbook.md). Administrator profiles are no longer used for collection. `AtlasCollectRead` holds `cloudwatch:DescribeAlarms` only; it is widened when the deployments collector exists. |
| OVH and SoYouStart | One API token per provider, limited to `GET /dedicated/server` and `GET /dedicated/server/*`, given to the collector in environment variables of the admin's shell only. | No prior art: nothing was collected from OVH or SoYouStart before. The token creation steps and the scoping are described in [`ovh/README.md`](ovh/README.md) and are still to be verified by the admin who creates the first token. |

Profile names, account numbers and token values never go into an entity, a log entry, a merge request or this README. In `sources[].resource` an AWS account is written by its account name, never by a profile name or a 12-digit ID (ADR 0004).

## What a collector may write

Per type, a collector owns a declared list of fields, kept next to it in a `fields.json` per source (ADR 0007 rule 4).

| It writes | It never touches |
|---|---|
| The fields declared for that type | Any hand-written field |
| `verified`: appends one entry, `by: process:collect-<collector>`, keeps the last three (ADR 0004) | The body |
| `sources` (with the API call, ADR 0004 amendment of 2026-11-13) | `owner` and other fields no collector declares |
| `stale_after`: `verified[0].at` plus the type's threshold (ADR 0008) | |
| `generated`: `process:collect-<collector>` and the run time | |

Frontmatter format: [`schemas/entity-writing-guide.md`](../schemas/entity-writing-guide.md). Schema: [`schemas/`](../schemas/).

### Matching: natural keys

A collector looks for the existing entity before it creates one. A matched entity is updated in place and keeps its ID.

| Type | Natural key |
|---|---|
| `repo` | `forge` + `forge_id` (ADR 0011) |
| `cloud-account` | `account_id` |
| `deployment` | account + region + cluster + namespace + release |

ADR 0007 decides no key for the other types. The `fields.json` files declare a working key for the two others a collector may write, to be confirmed: `alert` on `alert_source` + `name_pattern`, `hosting-site` on `provider` + `hosts`.

### Moves, new entities and collisions

- **A file moves** (a GitLab project is transferred or renamed): the collector matches on the key, moves the file and writes the old ID into `aliases`. IDs are never reused (ADR 0002).
- **A new resource** gets a new entity, with the slug rules of ADR 0002. For `repo`, each GitLab path segment is lowercased and `_` and `.` become `-`; the exact GitLab path stays in `resource`.
- **Slug collision**: two projects that convert to the same slug are an error. The collector reports it and does not choose. An admin picks the slugs by hand.

### Disappearance

A resource no longer found is **never deleted** and the collector never changes its `lifecycle`. It is listed in the run report. An admin reads the list and, if the resource is really gone, sets `lifecycle: decommissioned` by hand in the same merge request. The file stays, and its ID is not reused.

## Redaction at write time (ADR 0007 rule 8, ADR 0005)

A collector never writes:

- secret values: passwords, tokens, keys, Vault links, share keys in URLs;
- environment variable values;
- AWS root e-mails, or any personal e-mail, phone number or individual name;
- a local filesystem path.

It writes the **names** of secrets only (`secret_refs`). Owners and actors are teams, vendors or roles.

Redaction is done by the shared library at write time. `atlas scan` is the second net: it scans the whole source for what is forbidden. Neither replaces review.

## Run procedure

The same steps for every collector. A step marked "not built yet" depends on a script or target that does not exist.

1. **Branch from `main`.** Update `main` first, then create a branch for this run. Name it after the collector and the date. One branch per run.
2. **Log in** to the source with your own access: GitLab (`glab` on the host), AWS SSO (plus the organisation root profile if the account list is needed), OVH and SoYouStart (the token variables of [`ovh/README.md`](ovh/README.md)).
3. **Dry run.** The shared library provides a dry-run mode that writes nothing and reports what would change. Read it before the real run. Collectors will run as Python modules from the repo root; the command is not built yet.
4. **Run the collector** over its scope. For AWS the run is resumable per account and per region (ADR 0007): if it stops, resume it instead of restarting. Built for accounts: `atlas collect aws --profile <profile>` (one run, a few seconds; nothing to resume). Built for alarms: `atlas collect aws --what alarms --place <profile>:<region> …"`; a run may cover a subset of the accounts and regions, so resume it with the places that are left. Built for OVH and SoYouStart: `atlas collect ovh --dry-run` (`PROVIDER=ovh` or `PROVIDER=soyoustart` for one of the two).
5. **Read the run report.** It must give:
   - counts per type: created, updated, reported as not found;
   - the **not-seen list**: entities in scope that the source no longer returned;
   - slug **collisions** and any resource it could not read.

   Resolve collisions by hand. Decide, for each entry of the not-seen list, whether to set `lifecycle: decommissioned`.
6. **Check `atlas/log.md`.** The run appends one entry, newest first, in the format of [`schemas/log-format.md`](../schemas/log-format.md): `actor`, `collector`, `scope`, `created`, `updated`, `decommissioned`, optional `by_type` and `note`. `decommissioned` counts only what you set in this merge request. Put anomalies and the not-seen list in `note`. A run that changes nothing is still logged.
7. **Rebuild the index** (ADR 0009): `atlas index` (`ci/build_index.py`). It regenerates `atlas/index.md`, the per-type `index.md` files and `index/`, and removes the `index.md` of a type folder left without entities. Commit its output with the entities; never edit these files by hand ([`index/README.md`](../index/README.md)). For a trial into a scratch bundle, pass `--atlas` and `--index` (for example `--atlas tmp/<run>/atlas --index tmp/<run>/index`) so the repository's `index/` is not touched.
8. **Run the checks** from the repo root:
   - `atlas validate`: validates the entities against the schemas;
   - `atlas scan`: secrets, Vault links, local paths, personal e-mails;
   - `atlas index --check`: the committed index equals a fresh build (CI job `check-index`).

   All four must pass. Fix the cause, not the check.
9. **Commit** on the branch. Use a conventional commit message.
10. **Open the merge request** against `main`. Put in its description: the collector, the scope, the counts from the log entry, the not-seen list and the collisions you resolved.
11. **Another admin reviews** and merges. You do not merge your own run.

## Reviewer checklist

Merge requests after a full run are large. The log entry and the per-type counts are what make them reviewable (ADR 0007).

- [ ] The `atlas/log.md` entry exists, is dated, names the right collector and scope, and its counts match the changed files.
- [ ] The counts are plausible against the previous run. A large drop in `updated`, or a spike in `created`, needs an explanation.
- [ ] The not-seen list is in the description. Each `lifecycle: decommissioned` was set on purpose. Nothing is deleted.
- [ ] No field outside the collector's declared ones changed. A diff on a hand-written field or on a body is a defect.
- [ ] Moved files carry the old ID in `aliases`. Slug collisions were settled by an admin.
- [ ] No secret value, environment variable value, local path, personal data, root e-mail, Vault link.
- [ ] Nothing that looks like a host name or an IP address in a field marked `publishable`. The public export fails on any IP or 12-digit number (ADR 0005); catch it here first.
- [ ] No profile name or token in `sources`. AWS sources use the account name.
- [ ] `verified` is newest first with at most three entries, and `stale_after` matches the type's threshold.
- [ ] `atlas validate`, `atlas scan` and `atlas index --check` pass.

## Handling a stale-entity issue (ADR 0008)

A weekly scheduled pipeline runs `atlas stale` (job `stale`, [CI fragment](../../docs/ci-fragment.md)). It reads the frontmatter of `atlas/` only and keeps at most one open issue per entity type, titled `Stale entities: <type>`, with the label `atlas-stale`. An entity is stale when `now >= stale_after`; `lifecycle: decommissioned` is exempt. Thresholds per type are in [`schemas/stale-thresholds.json`](../schemas/stale-thresholds.json), from 90 days (`deployment`, `alert`) to 365 days (`tool`, `product`). Set-up: the [CI fragment](../../docs/ci-fragment.md). To see the list locally without touching any issue: `atlas stale --dry-run`.

**What the issue contains.** A short header, the number of stale entities of that type, then one checkbox per entity, oldest `stale_after` first: the entity ID, its `stale_after`, and the collector that refreshes the type (`gitlab` for `repo`, `aws` for `cloud-account`, `deployment` and `alert`, `ovh` for `hosting-site`), or `hand-written` when no collector writes the type (`product`, `service`, `tool`). At most the oldest 500 entities are listed; the issue then says how many are not shown, and they appear as the listed ones are refreshed.

**What to do.**

- **Type fed by a collector**: run that collector with the [run procedure](#run-procedure) above and open its merge request. A collection re-verifies every entity in its scope, which moves `stale_after` forward. One run usually clears the whole issue. The AWS collector for deployments is not written yet, and the OVH collector has not run yet (see [Status](#status)): until they have, handle their types as hand-written. A listed entity the collector did not refresh is outside its scope (for example a `deployment` that is not a Helm release on EKS): handle it as hand-written, and if the collector reported it as not seen, decide whether to set `lifecycle: decommissioned`.
- **Hand-written entity** (or one the collector does not cover): review its facts against a source, fix what changed, add an entry to `verified` (newest first, keep the last three; `human:<role>`, never a person's name) and set `stale_after` to that entry's `at` plus the type's threshold. Add the `sources` you checked. If the thing no longer exists, set `lifecycle: decommissioned` instead. Open a merge request; another admin reviews it.
- Run `atlas validate`, `atlas scan` and `atlas index --check` before the merge request, as for a collection.

**You do not edit the issue.** Ticking a box is optional and only for your own tracking: the job rewrites the description on each run, which unticks the boxes and drops any edit. Write notes as comments. Once the merge request is merged, the next weekly run removes the refreshed entities; when none is left it comments and closes the issue. If entities of that type go stale again later, it opens a new issue rather than reopening the old one.

**Two open issues with the same title** (one created by hand, for example): the job works on the oldest and lists the others in its log; close the extra ones by hand.

Stale entities are still exported (ADR 0008), and the job does not fail on them. It turns red only when an entity cannot be read (fix it: `atlas validate`) or when the GitLab API refuses a call (token expired or role too low: see the [CI fragment](../../docs/ci-fragment.md)).

## Status

| Item | State |
|---|---|
| This README | Written (ADR 0007, task 1) |
| `lib/` (shared library: frontmatter write preserving hand-written fields, natural-key matching, redaction, provenance, run report and log entry, dry run) | Written; API in [`lib/README.md`](lib/README.md); tests in `tests/` |
| `gitlab/fields.json`, `aws/fields.json`, `ovh/fields.json` (declared fields per type) | Written |
| `gitlab/` collector (`atlas collect gitlab`, `repo` entities) | Written; first real run on 2026-11-14; commands in [`gitlab/README.md`](gitlab/README.md) |
| `github/` collector (`atlas collect github`, `repo` entities) | Written on 2026-12-08; first real run on 2026-12-12, second on 2026-12-20 with a fine-grained read-only token; commands in [`github/README.md`](github/README.md) |
| `aws/` collector script | Accounts (`cloud-account`), first run on 2026-11-14; alarms (refresh of the existing `alert` entities), written on 2026-11-15, not run yet; deployments not built |
| `ovh/` collector script (`atlas collect ovh`, `hosting-site` entities of the OVH and SoYouStart dedicated servers) | Written on 2026-11-15, tested with fakes; not run yet: no token exists, and `ovh/neutral-names.json` has no entry. Commands in [`ovh/README.md`](ovh/README.md) |
| Read-only AWS permission sets | Built: `AtlasCollectOrg` and `AtlasCollectRead`, applied through `aws-ic-manager`, checked by dry runs on 2026-11-18 ([`aws/permission-sets-runbook.md`](aws/permission-sets-runbook.md)) |
| OVH and SoYouStart access method | Defined in [`ovh/README.md`](ovh/README.md) (read-only API token in environment variables); no token created yet, steps to be verified |
| Index rebuild (`atlas index`, `ci/build_index.py`) and its CI check (`check-index`, `atlas index --check`) | Written (ADR 0009); tried on a 1202-entity scratch bundle |
| `ci/validate.py`, `.gitlab-ci.yml`, `atlas validate` | Written; the pipeline runs on merge requests and on `main` |
| Stale job (`ci/stale_issues.py`, job `stale-issues`, `atlas stale --dry-run`) and its issue label (ADR 0008) | Written; label, token and weekly schedule exist; first scheduled run on 2026-11-13 (nothing stale, no issue) |
| Weekly schedule, `ATLAS_STALE_TOKEN` project access token, `atlas-stale` label in GitLab | Not created; an admin sets them up ([CI fragment](../../docs/ci-fragment.md)). Until then the job is a dry run |

Editing: hand-written scripts, committed, read-only against the infrastructure. They run on an admin's workstation, never in CI. The atlas files they write are the output, not this folder.
