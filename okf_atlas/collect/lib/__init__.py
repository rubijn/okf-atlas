"""Shared library of the atlas collectors (ADR 0007 decision 2). Standard library only.

Modules (see README.md in this folder):

- `paths`: repository locations (`atlas/`, `schemas/`, `collect/<source>/fields.json`).
- `schema`: field order, required fields, enums and value checks read from `schemas/`.
- `fields`: the per-collector declaration of collected fields (`fields.json`).
- `ids`: slug and ID helpers (ADR 0002 and its amendment), source locators (ADR 0004 §3).
- `frontmatter`: deterministic YAML rendering and in-place editing that preserves
  every line the collector does not own.
- `redact`: refusal of secrets, e-mails, local paths, Vault links, personal names.
- `provenance`: `verified`, `sources`, `stale_after`, `generated`, `status`.
- `entities`: loading of existing entities and their natural-key index.
- `report`: run report, per-type counts and the `atlas/log.md` entry.
- `run`: `Run`, the entry point a collector uses.
"""
