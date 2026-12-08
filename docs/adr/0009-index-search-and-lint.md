# ADR 0009: Index, search and lint

- Status: Accepted
- Date: 2026-11-12

## Context

The storage format is fixed (ADR 0002). What remains is the tooling around it: how the index is built, how agents find an entity, how content enters, and how it is kept clean.

Several "second brain" and LLM-memory projects were compared on index, search, ingestion and update. They range from the llm-wiki pattern (an `index.md` and a `log.md` kept next to Markdown pages, no runtime) to services with a database, embeddings or a sync server. The llm-wiki pattern keeps Markdown as the only source of truth and needs nothing to install, but a single hand-kept index holds only up to a few hundred pages, and an atlas is at that scale from the start.

## Decision

None of the reviewed projects is adopted as a runtime. The atlas uses the llm-wiki pattern with plain files and scripts.

1. **Index.** A script in Python standard library (`atlas index`, `okf_atlas/ci/build_index.py`) generates:
   - `atlas/index.md` and one `index.md` per type folder, in OKF format;
   - `index/catalog.jsonl`: one line per entity with its frontmatter and outgoing relations;
   - `index/names.json`: title, slug, aliases and, for a `repo`, its project path on the forge → ID;
   - `index/relations.jsonl`: reverse relations (what deploys a service, what watches a deployment, what a repo is part of).

   The index is committed. The collecting agent or admin runs the script before opening a merge request; the CI fails if the committed index differs from a fresh build. Index files are never edited by hand. The build is deterministic: the same inputs give byte-identical files.
2. **Search.** An agent reads the type index, then the entity file, and filters on frontmatter through `index/catalog.jsonl`. No server, database or embedding is required.
3. **Optional local search layer.** If index-then-file proves insufficient, a local full-text index may be added. It is rebuilt from the Markdown, never committed, and never a source of truth.
4. **Ingestion.** Collectors and agents write entity files following the llm-wiki loop: write or update the entity, update the entities it links to, append to `atlas/log.md`, rebuild the index. Ingestion from forges and cloud providers is the job of `collect/` (ADR 0007).
5. **Lint.** The validator (`atlas validate`, `okf_atlas/ci/validate.py`) checks, without any infrastructure access:
   - schema conformance per type;
   - broken links and relations pointing to unknown IDs;
   - orphans (entities nothing points to, where the type expects a parent);
   - duplicate natural keys (`resource`, `forge` + `forge_id`, `account_id`, the deployment key);
   - alias collisions;
   - entities with `owner: unknown` or a non-empty `unconfirmed`, as warnings.
6. **Re-verification.** An admin or agent with access re-checks facts against the live system, adds to `verified`, and proposes changes in a merge request.

## Consequences

- No runtime to install or operate; any agent with a clone can use the atlas.
- Search quality depends on good `title`, `description` and `tags`; there is no semantic search unless the optional layer is added.
- Committing the index adds generated diffs to merge requests.
- `index/` holds the full frontmatter: it is private, like `atlas/` (ADR 0005). The `index.md` files use only publishable fields.

## Rejected options

- **A database or vector store as the primary store.** It breaks "Markdown is the only source of truth" when pages exist only in the database, and it needs a runtime and embeddings.
- **A memory server that owns its data directory.** The atlas changes through merge requests, not through a server.
- **An index generated only in CI and not committed.** Agents reading the repository would have no index without downloading an artefact.
- **An index edited by the agent by hand.** It drifts and does not scale to several hundred entities.

## Amendments

### 2026-11-13 — Orphans, coverage warning, output cap

Decision 5 named orphans without defining them.

1. **Orphans are warnings**, declared per type in the schemas' `x-rules` (`orphan-no-parent`, `orphan-no-child`):
   - a `repo` with no `part_of` (archived repositories are exempt);
   - a `product` no service or repository points to;
   - a `service` or a `tool` no deployment runs (`network-link` services and `saas` tools are exempt);
   - a `cloud-account` or a `hosting-site` no deployment or network link points to.

   Decommissioned entities are exempt. A `deployment` and an `alert` cannot be orphans: their parent is a required field.
2. **A production deployment no alert watches is a warning** (`prod-deployment-unwatched`). An alert on the service or tool the deployment runs counts; a decommissioned alert does not.
3. **Repeated warnings are capped in the text output** (ten per rule by default, with the total per rule always printed). Errors are never capped; the JSON output lists everything.
4. **Index freshness is checked by `atlas index --check`**, in its own CI job, not by the validator.
5. **The per-type index of `repo`** is one file with a section per forge namespace; no `index.md` is generated in sub-folders.
