# ADR 0002: OKF v0.2 bundle: layout, IDs and links

- Status: Accepted
- Date: 2026-11-12

## Context

The atlas format is fixed: one Markdown file per entity, metadata in the frontmatter following the Open Knowledge Format (OKF), organised on the llm-wiki pattern (links between files, an index kept by an agent).

Facts about OKF that shape this decision:

- The canonical specification (`SPEC.md` in `GoogleCloudPlatform/open-knowledge-format`) is at **v0.2**, with two breaking changes since v0.1.
- OKF requires only `type` in the frontmatter. Extra keys are allowed.
- The concept ID is the file path minus `.md`. A rename therefore changes the ID, and OKF defines no alias or redirect rule.
- `index.md` and `log.md` are reserved file names at any level. The root `index.md` declares `okf_version`.
- Links are standard Markdown links; the bundle-absolute form (`/path/x.md`) is recommended.

Consumer repositories cite entities by ID (ADR 0006), so IDs must be stable.

## Decision

1. **Bundle root.** `atlas/` is the OKF bundle. It targets OKF **v0.2**; the root `atlas/index.md` declares `okf_version: "0.2"`.
2. **Language.** The atlas is in English only. There is one copy of each entity.
3. **Layout.** One folder per entity type, named after the type: `atlas/product/`, `service/`, `repo/`, `tool/`, `cloud-account/`, `hosting-site/`, `deployment/`, `alert/`. An entity's `type` is the folder it sits in.
4. **Identity.** The ID is the path under `atlas/` without `.md`, for example `tool/example-tracker`. Slug rules:
   - lowercase letters, digits and hyphens only;
   - `repo/` mirrors the forge namespace: `repo/<group>/<subgroup>/<project>`, two or more segments after `repo/`;
   - `cloud-account/<account-name>`;
   - `deployment/<service-or-tool>-<environment>[-<qualifier>]` (amendment of 2026-11-14);
   - other types: `<type>/<short-name>`.

   IDs travel in the public export: an ID never holds a 12-digit number or an IP address, and a collector never builds a slug from a host name (ADR 0005).
5. **Stability.** A slug never changes for cosmetic reasons. When a file must move (a forge project is transferred, a tool is renamed), the old ID is added to `aliases` in the same change. A removed entity keeps its file with `lifecycle: decommissioned`; IDs are never reused.
6. **Links.** Body links are Markdown links in bundle-absolute form: `[Example Tracker](/tool/example-tracker.md)`. Wikilinks (`[[...]]`) are not used. Frontmatter relations hold bare IDs (`tool/example-tracker`), not links.
7. **Index and log.** The root `atlas/index.md` and one `index.md` per type folder that holds entities are generated in OKF format (`* [Title](url) - description`) (ADR 0009). `atlas/log.md` records each collection or migration run, newest first, under `## YYYY-MM-DD` headings (format in `schemas/log-format.md`).
8. **Body.** The body is free Markdown for what the frontmatter cannot hold: layout notes, known limits, low-level resources, open questions. It is never the only place a schema field's value is stated.

## Consequences

- A forge project transfer moves a file. The collector matches on the natural key of the repository (ADR 0003, amendment of 2026-12-08 below), not on the path, and writes the alias.
- Agents and consumers resolve names through `index/names.json`, which includes aliases (ADR 0009).
- OKF is still moving. A v0.3 may require a migration; the root `okf_version` and the schemas make the gap visible.
- The body is not validated beyond links and forbidden content, so its quality depends on the writing guide (`schemas/entity-writing-guide.md`).
- No other `.md` file may sit in the bundle: any `.md` under `atlas/` other than `index.md` and `log.md` is read as an entity.

## Rejected options

- **OKF v0.1.** `timestamp` was replaced by `generated` in v0.2, and the lifecycle fields the atlas needs (`verified`, `stale_after`) only exist in v0.2.
- **A separate `id` field independent of the path.** It would survive renames, but it duplicates what OKF already defines and lets the field and the path disagree. `aliases` covers renames.
- **Wikilinks.** OKF specifies Markdown links, and wikilinks resolve by note name, which breaks as soon as two types share a name.
- **Flat `repo/` folder.** Hundreds of files in one folder, and project names collide across forge groups.
- **Bilingual atlas.** The readers are agents; translation doubles the maintenance and makes the copies drift.

## Amendments

### 2026-11-13 — Forge paths that are not valid slugs

Rule 4 asks `repo/` to mirror the forge namespace and also limits slugs to lowercase letters, digits and hyphens, but forge paths may hold capitals, `_` and `.`. Each segment of the forge path is converted: lowercased, then every `_` and `.` replaced by `-` (`Example_Group/My.Project` gives `repo/example-group/my-project`). Doubled, leading or trailing hyphens that the conversion produces are valid. The exact forge path stays in `resource`, and the collector matches on the project's natural key, so nothing is lost. Two projects that convert to the same slug are an error the collector reports; an admin picks the slugs by hand.

### 2026-11-14 — Qualifier of a deployment ID

Several deployments may share service, environment and region, and differ only by the account or by the namespace.

The slug of a deployment is `deployment/<service-or-tool>-<environment>[-<qualifier>]`. The qualifier is the first of these that tells the deployments apart: the region, the site, a short suffix of the account name (`fleetboard-prod-ground` for an account `example-ground-prod`), the namespace. No qualifier when the environment is enough. The caller gives the qualifier explicitly; it is never derived.

### 2026-12-08 — Natural key of a repository: `forge` + `forge_id` (ADR 0011)

The collector matches a `repo` entity on (`forge`, `forge_id`): `forge` is a key of the `forges` table of `atlas.json` (ADR 0001, decision 7), `forge_id` the numeric project ID on that forge. The slug rule of rule 4 and of the amendment of 2026-11-13 applies to the namespace of every forge. It holds for the export format 2.0, the only one the engine writes.

### 2026-12-28 — Hand-written changes in the log

Rule 7 logs collection and migration runs only, while ADR 0009 §4 and the writing guide ask everyone who writes an entity to append to `atlas/log.md`. A hand-written change had no kind to use.

`atlas/log.md` gains a third kind, `Edit`: a change made by hand by a person or an AI agent. One entry per merge or pull request, with the actor `human:<role>` or `<agent>/<model>`, and neither `collector` nor `source`. The format is in `schemas/log-format.md`; `atlas validate` checks it. An engine older than 0.3.2 refuses the kind.
