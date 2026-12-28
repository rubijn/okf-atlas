# Entity writing guide

How to write or edit one entity file under `atlas/`, by hand or from a collector. Read it before creating an entity; it takes about five minutes.

- **Readers:** an agent or admin editing an entity by hand, and collector authors.
- **Status:** the schemas (`schemas/*.schema.json`) win on fields and `atlas validate` checks an entity against them; this guide keeps the body, style and link rules.
- **Why it lives in `schemas/`:** every non-reserved `.md` file inside the bundle is an OKF concept (spec §3.1). This file must not be one.
- **Marking:** each rule cites its ADR or the OKF v0.2 spec (`SPEC.md` in `GoogleCloudPlatform/open-knowledge-format`). Rules marked **[guide]** are conventions this guide adds where neither settles the point; challenge them in review.

## 1. The file

- One entity per file, at `atlas/<type>/<slug>.md`. The ID is the path without `.md` (ADR 0002 §4, spec §2).
- Slugs: lowercase letters, digits and hyphens; `repo/` mirrors the forge namespace (each segment lowercased, `_` and `.` turned into `-`); a moved entity keeps its old ID in `aliases`; a removed one keeps its file with `lifecycle: decommissioned`; IDs are never reused. Full rules: ADR 0002 §4–5 and [`AGENTS.md`, Entity IDs, slugs and aliases](../AGENTS.md#entity-ids-slugs-and-aliases-adr-0002). Not repeated here.
- Deployment slugs: `deployment/<service-or-tool>-<environment>[-<qualifier>]`. Add a qualifier only when the environment does not tell the deployments of one service or tool apart; it is the first of these that does, in this order: the region (`fleet-api-prod-eu-central-1`), the site, a short suffix of the account name (`fleet-api-prod-site-b`), the namespace (`fleet-api-dev2`) (ADR 0002, amendment of 2026-11-14). The qualifier is chosen by the writer, never derived from a host name.
- Never name an entity file `index.md` or `log.md` (spec §3.1). Never edit a generated `index.md` (ADR 0009 §1).
- English only (ADR 0002 §2). UTF-8, a YAML frontmatter between two `---` lines, then the body (spec §4).

## 2. Frontmatter

### 2.1 Which keys exist

Do not invent keys. Adding a field needs an ADR or a reviewed schema change (ADR 0003, Consequences). The allowed keys are:

| group | keys | defined by |
|---|---|---|
| OKF core | `type`, `title`, `description`, `tags`; `resource` (on `repo` only); `status` | spec §4.1, §5.4; ADR 0003 §2–3 and amendment 1 |
| OKF provenance and trust | `verified`, `sources`, `stale_after`, `generated` | spec §5.1, §5.2, §5.5; ADR 0004 |
| atlas common | `lifecycle`, `owner`, `aliases`, `unconfirmed`, `on_call`, `regulatory`, `decommissioned_on` | ADR 0003 §2 |
| atlas per type | the type's required and optional fields | ADR 0003 §3, enums in §4 |

- Which fields are publishable: ADR 0005 §4 and its amendment (`unconfirmed`, `stale_after` and `status` are).
- `environment` on a `deployment` is the role the deployment plays; it may differ from its account's `environment` (ADR 0003, amendment 5). Thresholds for `stale_after`: ADR 0008 §1.
- Always write the OKF `status` key (spec §5.4) next to `lifecycle` (ADR 0003, amendment 1). `lifecycle` describes the thing, `status` the file. `status` is not a judgement: it follows from other fields (ADR 0003, amendment of 2026-11-13), in this order: `deprecated` if and only if `lifecycle: decommissioned`; `stable` if `verified` holds a trusted actor (`human:<role>` or `process:collect-<collector>`) **and** `unconfirmed` is absent or empty; `draft` otherwise. A wrong `status` fails `atlas validate` (rule `draft-until-trusted-verification`).
- `tool.hosting_model`: `saas` is hosted by the vendor; `self-hosted` is third-party software we install and run (GitLab); `internal` is software we develop (ADR 0003, amendment 4).
- Fields whose format ADR 0003 §3 leaves open (`auth`, `audience`, `stack`, `deployed_by`, `endpoints`, `logs`, …) are free text: a string, or a list of strings (ADR 0003, amendment 2). Relations are bare IDs; vocabulary fields are codes.
- `repo.part_of` is always a list of one or more bare IDs (services, tools or products), one per line, no duplicates, even with a single target. A repository that builds or deploys several services or tools names them all (ADR 0003, amendment of 2026-11-14). A scalar `part_of: service/x` fails `atlas validate`.
- `repo.depends_on` (optional) is a list of the `repo` and `tool` entities the repository depends on to build or run (vendored, imported or called), one bare ID per line, no duplicates. It is not a parent: it never replaces `part_of` (ADR 0003, amendment of 2026-12-20).
- `alert.has_action` is `true` only when the alert actually reaches a person or a channel, whatever the path (a topic with a subscriber, a chat or paging integration, a handler that notifies someone). An action that points to a topic with no subscriber is `false`. An alarm that notifies nobody is still written as an `alert`, with `has_action: false` (ADR 0003, amendment of 2026-11-14).
- `deployment.url` is the address a person opens to use that deployment, one `http` or `https` URL; `tool.url` is the address of its production deployment. Both are publishable; other addresses go to `endpoints`, which is not (ADR 0003 and ADR 0005, amendments of 2026-12-10).
- `deployment.secret_refs` and `repo.secret_refs` hold names of secrets: a Kubernetes or Secrets Manager secret name, or a HashiCorp Vault path written as a name (`secret/<team>/<app>/<name>`). Never a Vault link or URL (an `https` address or one with the `vault` URL scheme), never the host name of the secrets store, never a value (ADR 0003 §9, ADR 0005 amendment of 2026-11-14). `atlas scan` and the collectors' redaction refuse a link and accept the bare path.
- `usage_count`, `usage_window` and the computation keys of spec §10 are not used.

### 2.2 Key order [guide]

Write keys in this order and omit the ones you do not set:

1. `type`, `title`, `description`, `resource`, `tags` (spec §4.1 order);
2. `status`, `lifecycle`, `decommissioned_on`, `owner`, `aliases`, `on_call`, `regulatory` (ADR 0003 §2 order);
3. the type's required fields, then its optional fields, each in the order of the ADR 0003 §3 table;
4. `unconfirmed`;
5. `verified`, `sources`, `stale_after`, `generated` (ADR 0004 table order).

Collectors write the same order, so diffs stay small.

### 2.3 YAML style

- **Lists:** always block style, one item per line (`- item`). No flow lists `[a, b]` [guide].
- **`verified`:** always a list of block mappings, even with one entry. Spec §5.2 allows a bare mapping; ADR 0004 defines a list.
- **Timestamps:** ISO 8601 with an explicit offset, unquoted: `2026-11-13T10:00:00+01:00` (spec §5, ADR 0004).
- **Dates** (`decommissioned_on`): `YYYY-MM-DD`, unquoted.
- **Quote** a string when it contains `: `, `#`, starts with a special character, or would otherwise parse as another type. Always quote actors, `sources[].resource` values and URLs [guide, following the ADR 0004 example].
- **AWS account IDs:** always quoted (`account_id: "<12 digits>"`). Unquoted, YAML reads an integer and drops leading zeros [guide].
- **Booleans:** `true` or `false`, never `yes`/`no`.
- **Relations:** bare IDs, no `.md`, no leading `/` (ADR 0002 §6): `product: product/fleetboard-suite`.
- **Closed values:** enums from ADR 0003 §4; customers, vendors, tool categories and tags from `schemas/vocab/` (ADR 0003 §7). `schemas/vocab/` does not exist yet: omit `tags`; for a required vocabulary field (`tool.category`), write the closest value and list the field in `unconfirmed` [guide].
- **`description`:** one sentence, no line break, no link (spec §4.1, §8: it is copied into `index.md`). It is publishable (ADR 0005 §4): no host name, IP or account ID.

### 2.4 Unknown and unconfirmed values (ADR 0004 §5)

- Never write `[TO CONFIRM]`, `TBD`, `?` or any inline marker in a value.
- A value you cannot confirm: write the value the sources support, and add the field name to `unconfirmed`.
- A required field with no supported value: write `unknown` and list the field. `owner`, `lifecycle`, every enum of ADR 0003 §4, every required vocabulary field (ADR 0003 §2 and amendment 3) and two required free-text fields, `hosting-site.operator` and `deployment.deployed_by` (ADR 0003, amendment of 2026-11-14), accept `unknown`. Write the bare string `unknown`, not a list holding it; `atlas validate` requires the field in `unconfirmed` either way (rule `unknown-listed-in-unconfirmed`).
- Any other required field (a relation, `forge`, `forge_id`, `account_id`, `name_pattern`, …) has no unknown value: do not guess, and do not write the entity without it. Stop and ask an admin. `forge` and `forge_id` replaced `gitlab_id` with ADR 0011; a `repo` entity is created by a collector, never by hand.
- An optional field you know nothing about: omit it. Do not write `null`, `""` or `false` for "unknown" [guide].
- Every name in `unconfirmed` gets one bullet in the body's `# Open questions` saying why [guide].
- While `unconfirmed` lists anything, `status` is `draft` (§2.1). Removing the last name makes it `stable`, if a person or a collector has verified the entity.
- `owner` is a team or vendor, never a person (ADR 0003 §2, ADR 0005 §9). With no source naming one, it is the default team of the atlas (`defaults.owner` in `atlas.json`), with the source `defaults.owner_source` (ADR 0003, amendment of 2026-11-19).

### 2.5 Provenance, actors and freshness (ADR 0004)

`verified` (at least one entry, newest first, keep the last three), `sources` (at least one) and `stale_after` are required on every entity.

Actors in `verified[].by` and `generated.by` (ADR 0004, amendment of 2026-11-13; spec §7):

| actor | when |
|---|---|
| `human:<role>` | a person checked the facts against the live system or a primary source. A role from the closed list (`atlas-admin`, `on-call`, `tool-owner`; later in `schemas/vocab/`), never a name or e-mail. |
| `process:collect-<collector>` | a collector run: `process:collect-gitlab`, `process:collect-github`, `process:collect-aws`, `process:collect-ovh` (ADR 0007 §2). |
| `process:migrate-<source>` | a migration script, named after what it migrates (`example-inventory`); the names are the `migration_sources` of `atlas.json`. |
| `<agent>/<model>` | an AI agent that checked the facts against the cited sources, for example `claude-code/<model>`. |

- Editing text is not verifying (spec §5.2 keeps the two apart). Add a `verified` entry only after a check.
- An agent or a script never writes a `human:` actor: OKF consumers derive trust from that prefix. Only the person who checked adds it.
- An entity with no `human:` and no `process:collect-` entry in `verified` is `status: draft`, and so is an entity that still lists a field in `unconfirmed`, whoever verified it. It becomes `stable` when a person or a collector has verified it **and** nothing is left in `unconfirmed`. A collector-created entity whose `kind` or `lifecycle` is `unknown` therefore stays `draft` until a person fills those fields and removes them from `unconfirmed`; its `owner` is seeded with the default team of `atlas.json` (ADR 0003, amendment of 2026-11-19).

Prefixes for `sources[].resource` (ADR 0004 §3):

| prefix | form |
|---|---|
| `aws:` | `aws:<account-name>/<region>[:<api-call>]`. Collectors always write the call. No region: use `eu-west-3`. Never a 12-digit ID, never a personal profile name. |
| `gl:` | `gl:<project-path>[:<file>]`, the exact GitLab path |
| `gh:` | `gh:<owner>/<repo>[:<file>]`, the exact GitHub `full_name` (ADR 0004, amendment of 2026-12-08) |
| `ovh:` | `ovh:<api-call>` |
| `user:` | `user:<YYYY-MM-DD>`, a fact stated by an admin |
| `doc:` | `doc:<url-or-title>`, vendor or internal documentation |

- Give a source an `id` (short, lowercase, hyphens) when the body cites it (spec §5.1). `title` is optional.
- `stale_after` = newest `verified[].at` + the type's threshold (ADR 0004 §4, ADR 0008 §1, file `schemas/stale-thresholds.json`: 90 days for `deployment`, `alert`; 180 for `repo`, `service`, `cloud-account`, `hosting-site`; 365 for `tool`, `product`). Not later than that.
- `generated` is set by whatever wrote or substantially rewrote the file: a collector, a migration script or an agent. A person editing by hand does not set or change it. Neither does an agent that completes the hand-written fields and the body of an entity a collector created: it signs in `verified` (ADR 0004, amendment of 2026-12-28).

### 2.6 Hand-written versus collector-owned fields (ADR 0007 §4)

- A collector rewrites the fields it collects, appends to `verified`, and sets `stale_after` and `generated`. It never touches hand-written fields or the body.
- Collected fields are declared per type next to each collector (ADR 0007 §4): `collect/gitlab/fields.json`, `collect/github/fields.json`, `collect/aws/fields.json`, `collect/ovh/fields.json`. `collected` fields are rewritten at every run; `initial` fields are seeded when the collector creates the entity and are hand-written afterwards.
- Do not hand-fix a collected field on an entity carrying `generated` from a collector: the next run overwrites it. Fix the source or the collector, or record the problem under `# Open questions`.
- Everything else, and the whole body, is hand-written. Contributors without admin access edit only these, by merge request (AGENTS.md invariant 6).

### 2.7 Aliases and decommissioning

- `aliases` holds former IDs (bare), other names (`ExampleDash`), and migrated row IDs such as `INV-012` from an inventory (ADR 0002 §5, ADR 0003 §2). Aliases are publishable (ADR 0005 §4): no host name or IP.
- When an ID moves, add the old ID to `aliases` and rewrite links to it in the same change (ADR 0002 §5, ADR 0009 §5 lints broken links).
- To decommission: `status: deprecated`, `lifecycle: decommissioned` plus `decommissioned_on: YYYY-MM-DD` (ADR 0003 §2). Keep the file and its relations. Only an admin does this; a collector only reports the resource missing (ADR 0007 §5). Add a dated `# Observations` bullet with the reason [guide].

## 3. Body

The body holds what the frontmatter cannot: layout notes, known limits, low-level resources, open questions (ADR 0002 §8). Nothing validates it beyond links and forbidden content (ADR 0002, Consequences): this section is the only control.

### 3.1 Headings

Use only these headings, as `#` level-one headings in this order, and omit those with nothing to say [guide; `#` level as in spec §4.2]. Use `##` inside a section if needed. Do not repeat `title` as a heading.

| heading | what goes there |
|---|---|
| `# Layout` | How the thing is built and organised: components, internal names, data held, how parts connect, links to related entities. |
| `# Build and run` | `repo` only: entry points, build and test commands, what the CI does. |
| `# Resources` | Low-level resources that are not entities: IAM roles, buckets, ENIs, endpoints, account IDs found in code. On a `cloud-account`: account-level resources no deployment owns. On a `service` or a `tool`: the resources of a network link, or of a service spread over several regions, that belong to no single deployment (ADR 0003, amendment of 2026-11-14). |
| `# Restart` | `deployment` only: how it is restarted or redeployed (mechanism, pipeline, by name). Facts, not a runbook. |
| `# Known false signals` | Symptoms or alerts that look like failures but are not, and why. |
| `# Known limits` | Known limitations, gaps, workarounds, what the atlas deliberately does not record. |
| `# Observations` | Dated point-in-time facts, one per bullet starting `YYYY-MM-DD:`. Superseded bullets are deleted, not edited (Git keeps them). |
| `# Open questions` | One bullet per `unconfirmed` field, then other open questions. |

Which headings each type uses (ADR 0003 tasks name `deployment`'s resources, restart and known false signals; its amendment of 2026-11-14 adds `# Resources` to `cloud-account`, `service` and `tool`):

| type | Layout | Build and run | Resources | Restart | Known false signals | Known limits | Observations | Open questions |
|---|---|---|---|---|---|---|---|---|
| `product` | scope and boundaries | | | | | ✓ | ✓ | ✓ |
| `service` | ✓ (`network-link`: what it joins and how) | | ✓ | | | ✓ | ✓ | ✓ |
| `repo` | ✓ | ✓ | ✓ | | | ✓ | ✓ | ✓ |
| `tool` | ✓ | | ✓ | | | ✓ | ✓ | ✓ |
| `cloud-account` | ✓ | | ✓ | | | ✓ | ✓ | ✓ |
| `hosting-site` | ✓ | | ✓ | | | ✓ | ✓ | ✓ |
| `deployment` | ✓ | | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `alert` | what is measured, how it reaches its channels | | | | ✓ | ✓ | ✓ | ✓ |

Where migrated content lands: technical prose beyond the fields goes to the body of the entity; resources of an inventory row that are not entities (IAM roles, buckets, ENIs, endpoints) go to `# Resources`; an observed state (`running`, `standby`, `stopped`) goes to `# Observations`, dated; open questions travel to `# Open questions`.

### 3.2 Rules

- **Never the only place.** A value that a schema field can hold goes in that field, on the entity whose type has it (ADR 0002 §8). The body may explain it, never be its only record. Hosting of a tool belongs in its `deployment` (`region`, `runtime`, `account`, `datastores`), not in the tool body.
- **No reverse relations.** Do not list children (a tool's deployments, a product's services, a service's or tool's repositories). The child names its parent (`deployment.of`, `service.product`, `repo.part_of`); the reverse view is computed into `index/relations.jsonl` (ADR 0003 §5) [guide: same drift risk as storing both sides]. A body link to a child for reading (`# Layout`) is fine; it is never the record of the relation.
- **Facts with sources.** End each factual bullet with a footnote keyed to a `sources[].id`: `...[^gl-app]` and, once at the end, `[^gl-app]: <source title>` (spec §5.1). No `# Citations` or `# Sources` list (spec §13.1).
- **Write for an agent.** Bullets and tables, one fact per bullet, exact names in backticks, no narrative, no marketing, no repetition of the frontmatter. Diagrams, glossaries, use cases, screenshots and "who uses it" belong to the consumers that render the atlas for people [guide: no diagrams in bodies].
- **No volatile facts** (image versions, alarm states, certificate expiry, subscriber counts) except as a dated `# Observations` bullet (ADR 0003 §8).
- **No procedures.** Runbooks and escalation stay in the repositories that consume the atlas.

### 3.3 Never in a file (frontmatter or body)

- Secrets: credentials, passwords, tokens, keys, share keys in URLs, HashiCorp Vault links or URLs, the host name of the secrets store. Name a secret only (`secret_refs`; a bare Vault path is a name, §2.1) (ADR 0003 §9, ADR 0005 §7 and amendment of 2026-11-14).
- Local filesystem paths (ADR 0005 §8, ADR 0010 §1). Clone locations go in the git-ignored `local-repos.json`.
- Personal data: individual names, personal e-mails, phone numbers, AWS root e-mails (ADR 0005 §9).
- The body is private: it is never exported publicly (ADR 0005 §5). Account IDs, IPs and host names are allowed in it, but follow the [`AGENTS.md` identifier table](../AGENTS.md#content-and-safety-rules): never in `sources[].resource` or a publishable field. Refer to an account by linking its `cloud-account` entity rather than writing its number.

## 4. Links

| where | form | example |
|---|---|---|
| frontmatter relation | bare ID (ADR 0002 §6) | `of: tool/example-dashboard` (on a `deployment`); in a list field, one ID per item (`part_of:` then `  - tool/example-dashboard`, on a `repo`) |
| frontmatter relation to another atlas | `<atlas>:<id>` (ADR 0012, amendment of 2026-12-20) | `part_of:` then `  - second-atlas:product/example-suite`; only towards an atlas declared in `cites` of `atlas.json` whose zone may flow into this atlas's zone, else use a link layer |
| body, to an entity | bundle-absolute Markdown link to the `.md` file (ADR 0002 §6, spec §6.1) | `[example-dashboard](/repo/example-group/tools/example-dashboard.md)` |
| body, external | footnote to a `sources` entry, or a plain Markdown link to a URL | `[^vendor-doc]` |

- `repo/` IDs are nested: link the full path, `/repo/<group>/<subgroup>/<project>.md`. Link text: the project path or the entity `title` [guide].
- No wikilinks, no relative links (`./x.md`), no link to an alias [guide for the last three].
- `<atlas>:<id>` (the atlas name, for example `example-atlas:<id>`) is how consumer repos cite entities (ADR 0006; the bare `atlas:<id>` is refused). Do not use it inside the atlas: link `/type/slug.md`.
- **Target does not exist yet.** OKF tolerates broken links (spec §6.1); the atlas lint does not (ADR 0009 §5). Either create the target in the same change from the minimal skeleton (§5.2, with `owner: unknown` and `unconfirmed`), or name it in plain text without a link under `# Open questions`. Never link a guessed ID [guide].

## 5. Examples

### 5.1 Worked example: `atlas/tool/example-dashboard.md`

All facts come from the legacy sheet `docs/en/example-dashboard/index.html` (removed from this repository on 2026-11-15; the path is kept as the source). The linked `repo`, `tool/keycloak` and `cloud-account` entities are assumed to be created in the same change. The tool does not list its repositories: each of the two `repo` entities lists `tool/example-dashboard` in its `part_of` (relations are stored on the child side, ADR 0003 §5), and `index/relations.jsonl` gives the reverse view. The `human:` entry shows the shape only: a real one is added by the admin who checked; an agent writing this file would sign with its own actor. The entity is `status: draft` even with the `human:` entry, because three fields remain in `unconfirmed`; it becomes `stable` once they are confirmed and the list is empty.

```markdown
---
type: tool
title: Example Dashboard
description: Internal home page that gathers links to company tools as clickable tiles, with one board per team.
status: draft
lifecycle: active
owner: unknown
aliases:
  - ExampleDash
category: portals
origin: internal
hosting_model: internal
url: "https://dashboard.example.com"
auth: keycloak-sso
stack:
  - nextjs
  - react
  - typescript
  - tailwindcss
  - shadcn-ui
  - nextauth
  - prisma
  - dnd-kit
unconfirmed:
  - owner
  - lifecycle
  - category
verified:
  - by: "human:atlas-admin"
    at: 2026-11-13T10:00:00+01:00
sources:
  - id: sheet
    resource: "gl:example-group/example-docs:docs/en/example-dashboard/index.html"
    title: Legacy sheet for Example Dashboard (English)
stale_after: 2027-11-13T10:00:00+01:00
---

# Layout

- Internal name in the code is `ExampleDash`; users see "Example Dashboard".[^sheet]
- Users sign in through [Keycloak](/tool/keycloak.md) (OIDC); the board shown by default depends on the user's team.[^sheet]
- Data held: a catalogue of applications, boards, sections, tiles and groups; groups decide which teams see a board.[^sheet]
- Each board has its own address, which can be shared or bookmarked.[^sheet]
- Application code: [example-group/tools/example-dashboard](/repo/example-group/tools/example-dashboard.md). Infrastructure code: [example-group/infra/example-dashboard-config](/repo/example-group/infra/example-dashboard-config.md).[^sheet]

# Known limits

- Board content (tools, tiles, which teams see them) is managed inside Example Dashboard and changes without a code change. The atlas does not record it.[^sheet]

# Observations

- 2026-07-06: in service since this date, according to the deployment documentation cited by the sheet.[^sheet]

# Open questions

- `owner`: no business owner is stated in any source.[^sheet]
- `lifecycle`: the sheet shows it as in production but flags the official production status; it runs on the AWS account [example-ground-dev](/cloud-account/example-ground-dev.md), described as a development account shared with other services.[^sheet]
- `category`: `portals` is the legacy catalogue category; `schemas/vocab/` does not exist yet.

[^sheet]: Legacy sheet for Example Dashboard (English), generated 2026-10-29.
```

Not carried over, on purpose: who uses it, use cases, diagram, glossary, screenshots (the consumers that render the atlas for people); region, runtime, database, load balancer, DNS (the `deployment` entity); CI and image builds (the `repo` entities); latest-change dates (`repo.last_activity`, collected); framework versions (volatile, ADR 0003 §8).

### 5.2 Minimal skeleton

```markdown
---
type: <type>
title: <Display name>
description: <One sentence, no link, no host name.>
status: <draft | stable | deprecated>
lifecycle: <active | development | poc | legacy | decommissioned | unknown>
owner: unknown
# required fields of the type: ADR 0003 §3
unconfirmed:
  - owner
verified:
  - by: "human:<role>"
    at: <YYYY-MM-DDThh:mm:ss+hh:mm>
sources:
  - id: <short-key>
    resource: "<prefix>:<...>"
stale_after: <newest verified at + type threshold>
---

# Layout

- <fact>.[^<short-key>]

# Open questions

- `owner`: <why it is unknown>.[^<short-key>]

[^<short-key>]: <source title>
```

## 6. After writing (ADR 0009 §4)

Follow the write loop: the entity, then the entities it links to, then an `atlas/log.md` entry in the format of [`log-format.md`](log-format.md) (kind `Edit` for a hand-written change, one entry per merge or pull request), then the index rebuild: `atlas index` (`ci/build_index.py`), whose output is committed with the change ([`index/README.md`](../index/README.md)). Run `atlas validate` (`ci/validate.py`) and `atlas index --check`.

## 7. Pre-merge checklist

- [ ] Path, slug and ID follow ADR 0002 §4; any move adds the old ID to `aliases`.
- [ ] Only keys from ADR 0003 §2–3 and ADR 0004, in the §2.2 order; all required fields present.
- [ ] Enum values from ADR 0003 §4; no inline "to confirm" marker; every `unconfirmed` field has an `# Open questions` bullet.
- [ ] `verified` (newest first, at most three, allowed actors), `sources` with prefixes, `stale_after` within the threshold.
- [ ] No collector-owned field changed by hand; `generated` set only by a collector, script or agent; no `human:` actor written by an agent.
- [ ] Body: only §3.1 headings, in order; no value stated only in the body; no reverse relation.
- [ ] Every body fact has a footnote to a `sources[].id`.
- [ ] Links bundle-absolute, relations bare IDs (or `<atlas>:<id>` towards a cited atlas), every bare target exists.
- [ ] No secret, Vault link, local path or personal data; no account ID, IP or host name in a publishable field or `sources`.
- [ ] Linked entities updated, log entry written (`log-format.md`), index rebuilt with `atlas index` and committed.
