# collect/lib

The code all collectors share (ADR 0007 decision 2). Python 3 standard library only. A collector calls its source API, builds one dict of fields per resource, and hands it to `Run`. Everything else is here.

Run collectors from the repository root as modules (`python3 -m collect.<source>…`): the library imports `ci.lib.frontmatter`, `ci.lib.bundle`, `ci.scan_secrets` and `ci.value_guard`, so the CI and the collectors share one reader and one rule set.

Tests: `tests/collect/` of the engine (`python3 -m unittest discover -s tests -t .`).

## Usage

```python
from collect.lib.run import Run, field_in
from collect.lib.ids import repo_id, gl_source

run = Run("gitlab", run_at=None, scope={"repo": None}, person_names=member_names)
for p in projects:                                    # from the GitLab API
    run.observe("repo",
                {"forge": "gitlab", "forge_id": p["id"], "resource": p["web_url"],
                 "default_branch": p["default_branch"], "last_activity": p["last_activity_at"],
                 "archived": p["archived"],
                 "title": p["name"], "description": "..."},   # initial: used on creation only
                sources=[gl_source(p["path_with_namespace"])],
                new_id=repo_id(p["path_with_namespace"]))
report = run.apply(dry_run=args.dry_run)              # dry run: computes everything, writes nothing
print(report.summary())                               # per-type counts and details, for the MR
run.write_log(report, "Refreshed GitLab repositories.", scope="repo")   # atlas/log.md
```

## API

| module | main names | guarantees |
|---|---|---|
| `run` | `Run(collector, *, atlas_dir, schemas_dir, fields_path, run_at, stale_days, person_names, scope, declaration)`; `.observe(type, fields, sources, new_id=None, unconfirmed=(), reasons=None)`; `.plan(dry_run=True) -> (ops, report)`; `.apply(dry_run=False) -> Report`; `.write_log(report, summary, scope="all", decommissioned=None, note=None) -> str`; `field_in(field, values)` | `observe` raises on an undeclared field (`UndeclaredFieldError`), a value the schema rejects, a missing natural key, a source without the collector's prefix (`ObservationError`), and anything `redact` refuses. Matching is by natural key only. Each file is written atomically. Same input and same `run_at` give byte-identical files. |
| `fields` | `load(collector) -> Declaration`; `problems(raw, schemas_dir=None, folder=None) -> [str]`; `LIB_OWNED` | Every declared field exists in the type's schema; the natural key is collected; no field is both collected and initial; lib-owned fields cannot be declared. |
| `frontmatter` | `Editor(text, order)` with `.set(key, value)`, `.remove(key)`, `.text()`, `.expected`; `render_document(data, order, body="")`; `render_field`; `render_scalar` | Only the blocks of the fields set or removed change; every other line and the body stay byte-identical. Every output is re-read with `ci/lib/frontmatter.py` and must equal the intended data. |
| `redact` | `redact(type, fields, *, person_names=()) -> dict`; `check_string(s, names) -> rule or None`; `check_value(...)`; `normalize(value)`; `RedactionError(.entity_type, .field, .rule)` | Raises, never drops silently. The error names the field and the rule, never the value. |
| `provenance` | `merge_verified`, `merge_sources`, `status_for(lifecycle, verified, unconfirmed)`, `stale_after`, `stale_days`, `run_time`, `DEFAULT_STALE_DAYS` | See "Provenance" below. `status_for` is `ci/lib/status.py`, the rule `ci/validate.py` checks. |
| `entities` | `load_type(atlas_dir, type) -> [Entity]`; `build_index(entities, natural_key) -> Index`; `key_of`, `key_part` | A file that does not parse stops the run (`LoadError`): its key is unknown, so a duplicate could follow. |
| `ids` | `repo_id(gitlab_path)`, `cloud_account_id(name)`, `deployment_id(of, env, place=None)` (`place`: the explicit qualifier of ADR 0002 amendment of 2026-11-14), `entity_id(type, name)`, `slugify`, `check_id`; `gl_source`, `aws_source(account_name, region, api_call)`, `ovh_source` | IDs match the grammar of `ci/lib/bundle.py`; an ID with a 12-digit number or an IP is refused (IDs are publishable). `aws_source` refuses an account number and requires the API call. |
| `report` | `Report.summary()`, `.log_entry(summary, scope, decommissioned, note)`, `.has_errors()`; `append_log_entry(log_path, day, entry)` | Log entries follow `schemas/log-format.md`, hold counts only, and go under the right `## YYYY-MM-DD` heading, newest first. |
| `schema` | `type_info(type) -> TypeInfo` (`.order`, `.required`, `.enum(f)`, `.publishable`, `.check(f, v)`) | Key order of the entity writing guide §2.2; value check against the schema subset (type, enum, const, pattern, items). |

## `fields.json`

One per source folder (`collect/gitlab/`, `collect/aws/`, `collect/ovh/`); the format is in the docstring of `fields.py`. Per type: `natural_key`, `collected` (owned by the collector, rewritten at every run), `initial` (seeded only when the collector creates the entity, hand-written afterwards), `move_on_id_change` (the file follows the source's ID, old ID to `aliases`; `repo` only). Any other field is hand-written: refused in a collected dict, never touched in a file.

## What a run writes

- **Matched entity** (same natural key): the collected fields; `unconfirmed` loses the collected fields the run confirmed (and gains a collected field whose value is `unknown`); `status` is recomputed (see below); `verified`, `sources`, `stale_after`, `generated`. The ID is kept, except for a `move_on_id_change` type whose source path changed: the file moves and the old ID is appended to `aliases`.
- **New entity**: needs `new_id`. `owner`, when the collector does not give it, is the default team of the atlas (`defaults.owner` in `atlas.json`), with the source `defaults.owner_source` (ADR 0003, amendment of 2026-11-19). Other required fields the collector does not give are `unknown` when the schema allows it (enums) and listed in `unconfirmed`, with one `# Open questions` bullet each. An initial field the collector supplies but names in `observe(unconfirmed=...)` (a placeholder, a deduction) keeps its value and is listed too. The bullet says "not given by the <collector> collector; set it by hand" for a defaulted field, "seeded by the <collector> collector from the source; review it" for a supplied one, or the collector's own text from `observe(reasons={field: why})` (one line, redacted like a field, only for fields of `unconfirmed`).
- **`status`** (ADR 0003 amendment of 2026-11-13), computed on the entity as written, after its final `unconfirmed` (hand-written entries included): `deprecated` if and only if `lifecycle: decommissioned`; `stable` if `verified` holds a `human:` or `process:collect-` actor (the collector's own entry always counts) and `unconfirmed` is empty; `draft` otherwise. A created entity with an `unknown` field is therefore `draft`, and a matched one goes from `draft` to `stable` only when the run confirms its last unconfirmed field. A required field with no unknown value (`deployment.of`, `alert.watches`, `hosting-site.operator`…) must come as an initial field, or the resource is skipped and reported.
- **Not seen**: an existing entity in `scope` with a complete natural key, not decommissioned, that no observation matched. Reported, never modified (ADR 0007 decision 5).
- **Never resolved automatically**: slug collisions (an ID already used, an alias of another entity, or one ID computed for two resources), duplicate natural keys, the same key observed twice with different values. Reported; nothing is written for them.

## Provenance

- A run is one instant (`run_at`, default now in UTC, to the second). Every `verified[0].at`, `generated.at` and the base of `stale_after` in the run is that instant.
- `verified`: the collector's entry goes first. If the newest entry is already this collector's, its `at` is refreshed instead of adding a second one, so repeated runs do not push a `human:` check out of the three kept entries. A `run_at` older than the entity's newest verification is refused.
- `stale_after` = `run_at` + the type threshold. The thresholds come from `schemas/stale-thresholds.json` through `ci/lib/stale.py` (ADR 0008; a missing or malformed file is a `ProvenanceError`), overridable per run with `Run(stale_days=…)`. A changed threshold applies to the entities a run verifies; it does not move the `stale_after` of the others.
- `sources`: entries with another prefix are kept in place; an entry with the collector's prefix is updated if emitted again (a hand-written `id` is kept, since a body footnote may cite it), dropped if not emitted and without `id`, kept if it has an `id`; new entries are appended.

## Resuming

There is no ledger (ADR 0007 decision 6). Re-running is safe: unchanged input and the same `run_at` give no diff; a later `run_at` changes three lines per file. To finish a run cut short (one AWS account or region at a time), run again on the remaining subset with a `scope` restricted to it (`field_in("account", [...])`), so that the rest is not reported as not seen. Pass `scope={type: False}` when a partial run must not report disappearance at all (alerts, which have no account field).
