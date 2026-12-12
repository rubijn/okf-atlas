# ADR 0007: Admin-run collection and infra-free CI

- Status: Accepted
- Date: 2026-11-12

## Context

Building an atlas needs broad read access: a forge token, cloud read access over many accounts, hosting provider APIs. Two failure modes are common:

- discovery is done by an agent or a person in a throw-away session, and the script and its output are lost;
- notes are written once from local clones and a "processed" ledger forbids writing them again, so they are never refreshed.

A CI runner with standing read access to every account, forge group and provider project is a larger attack surface than the atlas is worth.

## Decision

1. **Collection runs on an admin's workstation**, with that admin's own forge, cloud and provider access. It never runs in CI.
2. **Collectors live in `collect/`**, one folder per source (`gitlab/`, `aws/`, `ovh/`), plus `lib/` for shared code. In the engine they are `okf_atlas/collect/`, with one `fields.json` per source. They are read-only against the infrastructure, and written in Python with the standard library and the vendor CLIs. The tables that belong to one atlas (exclusions, neutral names, kinds by group) live in the atlas repository, under `collect/<collector>/`, never in the engine.
3. **Matching.** A collector finds the existing entity by natural key before creating one: `forge` + `forge_id` for `repo` (amendment of 2026-12-08), `account_id` for `cloud-account`, account + region + cluster + namespace + release for `deployment` (other runtimes: amendment of 2026-11-19). A matched entity is updated in place and keeps its ID.
4. **Field ownership.** A collector rewrites only the fields it collects, writes its `verified` entry, sets `stale_after` and `generated`, and leaves hand-written fields and the body untouched. The collected fields are declared per type in the collector's `fields.json`.
5. **Disappearance.** A resource no longer found is not deleted: the collector reports it as not seen, and an admin sets `lifecycle: decommissioned`.
6. **Re-collection is the normal path.** There is no "already processed" ledger; every run refreshes every entity in its scope.
7. **Output is a merge request.** The collector works on a branch, appends an entry to `atlas/log.md`, the index is regenerated, and the admin opens a merge request that another admin reviews.
8. **Redaction at write time.** Collectors never write secret values, environment variables, root e-mails or personal data. They write names of secrets only.
9. **The CI has no read access to the infrastructure.** Its jobs:
   - validate schemas, links and index freshness;
   - scan for secrets and forbidden content;
   - build the exports;
   - publish them to object storage with the write-only role of ADR 0006;
   - trigger the consumer pipelines;
   - run the scheduled stale job (ADR 0008).

## Consequences

- Freshness depends on admins running collectors; the stale job (ADR 0008) is the only automatic reminder.
- Collectors need least-privilege read-only access; an administrator profile works but is not the intent.
- A full cloud run touches many accounts and regions; collectors are resumable per account and per region.
- Merge requests after a full run are large; the log entry and the per-type counts of the run report make them reviewable.
- `repo` entities come from the forge API, never from local clones (ADR 0010).
- The AWS collector reads accounts, alarms and the deployments of the `lambda`, `step-functions`, `ec2` and `ecs-fargate` runtimes. It does not read Helm releases on EKS yet, so `eks` deployments are hand-written until it does.

## Rejected options

- **Collection in CI with read-only roles.** It refreshes the atlas without human effort, but gives a shared runner standing access to every account, forge group and provider project.
- **Agent-only collection without committed scripts.** The script is lost with the session.
- **A processed ledger.** It turns entities into snapshots that are never refreshed.
- **Direct commits to the main branch by the collecting admin.** No second review of what leaves the infrastructure and enters a repository that is exported.
- **Collecting from local clones.** It ties the result to one machine and reads stale branches.

## Amendments

### 2026-11-13 — Initial fields, verification entry, keys, forge collector rules

1. **Initial fields.** Next to the fields it collects, a collector may declare `initial` fields: values it supplies only when it creates the entity (`title`, `description`, `lifecycle`, `owner`, and others per type). They are hand-written afterwards and never rewritten. A required field with no value starts as `unknown`, listed in `unconfirmed`, where the schema allows it; otherwise the resource is skipped and reported.
2. **One `verified` entry per collector, refreshed.** When the newest `verified` entry is the collector's own, a run updates its timestamp instead of adding one, so that repeated runs do not push a `human:` verification out of the three entries kept (ADR 0004). Otherwise the new entry goes first.
3. **`status` after a run** follows ADR 0003: `draft` while `unconfirmed` is not empty.
4. **`deployment` key.** The key of decision 3 describes EKS deployments only. Replaced by the amendment of 2026-11-19.
5. **`alert` key.** `alert_source` + `name_pattern`: one entity per alarm pattern, not per account. The same alarm in several accounts is one entity with one source per account. Completed by the amendment of 2026-11-15.
6. **`hosting-site` names.** The ID of a hosted server never comes from its host name (IDs are publishable). The atlas keeps a table in `collect/ovh/` that maps each server to a neutral name; a server missing from the table is reported, not created.
7. **GitLab collector.**
   - Projects in personal namespaces are not collected.
   - A project whose ID, `resource` or `default_branch` would hold a person's name is skipped and reported by project ID, field and rule. The fix is made on the forge, or the project is added to the exclusion list.
   - An exclusion list (project IDs, each with a reason) and a list of account names that are not persons (service accounts, tool names) are committed in the atlas repository, in `collect/gitlab/`.
   - A slug collision is settled on the forge (rename or delete), not by a rule.
   - An archived project starts as `lifecycle: legacy`, listed in `unconfirmed`. Only an admin sets `decommissioned` (decision 5).
   - A project with no description gets a placeholder sentence, with `description` listed in `unconfirmed`.
   - `kind` may be deduced from the group through a table committed in the atlas repository (`collect/gitlab/`), at creation only; it stays listed in `unconfirmed`.

### 2026-11-15 — How an alarm is matched to its `alert` entity

Completes item 5 of the amendment of 2026-11-13.

1. **One entity per family of alarms.** `name_pattern` is a glob: `*` stands for any run of characters, every other character is literal, and the match is case-sensitive. A pattern without `*` names one alarm.
2. **Matching.** The collector compares each alarm name with every pattern of the same `alert_source`. One match: it refreshes that entity. No alarm is turned into an entity of its own, and the number of alarms behind a family is not recorded.
3. **Reported, never written:** an alarm that matches no pattern (an admin adds an entity or widens a pattern), and a pattern that matches no alarm (not seen; only an admin sets `decommissioned`).
4. **Patterns never overlap.** An alarm name that matches two patterns is an error of the run; nothing is written for the entities involved.
5. **What the collector writes on a family.** `sources`: one per account and region where the family was seen. `has_action`: never written; it is hand-written, because an alarm can notify through event rules on its state changes that the alarm description does not show. The run only warns when the field and the alarm actions disagree, in both directions. `channels`: additive, the name of a notification topic no existing entry mentions is appended; nothing hand-written is removed. `condition`: never written. The alarm state is never read (ADR 0003 §8).

### 2026-11-19 — Natural keys of deployments per runtime

Replaces item 4 of the amendment of 2026-11-13.

1. **A field `deployment.resource_name`**: the cloud name of the resource the deployment runs as, for every runtime that is not a Helm release.
2. **Keys** (always with the `account` and `region` of the entity):

   | Runtime | Key | Read with |
   |---|---|---|
   | `eks` | `cluster` + `namespace` + `release` (decision 3, unchanged) | the Helm releases of each cluster; a read-only access entry on each cluster |
   | `lambda` | `resource_name` = function name | `lambda:ListFunctions` |
   | `ec2` | `resource_name` = Auto Scaling group name, else the `Name` tag of the instance | `autoscaling:DescribeAutoScalingGroups`, `ec2:DescribeInstances` |
   | `ecs-fargate` | `cluster` + `resource_name` = ECS service name | `ecs:ListClusters`, `ecs:ListServices` |
   | `step-functions` | `resource_name` = state machine name | `states:ListStateMachines` |

3. **Hand-written, no key**: `static-site`, `k3s`, `docker-compose`, `managed-service`, `ci-job`. A person re-verifies them; the stale job lists them (ADR 0008).
4. **Unknown runtime**: hand-written until a person sets the runtime; the rule of that runtime then applies.
5. **A weak key is reported, never guessed**: an EC2 instance with no `Name` tag, or a name shared by several instances or groups, is listed by the run and matches nothing.
6. **`resource_name` is a glob**, with the rules of `alert.name_pattern` (amendment of 2026-11-15): `*` is any run of characters, every other character is literal, case-sensitive, the whole name must match; a value without `*` names one resource. One deployment may group several resources. A resource whose name matches the patterns of two deployments of the same account and region is an error of the run. The values are written from the names the collector lists (its dry run proposes them), never guessed.
7. **Rights**: the collector needs only the read-only list and describe calls of item 2, granted to the collecting admin on the accounts that hold deployments.

### 2026-12-08 — Natural key of `repo`: (`forge`, `forge_id`)

In decision 3, the natural key of `repo` is the pair (`forge`, `forge_id`) (ADR 0011). Every forge collector (GitLab, GitHub) follows the same rules and the same key, and only considers entities of its own forge.

### 2026-12-12 — The GitLab collector on a shared host

When the forge entry lists `groups` or `users` (ADR 0001, amendment of 2026-12-12), `atlas collect gitlab` reads `groups/<path>/projects` for each group, subgroups included, and `users/<username>/projects` for each user, GET only. It then follows the rules of the amendment of 2026-11-13, with these differences:

1. The users of the host are not listed. On a shared host they are other people, so the person-name deny list holds only the personal namespaces seen in the projects.
2. The projects of the listed users are collected, and their usernames are left out of the deny list, as a group path is: they are in every ID and URL of those projects (ADR 0005, amendment of 2026-12-08).
3. An entity outside the listed groups and users is not reported as not seen.

### 2026-12-08 — The GitHub collector

`atlas collect github` reads the repositories of the `owners` of the forge entry of `type: github` (ADR 0001, amendment of 2026-12-08), GET only, with an optional read-only fine-grained token from `$ATLAS_GITHUB_TOKEN` (never written anywhere; redirects refused). It follows decisions 1 to 9 and the GitLab rules of the amendment of 2026-11-13, with these differences:

1. Forks are not collected.
2. Private repositories are collected only with `include_private: true`, and repositories of a user account only with `personal_namespaces: "collect"` (ADR 0005, amendment of 2026-12-08).
3. Sources are `gh:<owner>/<repo>` (ADR 0004, amendment of 2026-12-08); the ID mirrors `full_name` (ADR 0002 rule 4).
4. `kind` is not deduced; it stays `unknown`.
5. The atlas's table is `collect/github/exclude.json` (`forge_id` and a reason per repository), optional.
