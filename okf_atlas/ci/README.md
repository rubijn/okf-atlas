# ci/

Role (ADR 0001): tooling. Scripts run by the CI pipeline, which has no read access to the infrastructure (ADR 0007).

Python standard library only (ADR 0009). An atlas's `.gitlab-ci.yml` (ADR 0007) runs them as `atlas` commands on every merge request and every push to the default branch (see the [CI fragment](../../docs/ci-fragment.md)); it first ran on 2026-11-13 on a real GitLab. Run them by hand too; they exit 1 on findings.

The tools work on the atlas whose root holds `atlas.json`: the working directory or its first parent that does, or the folder given with `--root` (`validate.py`, `scan_secrets.py`, `stale_issues.py`, and the collectors; `lib/root.py`, ADR 0001, decision 6). They no longer assume that they sit inside that atlas.

`atlas.json` is the atlas configuration (ADR 0001, decision 7), read and checked by `lib/config.py`: a missing or unknown key stops the tools with exit 2. It holds the values that used to be constants of the code: the atlas name, the citation prefix refused in bodies (`atlas` until contract 2.0, ADR 0011), the forge hosts and the personal-namespace rule, the default owner and its source, the default AWS region, the collectors and migration sources accepted in `atlas/log.md`, the stale label and the review policy. A change to it is a merge request like any contract change.

## Present

### `scan_secrets.py` (ADR 0005 rules 7, 8, 9; ADR 0010)

Scans text files for what is forbidden everywhere: in the source, in the private export and in the public export. It does not flag 12-digit numbers or IPs (allowed in the private source; see `value_guard.py`).

```bash
atlas scan                 # default: atlas/ schemas/ index/ collect/ ci/ .ai/ and root *.md (also: atlas scan)
atlas scan exports/public  # an export is scanned only when passed explicitly
atlas scan --list-rules
```

- Skipped while walking: binaries, `.git/`, `tmp/`, `exports/` (unless passed explicitly), `node_modules/`.
- A `.env`, `*.pem`, `*.key`, `id_rsa`-style file inside a scanned path is a finding by file name; its content is never read. `.env.example` is allowed.
- Output: `path:line: rule-id: message [1234…]`. The value is redacted to its first 4 characters, so the output is safe to paste or log.
- Exit: 0 clean, 1 findings, 2 usage or allowlist error.

Rules:

| id | flags |
|---|---|
| `private-key` | PEM / OpenSSH / PGP private key block |
| `aws-access-key` | AWS access key id (`AKIA…`, `ASIA…`; the `…EXAMPLE` documentation value is ignored) |
| `gitlab-token` | `glpat-`, `glptt-`, `glrt-`, `gldt-`… tokens |
| `github-token` | `ghp_`, `gho_`, `ghu_`, `ghs_`, `ghr_`, `github_pat_` |
| `slack-token` | `xox?-` tokens and `hooks.slack.com/services/…` webhooks |
| `jwt` | three-part `eyJ…` token |
| `secret-assignment` | `password`, `secret`, `token`, `api_key`, `access_key`… assigned a value of 8+ characters that has a letter and a digit (or is long and mixed-case). Placeholders (`<…>`, `${…}`, `changeme`, `xxxx`) and name/reference keys (`secret_refs`, `*_name`, `*_url`, `*_id`) are ignored |
| `vault-link` | URL whose host contains `vault`, `*.hashicorp.cloud`, URLs with a `/ui/vault/` or `/v1/(secret\|kv)/` path, `vault kv` CLI commands, an address with the `vault` URL scheme, a `VAULT_ADDR` assignment. The vendor sites (`vaultproject.io`, `hashicorp.com`) are not flagged. A bare Vault path with no scheme or host (`secret/example/app/db`) is not a link: it is the name of a secret, allowed in `secret_refs` (ADR 0005 amendment of 2026-11-14) |
| `share-key-url` | query parameter `key`, `token`, `access_token`, `sig`, `signature`, `api_key`, `secret`, `X-Amz-Signature`, `X-Amz-Credential`, `X-Amz-Security-Token`… with a secret-looking value; `usp=sharing`; `/share/<opaque id>`; `box.com/s/<id>`; `dropbox.com/s/<id>` |
| `url-credentials` | `user:password@` inside a URL |
| `local-path` | `/Users/<name>…`, `/home/<name>/…`, `C:\Users\<name>…`, `~/<dir>`. Not flagged: placeholders (`/path/to/…`, `<name>`, `{x}`), generic accounts (`you`, `user`, `ubuntu`…), `~/.dotdir` |
| `personal-email` | any e-mail except `noreply@`, `no-reply@`, `git@` (ssh syntax), `example.com/org/net`, `.example`/`.invalid`/`.test` domains |
| `forbidden-file` | `.env`, `*.pem`, `*.key`, `*.p12`, `*.pfx`, `*.jks`, `id_rsa`… by name |

Allowing a false positive. Keep it narrow and reviewable; prefer rewriting the text into a clear placeholder.

1. **Inline marker** on the same line: `scan:allow <rule-id>[, <rule-id>]` (in Markdown, `<!-- scan:allow local-path -->`). It covers that line and those rules only.
2. **`ci/scan-allowlist.txt`**, for files that cannot hold a marker (JSON, fixtures). One entry per line, `path-glob:rule-id  # reason`. The reason is mandatory, the rule id is exact (no wildcard), the glob is matched against the path relative to the repo root. A malformed entry stops the scan with exit 2. Every entry shows up in review.

### `value_guard.py` (ADR 0005 rule 6)

Guard for the public export: no 12-digit number (AWS account ID) and no IP address in any value, whatever the field. No allowlist.

```bash
atlas value-guard PATH ...   # directory: *.json, *.jsonl, *.md; a file: any type
```

From the future build (`ci/build_exports.py`, ADR 0006):

```python
from value_guard import check_values
findings = check_values(obj_or_text)   # [] when clean; Finding(location, rule, redacted)
```

Rules: `value-12-digit` (also `1234-5678-9012`), `value-ipv4`, `value-ipv6`. Boundaries: 13-digit numbers, timestamps, dates, `1.2.3` and `1.2.3.4.5` do not match; CIDR, `ip:port`, IPs in URLs and bracketed IPv6 do. JSON is walked (strings, integers and keys), anything else is scanned as text. Details and fail-closed edge cases are in the module docstring. Infrastructure host names are out of scope: they are kept out of the public export by the allow-list of publishable fields (ADR 0005 rule 2), not by this guard.

### `build_exports.py` (ADR 0005, ADR 0006)

Builds the private and the public export of one version. The format (archive layout, records, catalogue, `content_hash`, `latest.json`, format versioning) is specified in [`schemas/export-format.md`](../schemas/export-format.md).

```bash
atlas exports --version 2026.11.13.1                 # into exports/ (git-ignored)
atlas exports --version 2026.11.13.1 --out /some/dir \
    [--atlas atlas] [--schemas schemas] [--index index] [--built-at 2026-11-13T14:05:00+01:00]
```

Writes, per export, `<out>/<export>/<version>/atlas-<export>.tar.gz`, its immutable descriptor `<out>/<export>/<version>/export.json` (checksum, size, counts), and `<out>/<export>/latest.json`, a byte copy of the newest descriptor (written last).

- Fails, printing every problem and writing nothing, when: an entity file is outside the YAML subset (with file and line), sits in a folder without a schema, has a `type` that differs from its folder, or has a field unknown to its schemas, or has a `stale_after` or `verified[0].at` that is not an RFC 3339 timestamp with an offset; a forbidden file name (`.env`, `*.pem`…) is in `atlas/` or `index/`; `scan_secrets` finds something in either export; `value_guard` finds a 12-digit number or an IP in the public export. Exit 1; bad arguments exit 2.
- Does not validate entities against the schemas (that is `validate.py`); it reads them only for the field names and the `publishable` markers.
- Secret scan of the exports: JSON files are walked string by string, so a body keeps its lines; `scan:allow` markers travel with the text, and `ci/scan-allowlist.txt` entries apply to an entity's records under its source path (`atlas/<id>.md`), as in `atlas scan`.
- Deterministic: the same inputs, `--version` and `--built-at` (default `<version date>T00:00:00Z`) give byte-identical archives.
- Works on today's tree (no entity, `index/` holding its README and the three empty index files): eight empty type files, an empty catalogue, counts at 0.

### `build_index.py` (ADR 0009 §1)

Generates the index from the entity files: the OKF `atlas/index.md` (with `okf_version: "0.2"`), one `atlas/<type>/index.md` per type folder that has entities, and `index/catalog.jsonl`, `index/names.json`, `index/relations.jsonl`. Formats, the name normalisation and the retrieval protocol: [`index/README.md`](../index/README.md).

```bash
atlas index           # also: atlas index; writes the files that differ, removes stale ones
atlas index --check   # also: atlas index --check; writes nothing (CI job check-index)
atlas index --atlas DIR --index DIR [--schemas schemas]   # another bundle, e.g. a collector trial under tmp/
```

- Exit 0 written (or fresh with `--check`); 1 with `--check` when a generated file is missing, different or extra (file names only, and the hint to run `atlas index`); 2 on a usage error or unreadable input, with nothing written: missing folder, schema error, an entity whose frontmatter does not parse (file and line, values redacted), an entity outside a type folder, a hand-written `index.md` under the bundle, or generated content that `scan_secrets.py` would flag (a YAML `# scan:allow` comment in an entity does not travel into the index).
- All-or-nothing: everything is built in memory, scanned, then written. Unchanged files are not rewritten. A stale generated `index.md` (a type folder that lost its last entity) is removed; nothing else is ever deleted, and `index/README.md` is kept.
- `index.md` lines use publishable fields only (title, description, enum facets, `lifecycle`, `status`; ADR 0005). `index/` carries the full frontmatter and is private: the private export bundles `atlas/` (with the generated `index.md` files) and `index/`; the public export carries neither.
- Deterministic: sorted, fixed formatting, final newline, no timestamp, no absolute path.
- Not built: sub-folder `index.md` files under `atlas/repo/` (the type index has one section per namespace instead; see `index/README.md`).

Tests: `test_build_index.py` (every format, determinism, `--check` on fresh, missing, extra and modified files, stale removal, aliases and shared names, reverse relations, nested `repo` folders, refusals that write nothing, the exports of a built bundle).

### `lib/` (shared helpers)

Reused by `build_exports.py`, `build_index.py`, `validate.py` and `collect/lib/`. Import with `sys.path.insert(0, <ci dir>)` then `from lib import frontmatter`.

- `frontmatter.py`: strict reader of entity files. `read_file(path)` → `Document(data, body, body_line)`; `loads(yaml_text)`; `split(text)`; errors are `FrontmatterError` with `.path`, `.line`, `.message`. It reads only the YAML subset of the [writing guide §2.3](../schemas/entity-writing-guide.md) (block mappings and lists, lists of mappings, quoted and plain scalars, `true`/`false`, plain integers, comments) and keeps unquoted dates and timestamps as the strings written. It rejects with file and line: tabs, flow collections, anchors, aliases, tags, block and multi-line scalars, null and empty values, duplicate keys, YAML 1.1 booleans (`yes`, `on`…), floats, octal and other ambiguous numbers, unreal dates. The full subset is in the module docstring.
- `schemas.py`: `load(schemas_dir)` → per type, the merged fields with their `publishable` marker and the `x-public-derived` fields; `resolve_path`; `schemas_digest` (type schemas and overlay).
- `overlay.py`: `load(schemas_dir)` and `apply(schemas, added)`: the enum values of `schemas/overlay.json` merged into the base schemas (ADR 0001, decision 8).
- `bundle.py`: `entity_files(atlas_dir)` (IDs and type folders, skipping `index.md` and `log.md`), `tree_files(root)`.
- `stale.py`: `load_thresholds(schemas_dir)` reads `schemas/stale-thresholds.json` strictly (one positive integer per entity type, types taken from the `schemas/*.schema.json` file names) and `is_stale(stale_after, lifecycle, now)` is the ADR 0008 §2 test (`now >= stale_after`, `decommissioned` exempt); used by `validate.py`, `stale_issues.py` and `collect/lib/provenance.py`. Tests: `test_stale.py`.
- `status.py`: `expected_status(lifecycle, verified, unconfirmed)`, the `status` rule (ADR 0003 amendment of 2026-11-13); used by `validate.py` and by `collect/lib/provenance.py`, so the validator and the collectors apply one definition.

Tests: `test_build_exports.py` (filtering, derived field, `unconfirmed`, body absence, hash behaviour, the spec's worked example, determinism, guard and scan failures) and `test_frontmatter.py` (accepted and rejected cases; compared with `yaml.safe_load` when PyYAML is installed, skipped otherwise). Fixture bundle: `tests/fixtures/bundle/` (fictional, from the `schemas/examples/` universe).

### Tests

```bash
python3 -m unittest discover -s tests -t .   # the engine's tests
```

Fixtures build secret-shaped strings at run time from fragments, so no literal secret sits in the repo; use only fictional values (`example.com`, documentation IP ranges, account `123456789012`).

## `validate.py` (ADR 0007, ADR 0009)

```bash
atlas validate                     # the real bundle atlas/ against schemas/ (also: atlas validate)
atlas validate --examples          # the fictional entities of schemas/examples/
atlas validate --strict            # warnings fail too
atlas validate --format json       # every finding, plus counts per type and per rule
atlas validate --max-per-rule 0    # text output without the warning cap
```

Exit 0 when there is no error, 1 on an error (or a warning with `--strict`), 2 on a usage or input problem. One line per finding, `<severity> <id or file>: <field>: <message> [<rule-id>]`, then counts per rule (`summary rule <rule-id>: …`, always complete), per type, and the total. It never prints a field value.

- Warning cap, text output only: at most `--max-per-rule` warnings of one rule are printed (default 10, the first in sorted order), then one line `… and N more warning(s) [<rule-id>]`. Errors are never capped; `--format json` always lists every finding; the cap changes neither the counts nor the exit status. On the GitLab collector trial (1202 `repo` entities, 3606 warnings) the text output is 46 lines instead of 3619.

- Checks: bundle structure and IDs, frontmatter, the type schema (`lib/jsonschema_subset.py`, the JSON Schema keywords the schemas use, `uniqueItems: true` included; an unsupported keyword is an error; a scalar where the schema wants a list, such as `part_of: service/x`, is a `schema-type` error that says to write a list), `x-vocab`, `x-relation`, every `x-rules` id (an unknown id is an error), body links, `atlas/log.md` (`lib/atlas_log.py`), and the vocabulary files.
- `status` is an error when it differs from the rule of `lib/status.py`: `deprecated` if and only if `lifecycle: decommissioned`; otherwise `stable` when `verified` holds a `human:` or `process:collect-` actor and `unconfirmed` is absent or empty; `draft` otherwise (rule `draft-until-trusted-verification`, ADR 0003 amendment of 2026-11-13).
- Reads `schemas/stale-thresholds.json` through `lib/stale.py`; a missing or malformed file exits 2.
- Warnings, not errors: `stale_after` in the past (`lib/stale.is_stale`), `environment` differing from the account's, `owner: unknown`, a non-empty `unconfirmed`, orphans, unwatched production deployments.
- Orphans (ADR 0009 §5), declared in the type schemas' `x-rules` with an `inbound` list (the `<type>.<field>` relations that count) and an `exempt` map (field → values): `orphan-no-parent` for a `repo` whose `part_of` list is absent or empty (no `inbound`: relations are stored on the child side, so nothing else can attach a repo; `archived: true` exempt); `orphan-no-child` for a `product` no `service` or `repo` points to, a `service` no `deployment` names in `of` (`network-link` exempt), a `tool` with no `deployment` (`saas` exempt), a `cloud-account` or `hosting-site` with no `deployment` and no `network-link` `connects`. `decommissioned` is exempt everywhere. `deployment` and `alert` have required parents, so they have no orphan rule. Skipped with `--examples`.
- `prod-deployment-unwatched` (deployment schema): a `deployment` with `environment: prod`, not decommissioned, that no alert covers. An alert covers it when its `watches` names the deployment or the `service` or `tool` in the deployment's `of`; decommissioned alerts do not count, relations written to an alias do. The production value is the constant `PROD_ENVIRONMENT`, checked against the schema's `environment` enum. Skipped with `--examples`.
- Every date and timestamp field is checked for a real calendar value (rule `timestamps-are-real-instants`); the fields are the properties whose schema pattern starts with a date, so a new date field is covered without code.
- `relation-cross-atlas` (ADR 0012, amendment of 2026-12-20): a relation value `<atlas>:<id>` names an atlas declared under `cites` of `atlas.json`, not this atlas, whose zone may flow into this atlas's zone; the target's existence is not checked (the other atlas is not read), its type is. `atlas check` runs the same checks as `atlas validate`.
- `relation-target-type` repeats `schema-pattern` today (each relation pattern already restricts the type prefix): kept as defence in depth. `public-unconfirmed-filtered` is an export rule: `build_exports.py` applies it, the validator only accepts its declaration.
- Body links to `/index.md` and `/<type>/index.md` are valid once the folder exists (the index script writes them); `index.md` files themselves are never read as entities.
- Not checked here: index freshness (`build_index.py --check`, its own CI job `check-index`), secrets and local paths (`scan_secrets.py`).

Tests: `test_validate.py`, `test_jsonschema_subset.py`; fixture bundle `tests/fixtures/validate/valid/`.

## `stale_issues.py` (ADR 0008)

Weekly job of the scheduled pipeline (`stale-issues` in `.gitlab-ci.yml`). Keeps at most one open issue per entity type, titled `Stale entities: <type>` and labelled `atlas-stale`, listing the stale entities (`now >= stale_after`, `decommissioned` exempt, `lib/stale.py`) oldest first with their `stale_after` and collector. Reads `atlas/`, `schemas/` and `collect/*/fields.json` only; its only network calls go to this project's issues API.

```bash
atlas stale --dry-run          # also: atlas stale --dry-run; no token set = dry run, no API call
atlas stale --now 2027-01-01T00:00:00Z --dry-run
atlas stale --summary stale-summary.json \
    [--atlas atlas] [--schemas schemas] [--collect collect] [--label atlas-stale] \
    [--max-items 500] [--api-url URL] [--project-id ID]   # CI: $CI_API_V4_URL, $CI_PROJECT_ID
```

- Token: `ATLAS_STALE_TOKEN` (project access token, role Reporter, scope `api`). Unset: dry run from the local files. Sent in a header only, never printed.
- A dry run never writes; with a token it reads the open issues to print the exact plan (create, update, close, none).
- Exit 0 when done (stale entities are not a failure), 1 on an API error or an unreadable entity, 2 on usage.
- Rules, cap (500 entities per issue), API calls and the admin's set-up steps (label, token, variable, schedule): the [CI fragment](../../docs/ci-fragment.md).

Tests: `test_stale_issues.py` (fake HTTP transport, no network).

## Planned

- Each atlas creates its bucket and OIDC roles, and the schedule, token and label of the stale job (ADR 0006, ADR 0008).

Editing: hand-written scripts, committed.
