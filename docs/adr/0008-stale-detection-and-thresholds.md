# ADR 0008: Stale detection and thresholds

- Status: Accepted
- Date: 2026-11-12

## Context

An atlas holds several hundred entities and is refreshed by admins running collectors by hand (ADR 0007). Without a reminder, entities age silently. Inventories kept by hand with one date per file and a manual review rule go stale within weeks.

Every entity carries `stale_after` (ADR 0004). Entity types age at different speeds: a deployment changes with every release, a third-party tool rarely.

A collector verifies hundreds of entities on the same day, so they also become stale on the same day.

## Decision

1. **Thresholds per type** live in the atlas's `schemas/stale-thresholds.json`, one positive number of days for each entity type, and no other type. Initial values:

   | type | threshold |
   |---|---|
   | `deployment` | 90 days |
   | `alert` | 90 days |
   | `repo` | 180 days |
   | `service` | 180 days |
   | `cloud-account` | 180 days |
   | `hosting-site` | 180 days |
   | `tool` | 365 days |
   | `product` | 365 days |

2. **Definition.** An entity is stale when `now >= stale_after`. Entities with `lifecycle: decommissioned` are exempt.
3. **Scheduled job.** A scheduled pipeline of the atlas repository runs weekly (`atlas stale`), reads the frontmatter only, and needs no infrastructure access.
4. **One issue per type.** The job keeps at most one open issue per entity type in the atlas repository, titled `Stale entities: <type>`, with the label of `stale.label` in `atlas.json`:
   - the body lists the stale entities as checkboxes, oldest first, with their `stale_after` date and the collector that refreshes them ("hand-written" when no collector declares the type);
   - the job updates the body on each run, only when it changed;
   - the job closes the issue when the list is empty and opens a new one when entities become stale again; a closed issue is never reopened.
5. **Exports are not blocked.** A stale entity is still exported; its `stale_after` travels with it so consumers and agents can see it.
6. **Reporting.** The job also writes the stale count per type to the pipeline summary.

## Consequences

- At most one issue per type is open at any time; each maps to a concrete action (re-run a collector, or review hand-written entities).
- Individual stale entities are not assignable on their own.
- The job needs a token of the atlas repository allowed to create and edit issues: a forge permission, not an infrastructure access. The engine talks to the GitLab issues API today.
- Thresholds are initial values; changing one does not move existing `stale_after` dates until the next verification.
- Volatile facts are kept out of the schemas (ADR 0003), so a 90-day cycle on deployments is realistic.
- The validator reports a passed `stale_after` as a warning only (`stale-after-passed`); it never fails a pipeline without `--strict`.

## Rejected options

- **One issue per stale entity.** After a full collection it opens hundreds of issues on the same day.
- **One issue per entity with a cap per run.** Avoids the flood but hides the real backlog behind the cap.
- **One issue per collector.** Matches the unit of work, but hand-written entities have no collector, and one type can be fed by two collectors.
- **Failing the pipeline on stale entities.** It blocks every unrelated merge request and the exports.
- **A single threshold for all types.** Either too short for tools or too long for deployments.
