"""`Run`: what a collector calls (ADR 0007 decisions 3 to 8).

    from okf_atlas.collect.lib.run import Run
    from okf_atlas.collect.lib.ids import repo_id, gl_source

    run = Run("gitlab", run_at=None, scope={"repo": None})
    for p in projects:                                  # from the GitLab API
        run.observe("repo",
                    {"forge": "gitlab", "forge_id": p["id"], "resource": p["web_url"], ...},
                    sources=[gl_source(p["path_with_namespace"])],
                    new_id=repo_id(p["path_with_namespace"]))
    report = run.apply(dry_run=args.dry_run)
    print(report.summary())
    run.write_log(report, "Refreshed GitLab repositories.", scope="repo")

* `observe` refuses undeclared fields, values the schema rejects, and anything
  `redact` refuses; it raises, so nothing wrong is written. Observing the same
  natural key twice merges the two (their `sources` are joined) if the fields
  are equal, and skips the entity otherwise.
* `plan` loads the existing entities of every observed or scoped type, matches
  by natural key, computes every file, and writes nothing. `apply(dry_run=True)`
  is `plan` plus the report. `apply()` writes the files, each atomically.
* Not seen: an existing entity of a covered type with a complete natural key,
  not decommissioned, inside `scope`, that no observation matched. Reported only.
* Re-running is safe: with the same `run_at` and the same source data a second
  run writes byte-identical files; with a later `run_at` only `verified[0].at`,
  `stale_after` and `generated.at` change. There is no ledger of processed
  resources (ADR 0007 decision 6). To resume a run cut short (one AWS account
  or region at a time), run again on the remaining subset with a `scope`
  restricted to it, so that the rest is not reported as not seen.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Callable, NamedTuple, Optional

from okf_atlas.ci.value_guard import check_values

from . import entities, fields as fields_mod, frontmatter, ids, paths, provenance, redact, schema
from .report import Report, append_log_entry

# Lib-written fields checked against the schema before a file is written.
# The owning team written on a new entity when the collector gives no owner,
# and its source, are `defaults.owner` and `defaults.owner_source` of
# atlas.json (ADR 0003, amendment of 2026-11-19; ADR 0001, decision 7).

_LIB_FIELDS = ("type", "status", "aliases", "unconfirmed", "verified", "sources",
               "stale_after", "generated")
_PROVENANCE_ONLY = frozenset({"verified", "stale_after", "generated"})


class UndeclaredFieldError(ValueError):
    pass


class ObservationError(ValueError):
    pass


class Observation(NamedTuple):
    type: str
    key: tuple
    fields: dict
    sources: list
    new_id: Optional[str]
    unconfirmed: tuple
    reasons: tuple = ()     # ((field, why), ...): Open questions text of seeded guesses


class Op(NamedTuple):
    action: str             # "create" or "update"
    type: str
    id: str
    path: Path
    text: str
    old_id: Optional[str]   # set for an update; differs from id on a move
    old_path: Optional[Path]
    old_text: Optional[str]


def field_in(field: str, values) -> Callable:
    """Scope predicate: the entity's `field` is one of `values`
    (for example `field_in("account", ["cloud-account/example-dev"])`)."""
    allowed = set(values)
    return lambda ent: entities.key_part(ent.data.get(field)) in allowed


class Run:
    def __init__(self, collector: str, *, atlas_dir=None, schemas_dir=None, fields_path=None,
                 run_at=None, stale_days=None, person_names=(), scope=None, declaration=None):
        """
        collector    -- folder name under collect/ (gitlab, aws, ovh)
        run_at       -- datetime with offset; default now (UTC). Every timestamp
                        written by the run is this instant.
        stale_days   -- int or {type: int}; default `schemas/stale-thresholds.json`
                        (ADR 0008).
        person_names -- deny list for redaction (names of people seen in the API).
        scope        -- {type: predicate(Entity) -> bool | None | False}: which
                        existing entities the run covers, for the not-seen report.
                        None = every entity of the type; False = report nothing.
                        A type listed here is covered even if nothing is observed.
        """
        self.atlas_dir = Path(atlas_dir or paths.atlas_dir())
        self.schemas_dir = schemas_dir
        self.decl = declaration or fields_mod.load(collector, fields_path, schemas_dir)
        self.at = provenance.run_time(run_at)
        self.at_text = provenance.format_ts(self.at)
        self.stale_days = stale_days
        self.person_names = tuple(person_names)
        self.scope = dict(scope or {})
        for t in self.scope:
            self.decl.type(t)
        self._obs: dict = {}        # type -> {key: Observation}
        self._conflicts: dict = {}  # type -> set of keys
        self._plan = None

    # -- input -------------------------------------------------------------------

    def observe(self, entity_type: str, fields: dict, sources, new_id: str = None,
                unconfirmed=(), reasons=None) -> Observation:
        """Record one resource seen in the source.

        fields      -- collected fields, plus `initial` fields used only if the
                       entity is created. A None value removes a collected field.
        sources     -- list of resource strings or {resource, id?, title?} dicts,
                       each starting with the collector's source prefix.
        new_id      -- the ID the resource would get (ids.repo_id, ids.entity_id...).
                       Required to create; used to move when move_on_id_change.
        unconfirmed -- names of `initial` fields whose seeded value is a guess;
                       listed in `unconfirmed` of a created entity.
        reasons     -- {field: why} for fields of `unconfirmed`: the text of the
                       field's `# Open questions` bullet in a created entity
                       (one line, no final period; redacted like a field).
                       Without it the bullet says the value was seeded from
                       the source and must be reviewed.
        """
        td = self.decl.type(entity_type)
        info = schema.type_info(entity_type, self.schemas_dir)
        undeclared = sorted(set(fields) - td.allowed())
        if undeclared:
            raise UndeclaredFieldError(
                f"{self.decl.collector}: field(s) {undeclared} are not declared for {entity_type} "
                f"in collect/{self.decl.collector}/fields.json; hand-written fields are never "
                "written by a collector")
        clean = redact.redact(entity_type, fields, person_names=self.person_names,
                              schemas_dir=self.schemas_dir)
        for f, v in clean.items():
            if v is None:
                if f in td.natural_key:
                    raise ObservationError(f"{entity_type}.{f}: natural key field is missing")
                continue
            problems = info.check(f, v)
            if problems:
                raise ObservationError(f"{entity_type}: " + "; ".join(problems))
        missing = [f for f in td.natural_key if clean.get(f) is None]
        if missing:
            raise ObservationError(f"{entity_type}: natural key field(s) {missing} missing")
        key = tuple(entities.key_part(clean[f]) for f in td.natural_key)
        if new_id is not None:
            ids.check_id(new_id, entity_type)
            # The ID is publishable: a personal namespace or a name must not leak into it.
            redact.check_value(entity_type, "id", new_id, publishable=True,
                               person_names=self.person_names)
        srcs = self._sources(entity_type, sources, info)
        for u in unconfirmed:
            if u not in td.initial:
                raise ObservationError(f"{entity_type}: unconfirmed {u!r} must be an initial field")
        why = self._reasons(entity_type, reasons, unconfirmed)
        ob = Observation(entity_type, key, clean, srcs, new_id, tuple(unconfirmed), why)
        self._plan = None
        per_type = self._obs.setdefault(entity_type, {})
        prev = per_type.get(key)
        if prev is None:
            per_type[key] = ob
            return ob
        if ((prev.fields, prev.new_id, prev.unconfirmed, prev.reasons)
                != (ob.fields, ob.new_id, ob.unconfirmed, ob.reasons)):
            self._conflicts.setdefault(entity_type, set()).add(key)
            return ob
        merged = list(prev.sources) + [s for s in ob.sources
                                       if s["resource"] not in {p["resource"] for p in prev.sources}]
        per_type[key] = prev._replace(sources=merged)
        return per_type[key]

    def _reasons(self, entity_type: str, reasons, unconfirmed) -> tuple:
        out = []
        for f, why in sorted((reasons or {}).items()):
            if f not in unconfirmed:
                raise ObservationError(f"{entity_type}: reason given for {f!r}, which is not in "
                                       "unconfirmed")
            if not isinstance(why, str) or not why.strip() or "\n" in why or "\r" in why:
                raise ObservationError(f"{entity_type}: the reason for {f!r} must be one "
                                       "non-empty line")
            redact.check_value(entity_type, f"reasons.{f}", why, publishable=False,
                               person_names=self.person_names)
            out.append((f, why.strip().rstrip(".")))
        return tuple(out)

    def _sources(self, entity_type: str, sources, info) -> list:
        out = []
        if isinstance(sources, (str, dict)):
            sources = [sources]
        for s in sources or []:
            entry = {"resource": s} if isinstance(s, str) else dict(s)
            entry = redact.normalize(entry, "sources")
            res = entry.get("resource")
            if not isinstance(res, str) or not res.startswith(self.decl.source_prefix):
                raise ObservationError(f"{entity_type}: every source must start with "
                                       f"{self.decl.source_prefix!r}")
            redact.check_value(entity_type, "sources", entry, publishable=False,
                               person_names=self.person_names)
            if check_values(res):
                raise redact.RedactionError(entity_type, "sources.resource", "account-id-in-source")
            out.append(entry)
        if not out:
            raise ObservationError(f"{entity_type}: at least one source is required (ADR 0004)")
        problems = info.check("sources", out)
        if problems:
            raise ObservationError(f"{entity_type}: " + "; ".join(problems))
        return out

    # -- planning ----------------------------------------------------------------

    def covered_types(self) -> list:
        return sorted(set(self._obs) | set(self.scope))

    def plan(self, dry_run: bool = True):
        """(ops, report). Computes every file; writes nothing."""
        report = Report(self.decl.collector, self.decl.actor, self.at_text, dry_run=dry_run)
        ops = []
        for t in self.covered_types():
            ops += self._plan_type(t, report)
        self._plan = ops
        return ops, report

    def _plan_type(self, t: str, report: Report) -> list:
        td = self.decl.type(t)
        info = schema.type_info(t, self.schemas_dir)
        tr = report.t(t)
        ents = entities.load_type(self.atlas_dir, t)
        idx = entities.build_index(ents, td.natural_key)
        tr.unkeyed.extend(sorted(idx.unkeyed))
        for k, dup_ids in sorted(idx.duplicates.items(), key=lambda kv: kv[1]):
            tr.duplicates.append((entities.format_key(td.natural_key, k), dup_ids))
        observed = self._obs.get(t, {})
        conflicts = self._conflicts.get(t, set())

        decisions, claimed = [], {}
        for key, ob in observed.items():
            fmt = entities.format_key(td.natural_key, key)
            if key in conflicts:
                tr.skipped.append((fmt, "observed several times with different values"))
                continue
            if key in idx.duplicates:
                continue  # reported under duplicates
            ent = idx.by_key.get(key)
            if ent is not None:
                target = ent.id
                if ob.new_id and ob.new_id != ent.id:
                    if td.move_on_id_change:
                        target = ob.new_id
                    else:
                        tr.warnings.append(f"{ent.id}: the source would give the ID {ob.new_id}; "
                                           "kept (slugs never change for cosmetic reasons)")
                if ent.data.get("lifecycle") == "decommissioned":
                    tr.warnings.append(f"{ent.id}: decommissioned but found again in the source")
            elif ob.new_id is None:
                tr.skipped.append((fmt, "new entity without an ID"))
                continue
            else:
                target = ob.new_id
            decisions.append((ob, ent, target, fmt))
            claimed.setdefault(target, []).append(key)

        ops = []
        for ob, ent, target, fmt in decisions:
            if ent is None or target != ent.id:
                reason = None
                if len(claimed[target]) > 1:
                    reason = "the same ID is computed for several resources of this run"
                elif target in idx.ids or (self.atlas_dir / (target + ".md")).exists():
                    reason = "the ID belongs to another entity"
                elif target in idx.aliases and idx.aliases[target] != (ent.id if ent else None):
                    reason = "the ID is an alias of another entity (IDs are never reused)"
                if reason:
                    tr.collisions.append((f"{target} [{fmt}]", reason))
                    if ent is None:
                        continue
                    target = ent.id  # update in place, do not move
            try:
                if ent is None:
                    op = self._create(ob, target, td, info)
                    tr.created.append(target)
                else:
                    op, changed = self._update(ob, ent, target, td, info)
                    if target != ent.id:
                        tr.moved.append((ent.id, target))
                    (tr.updated if changed or target != ent.id else tr.unchanged).append(target)
                    if op.text != ent.text or target != ent.id:
                        tr.modified += 1
            except (provenance.ProvenanceError, frontmatter.WriteError, ObservationError) as e:
                tr.skipped.append((fmt, str(e)))
                continue
            ops.append(op)

        scope = self.scope.get(t)
        if scope is not False:
            seen = set(observed)
            for ent in ents:
                k = entities.key_of(ent.data, td.natural_key)
                if k is None or k in seen or k in idx.duplicates:
                    continue
                if ent.data.get("lifecycle") == "decommissioned":
                    continue
                if scope is not None and not scope(ent):
                    continue
                tr.not_seen.append(ent.id)
        return ops

    def _check_lib_fields(self, t: str, info, data: dict):
        problems = []
        for f in _LIB_FIELDS:
            if f in data:
                problems += info.check(f, data[f])
        if problems:
            raise ObservationError(f"{t}: " + "; ".join(problems))

    @staticmethod
    def _is_unknown(value) -> bool:
        """The value means unknown: the string, or a list holding it (rule
        unknown-listed-in-unconfirmed of ci/validate.py)."""
        return value == "unknown" or (isinstance(value, list) and "unknown" in value)

    def _unknown_fields(self, data: dict, names) -> list:
        return [f for f in names if self._is_unknown(data.get(f))]

    def _create(self, ob: Observation, new_id: str, td, info) -> Op:
        days = provenance.stale_days(ob.type, self.stale_days)
        data = {"type": ob.type}
        data.update({k: v for k, v in ob.fields.items() if v is not None})
        defaulted = []
        owner_defaulted = False
        for r in info.required:
            if r in data or r in _LIB_FIELDS:
                continue
            enum = info.enum(r)
            if r == "owner":
                data[r] = paths.config().default_owner
                owner_defaulted = True
            elif enum and "unknown" in enum:
                data[r] = "unknown"
                defaulted.append(r)
        missing = [r for r in info.required if r not in data and r not in _LIB_FIELDS]
        if missing:
            raise ObservationError(f"cannot create {new_id}: required field(s) {missing} have no "
                                   "value and no unknown value (supply them as initial fields)")
        flagged = set(defaulted) | set(ob.unconfirmed) | set(self._unknown_fields(data, data))
        unconfirmed = [f for f in info.order if f in flagged]
        verified = [{"by": self.decl.actor, "at": self.at_text}]
        data["status"] = provenance.status_for(data.get("lifecycle"), verified, unconfirmed)
        if unconfirmed:
            data["unconfirmed"] = unconfirmed
        data["verified"] = verified
        data["sources"] = list(ob.sources) + ([dict(paths.config().default_owner_source)] if owner_defaulted else [])
        data["stale_after"] = provenance.stale_after(self.at, days)
        data["generated"] = {"by": self.decl.actor, "at": self.at_text}
        self._check_lib_fields(ob.type, info, data)
        body = ""
        if unconfirmed:
            bullets, reasons = [], dict(ob.reasons)
            for f in unconfirmed:
                if f in reasons:
                    why = reasons[f]
                elif f in ob.unconfirmed:
                    why = f"seeded by the {self.decl.collector} collector from the source; review it"
                else:
                    why = f"not given by the {self.decl.collector} collector; set it by hand"
                bullets.append(f"- `{f}`: {why}.")
            body = "# Open questions\n\n" + "\n".join(bullets) + "\n"
        text = frontmatter.render_document(data, info.order, body)
        path = self.atlas_dir / (new_id + ".md")
        return Op("create", ob.type, new_id, path, text, None, None, None)

    def _update(self, ob: Observation, ent, target: str, td, info):
        days = provenance.stale_days(ob.type, self.stale_days)
        ed = frontmatter.Editor(ent.text, info.order, path=ent.id + ".md")
        old = dict(ent.data)
        for f in td.collected:
            if f in ob.fields:
                ed.set(f, ob.fields[f])
        confirmed = {f for f in td.collected
                     if ob.fields.get(f) is not None and not self._is_unknown(ob.fields.get(f))}
        unknown = set(self._unknown_fields(ob.fields, td.collected))
        uc = [u for u in (old.get("unconfirmed") or []) if u not in confirmed]
        uc += [f for f in info.order if f in unknown and f not in uc]
        ed.set("unconfirmed", uc)
        if target != ent.id:
            aliases = [a for a in (old.get("aliases") or []) if a != target]
            if ent.id not in aliases:
                aliases.append(ent.id)
            ed.set("aliases", aliases)
        verified = provenance.merge_verified(old.get("verified"), self.decl.actor, self.at)
        lifecycle = (ob.fields.get("lifecycle") if "lifecycle" in td.collected and "lifecycle" in ob.fields
                     else old.get("lifecycle"))
        # After the final unconfirmed (hand-written entries included) is known.
        ed.set("status", provenance.status_for(lifecycle, verified, uc))
        ed.set("verified", verified)
        ed.set("sources", provenance.merge_sources(old.get("sources"), ob.sources,
                                                   self.decl.source_prefix))
        ed.set("stale_after", provenance.stale_after(self.at, days))
        ed.set("generated", {"by": self.decl.actor, "at": self.at_text})
        text = ed.text()
        new = ed.expected
        self._check_lib_fields(ob.type, info, new)
        keys = (set(old) | set(new)) - _PROVENANCE_ONLY
        changed = any(old.get(k) != new.get(k) for k in keys)
        path = self.atlas_dir / (target + ".md")
        return Op("update", ob.type, target, path, text, ent.id, ent.path, ent.text), changed

    # -- output ------------------------------------------------------------------

    def apply(self, dry_run: bool = False) -> Report:
        """Plan, then write every file unless `dry_run`. Returns the report."""
        ops, report = self.plan(dry_run=dry_run)
        if not dry_run:
            for op in ops:
                _write(op)
        return report

    def write_log(self, report: Report, summary: str, scope: str = "all",
                  decommissioned: dict = None, note: str = None) -> str:
        """Append the run's entry to `atlas/log.md` (nothing in a dry run).
        Returns the entry text."""
        entry = report.log_entry(summary, scope, decommissioned, note)
        if not report.dry_run:
            append_log_entry(self.atlas_dir / "log.md", self.at.date().isoformat(), entry)
        return entry


def _atomic_write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name("." + path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.replace(tmp, path)


def _write(op: Op):
    moving = op.old_path is not None and op.old_path != op.path
    if (op.action == "create" or moving) and op.path.exists():
        raise FileExistsError(f"{op.id}: target file appeared during the run; nothing overwritten")
    if op.action == "update" and op.text == op.old_text and not moving:
        return
    _atomic_write(op.path, op.text)
    if moving:
        op.old_path.unlink()
