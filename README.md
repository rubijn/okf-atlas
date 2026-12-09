# okf-atlas

**okf-atlas** is the engine behind a *technical atlas*: a knowledge base of Markdown entity files (tools, repositories, cloud accounts, deployments, services, alerts…) written in the Open Knowledge Format (OKF v0.2) and read first by AI agents.

It provides:

- the per-type JSON schemas, and an overlay mechanism for the enum values of one atlas;
- a validator and linter, and a generated index for retrieval;
- collectors that refresh facts from forges and cloud providers without ever overwriting hand-written fields;
- versioned private and public exports (`okf-atlas-export` 2.x) that consumer repositories pin and drift-check.

Each atlas is a separate repository, configured by its own `atlas.json`. This repository holds only the shared, neutral tooling. Python standard library only. MIT licence.

## Status

The code is here, extracted from a working atlas; nothing is released yet. The first release, `v1.0`, will read and write the export format 2.0 only. Still to come before it: the first real runs of the plugin `atlas` and of the GitHub collector. The rules are in [`docs/adr/`](docs/adr/README.md); an atlas's GitLab pipeline is in [`docs/ci-fragment.md`](docs/ci-fragment.md).

## Use

```bash
pip install git+https://github.com/rubijn/okf-atlas@<tag>   # Python 3.10 or later, no dependency

atlas validate                 # the entities against the schemas
atlas index --check            # index/ and the index.md files are up to date
atlas scan                     # secrets, vault links, local paths, personal e-mails
atlas exports --version 2026.12.01.1 --out exports
atlas stale --dry-run          # the stale entities, by type
atlas collect gitlab --dry-run # a collector (an admin's workstation, never CI); also github, aws, ovh
```

The atlas is the folder that holds `atlas.json`: `--root DIR`, else `$OKF_ATLAS_ROOT`, else the working directory or one of its parents.

## Layout

| Path | What |
|---|---|
| `okf_atlas/ci/` | validator, secret scan, value guard, index, exports, stale issues, next version |
| `okf_atlas/collect/` | the collector library and the GitLab, GitHub, AWS and OVH collectors, with their `fields.json` |
| `okf_atlas/schemas/` | the shared contract: the type schemas, `export-format.md`, `consumer-contract.md`, the writing guide, the log format and fictional examples |
| `tests/` | the tests, on the fictional atlas of `tests/fixtures/example-atlas/` |
| `plugins/atlas/` | the Claude Code plugin `atlas` (also listed by `.claude-plugin/marketplace.json`) |
| `docs/adr/` | the decision records: the generic rules of an atlas |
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
