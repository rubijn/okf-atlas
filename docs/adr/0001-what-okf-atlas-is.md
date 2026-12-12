# ADR 0001: What okf-atlas is

- Status: Accepted
- Date: 2026-12-08

## Context

An organisation's technical estate (tools, repositories, cloud accounts, deployments, hosting sites, the products and services they belong to, the alerts that watch them) often lives in several inventories at once: site pages, inventory tables, personal notes. Each is collected by a different process, with its own identifiers, and each cites the others as a second-hand source. Facts go stale and the same component gets several names.

The estate covers several hundred components. Collecting it needs broad admin access (cloud, forge, hosting provider), and it must stay current when a component changes.

The tooling that builds such an atlas (validator, secret scan, index, exports, collectors, stale detection) was first written inside one atlas repository. It found the repository root from its own location, and it held values of that one atlas in its code and in the shared schemas: default owner and region, forge host, log sources, enum values. A second atlas could not reuse it without a copy, and a copy drifts on the first fix.

## Decision

1. **What an atlas is.** An atlas is a knowledge base of Markdown entity files, in the Open Knowledge Format (OKF, ADR 0002), read first by AI agents. It covers:
   - internal and external tools;
   - source repositories on one or more forges;
   - cloud accounts and deployments;
   - on-premise hosting sites;
   - the products and services these belong to, and the alerts that watch them.

   An atlas is not a website. Deliverables for humans (a catalogue site, on-call guides) live in separate consumer repositories, fed by the atlas exports (ADR 0005, ADR 0006).

2. **Role of each folder of an atlas repository.**
   - `atlas/`: the entity files, the **only source of truth**. A fact that is not in `atlas/` is not in the atlas.
   - `schemas/`: **contract**. It defines what an entity may contain. Adding a type, a field or an enum value needs a decision record or a schema change reviewed in a merge request (ADR 0003).
   - `index/` and `exports/`: **derived**. The engine generates them; nobody edits them by hand. `index/` is committed (ADR 0009); `exports/` is not.
   - Tooling: the engine (decision 3) and the atlas's collector tables. Collectors run on an admin's workstation, never in CI; the CI has no read access to the infrastructure (ADR 0007).

   The atlas cannot be produced without admin access. Contributors without it edit only hand-written fields and the body, through merge requests. Collector output is also a merge request (ADR 0007).

3. **One public engine, pinned by each atlas.** `okf-atlas` is a separate, public repository. Each atlas is its own repository and pins an engine tag: `pip install git+https://github.com/<owner>/okf-atlas@vX.Y.Z`. There is no package index. An engine change reaches an atlas only when that atlas bumps its pin, in a merge request where its CI proves it. The first release, `v1.0`, reads and writes the export format 2.0 only (ADR 0011).

4. **What the engine holds.**
   - One Python package with one command, `atlas`: `validate`, `scan`, `index [--check]`, `exports`, `value-guard`, `stale`, `next-version`, `collect <source>`.
   - The collector library and the collectors (GitLab, AWS, OVH), each with its `fields.json` (the fields it collects).
   - The **shared contract**: `common.schema.json` and the eight type schemas, `export-format.md`, `consumer-contract.md`, the entity writing guide, the log format and fictional examples. Every atlas has the same types, OKF profile, ID grammar and `content_hash`.
   - The tests, on a fictional atlas.
   - These decision records, for the generic rules.

5. **What each atlas holds.**
   - `atlas/` (with `atlas/index.md` and `atlas/log.md`), `index/`, its own decision records and agent instructions.
   - `atlas.json`, its configuration (decision 7).
   - `schemas/overlay.json` (decision 8), `schemas/vocab/`, `schemas/stale-thresholds.json`.
   - Its collector tables in `collect/<collector>/`: exclusions, neutral names, kinds by group.
   - Its CI file, its export infrastructure if it publishes exports, and its git-ignored `local-repos.json` (ADR 0010).

6. **Finding the atlas root.** The atlas root is the folder that holds `atlas.json`. The engine takes it from `--root DIR`; else from `$OKF_ATLAS_ROOT`; else from the working directory or the first of its parents that holds `atlas.json`. The engine never assumes that it sits inside the atlas it works on. No root found is an error.

7. **`atlas.json`.** One file at the atlas root holds every value that differs from one atlas to another. The engine reads it instead of constants in its code. Its keys:
   - `atlas_config`: the format version, `1`.
   - `name`: the atlas name, also the `atlas` key of its exports.
   - `citation_prefix`: the prefix consumers cite entities with (`<prefix>:<id>`); equal to `name` (ADR 0011).
   - `forges`: a table of forges, by key. Each entry gives `type` (`gitlab`), `host`, and `personal_namespaces` (`skip`: projects in a personal namespace are never collected). A `repo` entity's `forge` field is a key of this table (ADR 0011).
   - `defaults`: `owner` (the default owning team, ADR 0003), `owner_source` (the `sources` entry written with it) and `aws_region` (the region of an `aws:` source that names none, ADR 0004).
   - `collectors` and `migration_sources`: the values of `collector` and `source` accepted in `atlas/log.md`.
   - `stale.label`: the issue label of the stale job (ADR 0008).
   - `review.second_admin`: the review policy of collector output for this atlas (ADR 0007).

   The check is strict: a missing or unknown key, or a value of the wrong shape, stops every command. A change to `atlas.json` is a merge request like any contract change.

8. **Schema overlay.** The base schemas hold no value specific to one atlas. An atlas adds its own enum values in `schemas/overlay.json`:

   ```json
   {"overlay": 1, "enum": {"<type>.<field>": ["<value>", "..."]}}
   ```

   `<type>` is a type schema or `common`; `<field>` is a top-level property with an `enum`. Every reader of the schemas (the validator, the collectors, the exports) merges the overlay in. An added value goes before `unknown` when the base enum has it, else at the end. A value already in the base enum, an unknown type or field, or a field without an enum is an error. No overlay file means no added value. `schemas_digest` in the export manifest covers the overlay (ADR 0006).

9. **No organisation literal in the engine.** The engine is public; the atlases that use it are not. No organisation name, host, group, project path, account name or atlas-specific enum value is written in the engine. Examples and test fixtures are fictional. Three guards keep them out, and none of them stores the forbidden values in the engine repository:
   1. the engine CI scans every tracked file and the author and committer identities of the history with a list held in the `COMPANY_LITERALS` CI secret (one value per line); its report gives positions, never values, and it fails when the secret is empty;
   2. a pre-push hook runs the same scan with a list kept on the maintainer's workstation;
   3. before an atlas pins a new engine tag, its own secret scan runs on that snapshot of the engine.

10. **Python standard library only, MIT licence.** The engine has no third-party dependency (ADR 0009) and needs Python 3.10 or later. It is published under the MIT licence.

## Consequences

- Two kinds of repositories to keep in step: the engine, and each atlas. An atlas sees an engine fix only after it bumps its pin.
- A value that passes the three guards of decision 9 is published for good.
- An atlas CI must be able to install the engine from its tag, or run on an image that already holds it.
- The engine decision records hold the generic rules. An atlas's own decision records hold only what is specific to it and point here for the rest.

## Rejected options

- **One atlas is also the engine, and the others install from it.** Every other atlas then clones a private bundle and its history, and needs read access to it.
- **One repository with several bundles.** Every script assumes one bundle, and the entities of one atlas become readable by the admins of the other.
- **A copy of the tooling in each atlas.** The copies drift on the first fix.
- **A private engine.** The CI of every atlas then needs a credential to another organisation.

## Amendments

### 2026-12-08 — Forges of type `github`

Decision 7 gains a second forge type. A `forges` entry of `type: github` also takes `owners`, the user and organisation logins whose repositories are read (required, at least one), and `include_private` (optional, default `false`, ADR 0005). `personal_namespaces` accepts `collect` as well as `skip` (ADR 0005); the GitLab collector supports `skip` only, and a GitLab entry with `collect` is refused.

### 2026-12-12 — Groups and users of a forge of type `gitlab`

A `forges` entry of `type: gitlab` takes two optional lists: `groups`, the groups to read by full path, each with its subgroups, and `users`, the usernames whose own projects are read. With neither, the collector reads every project its account sees on the host, which suits an instance that belongs to the organisation. With either, it reads only those, which a shared host such as a public GitLab needs. `personal_namespaces` is `collect` exactly when `users` is not empty (ADR 0005, amendment of 2026-12-08): the sentence of the amendment above that refuses `collect` on a GitLab entry no longer holds.

### 2026-12-08 — The Claude plugin `atlas`

Decision 4 gains the Claude Code plugin `atlas`, in `plugins/atlas/` of the engine repository and versioned with it. It holds one copy of each agent skill that works on an atlas: `/atlas:repos` (the clone map of ADR 0010), the agent `repo-to-atlas` and `/atlas:repo-onboard`. Each finds its atlas as decision 6 says, or through the linked repositories of the nearest `context.json`, and reads its values from `atlas.json`. The engine repository is also a plugin marketplace (`.claude-plugin/marketplace.json`); an organisation's marketplace may list the plugin from it.

