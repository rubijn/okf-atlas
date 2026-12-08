# ADR 0011: Forge key, citation prefix per atlas and export format 2.0

- Status: Accepted
- Date: 2026-12-08

## Context

The engine serves more than one atlas. Three parts of the first contract stop working once two atlases exist:

- **The natural key of `repo` was tied to one forge.** A single `gitlab_id` field, required and unique, was the key collectors matched on (ADR 0007 decision 3) and the way a moved file was found (ADR 0002). The host was implied. An atlas that covers two forges (two GitLab hosts, or GitLab and GitHub) has no such single host, and a GitHub repository has no `gitlab_id`.
- **The citation prefix `atlas:` names no atlas** (ADR 0006). A reader of several atlases, such as a notes vault, cannot tell `atlas:tool/x` of one atlas from the other.
- **The export said which format, not which atlas.** The format id carried the name of one atlas, and an archive did not say which atlas built it.

A compatibility layer (both keys, both prefixes, both format ids) would live for ever in a public engine. Breaking once, before the engine's first release, costs one coordinated move per atlas.

## Decision

1. **One MAJOR version, with no compatibility code.** Every breaking change of this ADR ships together, in the same export version. The engine reads and writes contract 2 and export format 2.0 only. An atlas still on the 1.x contract keeps it until its first 2.0 export is published.

2. **Natural key of `repo`: `forge` + `forge_id`.**
   - A `repo` carries `forge`, a key of the `forges` table of `atlas.json`, and `forge_id`, the numeric project ID on that forge. Both are required and collected (refreshed at every run). `forge_id` is not publishable; `forge` is publishable (it names a configuration key, not a host).
   - The pair (`forge`, `forge_id`) is unique across the bundle (rule `natural-key-unique`, with `resource` unique on its own) and is the natural key of ADR 0007 decision 3.
   - The forge host stays in `atlas.json`, never in the entity. `resource` keeps the exact project path.
   - Moving a 1.x atlas: every `repo` gets `forge: <key>` and `forge_id: <former gitlab_id>`. IDs and slugs do not change (ADR 0002 rule 4 applies to the namespace of every forge).

3. **Citation prefix per atlas.**
   - A citation is `<citation_prefix>:<id>`, the `citation_prefix` of `atlas.json`, for example `example-atlas:tool/example-tracker`.
   - A bare `atlas:` is refused: by the validator (body links, rule `link-atlas-citation`), by the drift check of each consumer, and by any reader of several atlases.

4. **Export format 2.0.**
   - `format: okf-atlas-export`, `format_version: 2.0`.
   - A key `atlas` (the `name` of `atlas.json`) in `manifest.json`, in the version descriptor `export.json` and in `latest.json`.
   - The consumer contract becomes version 2: a consumer checks `format`, the MAJOR 2, and that `atlas` equals the atlas it pinned in `atlas.lock` (lock key `atlas`).
   - `content_hash` keeps its definition. Every `repo` hash of the private export changes because its fields change, and of the public export because `forge` is new there. `schemas_digest` changes; consumers compare it for equality only.

5. **Moving an atlas and its consumers.** The atlas publishes its first 2.0 export from one merge request that holds every change of this ADR. Its consumers then move once each (`bump --rebaseline`, amendment item 3). A consumer pipeline that still expects format 1 fails between the two steps; this is expected and short. No other change to `atlas/` or `schemas/` is merged until every consumer is green again.

6. **Proof that nothing was lost.** A one-off comparison of the last 1.x export with the first 2.0 export, entity by entity, private and public, is attached to the atlas merge request. The only differences allowed are `gitlab_id` → `forge`/`forge_id`, the citation prefix, the format id and the `atlas` key. On the strength of that report, consumers re-baseline their `atlas.lock` on 2.0 without an entity-by-entity review; each consumer merge request links it.

7. **A reader of several atlases.** A notes vault that reads several atlases reads local clones of each, read-only, with the retrieval protocol of ADR 0009 (`index/names.json`, `atlas/<type>/index.md`, `atlas/<id>.md`) applied to each root. The citation prefix selects the atlas; an unknown prefix or a bare `atlas:` is reported, never guessed. A note holds a citation and the entity's title, nothing else from an atlas: no body, no non-publishable field, no export archive, no `index/` file, no local path.

## Consequences

- Every `repo` entity, every citation and every consumer of an atlas changes once.
- Forge collectors write `forge` and `forge_id`; a GitHub collector uses the same key as the GitLab collector.
- `schemas/export-format.md` and `schemas/consumer-contract.md` are at format 2.0 and contract 2.
- The engine needs `atlas.json` for `forges`, `name` and `citation_prefix`.
- Effect on earlier ADRs: ADR 0002 (a moved `repo` is matched on `forge` + `forge_id`), ADR 0003 (`forge` and `forge_id` are required fields of `repo`), ADR 0006 (citations are `<citation_prefix>:<id>`, the export format is `okf-atlas-export` 2.0), ADR 0007 (natural key of `repo`, amendment of 2026-12-08).

## Rejected options

- **Keep `gitlab_id` and add `github_id`.** One optional key per forge, a uniqueness rule per field, and nothing that says which host an ID belongs to. An atlas on two GitLab hosts would collide.
- **Put the host in the entity.** The host is configuration; it would change every entity when an instance moves, and it is an infrastructure name the public export avoids.
- **Keep `atlas:` for one atlas and add a prefix for the others.** The bare prefix stays ambiguous for a reader of several atlases.
- **A compatibility period (both keys, both prefixes, format 1 and 2).** The compatibility code would be carried into a public engine for nothing.

## Amendments

### 2026-12-08 — Choices made while building contract 2

1. (Not kept: it concerned a tool of the organisation.)
2. **The citation prefix is the atlas name.** Consumers read the `atlas` key of the export, not `atlas.json`, so `citation_prefix` must equal `name`; the configuration loader refuses any other value.
3. **Lock layout 2.** `atlas.lock` gains the key `atlas` and `lock_format: 2`. A consumer moves once with `bump --rebaseline <version>` (consumer contract 2, section 2): it rewrites every citation record from the 2.0 export without a review item, only in a merge request that links the comparison report of decision 6.
4. **The entity rewrite is a migration.** Its `atlas/log.md` entry names a migration source declared in `migration_sources` of `atlas.json`, with the actor `process:migrate-<source>`.
5. **The GitLab collector writes `forge`** with the key of the `forges` table it reads (`gitlab`), and only considers entities of that forge (match, not-seen report, excluded projects). Its exclusion table (`collect/gitlab/exclude.json` in the atlas repository) keeps `gitlab_id` keys: it is a table of GitLab project IDs.
