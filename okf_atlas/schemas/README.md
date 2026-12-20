# schemas/

Role (ADR 0001): contract. It defines what an atlas entity may contain.

Planned content:
- `common.schema.json` and one schema per entity type (ADR 0003).
- Provenance and freshness fields `verified`, `sources`, `stale_after` and `generated`, added to `common.schema.json` (ADR 0004).
- `vocab/`: closed lists of customers (ICAO codes), vendors, tool categories and tags (ADR 0003).

Editing: hand-edited. Changes to this folder produce a new export version (ADR 0006).

Status:
- `entity-writing-guide.md` and `log-format.md` (ADR 0002).
- `common.schema.json` and one schema per type (ADR 0003), in JSON Schema 2020-12. Each type schema refers to the common one and rejects any key declared in neither. Three annotations are read by `ci/validate.py`: `x-vocab` (the value is a code of `vocab/<stem>.json`), `x-relation` (the value is an entity ID of the listed types) and `x-rules` (cross-field and cross-entity rules the schema cannot express; each entry is `{id, severity, fields, source, description}`, and an unknown `id` fails validation). The orphan rules (ADR 0009 §5) carry their table in the schema: `orphan-no-parent` (on `repo`) and `orphan-no-child` (on `product`, `service`, `tool`, `cloud-account`, `hosting-site`) also take `inbound`, the `<type>.<field>` relations that count as pointing to the entity, and `exempt`, the field values that exempt it (`lifecycle: decommissioned` on all, `archived: true` on `repo`, `kind: network-link`, `hosting_model: saas`). `repo` has no `inbound`: relations are stored on the child side (ADR 0003 §5), so `repo.part_of`, a list of one or more targets (amendment of 2026-11-14), is the only link from a repository to its services, tools or products (`repo.depends_on`, amendment of 2026-12-20, names the repositories and tools it depends on, and is not a parent link); `service` and `tool` have no `repos` field. Changing what counts as an orphan is a schema change, not a code change. `prod-deployment-unwatched` (on `deployment`, warning) reports a production deployment that no alert watches, directly or through the service or tool in its `of`.
- `vocab/`: customers, vendors, tool categories, tags, roles. See `vocab/README.md`.
- `examples/`: four fictional entities. They use fictional vocabulary codes, so the default validation skips this folder; `atlas validate --examples` checks them against the schemas.
- Provenance fields `verified`, `sources`, `stale_after` (required) and `generated` are strict in `common.schema.json` (ADR 0004).
- `export-format.md` is the format of the private and public exports and of `content_hash`; `consumer-contract.md` is what a consumer repo implements: fetching, `atlas.lock`, `<atlas>:<id>` citations, drift check (ADR 0006, contract 2 since ADR 0011).
- Every field carries its `publishable` marker (ADR 0005).
- `status` follows from other fields (ADR 0003 amendment of 2026-11-13): `deprecated` if and only if `lifecycle: decommissioned`; otherwise `stable` when `verified` holds a `human:` or `process:collect-` actor and `unconfirmed` is absent or empty; `draft` otherwise. A wrong `status` is an error of `ci/validate.py` (rule `draft-until-trusted-verification`); `ci/lib/status.py` holds the one implementation, shared with the collectors.
- `overlay.json`: the enum values specific to this atlas (ADR 0001, decision 8), for example `tool.origin: example-origin`. The type schemas are the shared contract and hold no value of one atlas; every reader of the schemas (`ci/validate.py`, `collect/lib/schema.py`, through `ci/lib/overlay.py`) merges the overlay into them, each value before `unknown`. A value already in the base enum, an unknown type or field, or a field without an enum fails the tools. The overlay is part of `schemas_digest`. Adding a value is a schema change, reviewed in a merge request (ADR 0003).
- `stale-thresholds.json`: days per entity type (ADR 0008 §1: 90 for `alert` and `deployment`, 180 for `cloud-account`, `hosting-site`, `repo` and `service`, 365 for `product` and `tool`). Exactly one positive integer per type, no other key besides `$comment`; `ci/lib/stale.py` reads it strictly, and collectors, `ci/validate.py` and `ci/stale_issues.py` all go through that reader. Changing a threshold does not move any existing `stale_after`: an entity takes the new value at its next verification (ADR 0008).
