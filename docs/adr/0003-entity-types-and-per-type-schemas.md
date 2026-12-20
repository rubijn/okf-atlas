# ADR 0003: Entity types and per-type schemas

- Status: Accepted
- Date: 2026-11-12
- Depends on: 0002

## Context

OKF requires only `type` and does not register types centrally. The vocabulary of types, the fields of each type and the relations between entities are for the atlas to define.

The sources an atlas is filled from are typically:

- an inventory table with a few standard columns (account, region, type, name, environment, on-call, regulatory, owner, deployed by, status, notes, source). Many rows are composite: one row is a small stack, not one resource;
- repository notes in a notes vault, with free-text frontmatter (`language`, `stack`, `default_branch` sometimes holding prose);
- prose sheets per tool, with status, access, stack and hosting written as text.

An on-call guide is indexed by alert. Alerts have their own attributes (source, condition, channel, whether any action is attached). Network links, customers and vendors also appear in the sources without a type.

## Decision

1. **Eight types**: `product`, `service`, `repo`, `tool`, `cloud-account`, `hosting-site`, `deployment`, `alert`.
2. **Common fields** (all types):

   | field | type | required | description |
   |---|---|---|---|
   | `type` | enum | yes | one of the eight types |
   | `title` | string | yes | display name |
   | `description` | string | yes | one sentence, reused in indexes |
   | `lifecycle` | enum | yes | `active`, `development`, `poc`, `legacy`, `decommissioned` |
   | `owner` | string | yes | team or vendor, never a person; `unknown` allowed |
   | `tags` | list | no | from the closed vocabulary |
   | `aliases` | list | no | former IDs and other names |
   | `unconfirmed` | list | no | names of fields whose value is not yet confirmed |
   | `on_call` | bool | no | in on-call scope |
   | `regulatory` | bool | no | carries a regulatory obligation |
   | `decommissioned_on` | date | no | set when `lifecycle` is `decommissioned` |

   Provenance and freshness fields (`verified`, `sources`, `stale_after`, `generated`) are defined in ADR 0004. Which fields are publishable is defined in ADR 0005. `status` is added by the first amendment of 2026-11-13.

3. **Type-specific fields**:

   | type | required | optional |
   |---|---|---|
   | `product` | — | `customers`, `criticality`, `impact` |
   | `service` | `product`, `kind` | `depends_on`, `vendor`, `connects` |
   | `repo` | `resource`, `forge`, `forge_id`, `kind`, `default_branch` | `part_of`, `language`, `stack`, `secret_refs`, `prod_ref`, `last_activity`, `archived`, `ci` |
   | `tool` | `category`, `origin`, `hosting_model` | `url`, `vendor`, `auth`, `access_request`, `audience`, `stack`, `docs_url` |
   | `cloud-account` | `provider`, `account_id`, `account_name`, `environment` | `client`, `regions`, `sso_profile`, `permission_sets` |
   | `hosting-site` | `provider`, `operator` | `location`, `access_path`, `hosts`, `contract_ref` |
   | `deployment` | `of`, `environment`, `runtime`, `deployed_by`, and one of `account` / `site` | `region`, `cluster`, `namespace`, `release`, `resource_name` (amendment of 2026-11-19, ADR 0007), `url` (amendment of 2026-12-10), `endpoints`, `status_url`, `logs`, `dashboards`, `datastores`, `secret_refs`, `deploy_ref` |
   | `alert` | `watches`, `alert_source`, `name_pattern`, `severity`, `has_action` | `condition`, `channels`, `deployed_by` |

   This table shows the fields as they are after the amendments below: `repos` is removed from `service` and `tool` (amendment of 2026-11-13, "No parent-side `repos` field"), `forge` and `forge_id` replace the original `gitlab_id` (amendment of 2026-12-08), and `repo.secret_refs` comes from ADR 0005 (amendment of 2026-11-15).

4. **Enumerations** (base values of the engine, after the amendments; `unknown` is added to each by amendment 3 of 2026-11-13):
   - `service.kind`: `api`, `worker`, `datastore`, `pipeline`, `network-link`, `vendor-appliance`;
   - `repo.kind`: `app`, `iac`, `chart`, `library`, `scripts`, `docs`, `ansible`, `firmware`, `simulator`, `poc`;
   - `tool.origin`: `internal`, `third-party`; `tool.hosting_model`: `saas`, `self-hosted`, `internal`;
   - `environment`: `prod`, `preprod`, `staging`, `dev`, `lab`;
   - `hosting-site.provider`: `ovh`, `soyoustart`, `on-prem`, `lab`, `saas`, `partner`;
   - `deployment.runtime`: `eks`, `ecs-fargate`, `lambda`, `ec2`, `k3s`, `docker-compose`, `vm`, `appliance`, `managed-service`, `static-site`, `step-functions`, `ci-job`;
   - `alert.alert_source`: `cloudwatch`, `uptime-kuma`, `sentry`, `elastic`, `script`, `grafana`; `alert.severity`: `critical`, `major`, `minor`.

   An atlas adds its own enum values in its `schemas/overlay.json` (ADR 0001), for example an extra `tool.origin` or `hosting-site.provider` value. The engine's base enums hold no value that only one atlas uses.
5. **Relations** are stored on one side only, the child pointing to the parent (`service.product`, `repo.part_of`, `deployment.of`, `deployment.account`, `deployment.site`, `alert.watches`). Reverse relations are computed into `index/relations.jsonl` (ADR 0009).
6. **`hosting-site`** is any place where things run outside a cloud account. A cloud region is an attribute of a deployment, not a site.
7. **Things without a type**:
   - network links (Direct Connect, VPN, tunnels) are `service` entities of kind `network-link`, with `connects` listing the sites or accounts they join;
   - customers and vendors are closed lists in `schemas/vocab/`, referenced by code, without entity files;
   - people, escalation and on-call schedules are not in the atlas; they stay with the consumer that runs on-call.
8. **Volatile facts** (image version, alarm state, certificate expiry, subscriber counts) are not schema fields. They go stale faster than any verification cycle.
9. **`secret_refs`** holds secret names only. A secret value, a token or a secrets-manager link (a Vault link, for example) is forbidden in any field and in the body.

## Consequences

- A composite inventory row is regrouped under one `deployment`; its low-level resources move to the body.
- Adding a type, a field or a base enum value requires an ADR or a schema change reviewed in a merge request. An enum value specific to one atlas goes to its overlay, reviewed in that atlas's repository.
- `owner: unknown` is valid, so writing an entity is not blocked by an owner nobody has named yet, but the lint reports it.
- Customers and vendors cannot carry their own attributes until promoted to a type.

Rejected options that explain the rules above:

- **Alerts as a list inside the deployment.** An alert would have no ID a runbook can cite.
- **One entity per inventory row.** Many low-level resources (IAM roles, buckets, network interfaces) that no runbook cites on their own.
- **Free-text fields everywhere.** Free text in a notes vault drifts into many spellings of the same value; enums and typed fields make validation possible.
- **Storing both directions of a relation.** The two sides drift apart on the first manual edit.

## Amendments

### 2026-11-13 — OKF `status`, free-text fields, `unknown` enum value, `hosting_model`, `environment`, relation targets, `appliance`, open fields

1. **OKF `status` is written next to `lifecycle`.** `status` (OKF v0.2 §5.4: `draft`, `stable`, `deprecated`) is a required common field. It describes the entity file, while `lifecycle` describes the thing:
   - `lifecycle: decommissioned` ⇒ `status: deprecated`, and only then;
   - `status: draft` for an entity that no person and no collector has verified yet (a stub created so a link resolves, an entity written by a migration script or an agent; ADR 0004, amendment of the same date);
   - `status: stable` otherwise.

   Without it, an OKF consumer reads a decommissioned entity as `stable`. The lint (ADR 0009) checks that `deprecated` and `decommissioned` go together. The `draft` / `stable` lines are replaced by the next amendment.
2. **Fields whose format §3 leaves open are free text**: `auth`, `audience`, `access_request`, `deployed_by` (on `deployment` and `alert`), `endpoints`, `status_url`, `logs`, `dashboards`, `datastores`, `location`, `access_path`, `hosts`, `contract_ref`, `condition`, `channels`, `language`, `stack`, `ci`. Each is a string, or a list of strings where several values are expected. The schemas validate the type only. Relations stay bare entity IDs (§5, and `depends_on`, `connects`); `customers`, `client`, `vendor`, `category` and `tags` stay vocabulary codes (§7). A field can be tightened into an enum later by a schema change.
3. **Every required enum accepts `unknown`.** `lifecycle` and all the enumerations of §4 gain the value `unknown`, and so does every required vocabulary field (`tool.category`). A field set to `unknown` must also be listed in `unconfirmed`; the lint reports it, as it does for `owner: unknown`. Required fields that are not enums (relations, `forge_id`, `account_id`, `name_pattern`, …) have no unknown value: the entity cannot be written without them.
4. **`tool.hosting_model` values.** `saas`: hosted by the vendor. `self-hosted`: third-party software that the organisation installs and runs itself (a self-managed forge, for example). `internal`: software that the organisation develops itself.
5. **`environment` is set independently on the account and on the deployment.** `cloud-account.environment` says what the account is; `deployment.environment` says what role the deployment plays. They may differ (a production service running in a development account). The lint reports the difference without failing.
6. **A `network-link` service has a `product`**, like every other service: the field stays required for all kinds.
7. **Relation targets.** `alert.watches` points to a `deployment`, a `service` or a `tool`. `service.depends_on` lists `service` and `tool` entities. `repo.part_of` points to a `service`, a `tool` or a `product`.
8. **`deployment.runtime` gains `appliance`**, for a physical or vendor-supplied box. A `vendor-appliance` service therefore has a deployment like any other, which gives it a site and something alerts can watch.
9. **A deployment is in exactly one place**: `account` or `site`, never both. A component that spans two places is two deployments.
10. **Fields that had a name only.** `product.criticality` is an enum: `critical`, `high`, `medium`, `low`. `cloud-account.provider` is an enum: `aws`, `ovh` (and `unknown`). `product.impact` (one sentence), `hosting-site.operator` (team, vendor or partner) and `repo.prod_ref` (branch or tag deployed in production) are free text.

### 2026-11-13 — `status: stable` requires nothing left unconfirmed

A collector that verifies an entity cannot know every field: a collected `repo` can still have `owner`, `lifecycle` and `kind` at `unknown`. Such an entity must not read as `stable`. This replaces the `draft` / `stable` lines of item 1 above.

1. **`status` is computed, in this order:**
   - `deprecated` if and only if `lifecycle: decommissioned`;
   - `stable` if `verified` holds at least one trusted actor (`human:<role>` or `process:collect-<collector>`) **and** `unconfirmed` is absent or empty;
   - `draft` otherwise.
2. **A wrong `status` is a validation error**, not a warning: the value follows from the other fields, so a difference is always a writing mistake.

A collected entity therefore stays `draft` until a person has filled the fields the collector cannot know.

### 2026-11-13 — No parent-side `repos` field

`service.repos` and `tool.repos` in the original §3 stored on the parent a relation that `repo.part_of` already stores on the child, against §5.

1. **`repos` is removed from `service` and `tool`.** The link between a repository and what it belongs to is written only in `repo.part_of`. The reverse view (the repositories of a service or a tool) is read from `index/relations.jsonl` (ADR 0009).
2. The mention of `repos` in item 2 of the first amendment above, and in the publishable lists of ADR 0005 §4, no longer applies.
3. **Open point.** `repo.part_of` holds one target, so a repository shared by several services or tools names only one of them. Closed by the amendment of 2026-11-14, item 1.

### 2026-11-14 — List-valued `part_of`, new enum values and alert rules

1. **`repo.part_of` is a list** of one or more targets. A repository that builds or deploys several services or tools names them all. This closes the open point of the amendment "No parent-side `repos` field".
2. **New enum values.** `deployment.runtime`: `managed-service` (a managed cloud service with no compute of the organisation's own), `static-site`, `step-functions`, `ci-job`. `hosting-site.provider`: `partner`. `alert.alert_source`: `grafana`. `repo.kind`: `simulator`.
3. **`unknown` on two required free-text fields**: `hosting-site.operator` and `deployment.deployed_by`, listed in `unconfirmed` like any other unknown.
4. **Vendors** are codes of the atlas's own `schemas/vocab/vendors.json`; a vendor named by a source is added there before an entity uses it.
5. **`alert.has_action` is `true` only when a person or a channel is actually reached**, whatever the path. An action that points to a topic with no subscriber is `false`. An alarm that notifies nobody is still an entity, with `has_action: false`.
6. **An alert watches the deployment of its environment**; it watches the service only when one alarm name spans several deployments of it.
7. **`# Resources` body section** is allowed on `cloud-account`, `service` and `tool` as well as `deployment`: account-level resources no deployment owns, and the resources of a network link or of a multi-region service.
8. **Tool or service.** What people open and use is a `tool`; what runs for the product with no interface is a `service`.

### 2026-11-19 — Default owner

Most entities written from collected or migrated sources have no source that names their owner.

1. **A default owner** is written on every entity whose owner would otherwise be `unknown`, whatever its type, third-party tools included: for a vendor's tool it names the internal team accountable for it, not the vendor. The atlas names that team in `atlas.json` (`defaults.owner`), with the `sources` entry that records the decision (`defaults.owner_source`).
2. **It is a decided value, not a guess**: `owner` leaves `unconfirmed`, and the entity gains the source of `defaults.owner_source`. An entity verified by a collector with nothing else unconfirmed becomes `stable`.
3. **Collectors seed it**: a new entity whose collector gives no owner gets the default owner and its source, not `unknown`.
4. Another team or a vendor replaces it by hand, in a merge request, when a source names one; drop the `owner` source then.

`owner: unknown` stays valid and is still reported by the lint.

### 2026-12-08 — `repo`: `forge` and `forge_id` replace `gitlab_id` (ADR 0011)

1. In the required fields of `repo`, `gitlab_id` is replaced by `forge` and `forge_id`; the list of required non-enum fields of amendment 3 of 2026-11-13 likewise.
2. `forge` is a key of the `forges` table of `atlas.json`; it is publishable. `forge_id` is the numeric project ID on that forge; it is not publishable. The pair is unique across the bundle.
3. An atlas that used `gitlab_id` moves each `repo` to `forge: <key>` and `forge_id: <former gitlab_id>`.

It takes effect with the first export in format 2.0 (ADR 0011).

### 2026-12-10 — `deployment.url`

A tool often runs in several environments, each at its own address, and a person needs the address of each. `tool.url` holds one value, and `deployment.endpoints` is private free text (host names, ports, addresses) that cannot be shown.

1. `deployment` gets an optional field `url`: the address a person opens to use this deployment. It is one `http` or `https` URL.
2. `tool.url` stays the address of the production deployment, or the main one when the tool has several production deployments.
3. `endpoints` keeps the other addresses of the deployment. A URL may appear in both fields.
4. `url` is publishable (ADR 0005, amendment of the same date).

### 2026-12-20 — `repo.depends_on`

A repository often uses another one: it vendors its code at a pinned commit, imports it as a library, or calls a tool. No field recorded that: `repo.part_of` names only what the repository belongs to (a service, a tool or a product), and a link layer (ADR 0012, amendment of 2026-12-20) accepts only the relation fields of the schemas.

1. `repo` gets an optional field `depends_on`: a list of one or more entity IDs, without duplicates, of the `repo` and `tool` entities the repository depends on to build or run. Each value is a bare ID or `<atlas>:<id>` (ADR 0012, rule 8), so a link layer can use it too.
2. It is not a parent relation: it does not count for `orphan-no-parent`, and `part_of` stays the only link to what the repository belongs to. The reverse view (what depends on a repository) is read from `index/relations.jsonl` (ADR 0009).
3. It is hand-written: no collector writes it (ADR 0007).
4. It is not publishable (ADR 0005), as `service.depends_on`.
