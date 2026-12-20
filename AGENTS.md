# AGENTS.md

Instructions for AI agents working in `rubijn/okf-atlas`. Read this file in full before changing
anything. `CLAUDE.md` imports it and adds only Claude Code specifics.

## What this repo is

okf-atlas is the engine of *technical atlases*: Markdown knowledge bases in the Open Knowledge
Format (OKF v0.2), read first by AI agents. It ships the per-type schemas, a validator and linter,
a generated index, collectors (GitLab, GitHub, AWS, OVH), versioned exports and the atlas home
(exports installed once per machine for every agent), as one Python package with no dependency,
plus the Claude Code plugin `atlas`. Nothing is released yet; the
first release, `v1.0`, reads and writes the export format 2.0 only. Details: [`README.md`](README.md).

This repository is **public** (MIT). Each atlas is a separate, private repository configured by
its own `atlas.json`.

## Commands

```bash
python3 -m unittest discover -s tests -t . -v      # the test suite, on the fictional atlas of tests/fixtures/
pip install -e .                                   # the `atlas` command, from this checkout
atlas validate --root tests/fixtures/example-atlas # the entities against the schemas
claude plugin validate . --strict                  # the catalog
claude plugin validate plugins/atlas --strict      # the plugin
git config core.hooksPath hooks                    # once per clone: the pre-push literal scan
```

## Where things are

| Path | Role |
| --- | --- |
| `okf_atlas/ci/` | validator, secret scan, value guard, index, exports, stale issues, next version |
| `okf_atlas/collect/` | the collector library and the GitLab, GitHub, AWS and OVH collectors |
| `okf_atlas/home/` | `atlas home`: the atlas home of a machine (ADR 0012) |
| `okf_atlas/schemas/` | the shared contract: type schemas, export format, consumer contract, link-layer format, writing guide |
| `plugins/atlas/` | the Claude Code plugin `atlas`, listed by `.claude-plugin/marketplace.json` |
| `tests/` | the tests; every fixture is fictional |
| `tools/literal_scan.py`, `hooks/pre-push` | the company-literal guards (README, "Company literals") |
| `docs/adr/` | Architecture decision records: `NNNN-slug.md`, indexed by [`docs/adr/README.md`](docs/adr/README.md). They have no `Tasks` checklist. `okf_atlas/adr` links here so that the package ships them. |
| `docs/ci-fragment.md` | the GitLab pipeline an atlas copies |

## Decided and built

The ADRs are the reference; this table summarises them. Where it disagrees with an ADR, the ADR
wins and this table needs fixing. The ADRs carry no `Tasks` checklist, so "built" is not tracked
task by task here.

| Topic | ADR | Built now? |
| --- | --- | --- |
| What okf-atlas is | 0001 | Partly: code extracted from a working atlas, not released yet |
| OKF v0.2 bundle: layout, IDs and links | 0002 | Partly: not released yet |
| Entity types and per-type schemas | 0003 | Partly: not released yet |
| Provenance and freshness fields | 0004 | Partly: not released yet |
| Confidentiality and exports | 0005 | Partly: not released yet |
| Export distribution and consumer contract | 0006 | Partly: not released yet |
| Admin-run collection and infra-free CI | 0007 | Partly: not released yet; the GitHub collector ran for real on 2026-12-12 and 2026-12-20 |
| Stale detection and thresholds | 0008 | Partly: not released yet |
| Index, search and lint | 0009 | Partly: not released yet |
| Local paths | 0010 | Partly: not released yet |
| Forge key, citation prefix per atlas and export format 2.0 | 0011 | Partly: not released yet |
| Atlas home | 0012 | Partly: installed on a real machine from `file://` sources; `s3://` and `https://` tested with fakes only |
| Zones, relations across atlases, link layers | 0012, amendment of 2026-12-20 | Partly: real atlases declare zones and a real link layer is installed on one machine |

## Rules

- **No company literal.** No organisation name, host, group, project path, account name or
  enum value that only one atlas uses. Examples and fixtures are fictional. The CI job
  `literal-scan` and `hooks/pre-push` enforce it; their reports give positions, never values.
- **Standard library only**, Python 3.10 or later, in the package and in the plugin scripts.
- **Secrets stay out of files.** Collectors read credentials from the environment
  (`ATLAS_GITHUB_TOKEN`, `ATLAS_STALE_TOKEN`, `OVH_*`) or from the tool's own login (`glab`, an
  AWS profile); never print them, never write them, never pass them in argv.
- **Plugin `atlas`:** skills use `allowed-tools`, agents use `tools`; a skill `description` says
  when it applies, without `<` or `>`; any content change bumps `version` in
  `plugins/atlas/.claude-plugin/plugin.json` and in the catalog, with a line in
  `plugins/atlas/CHANGELOG.md`. The plugin `name` never changes once published.
- **Source repositories are read-only** for the plugin's agent and skills (see their files).
- **The atlas home of this machine is never touched by tests or development runs.** Tests get a
  temporary `$OKF_ATLAS_HOME` and `$HOME` (`tests/__init__.py`); try `atlas home` by hand only
  with `OKF_ATLAS_HOME` and `HOME` pointing to a scratch folder.
