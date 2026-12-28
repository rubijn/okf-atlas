# okf-atlas

**okf-atlas** is the engine behind a *technical atlas*: a knowledge base of Markdown entity files (tools, repositories, cloud accounts, deployments, services, alerts…) written in the Open Knowledge Format (OKF v0.2) and read first by AI agents.

It provides:

- the per-type JSON schemas, and an overlay mechanism for the enum values of one atlas;
- a validator and linter, and a generated index for retrieval;
- collectors that refresh facts from forges and cloud providers without ever overwriting hand-written fields;
- versioned private and public exports (`okf-atlas-export` 2.x) that consumer repositories pin and drift-check;
- an *atlas home*: the exports of one or more atlases installed once per machine, so that every coding agent on it (Claude Code, Codex, Gemini CLI) can look a name up from any folder, with relations across atlases, link layers and zones that say where a fact may be written.

Each atlas is a separate repository, configured by its own `atlas.json`. This repository holds only the shared, neutral tooling. Python standard library only. MIT licence.

## Status

The code is here, extracted from a working atlas; nothing is released yet. The first release, `v1.0`, will read and write the export format 2.0 only. Still to come before it: the first real run of the plugin `atlas`. The rules are in [`docs/adr/`](docs/adr/README.md); an atlas's GitLab pipeline is in [`docs/ci-fragment.md`](docs/ci-fragment.md).

## Use

```bash
pip install git+https://github.com/rubijn/okf-atlas@<tag>   # Python 3.10 or later, no dependency

atlas validate                 # the entities against the schemas
atlas index --check            # index/ and the index.md files are up to date
atlas scan                     # secrets, vault links, local paths, personal e-mails
atlas exports --version 2026.12.01.1 --out exports
atlas stale --dry-run          # the stale entities, by type
atlas collect gitlab --dry-run # a collector (an admin's workstation, never CI); also github, aws, ovh
atlas engine-path              # the folder of the installed engine (schemas/, collect/), however it was installed
```

The atlas is the folder that holds `atlas.json`: `--root DIR`, else `$OKF_ATLAS_ROOT`, else the working directory or one of its parents.

### Atlas home

Install the exports of your atlases once per machine (ADR 0012), in `~/.config/okf-atlas/` (or `$OKF_ATLAS_HOME`), and every agent finds them from any folder:

```bash
atlas exports --version 2026.12.19.1 --out exports     # in each atlas clone
atlas home install file://$PWD/exports/private         # or the exports folder (+ --channel public),
                                                       # s3://<bucket>[/<prefix>] --profile P, https://...
atlas home update                                      # the newest export of every installed atlas
atlas home status                                      # versions and age; stale after 7 days
atlas home lookup fleetboard                           # entity, citation <atlas>:<id>, local clone, relations
atlas home uninstall example-atlas
```

### Zones, relations across atlases and link layers

An atlas declares its zone in `atlas.json` (`"zone": {"name": "team", "rank": 1, "side": "alpha"}`; higher rank is more restricted). A fact may flow from zone A to zone B only if rank(A) <= rank(B) and A has no side or the side of B. A relation may name an entity of another atlas, `<atlas>:<id>`, when that atlas is declared under `cites` with its zone and its zone may flow into this one: `atlas check` (the same as `atlas validate`) enforces it. Atlases that may not cite each other are related by a link layer, a `links.json` kept outside both ([`link-layer.md`](okf_atlas/schemas/link-layer.md)):

```bash
atlas home links install ../example-links/links.json   # or a folder, file://, s3://, https://
atlas home links status
atlas home links uninstall example-links
atlas home links check links.json                      # the checks, without installing
```

`atlas home lookup` merges the relations of every installed atlas and link layer, both ways, and says "not installed here" for a target whose atlas is missing. The generated `AGENTS.md` lists the zones and, for each atlas and layer, the zones its facts may be written in.

`install` verifies the export (format, MAJOR version, atlas key, SHA-256), switches `current` atomically and keeps the last three versions. It writes `AGENTS.md` (the installed atlases and the lookup protocol) and `okf/` (the engine documents), offers to move the atlas's `local-repos.json` into the home, and offers a two-line block, between `<!-- okf-atlas:begin -->` and `<!-- okf-atlas:end -->`, in `~/.claude/CLAUDE.md`, `~/.codex/AGENTS.md` and `~/.gemini/GEMINI.md` (those that exist). Each change outside the home is shown first and applied after a yes (`--yes` when not on a terminal); `--no-agent-files` skips the block.

## Layout

| Path | What |
|---|---|
| `okf_atlas/ci/` | validator, secret scan, value guard, index, exports, stale issues, next version |
| `okf_atlas/collect/` | the collector library and the GitLab, GitHub, AWS and OVH collectors, with their `fields.json` |
| `okf_atlas/home/` | `atlas home`: install, update, status, lookup and uninstall of exports in the atlas home |
| `okf_atlas/schemas/` | the shared contract: the type schemas, `export-format.md`, `consumer-contract.md`, the writing guide, the log format and fictional examples |
| `tests/` | the tests, on the fictional atlas of `tests/fixtures/example-atlas/` |
| `plugins/atlas/` | the Claude Code plugin `atlas` (also listed by `.claude-plugin/marketplace.json`) |
| `docs/adr/` | the decision records: the generic rules of an atlas (also shipped in the package as `okf_atlas/adr`, a link) |
| `docs/ci-fragment.md` | the GitLab pipeline of an atlas, to copy |

An atlas keeps only what is its own: `atlas/`, `index/`, `atlas.json`, `schemas/overlay.json` (its enum values), `schemas/vocab/`, `schemas/stale-thresholds.json` and its collector tables in `collect/<collector>/` (exclusions, neutral names, kinds by group).

## Company literals

This repository is public; the atlases that use it are not. No value specific to one organisation may be written here: no company name, host, group, project path or account name, and no enum value that only one atlas uses (those go to the atlas's `schemas/overlay.json`). Examples and test fixtures are fictional.

Three guards, none of which stores the forbidden values in this repository:

1. **CI.** The `literal-scan` job of `.github/workflows/ci.yml` runs `tools/literal_scan.py` with the list held in the `COMPANY_LITERALS` Actions secret (one value per line). It fails when the secret is empty, and its report gives positions, never values.
2. **Pre-push hook.** `hooks/pre-push` runs the same scan with a list kept on the maintainer's workstation (`$OKF_ATLAS_LITERALS`, default `~/.config/okf-atlas/company-literals.txt`). Enable it once per clone:

   ```bash
   git config core.hooksPath hooks
   ```

3. **Before an atlas pins a new tag**, its own secret scan runs on that snapshot of the engine.

## Development

```bash
python3 -m unittest discover -s tests -t .  # tests
python3 tools/literal_scan.py --file <list> # the literal scan, by hand
```
