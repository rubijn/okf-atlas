"""Shared helpers for the ci/ scripts (Python standard library only, ADR 0009).

- `frontmatter`: strict reader for the YAML subset of the entity writing guide.
- `schemas`: field definitions and `publishable` markers of `schemas/*.schema.json`.
- `bundle`: discovery of entity files in the OKF bundle (`atlas/`).
- `status`: the `status` rule (draft / stable / deprecated), shared with `collect/lib`.
"""
