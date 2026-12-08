# collect/aws

AWS collector (ADR 0007). It has three collections, chosen with `--what`:

- **`accounts`** (the default): the `cloud-account` entities, from the account list of the organisation and, per account, the names of the Identity Center permission sets provisioned to it.
- **`alarms`**: the refresh of the existing `alert` entities from the CloudWatch alarms (ADR 0007, amendment of 2026-11-15). See [Alarms](#alarms). Written on 2026-11-15, first run on 2026-11-18.
- **`deployments`**: the refresh of the existing `deployment` entities of the runtimes `lambda`, `step-functions`, `ec2` and `ecs-fargate`, matched by `resource_name` (ADR 0007, amendment of 2026-11-19). See [Deployments](#deployments). Written on 2026-11-20, not run against AWS yet.

Helm releases on EKS are declared in [`fields.json`](fields.json) but not written yet: they need a read-only access entry on each cluster.

The sections up to [Alarms](#alarms) describe the account collection.

Read [`collect/README.md`](../README.md) first: prerequisites, branch, merge request and review are the same for every collector.

## What it reads

Five read-only calls for the accounts, through the `aws` CLI, on the **management account** of the organisation. Anything else is refused before the CLI runs (`api.py`).

| Call | Kept | Never read |
|---|---|---|
| `sts get-caller-identity` | the account ID of the profile, to name the management account in `sources` | the user ARN |
| `organizations list-accounts` | ID, name, status | the root e-mail (filtered by the CLI's `--query`, so it never reaches the collector) |
| `sso-admin list-instances` | the instance ARN, in memory only | |
| `sso-admin list-permission-sets-provisioned-to-account` | permission set ARNs, in memory only | |
| `sso-admin describe-permission-set` | the permission set name | its description and policies |

The profile needs `organizations:ListAccounts`, `sso:ListInstances`, `sso:ListPermissionSetsProvisionedToAccount` and `sso:DescribePermissionSet`. The permission set `AtlasCollectOrg` holds exactly these rights; it is applied on the management account and was checked by a dry run on 2026-11-18 (see [`permission-sets-runbook.md`](permission-sets-runbook.md)). Use its profile, not an administrator profile. Identity Center is in `eu-west-1`: pass `SSO_REGION=eu-west-1` when the profile has another default region.

## Run

```bash
atlas collect aws --profile <profile> --dry-run     # computes and reports, writes nothing
git switch --no-track -c collect/aws-YYYY-MM-DD
atlas collect aws --profile <profile>         # writes atlas/cloud-account/ and atlas/log.md
atlas index && atlas validate && atlas scan
```

Options of `atlas collect aws`: `--sso-region` when Identity Center is not in the region of the profile (the region read is written in `sources`), `--no-permission-sets` to read Organizations only, `--run-at`, `--atlas`. The profile name is never written anywhere.

## What it writes

- **Matched account** (same `account_id`): `provider`, `account_id`, `account_name`, `permission_sets`, and the provenance fields. The ID of the entity never follows a rename of the account. Every hand-written field and the body are left as they are.
- **New account**: created as a draft from its name, with `owner` and `environment` `unknown`. Review it in the merge request, and check that its name does not name a person before merging.
- **Account that is not active** (suspended or closed): if it has an entity, the run refreshes it and warns; an admin sets `lifecycle: decommissioned` (ADR 0007 decision 5). If it has none, it is not created.
- **Entity whose account is not in the organisation**: reported as not seen, never modified.
- **Permission sets that cannot be read** (no right on Identity Center, wrong region): the field is left as it is and the run says so.

## Accounts named after a person

[`neutral-names.json`](neutral-names.json) lists the entities whose `account_name` is not taken from AWS, with the neutral name written instead. The account is recognised by the `account_id` already in its entity, so the file holds no account number. Add an entry before the first run that would create or rename such an account.

## Alarms

One `alert` entity stands for a family of alarms, named by its `name_pattern`: `*` is any run of characters, every other character is literal (`?`, `[` and `.` included), the match is case-sensitive, and a pattern without `*` names one alarm. The run compares every alarm name it reads with the patterns of the entities whose `alert_source` is `cloudwatch`. It never creates an entity.

### What it reads

Per place (one account and one region), two read-only calls:

| Call | Kept | Never read |
|---|---|---|
| `sts get-caller-identity` | the account ID of the profile, in memory, to find the `cloud-account` entity and take its `account_name` for `sources` | the user ARN |
| `cloudwatch describe-alarms` (metric and composite alarms) | the alarm name, whether its actions are enabled, its alarm actions | the state of the alarm, its reason and its date (ADR 0003 §8), the metric, the threshold and the periods, the dimensions, the description, the OK and insufficient-data actions: the CLI's `--query` leaves them out |

The action ARNs hold an account number: `api.py` keeps only the SNS topic names and, for the other actions, the name of their AWS service.

**Pagination.** The CLI reads every page by itself and, with JSON output, applies `--query` to the merged result: one call per place returns all the alarms. The query keeps `NextToken` as a guard: if an answer is ever truncated, the next pages are read with `--starting-token`, and a token that cannot be followed stops the place with an error instead of giving a shorter list. Not verified against the real CLI yet; check the alarm count of the first dry run against the console for one account.

**Rights.** `cloudwatch:DescribeAlarms` in each place; `sts:GetCallerIdentity` needs no right. The permission set `AtlasCollectRead` of [`permission-sets-runbook.md`](permission-sets-runbook.md) holds this action only (the AWS managed policy `ViewOnlyAccess` does not grant it, read on 2026-11-16). It is applied on the six accounts that hold CloudWatch alerts and was checked by a dry run on 2026-11-18 (8 places read of 8). Use its profiles, not administrator profiles; an account outside these six is added to the set first (runbook, step 1).

### Run

A place is `<profile>:<region>`: the profile that opens the account, and the region to read. Give one per account and region that holds alarms. The profile name is yours: it is never written in an entity, the log or the report, and there is no committed or local file of places (pass them on the command line).

```bash
atlas collect aws --what alarms --place <profile-a>:eu-west-3 --place <profile-b>:eu-central-1 --dry-run   # writes nothing
git switch --no-track -c collect/aws-alarms-YYYY-MM-DD
atlas collect aws --what alarms --place <profile-a>:eu-west-3 --place <profile-b>:eu-central-1       # writes atlas/alert/ and atlas/log.md
atlas index && atlas validate && atlas scan
```

The module form is `atlas collect aws --what alarms --place <profile>:<region> [--place …] [--dry-run]`, with `--run-at` and `--atlas` as for the accounts. The account of each place must have its `cloud-account` entity: run the account collection first.

A run may cover a subset of the places. A source of a place that was not read is kept, and an entity whose `aws:` sources all name places not read is not reported as not seen.

### What it writes

Rules decided on 2026-11-15 and 2026-11-18: `has_action` and `condition` are never written, `channels` is only ever added to. On an entity matched by at least one alarm, the run writes this and nothing else (every other field and the body stay byte for byte):

- **`sources`**: one `aws:<account-name>/<region>:cloudwatch:DescribeAlarms` per place where an alarm of the family was seen. It replaces the migrated `aws:<account-name>/<region>` of the same place. The source of a place that was read and no longer holds the family is dropped, with a warning.
- **`verified`**, **`stale_after`**, **`generated`**, **`status`**: through the library, as for every collector.
- **`channels`**: for each SNS topic of the alarm actions that no entry already names, an entry `SNS topic <name>` is added, in name order. Entries already written are kept: they say what the call cannot (who is subscribed, what a Lambda does next). Never an ARN, never a subscriber. An entry that names a topic no longer used is not removed: do it by hand.
Never written: `has_action` (hand-written since 2026-11-18: `DescribeAlarms` shows neither the subscribers of a topic nor the EventBridge rules that react to alarm state changes; `true` means somebody is reached, whatever the path, alert schema), `condition` (hand-written on every entity, family or single alarm; the metric and the threshold are not even read), the state of an alarm, the number of alarms of a family, an account number, a profile name.

### What it reports

- **Unmatched alarms**, by name and place, in the terminal only (the log holds the count): add an entity or widen a pattern by hand.
- **Autoscaling alarms**: an unmatched alarm whose name starts with `TargetTracking-` and whose only actions are scaling policies is created by AWS for a target-tracking policy; it scales a resource and notifies nobody. It is counted (`autoscaling alarms ignored`), not listed (decision of 2026-11-19). A pattern that names it still matches it.
- **Patterns not seen**: the entity is not touched; only an admin sets `lifecycle: decommissioned`.
- **An alarm name that matches several patterns**: an error. The name and the entity IDs are listed, nothing is written for those entities, and the run ends with a non-zero code. Fix the patterns and run again.
- **Places not read** (closed SSO session, missing right, account without a `cloud-account` entity): listed, the other places are still read, and the run ends with a non-zero code.
- **`has_action` to check by hand**: a family marked `true` where an alarm has its actions disabled or no alarm action (the path may be an EventBridge rule), and a family marked `false` where every alarm has an action (the topic may have no subscriber). Both are warnings; the field is left as written.
- The `atlas/log.md` entry, with counts only: places read, alarms listed, matched, unmatched, patterns not seen, names matching several patterns.

## Deployments

A `deployment` entity of the runtimes `lambda`, `step-functions`, `ec2` and `ecs-fargate` names its resources with `resource_name`: a glob with the rules of `name_pattern` above (`*` is any run of characters, every other character is literal, case-sensitive, the whole name must match). The run compares every resource it reads in a place with the patterns of the deployments of the same `account`, `region` and `runtime`, and for `ecs-fargate` of the same `cluster`. It never creates an entity and never writes `resource_name`.

### What it reads

The permission set `AtlasCollectRead` allows these calls ([permission-sets-runbook.md](permission-sets-runbook.md)). Each one keeps names only, with the CLI's `--query`:

| Call | Kept | Never kept |
|---|---|---|
| `lambda list-functions` | the function names | the role, the code, the environment variables, the layers |
| `stepfunctions list-state-machines` | the state machine names | the ARN, the definition |
| `autoscaling describe-auto-scaling-groups` | the group names | the instances, the launch templates, the subnets |
| `ec2 describe-instances` | the `Name` tag, the `aws:autoscaling:groupName` tag and the state of each instance | the addresses, the image, the instance type, every other tag |
| `ecs list-clusters`, then `ecs list-services` per cluster | the cluster and service names, cut from their ARNs in `api.py` | the account number of the ARNs, the task definitions |

**EC2 names.** The resources are the Auto Scaling group names, then the `Name` tag of the running or stopped instances that belong to no group. A weak key (item 5 of the amendment) matches nothing: an instance without a `Name` tag is counted, and a `Name` shared by several instances or equal to a group name is listed.

**Pagination.** As for the alarms, the CLI reads every page and applies `--query` to the merged result. The query keeps the next token: a truncated answer is an error of that runtime in that place, never a shorter list.

A runtime that cannot be read (a call refused) is reported; the other runtimes of the place are still read, and no deployment of that runtime in that place is reported as not seen.

### Run

The places are given as for the alarms, one per account and region that holds deployments:

```bash
atlas collect aws --what deployments --place <profile-a>:eu-west-3 --place <profile-b>:eu-central-1 --dry-run   # writes nothing
git switch --no-track -c collect/aws-deployments-YYYY-MM-DD
atlas collect aws --what deployments --place <profile-a>:eu-west-3 --place <profile-b>:eu-central-1       # writes atlas/deployment/ and atlas/log.md
atlas index && atlas validate && atlas scan
```

The module form is `atlas collect aws --what deployments --place <profile>:<region> [--place …] [--dry-run]`.

### First run: the proposals

No deployment has `resource_name` before the first run. For each deployment of a place read without one, the run prints a proposal: the names of its runtime in its place that are written in the entity or that contain the base of its slug (`fleet-logs` for `deployment/fleet-logs-prod-site-b`), and a pattern for them: the name itself, or the common prefix followed by `*`. A pattern that also matches other names is flagged (`narrow it`). For `ecs-fargate`, the cluster is proposed too. Names already matched by another deployment are left out.

The proposals are never written. An admin checks them and writes `resource_name` (and `cluster` for ECS) by hand in a merge request reviewed like any other: the values come from the names AWS lists, never from the inventory text (ADR 0007, amendment of 2026-11-19, item 6). Then the real run refreshes the matched deployments.

### What it writes

On a deployment matched by at least one resource, the run writes this and nothing else (every other field and the body stay byte for byte):

- **`verified`**, **`stale_after`**, **`generated`**, **`status`** and **`unconfirmed`**: as for every collector (`collect/lib/README.md`). `account`, `region`, `runtime`, `resource_name` (and `cluster` for ECS) are written back unchanged: matched, they leave `unconfirmed`.
- **`sources`**: one `aws:<account-name>/<region>:<call>` per call that listed a matched resource (`lambda:ListFunctions`, `states:ListStateMachines`, `autoscaling:DescribeAutoScalingGroups`, `ec2:DescribeInstances`, `ecs:ListServices`). It replaces the migrated `aws:<account-name>/<region>` of the same place.

Never written: the number of resources, an address, an account number, a profile name.

### What it reports

- **Deployments without `resource_name`**, with their proposal (above).
- **Unmatched resources**, by name, runtime and place, in the terminal only: write or widen a `resource_name` by hand. Many of them belong to no deployment of the atlas.
- **Weak EC2 keys**: see above.
- **A resource that matches several patterns**: an error. Nothing is written for those entities and the run ends with a non-zero code.
- **Patterns not seen**: a deployment whose pattern matched nothing in a place read. Not touched; only an admin sets `decommissioned`.
- **Unkeyed**: a deployment of these runtimes, in an account read, that the run could not match: its `region` is missing, or it has no `resource_name` and its region was not read.
- The `atlas/log.md` entry, with counts only.

The library matches by one natural key per type, and [`fields.json`](fields.json) declares the key of the Helm releases. This run passes it `account` + `region` + `runtime` + `resource_name` instead (`deployments.py`): the glob and the ECS cluster are compared by the collector, and the matched entity is observed with its own values. Two deployments with the same pattern in the same account, region and runtime (two ECS clusters, for example) are reported as duplicates and not written.
