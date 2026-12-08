# okf-atlas

**okf-atlas** is the engine behind a *technical atlas*: a knowledge base of Markdown entity files (tools, repositories, cloud accounts, deployments, services, alerts…) written in the Open Knowledge Format (OKF v0.2) and read first by AI agents.

It provides:

- the per-type JSON schemas, and an overlay mechanism for the enum values of one atlas;
- a validator and linter, and a generated index for retrieval;
- collectors that refresh facts from forges and cloud providers without ever overwriting hand-written fields;
- versioned private and public exports (`okf-atlas-export` 2.x) that consumer repositories pin and drift-check.

Each atlas is a separate repository, configured by its own `atlas.json`. This repository holds only the shared, neutral tooling. Python standard library only. MIT licence.

## Status

Being extracted from a working atlas; nothing is released yet. The first release, `v1.0`, will read and write the export format 2.0 only. Until then, this repository holds the guards below and the code arrives by pull request.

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
python3 -m unittest discover -s tests       # tests
python3 tools/literal_scan.py --file <list> # the literal scan, by hand
```
