# Consumer contract

What a repository must implement to consume an atlas export (ADR 0006 decision 5). You do not need to open the atlas repository: this file and the export are enough. Export fields are defined in [`export-format.md`](export-format.md) (`EF`, with section numbers). "ADR" refers to the atlas ADRs.

Words: MUST and MUST NOT are requirements. **Contract decision** marks a rule that neither the ADRs nor `EF` settle; changing one needs a new version of this document.

This contract version: **2** (ADR 0011, 2026-12-08). It covers `format_version` MAJOR **2** of the export. Changes from version 1: the format id is `okf-atlas-export`; every descriptor and manifest names its atlas in `atlas`, and the lock pins it (`lock_format` 2); a citation is written `<atlas>:<id>`, the name of the atlas as prefix, and the bare `atlas:` of version 1 is malformed; `repo` entities carry `forge` and `forge_id` instead of `gitlab_id`, so every `repo` hash changed once. A consumer of version 1 moves by rewriting its citations, then re-baselining its lock on a 2.x export (section 2, `bump --rebaseline`).

## 1. Fetching

Inputs: `ATLAS_EXPORT_PREFIX` (`private` or `public`), `ATLAS_EXPORT_VERSION`, `ATLAS_EXPORT_SOURCE_URL` (ADR 0006 §4, `docs/ci-fragment.md`). `ATLAS_EXPORT_SOURCE_URL` is a link to the atlas pipeline; use it only in reports.

1. **Choose the version.**
   - Triggered by the atlas: `ATLAS_EXPORT_VERSION`. `ATLAS_EXPORT_PREFIX` MUST equal the `export` of your lock, else exit 2 (**contract decision**: a repo reads one export only, section 6).
   - Run on its own: the `version` of `atlas.lock`. Never read `latest.json` in a build; it is read only by an explicit `bump` (section 2).
2. **Read the version's descriptor `<prefix>/<version>/export.json`** (EF §1). It is immutable and has the same keys as `latest.json`. A missing descriptor is exit 2 with the message "version not available": every published version is kept (section 7), so the version was never published. Refuse, keeping the pinned version, and exit 2 if `format` is not `okf-atlas-export`, its `format_version` MAJOR is not 2 (EF §8), or `atlas`, `export` and `version` differ from the expected ones (`atlas` is the lock's). Ignore unknown keys. Never read `latest.json` here.
3. **Find the expected checksum.** It is the descriptor's `archive_sha256`. When the version is the one pinned in the lock, the lock's `archive_sha256` MUST equal it, else exit 2 ("archive replaced since the bump"): the lock, in Git, is a second record that does not depend on the bucket.
4. **Download** `<prefix>/<archive>` (the descriptor's `archive`, relative to the prefix). A missing object is exit 2 ("version not available").
5. **Verify** the SHA-256 of the file equals the expected `archive_sha256`; else exit 2. Never extract before.
6. **Extract** into a temporary folder, refusing absolute paths, `..`, links and non-regular members. Check `manifest.json`: `format` = `okf-atlas-export`, `format_version` MAJOR = 2, `atlas`, `export` and `version` equal the expected values (EF §2). Then replace the generated folder wholesale (delete files that are not in the new archive).
7. **Generated folder.** Default path `atlas-export/` (**contract decision**; any fixed path works if the lock repo documents it).
   - Never edit it by hand. It is only written by `fetch`.
   - Never copy private-export content (bodies, private fields, hashes) into anything published: a site, a public repo, a public artifact, a log shared outside the entitled group.

**Committed or ignored (contract decision).** Trade-off: a committed folder gives offline reproducible builds and a reviewable diff of facts on every bump, but its content stays in Git history for ever.

- Private export: **git-ignored, MUST NOT be committed.** It holds bodies, hosts, account IDs (ADR 0005); history cannot be unshared. Builds re-download the pinned version; reproducibility comes from the pinned version and `archive_sha256`, and every version is kept (section 7).
- Public export: **may be committed, recommended.** It is already cleared for the site's audience (ADR 0005 and Amendment), small, and the bump diff is what a PM/PO reviewer reads. If committed, CI MUST re-download the pinned archive and fail (exit 2) when the folder differs from it, which enforces "never edited by hand".

## 2. `atlas.lock`

Committed at the repo root. **Format: JSON** (**contract decision**), written like the export (UTF-8, keys sorted, two-space indent, final newline; EF §2). Reasons: no dependency in any language, no comments to drift, stable diffs. Rejected: YAML (ambiguous scalars), TOML (no sorted-key guarantee).

| key | meaning | source |
|---|---|---|
| `lock_format` | this contract's lock layout, integer `2` | this document |
| `atlas` | the atlas the repo consumes, for example `example-atlas`; also the prefix of its citations (section 3) | `manifest.json` `atlas` |
| `export` | `private` or `public` | `manifest.json` `export` |
| `format` | `okf-atlas-export` | `manifest.json` `format` |
| `format_version` | export format the lock was written against | `manifest.json` `format_version` |
| `version` | the pinned export version | `manifest.json` `version` |
| `archive_sha256` | checksum of the pinned archive; kept so that a replaced archive and descriptor are detected (section 1, step 3) | `<version>/export.json` `archive_sha256` at bump time |
| `built_at` | build time of that export | `manifest.json` `built_at` |
| `schemas_digest` | informative; compare for equality only | `manifest.json` `schemas_digest` |
| `citations` | map from each cited ID to its review record | written by `ack` |

A `citations` record, keyed by the ID **exactly as cited**:

- `content_hash`: the `content_hash` of the entity when its citing text was last reviewed (EF §5, §6). This is the only value the drift check compares.
- `reviewed_version`: the export `version` the hash came from. Informative, shown in reports, never compared.
- `status`, `lifecycle`: the entity's values at review, omitted when it has none. Used only to word the report (draft and decommissioning).

**Locations are recomputed, not stored** (**contract decision**): every run scans the repo (section 3). Stored line numbers go stale on every edit and add noise to diffs. One record per ID for the whole repo, not per file: an acknowledgement covers every place that cites the ID, and the report lists them all. Rejected: per-file records, which churn on every file move.

Operations (names are indicative; the rules are the contract):

- `fetch`: section 1. Writes only the generated folder.
- `check`: section 4. Writes only the report.
- `bump [version]`: takes the given version, or reads `<prefix>/latest.json` to find the newest one (its only use), then fetches and verifies that version through its `export.json` (section 1), then rewrites `export`, `format`, `format_version`, `version`, `archive_sha256`, `built_at`, `schemas_digest`. It MUST NOT touch `citations`, and refuses a version of another `atlas`. It refuses to lower `version` (compare `(date, N)` numerically) unless asked to roll back.
- `bump --rebaseline <version>`: once, to move a lock to a new MAJOR (a version 1 lock to contract 2): `bump`, then sets `lock_format` and `atlas`, renames each citation key to its new form and rewrites every record from the new export, as `ack` would, with no review item. Allowed only in a merge request that states the move and links the atlas's comparison report, which shows that the entities changed only as the new MAJOR says (ADR 0011 §6).
- `ack <id>...`: after a human or an agent re-read the text citing each ID against the current export, writes that ID's record from the export in the folder: current `content_hash`, `status`, `lifecycle`, and `reviewed_version` = the lock's `version`. It MUST name IDs; an "acknowledge everything" form is allowed only as `init`, on a repo with no `citations` yet. If a citation was rewritten from an alias to its new ID, `ack` the new ID; `prune` removes the old key.
- `prune`: removes records no longer cited.

**Who updates the lock.** Only a person or an agent, in a commit. CI never runs `bump`, `ack` or `prune`; a build MUST NOT change `citations`. A **version bump** changes the baseline export and acknowledges nothing: after it, every changed entity shows up in the drift check. A **review acknowledgement** (`ack`) is the only way a reviewed hash moves. Bumping and acknowledging in one commit is fine as long as each `ack` followed a real review. A bot may open the bump merge request; it must not `ack`.

Example (public export, the fictional entities of `schemas/examples/` and the test bundle; the hashes are those of `EF` §5 and §6, the checksum and digest are invented):

```json
{
  "archive_sha256": "5a1c0e7bd29f43c8a6f0e1d3b7c9a2e4f8d6b0c1a3e5f7092b4d6e8f0a1c3e5b",
  "built_at": "2026-11-13T00:00:00Z",
  "citations": {
    "deployment/example-tracker-prod": {
      "content_hash": "sha256:1716dc22a4f7b6627b8ff4e8313cd194d9d6f591162441a7451f2f5201b46816",
      "lifecycle": "active",
      "reviewed_version": "2026.11.13.1",
      "status": "draft"
    },
    "tool/example-legacy-wiki": {
      "content_hash": "sha256:0a93d588684ff1e59d347e26bf5596b9a979aee40874db079927130f52955e79",
      "lifecycle": "decommissioned",
      "reviewed_version": "2026.11.12.4",
      "status": "deprecated"
    },
    "tool/example-tracker": {
      "content_hash": "sha256:77cb3f851e7ae5cfeb024363cd9e37ffb4d1a74d8f06279aaebc847e1baf5072",
      "lifecycle": "active",
      "reviewed_version": "2026.11.12.4",
      "status": "draft"
    }
  },
  "atlas": "example-atlas",
  "export": "public",
  "format": "okf-atlas-export",
  "format_version": "2.0",
  "lock_format": 2,
  "schemas_digest": "sha256:c0ffee00112233445566778899aabbccddeeff00112233445566778899aabbcc",
  "version": "2026.11.13.1"
}
```

## 3. Citation syntax

A citation is the name of the atlas (`P`, the lock's `atlas`, for example `example-atlas`), a colon, then an entity ID, as defined by the ID grammar of EF §3 (type folder, then a slug of lowercase letters, digits and hyphens; `repo/` mirrors a namespace, so it has three or more segments). Examples with the fictional atlas `example-atlas`: `example-atlas:deployment/example-tracker-prod`, `example-atlas:repo/example-group/tools/fleetboard`. The prefix tells which atlas a citation points to, so a reader of several atlases (a notes vault) never guesses.

Pattern (Python `re` / PCRE syntax; `S` stands for a slug segment). Scan the **raw text** of files; do not parse Markdown or HTML:

```text
S    = [a-z0-9-]+
P    = the lock's atlas, escaped
CITE = (?<![A-Za-z0-9_:/-])P:((?:(?:alert|cloud-account|deployment|hosting-site|product|service|tool)/S|repo/S(?:/S)+))(?![A-Za-z0-9_/#-]|\.[A-Za-z0-9])
LINT = (?<![A-Za-z0-9_:/-])(?:P|atlas):(?=[A-Za-z0-9])
```

- Group 1 is the ID. The citation ends at the first character that cannot belong to an ID. A final `.`, `,`, `;`, `)`, quote, `<` or whitespace is not part of it; `.` followed by a letter or digit (`P:tool/x.md`) is not a citation. Group 1 matches exactly the ID grammar of EF §3: lowercase letters, digits and hyphens, hyphens anywhere (ADR 0002 §4 says "lowercase, digits and hyphens only", and converting GitLab paths can double a hyphen or put one at an end, ADR 0002 amendment), no uppercase, no `_`, no `.`. So every valid atlas ID can be cited, and an ID-shaped alias (EF §3) can be cited and resolved.
- **Same syntax in HTML**, in text, attributes or comments (`<li data-atlas="P:tool/x">`). Do not decode entities.
- **Malformed citation** (**contract decision**): every `LINT` match that is not a `CITE` match (`P:Tool/x`, `P:tool/`, `P:unknown-type/x`, `P:tool/x#url`, and any bare `atlas:tool/x` of contract 1) is an error, exit 1, with file and line. Rejected: skipping them, because a typo would silently remove a check. `P:<id>` (placeholder, `<` is not alphanumeric) is not a match. A citation of another atlas (`other-atlas:tool/x`) is not a match either: this repo checks the atlas of its lock only (section 6).
- **Writing the syntax without a citation** (documentation, this file): break the prefix, in Markdown `P\:tool/x`, in HTML `P&#58;tool/x`. Code spans and fences are scanned like any text.
- **No field targets** (**contract decision**): `P:tool/x#url` is malformed. A hash exists per entity (EF §6), so the check works per entity, and a field citation would promise a precision the export does not have. Rejected: `#field` with a field-level hash.
- **What a consumer renders.** The citation is a reference for the drift check. Rendered facts come from the export in the generated folder at build time, never retyped in the narrative. A consumer may hide the marker, show it as a link, or leave it in the text.
- **Scanned files** (**contract decision**): `*.md`, `*.html`, `*.htm`, `*.txt` of the repo, except the generated folder, `atlas.lock`, the drift report, `.git` and dependency folders. A repo may add extensions, never remove these.

## 4. Drift check

Needs: `atlas.lock`, the generated folder (`catalogue.json` is enough: it holds `id`, `aliases`, `content_hash`, `status`, `lifecycle`, `stale_after` and `unconfirmed` for every entity of the export, and its `content_hash` equals the record's; EF §5), the repo. It computes no hash. Time `now` is a parameter, for tests.

```text
cites = scan(CITE) ; refuse if any LINT-only match           # exit 1
check lock.atlas == manifest.atlas and lock.export == manifest.export
      and format MAJOR == 2                                  # else exit 2
for id in sorted(keys(cites) | keys(lock.citations)):
    if id not in cites:                      -> info  uncited ; continue
    e = by_id.get(id)
    if e is None:
        owners = [x for x in catalogue if id in x.aliases]
        if len(owners) == 0: -> fail missing ; continue
        if len(owners) >  1: -> fail ambiguous-alias ; continue
        e = owners[0] ; -> review alias(new_id = e.id)
    r = lock.citations.get(id)
    if r is None:                            -> review new-citation
    elif r.content_hash != e.content_hash:   -> review changed
    else:                                    -> unchanged
    if e.lifecycle == "decommissioned":      -> review decommissioned (info if hash unchanged)
    if e.status == "draft":                  -> info draft (review if r.status != "draft")
    if e.stale_after <= now:                 -> info stale
    if e.unconfirmed non-empty:   -> info unconfirmed
```

`unconfirmed` is read from the catalogue entry; absent means none (EF §5). In the public export it lists only public fields (EF §4). `stale_after` is an RFC 3339 instant with an offset: parse it before comparing with `now` (EF §3). Only ID-shaped aliases (EF §3) can match a cited ID, since a citation is always ID-shaped.

| Outcome | Condition | Severity | Exit | Report must contain |
|---|---|---|---|---|
| unchanged | hash equals the lock's | none | 0 | nothing (counted) |
| changed | hash differs; entity exists | review item | 3 | ID, locations, lock hash and `reviewed_version`, current hash and export `version`, `status` and `lifecycle` now and at review, action "re-read the text, then `ack`" |
| alias | the ID is only in some entity's `aliases` | review item | 3 | cited ID, **new ID**, locations, action "rewrite the citation to the new ID, then `ack` it and `prune`" (the old ID is never reused, ADR 0002 §5) |
| ambiguous alias | two entities claim the ID | fail | 1 | cited ID, both IDs |
| decommissioned | `lifecycle: decommissioned` and hash changed | review item | 3 | as changed, plus "decommissioned"; the entity keeps its file (ADR 0002 §5), so this is not "missing" |
| decommissioned, acknowledged | decommissioned and hash equals the lock's | info | 0 | ID, locations |
| draft | `status: draft` now, and the lock's `status` was not draft | review item | 3 | as changed, plus "now draft" |
| draft, unchanged | draft and the lock's `status` was draft | info | 0 | ID ("cites a draft entity"; an entity is a draft until a person or a collector has verified it and nothing is left in `unconfirmed`, ADR 0003 and ADR 0004 amendments of 2026-11-13) |
| left draft | the lock's `status` was draft, now it is not | review item | 3 | covered by `changed` (status is in the hash, EF §10): word it "draft to <status>" |
| missing | not an ID, not an alias in the export | fail | 1 | ID, locations, "typo or removed from the atlas; IDs are never deleted (ADR 0002 §5), so check the spelling" |
| new citation | cited, exists, no record in the lock | review item | 3 | ID, locations, current hash, action "check the text, then `ack`" |
| uncited | record in the lock, no longer cited | info | 0 | ID, action "`prune`" |
| stale | `stale_after` not after `now` | info | 0 | ID, `stale_after` |
| unconfirmed | `unconfirmed` not empty | info | 0 | ID, field names |
| malformed citation | `LINT` without `CITE` | fail | 1 | file, line, text |
| environment error | fetch, checksum, format, lock or folder mismatch (sections 1 and 2) | fail | 2 | the step and the cause |

The most severe outcome of an ID decides its exit code; the report lists every outcome found. Overall exit code: 2 if an environment error occurred (the check stops there); else 1 if any fail; else 3 if any review item; else 0.

**Review item (contract decision).** A review item is one entry of two artifacts written on every run, the `atlas-drift-report.md` (for people) and `atlas-drift-report.json` (for agents), kept as CI artifacts, with exit code **3**. There is no issue or ticket by default: the item exists as long as the lock lacks the matching `ack`, so the next run lists it again. A repo may also open one GitLab issue per run from the JSON, as ADR 0008 does per type, but the contract does not require it. Rejected: an issue per entity, which floods after a bulk edit.

**Exit 3 handling (contract decision).** In the pipeline, declare the job with `allow_failure: {exit_codes: [3]}` so review items show as a warning. In the **default-branch** pipeline and on tags (the delivery pipeline), run `check --strict`, which turns every 3 into 1: a bump merged without review blocks delivery (ADR 0006 Consequences). Exits 1 and 2 always block the consumer's delivery, never the atlas.

**Re-verification never opens a review item.** `content_hash` excludes `generated`, `stale_after`, `verified` and `verified_at` (EF §6, §10), so confirming a fact again changes no hash. Instead (ADR 0008 §5, ADR 0005 Amendment): when a cited entity is stale, a consumer shows a visible "may be out of date" marker next to what it renders from it; for every field named in `unconfirmed`, it shows "to be confirmed" next to that value (public `unconfirmed` lists only public fields, EF §4). Both are shown at build time, from the export, and reported as info. Confirming a fact changes `unconfirmed`, which is in the hash, so it does produce a `changed` review item: the text may now state it without a caveat.

## 5. Pipeline integration

- **Triggered with `ATLAS_EXPORT_VERSION`** (preview run): `fetch` that version, `check` against the committed lock, publish the report. It MUST NOT commit, `bump` or `ack`, and MUST NOT deliver (**contract decision**: delivery only ever comes from the version pinned in the lock, so what runs in production is what was reviewed). The result is the warning of exit 3, or red on 1/2; a person or a bot then runs `bump`, reviews, runs `ack`, and merges.
- **On its own** (merge request, default branch, tag, schedule): `fetch` the lock's version, `check`, then build and deliver. Merge request pipelines use plain `check`; default branch and tags use `check --strict`.
- Failure of the consumer pipeline never affects the atlas (the trigger jobs allow failure, `docs/ci-fragment.md`).
- Credentials: the read-only role of the consumer's own prefix (`private/` for a consumer of the private export, `public/` for one of the public export), assumed through GitLab OIDC. A consumer cannot read the other prefix. Because `check` runs on merge requests and tags, the role must trust those refs, not the default branch alone; the trust of each role is in `docs/ci-fragment.md`.

## 6. Private versus public

Hashes of one entity differ between the exports and are only comparable within one (EF §6). A consumer uses only the export it is entitled to. **A repo uses one export and one lock** (**contract decision**): a citation carries no export marker, so a repo with two locks would need a rule to pick one, and a repo that held the private export could not safely produce public content. Rejected: two locks (`atlas.private.lock`, `atlas.public.lock`). Switching a repo's export is a new lock, fully reviewed.

## 7. Retention of old export versions

Decided (ADR 0006, amendment of 2026-11-13): every export version is kept and nothing is deleted, so a version pinned in `atlas.lock` can always be fetched and verified through its `<version>/export.json`. "Version not available" therefore means a version that was never published, not one that expired.

## 8. The atlas home of a machine

An atlas home (ADR 0012) is a consumer of this contract for people and agents, not for a pipeline. `atlas home install` and `update` apply section 1, steps 2 to 6 (descriptor checks, SHA-256 before extraction, safe extraction, manifest checks) and keep the last three versions under `~/.config/okf-atlas/<atlas>/versions/` (or `$OKF_ATLAS_HOME`), with `current` pointing to the one in use. It has no `atlas.lock` and no drift check: it always follows the newest version of its channel, and says when it was last checked more than 7 days ago.

- The home is a generated folder in the sense of section 1, step 7: never edited by hand, never inside a Git working tree or a synced folder, never committed.
- An agent that reads it cites entities with the syntax of section 3, `<atlas>:<id>`. A repository whose text an agent writes from the home is a consumer like any other: it pins its own lock and runs its own drift check.
- What section 1 forbids for the private export holds for a private install: no body, private field, hash or local path copied into anything published.
- Zones (ADR 0012, amendment of 2026-12-20) refine that rule for agents: before writing in a repository, an agent finds the repository's zone and writes there nothing from an atlas or a link layer whose zone may not flow into it. The generated `AGENTS.md` of the home lists the zones and where each source may flow.
- A relation value may be `<atlas>:<id>` (export format 2.1, private records only). A citation of another atlas found in an export is resolved against that atlas, never against the atlas of the lock. Link layers (`link-layer.md`) are read by the home only; a consumer pipeline does not read them.

## Appendix: export fields used

| Field | Defined in `export-format.md` |
|---|---|
| `<version>/export.json` (and `latest.json`, same keys): `archive`, `archive_sha256`, `format`, `format_version`, `atlas`, `version`, `export` | §1 |
| ID grammar, ID-shaped aliases, RFC 3339 timestamps | §3 |
| `manifest.json`: `format`, `format_version`, `atlas`, `export`, `version`, `built_at`, `schemas_digest`, `content_hash.excluded_fields` | §2 |
| `catalogue.json`: `entities[]`: `id`, `aliases`, `content_hash`, `status`, `lifecycle`, `stale_after`, `unconfirmed` | §5 |
| Record in `entities/<type>.json`: `id`, `aliases`, `fields` | §3, §4 |
| `content_hash`, the excluded keys, same-export comparison | §6 |
| MAJOR/MINOR rule | §8 |
