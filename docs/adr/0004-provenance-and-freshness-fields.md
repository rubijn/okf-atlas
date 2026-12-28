# ADR 0004: Provenance and freshness fields

- Status: Accepted
- Date: 2026-11-12

## Context

Every entity must say when it was last checked and where its facts come from. A first design used two house fields: `last_verified` (date of the last check) and `source` (the command or file behind the information).

OKF v0.2 already defines equivalents (§5 and §7 of the specification):

- `verified`: a list of `{ by, at }` entries;
- `sources[]`: entries with a required `resource`, and optional `id`, `title`, `author`, `last_modified`;
- `stale_after`: an absolute instant; a concept is stale when `now >= stale_after`;
- `generated: { by, at }`;
- actors written as `<producer>/<version>`, `human:<id>` or `process:<id>`;
- timestamps in ISO 8601 with an explicit UTC offset.

Earlier inventories dated each file, not each fact, and marked unknown values inline with markers such as `[TO CONFIRM]`. Notes read the activity date of a repository from a local clone, without a fetch, and had no verification date.

## Decision

The requirement is expressed with the native OKF v0.2 fields. The first three are **required on every entity**:

| field | type | required | description |
|---|---|---|---|
| `verified` | list of `{by, at}` | yes | at least one entry; the most recent `at` is the verification date |
| `sources` | list of `{resource, …}` | yes | at least one entry; where each fact comes from |
| `stale_after` | timestamp | yes | when the entity must be re-verified |
| `generated` | `{by, at}` | no | set when a collector, a script or an agent wrote the file (amendment of 2026-11-13) |

Rules:

1. **`verified[].by`** names an actor. Roles and teams only; no personal name or e-mail. The allowed actor forms are those of the amendment of 2026-11-13 ("Actors"), which replaces the two forms first written here (`human:<role>` and `process:collect-<collector>`).
2. **`verified`** keeps the last three entries, newest first. Older history is in Git.
3. **`sources[].resource`** uses a prefix:
   - `aws:<account-name>/<region>:<api-call>`: never a 12-digit account ID, never a per-person profile name (the API call is optional in one case, amendment of 2026-11-13, "Sources of migrated entities");
   - `gl:<project-path>[:<file>]`: a GitLab project path;
   - `ovh:<api-call>`;
   - `user:<date>` for a fact stated by an admin;
   - `doc:<url-or-title>` for vendor or internal documentation.
4. **`stale_after`** is written by whoever verifies: `verified[0].at` plus the threshold of the entity's type (ADR 0008). The validator checks that it is not later than that, and that it is later than `verified[0].at`.
5. **Unconfirmed values** are listed by field name in `unconfirmed`. A required field whose value is unknown is filled with the schema's explicit unknown value where one exists (`owner: unknown`) and listed there. Inline markers such as `[TO CONFIRM]` are not used in the frontmatter.
6. **`last_activity`** on a `repo` is read from the forge API, not from a local clone.

Example:

```yaml
verified:
  - by: "process:collect-gitlab"
    at: 2026-11-12T10:00:00+01:00
sources:
  - resource: "gl:example-group/tools/fleetboard"
stale_after: 2027-05-11T10:00:00+01:00
```

## Rejected options

- **House fields `last_verified` and `source`.** Lighter to write and to validate. Set aside because OKF already standardises the same information, records who verified, and tells human checks from machine checks.
- **House fields in the files, OKF fields added at export.** Keeps the files light, but adds a conversion rule to maintain and makes the source files non-conformant.
- **A verification date per file or per collection run.** It hides the entities that a run skipped.
- **Staleness computed only in CI, without `stale_after`.** The field makes the deadline readable by any agent or OKF consumer that does not know the thresholds.

## Consequences

- The frontmatter is more verbose than with two scalar fields.
- A change of threshold does not move existing `stale_after` values until the next verification, unless a one-off rewrite is run.
- Hand-written entities need someone to add a `verified` entry; the stale job (ADR 0008) is what prompts it.
- `sources` never exposes operator profile names, which differ per workstation.

## Amendments

### 2026-11-13 — Actors

Rule 1 named two actor forms, no list of roles, and nothing for AI agents or migration scripts, which write many entities. This replaces rule 1 and the description of `generated`.

1. **Four actor forms** are allowed in `verified[].by` and `generated.by`:
   - `human:<role>`: a person checked the facts. The role is a code of the closed list in the atlas's `schemas/vocab/roles.json` (for example `atlas-admin`, `on-call`, `tool-owner`). No personal name or e-mail.
   - `process:collect-<collector>`: a collector run.
   - `process:migrate-<source>`: a migration script that converted an older source into entities.
   - `<agent>/<model>`: an AI agent (OKF v0.2 §7 `<producer>/<version>`), for example `claude-code/<model>`.
2. **An agent or a script never writes a `human:` actor.** OKF consumers derive trust from that prefix. Only the person who checked adds a `human:` entry, or asks for it explicitly in the merge request.
3. **`generated`** is set by whatever wrote or substantially rewrote the file: a collector, a migration script or an agent. A person editing by hand does not set it, and `generated.by` is never a `human:` actor.
4. **`status` follows the newest verification** (ADR 0003, amendment of the same date): an entity whose `verified` holds no `human:` and no `process:collect-` entry is `status: draft`. It becomes `stable` when a person or a collector verifies it.

### 2026-11-13 — Sources of migrated entities

Raised while mapping the source prefixes of an older inventory to the prefixes of rule 3.

1. **Second-hand sources are dropped.** A citation that points to a document being dissolved into the atlas (older notes, older sheets) is not carried over as a source. A field that no remaining source supports is listed in `unconfirmed`.
2. **The API call is optional in `aws:` sources**: `aws:<account-name>/<region>[:<api-call>]`. Collectors always write it. A migrated entity whose source did not record the call may omit it until its first collection.
3. **AWS facts without a region use the default region** of the atlas, `defaults.aws_region` in `atlas.json`. This covers organisation-level and global-service calls.

### 2026-12-08 — Source prefix `gh:`

Rule 3 gains the prefix `gh:<owner>/<repo>[:<file>]`: a read of the GitHub API, the exact `full_name` of the repository, as `gl:` is the exact GitLab path. The GitHub collector writes it (ADR 0007, amendment of 2026-12-08); `common.schema.json` accepts it.

### 2026-12-28 — `generated` when an agent completes an entity

Item 3 of "Actors" says that an agent that substantially rewrites a file sets `generated`. It did not say whether filling the hand-written part of a collected entity is such a rewrite.

It is not. An agent that completes the hand-written fields and the body of an entity a collector created leaves `generated` as it is: the field keeps naming the collector, which tells a reader that the collected fields are overwritten at the next run (ADR 0007 §4). The agent's work shows in `verified`, under its own actor. An agent that writes a new file, or rewrites one that no collector owns, still sets `generated`.
