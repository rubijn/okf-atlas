# Export format

The format of the atlas exports (ADR 0005, ADR 0006), format version **1.0**. It is the contract consumer repositories code against. `ci/build_exports.py` is its reference implementation; `ci/tests/test_build_exports.py` checks the worked example below.

`atlas.lock`, the `<atlas>:<id>` citation syntax and the drift check are specified in [`consumer-contract.md`](consumer-contract.md), not here.

## 1. Files

Each build writes one version `YYYY.MM.DD.N` of two exports:

```text
private/<version>/atlas-private.tar.gz   private consumers and agents
private/<version>/export.json            descriptor of that version, immutable
private/latest.json                      copy of the newest version's export.json
public/<version>/atlas-public.tar.gz     public consumers, such as a site
public/<version>/export.json
public/latest.json
```

Every version is kept; none is deleted (ADR 0006, amendment of 2026-11-13). `<version>/export.json` describes its archive and never changes once published. `latest.json` has exactly the same bytes as the newest version's `export.json` and is the only file that is overwritten:

```json
{
  "archive": "2026.11.13.1/atlas-public.tar.gz",
  "archive_sha256": "<64 hex digits, sha256 of the .tar.gz file>",
  "archive_size": 2628,
  "built_at": "2026-11-13T00:00:00Z",
  "counts": {"alert": 0, "cloud-account": 1, "deployment": 1, "hosting-site": 0,
             "product": 0, "repo": 1, "service": 2, "tool": 2, "total": 7},
  "atlas": "example-atlas",
  "export": "public",
  "format": "okf-atlas-export",
  "format_version": "2.1",
  "version": "2026.11.13.1"
}
```

`archive` is relative to the prefix, in both files, so one parser reads both and `latest.json` stays a plain copy.

`zone` (since 2.1) is present when the atlas declares its zone in `atlas.json`: `{"name": "team", "rank": 1, "side": "alpha"}`, `side` omitted when the zone has none (ADR 0012, amendment of 2026-12-20). The manifest carries the same value. `atlas home install` records it.

**Verifying a version.** To fetch version `V`, read `<prefix>/V/export.json`, check that `format` is `okf-atlas-export`, that `format_version` has a MAJOR you know (§8), that `atlas` is the atlas you consume and that `version` is `V`, download `<prefix>/<archive>`, and compare its SHA-256 with `archive_sha256` before extracting. A consumer pinned to `V` reads `V/export.json`, never `latest.json`; `latest.json` only answers "which version is the newest". A missing `V/export.json` means `V` was never published (a failed upload leaves no descriptor, §7).

## 2. Archive layout

Members sit at the archive root (no wrapping folder), so a consumer extracts into its generated folder and paths do not change from one version to the next.

```text
atlas-private.tar.gz                      atlas-public.tar.gz
├── manifest.json                         ├── manifest.json
├── catalogue.json                        ├── catalogue.json
├── entities/<type>.json   (8 files)      └── entities/<type>.json   (8 files)
├── atlas/…                (the bundle, byte for byte)
└── index/…                (index/ as committed)
```

- `entities/` holds one file per type of `schemas/` (`alert`, `cloud-account`, `deployment`, `hosting-site`, `product`, `repo`, `service`, `tool`), always present, possibly with no entity: `{"type": "tool", "entities": [ … ]}`, records sorted by `id`.
- `atlas/` and `index/` (private only) are copied as they are. Files and folders whose name starts with `.` and `__pycache__` are skipped. `atlas/` includes the generated `index.md` files and `index/` the files of `ci/build_index.py` (ADR 0009, [`index/README.md`](../index/README.md)); neither goes into the public export.
- All JSON files are UTF-8, keys sorted, two-space indent, final newline.

`manifest.json`:

```json
{
  "built_at": "2026-11-13T00:00:00Z",
  "content_hash": {"algorithm": "sha256", "covers_body": false,
                   "excluded_fields": ["generated", "stale_after", "verified", "verified_at"]},
  "counts": {"alert": 0, "…": 0, "total": 7},
  "atlas": "example-atlas",
  "export": "public",
  "format": "okf-atlas-export",
  "format_version": "2.1",
  "okf_version": "0.2",
  "schemas_digest": "sha256:<hex>",
  "version": "2026.11.13.1"
}
```

`atlas` is the `name` of the atlas configuration (`atlas.json`) of the atlas that built the export, for example `example-atlas`; consumers use it as the prefix of their citations (`consumer-contract.md` §3). `okf_version` is read from `atlas/index.md`. `schemas_digest` changes whenever a `schemas/*.schema.json` file or the schema overlay `schemas/overlay.json` changes (the overlay since 2026-12-08, ADR 0001, decision 8); compare it for equality only. `built_at` is passed to the build (`--built-at`), by default `<version date>T00:00:00Z`.

## 3. Entity records

One record per entity file `atlas/<id>.md`. Relations stay bare IDs, dates and timestamps stay strings exactly as written, integers stay integers.

Private record (abridged):

```json
{
  "aliases": [],
  "body": "# Layout\n\n- Runs as a Helm release in namespace `tracker` …\n",
  "content_hash": "sha256:98f62802b37f88ff6befc13a160293434383c3eb961dfa206795db019c86694b",
  "fields": {"account": "cloud-account/example-ground-prod", "cluster": "example-ground-eks",
             "logs": "CloudWatch log group /example/tracker in account 123456789012",
             "type": "deployment", "verified": [{"at": "2026-11-13T15:00:00+01:00", "by": "human:on-call"}],
             "…": "every frontmatter key, as written"},
  "id": "deployment/example-tracker-prod",
  "path": "atlas/deployment/example-tracker-prod.md",
  "type": "deployment"
}
```

Public record of the same entity (complete):

```json
{
  "aliases": [],
  "content_hash": "sha256:1716dc22a4f7b6627b8ff4e8313cd194d9d6f591162441a7451f2f5201b46816",
  "fields": {
    "account": "cloud-account/example-ground-prod",
    "description": "Production deployment of Example Tracker on the example ground cluster.",
    "environment": "prod", "lifecycle": "active", "of": "tool/example-tracker",
    "owner": "example-platform-team", "region": "eu-west-1", "runtime": "eks",
    "stale_after": "2027-02-11T15:00:00+01:00", "status": "draft",
    "title": "Example Tracker production", "type": "deployment",
    "unconfirmed": ["region"], "verified_at": "2026-11-13T15:00:00+01:00"
  },
  "id": "deployment/example-tracker-prod",
  "type": "deployment"
}
```

- `id`: the path under `atlas/` without `.md`. `type`: the type folder. `aliases`: the `aliases` field, `[]` when absent.
- `fields`, private: the whole frontmatter. Public: the filtered fields of §4.
- `body`, private only: the Markdown after the frontmatter, with leading blank lines and trailing whitespace removed and one final newline (empty string when there is no body). `path` is the same entity's file inside the archive.

**Relations to another atlas** (since 2.1). A relation value is a bare ID, or `<atlas>:<id>` for an entity of another atlas that this atlas cites (ADR 0012, amendment of 2026-12-20). Private records, `index/catalog.jsonl` and `index/relations.jsonl` carry such values as written. The public export drops them (§4, rule 8).

**Entity IDs.** Grammar (ADR 0002 §4 and its amendment; the same rule as the relation patterns of the schemas): a type folder, `/`, then a slug of lowercase letters, digits and hyphens. `repo/` IDs mirror a GitLab namespace and have two or more slug segments. Doubled, leading or trailing hyphens are valid: they come from converting GitLab paths, where `_` and `.` become `-`. No uppercase, no `_`, no `.`, no `.md`.

```text
^(?:(?:alert|cloud-account|deployment|hosting-site|product|service|tool)/[a-z0-9-]+|repo(?:/[a-z0-9-]+){2,})$
```

Examples: `tool/example-tracker`, `deployment/example-tracker-prod`, `repo/example-group/tools/fleetboard`. An ID is never reused, and a decommissioned entity keeps its record (ADR 0002 §5).

**Aliases.** `aliases` holds former IDs of the entity (written when its file moved, ADR 0002 §5) and other names: display names (`ExampleDash`) or row IDs from migrated inventories (`EXN-001`). Only an alias that matches the ID grammar above is a former ID; only such an alias can be the target of an `atlas:<id>` citation, and so only such an alias can be resolved to the current ID by a drift check (`consumer-contract.md`). The other aliases are names for search and display. The build does not classify them; a consumer applies the grammar.

**Timestamps.** `stale_after`, and `verified_at` in the public export, are RFC 3339 date-times with seconds and an explicit offset (`2027-02-11T15:00:00+01:00`, or `Z`; optional fraction). Parse them as instants and compare instants, never strings: the offset varies. They are carried as the exact string written in the entity; the build fails if either is not of this form. Other dates (`decommissioned_on`, `last_activity`, `sources[].last_modified`) are carried as written and checked by the schema validation only.

## 4. Public filtering

1. A field is kept only if it is a top-level property marked `publishable: true` in `common.schema.json` and, when the type schema also defines it, there too. Anything else is dropped (allow-list, ADR 0005 rule 2).
2. The fields of `x-public-derived` are added: `verified_at` = `verified[0].at`, the latest verification date.
3. `unconfirmed` keeps only names of publishable fields, in their order; it is omitted when nothing is left.
4. The body is never exported publicly (ADR 0005 rule 5).
5. Every entity is exported, including `status: draft` and `lifecycle: decommissioned` (`status: deprecated`) ones. Stale entities too (ADR 0008 §5): `stale_after` travels with them.
6. A field unknown to the entity's schemas, a type folder without schema, or a `type` value that differs from the folder fails the whole build; nothing is dropped silently.
7. The public content must pass `ci/value_guard.py` (no 12-digit number, no IP address, ADR 0005 rule 6), and both exports `ci/scan_secrets.py`. On any failure nothing is written.
8. A relation value `<atlas>:<id>` (another atlas) is dropped from the public record: the item from a list, the field when nothing is left. It names an entity of another atlas, whose zone the public export does not know.

## 5. Catalogue

`catalogue.json` (both exports) lists every entity of the export, sorted by `id`, built from that export's own fields:

```json
{"entities": [{
  "aliases": [], "category": "example-category-tracking",
  "content_hash": "sha256:77cb3f851e7ae5cfeb024363cd9e37ffb4d1a74d8f06279aaebc847e1baf5072",
  "description": "Third-party issue tracker that the example engineering and support teams run on their own servers.",
  "file": "entities/tool.json", "id": "tool/example-tracker", "lifecycle": "active",
  "stale_after": "2027-11-13T11:00:00+01:00", "status": "draft",
  "tags": ["example-tag-tracking"], "title": "Example Tracker", "type": "tool",
  "unconfirmed": ["category"]}]}
```

Always present: `id`, `type`, `aliases`, `content_hash`, `file`, `tags` (`[]` when absent). Present when the entity has them: `title`, `description`, `lifecycle`, `status`, `category`, `stale_after`, `unconfirmed`. Every value is copied from the record's own `fields` in the same export: in the public export `unconfirmed` is the already-filtered list of §4, and it is omitted when there is none, as in the record. A catalogue entry's `content_hash` is the record's `content_hash`, unchanged. The catalogue is enough to build a catalogue page, to resolve an alias to its ID and to run the drift check without opening the type files.

## 6. `content_hash`

`content_hash` changes when a fact a consumer may have written against changes, and only then. It is not an integrity checksum (that is `archive_sha256`).

1. Take the record's `fields` object as exported (private: the whole frontmatter; public: the filtered fields of §4).
2. Remove the keys `generated`, `stale_after`, `verified` and `verified_at`.
3. Build the object `{"fields": <result>}`. In the **private** export only, add `"body": <the record's body>`.
4. Serialise it as JSON: object keys sorted by Unicode code point at every level, no whitespace at all (separators `,` and `:`), strings with the minimal JSON escapes (`\"`, `\\`, `\n`, `\t`, `\b`, `\f`, `\r`, `\u00XX` lowercase for the other controls), every other character written as itself, never `\u` escaped. Integers in decimal without leading zeros (always within ±(2^53−1)); `true` / `false`; arrays keep their order. There are no floats and no `null`. For the values the atlas can hold this is RFC 8785 (JCS), and in JavaScript it is `JSON.stringify` with sorted keys.
5. Encode the text as UTF-8, without byte order mark.
6. Hash it with SHA-256 and write `sha256:` followed by the 64 lowercase hex digits.

Consequences: the private and public hashes of one entity differ, so compare hashes from the same export only. A change to a private field or to the body changes only the private hash (ADR 0006, Consequences). Reordering keys, requoting or reformatting the YAML changes neither.

### Worked example (public export)

Entity file `atlas/tool/example-legacy-wiki.md` (fixture):

```yaml
type: tool
title: Example Legacy Wiki
description: Former team wiki – replaced by Example Tracker pages.
status: deprecated
lifecycle: decommissioned
decommissioned_on: 2026-06-30
owner: example-platform-team
category: example-category-docs
origin: third-party
hosting_model: saas
verified:
  - by: "human:atlas-admin"
    at: 2026-11-13T09:00:00+01:00
sources:
  - resource: "user:2026-11-13"
stale_after: 2027-11-13T09:00:00+01:00
```

Step 1 (§4): `decommissioned_on`, `verified` and `sources` are not publishable; `verified_at` is derived. Step 2 removes `stale_after` and `verified_at`. Steps 3–5 give these 292 bytes (the dash is U+2013, bytes `e2 80 93`):

```text
{"fields":{"category":"example-category-docs","description":"Former team wiki – replaced by Example Tracker pages.","hosting_model":"saas","lifecycle":"decommissioned","origin":"third-party","owner":"example-platform-team","status":"deprecated","title":"Example Legacy Wiki","type":"tool"}}
```

Step 6:

```text
sha256:0a93d588684ff1e59d347e26bf5596b9a979aee40874db079927130f52955e79
```

Reproduce with `printf '%s' '<the line above>' | shasum -a 256` in a UTF-8 shell.

## 7. Determinism

The same `atlas/`, `schemas/`, `index/`, `--version` and `--built-at` give byte-identical archives with the same toolchain: members sorted by path, regular files only (no directory entries), PAX format, mtime 0, uid and gid 0, empty owner names, mode 0644; gzip level 9 with no file name and mtime 0. The wall clock is never read. A different Python or zlib may compress differently: `archive_sha256` can then change while every `content_hash` stays the same. This does not affect consumers: a published version is never rebuilt, and its `export.json` carries the checksum of the archive actually published.

Publication order (the publish job of `docs/ci-fragment.md`): both archives, then both `<version>/export.json`, then both `latest.json`; archives and descriptors are written only if the key does not exist yet. A descriptor therefore never points to a missing archive, and `latest.json` never to a missing descriptor.

## 8. Versioning of the format

`format_version` is `MAJOR.MINOR`, in `manifest.json` and `latest.json`.

- **MINOR** rises for additions a consumer can ignore: a new key in a record, the manifest, the catalogue or `latest.json`; a new file in the archive; a new entity type file. Consumers must ignore keys and files they do not know.
- **MAJOR** rises for anything else: a removed or renamed key or file, a changed meaning, a changed archive layout, any change to the `content_hash` steps (every hash would move at once). Consumers must refuse a MAJOR they do not know and keep their pinned version.
- A schema change (a new field, a field made publishable) is not a format change: it shows in `schemas_digest`, and in the public export only once a field is marked `publishable: true`.

**History.** Format 2.1 (ADR 0012, amendment of 2026-12-20): the optional key `zone` in descriptors and manifests; relation values `<atlas>:<id>` in private records and `index/`, dropped from public records. A 2.0 reader ignores the new key and reads the new values as strings. Format 1 (another format id, 2026-11-13 to 2026-12-08) had no `atlas` key, and `repo` records carried `gitlab_id`. Format 2.0 (ADR 0011): format id `okf-atlas-export`, which names no atlas; the `atlas` key in descriptors and manifests; `repo` records carry `forge` (a key of the atlas's forge table, public) and `forge_id` (the project ID on that forge, private) instead of `gitlab_id`, so every `repo` hash changed once.

## 9. What is not in the public export, and why

| left out | why |
|---|---|
| the Markdown body | free prose cannot be filtered reliably; it holds resources, IPs, account IDs (ADR 0005 rule 5) |
| fields marked `publishable: false`: `account_id`, `endpoints`, `hosts`, `status_url`, `logs`, `dashboards`, `cluster`, `namespace`, `resource_name`, `secret_refs`, `sources`, `generated`, `on_call`, `decommissioned_on`, … | allow-list per schema (ADR 0005 rules 2–4) |
| `verified` (who verified, when) | only its latest date travels, as `verified_at` (ADR 0005 §4, `x-public-derived`) |
| names of private fields in `unconfirmed` | they would reveal which private facts are uncertain (ADR 0005, amendment) |
| `atlas/` and `index/` | they hold the bodies and every private field |

## 10. Decisions taken in this format

| decision | reason |
|---|---|
| A per-version `export.json`, same content as `latest.json` | a consumer pinned to an older version can verify its archive from the bucket; one shape for both files, and `latest.json` is a plain copy of the newest descriptor |
| `unconfirmed` in the catalogue, omitted when empty | the drift check and catalogue pages need it without opening the type files; omitted as in the records, so "absent" means the same everywhere |
| Members at the archive root | the consumer extracts into its own generated folder; no path changes per version |
| A catalogue in both exports | `index/names.json` is in the private export only (ADR 0009); both consumers can resolve aliases the same way |
| Private records embed `body` and point to the bundled file (`path`) | one JSON file answers "what does the atlas say about X" without parsing Markdown; the duplicate costs little |
| Private hash covers the body | on-call runbooks cite deployments for their `# Restart` and `# Known false signals` sections, which live in the body |
| `verified`, `verified_at`, `stale_after`, `generated` excluded from the hash | a re-verification that changes no fact must not open review items in every consumer; freshness is read from the fields themselves |
| `status`, `unconfirmed`, `aliases`, `lifecycle` included in the hash | they change what a reader may rely on: draft to stable, a fact confirmed, a new name, a decommissioning |
| `id` not in the hash input | the hash describes content; a move already shows as a new alias and through the alias lookup |
| Drafts and decommissioned entities exported | migrated entities, and entities with a field left unconfirmed, are drafts (ADR 0003 and ADR 0004 amendments of 2026-11-13); a drift check must tell "decommissioned" from "disappeared" (ADR 0002 §5) |
| `built_at` from `--built-at`, default the version date at 00:00 UTC | byte-identical rebuilds |
| Integers limited to ±(2^53−1), no floats | the same value in every JSON implementation, JavaScript included |
