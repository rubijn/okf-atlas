"""The GitLab collector run and its command line (ADR 0007).

    atlas collect gitlab --dry-run              # every group, writes nothing
    atlas collect gitlab                        # every group, writes atlas/
    atlas collect gitlab --group example-group       # one group and its subgroups

When the forge entry of atlas.json lists `groups` or `users`, "every group"
means those groups (with their subgroups) and those users' own projects.

Fetching (`api.fetch`) is separate from the run (`collect_projects`), which
takes the fetched data and is tested without network.
"""
from __future__ import annotations

import argparse
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

from okf_atlas.collect.lib import entities, ids, paths
from okf_atlas.collect.lib.redact import RedactionError
from okf_atlas.collect.lib.run import ObservationError, Run

from . import api, config as config_mod, mapping


class Outcome:
    """What a run did, beyond the library report. Counts and project IDs only."""

    def __init__(self):
        self.listed = 0
        self.archived = 0
        self.skips = []                 # mapping.Skip
        self.replaced = []              # (gitlab_id, new_id, field, rule)
        self.groups = Counter()         # top-level group path -> observed projects
        self.names = 0
        self.names_left_out = 0         # organisation names
        self.not_persons_left_out = 0   # not-person-names.json
        self.users_listed = True
        self.excluded_with_entity = []  # gitlab_id of excluded projects that have an entity
        self.skipped_with_entity = []   # (gitlab_id, reason): other skipped projects with an entity
        self.kind_deduced = 0           # created entities whose kind came from kind-by-group.json

    def count(self, reason: str) -> int:
        return sum(1 for s in self.skips if s.reason == reason)


def _scope(host: str, group, excluded: dict, skipped=frozenset(), namespaces=()):
    """Which existing entities the run covers for the not-seen report: those of
    `group`, else those of `namespaces` (the groups and users of the forge
    entry), else every one; minus those of excluded projects and of the
    projects the run listed but skipped. `skipped` is read when the run
    applies, so the caller may fill it after building the predicate."""
    in_group = (mapping.in_group(host, group) if group
                else mapping.in_namespaces(host, namespaces) if namespaces else None)

    def pred(ent) -> bool:
        if ent.data.get("forge") != mapping.FORGE:
            return False            # a repository of another forge: not this run's
        key = entities.key_part(ent.data.get("forge_id"))
        if key in excluded or key in skipped:
            return False            # GitLab returned it: it is not "not seen"
        return in_group is None or in_group(ent)
    return pred


def collect_projects(data: dict, *, atlas_dir, host: str, group: str = None,
                     run_at=None, dry_run: bool = False, schemas_dir=None, write_log: bool = True,
                     config: config_mod.Config = None, personal: str = "skip", namespaces=()):
    """Map and write. `data` is what `api.fetch` returns; `config` defaults to
    the committed data files (`config.load()`). `personal` and `namespaces`
    come from the forge entry: `collect` takes the projects of user accounts,
    and `namespaces` are the groups and users the run read. Returns
    (report, outcome, log entry text)."""
    if config is None:
        config = config_mod.load(schemas_dir=schemas_dir)
    projects = sorted(data["projects"],
                      key=lambda p: p["id"] if isinstance(p.get("id"), int) else -1)
    archived_ids = set(data.get("archived_ids") or ())
    out = Outcome()
    out.listed = len(projects)
    out.users_listed = data.get("users") is not None
    deny = mapping.person_names(data.get("users"), projects, host, config.not_persons, personal)
    names = deny.names
    out.names, out.names_left_out, out.not_persons_left_out = (len(names), deny.organisation,
                                                               deny.not_persons)

    skipped_ids = set()     # filled below, read by the scope when the run applies
    run = Run("gitlab", atlas_dir=atlas_dir, schemas_dir=schemas_dir, run_at=run_at,
              person_names=names,
              scope={"repo": _scope(host, group, config.excluded, skipped_ids, namespaces)})
    existing = {entities.key_part(e.data.get("forge_id"))
                for e in entities.load_type(atlas_dir, "repo")
                if e.data.get("forge") == mapping.FORGE}
    out.excluded_with_entity = sorted(g for g in config.excluded if g in existing)

    created_by = {}
    for p in projects:
        archived = p.get("id") in archived_ids
        out.archived += archived
        m = mapping.map_project(p, archived=archived, names=names, schemas_dir=schemas_dir,
                                config=config, personal=personal)
        if isinstance(m, mapping.Skip):
            out.skips.append(m)
            continue
        if m.empty and m.gitlab_id not in existing:
            # default_branch is required and has no unknown value (ADR 0003 amendment 3).
            out.skips.append(mapping.Skip(m.gitlab_id, mapping.EMPTY))
            continue
        try:
            run.observe("repo", m.fields, m.sources, new_id=m.new_id, unconfirmed=m.unconfirmed,
                        reasons=dict(m.reasons))
        except RedactionError as e:
            out.skips.append(mapping.Skip(m.gitlab_id, mapping.REDACTION,
                                          f"field {e.field}, rule {e.rule}"))
            continue
        except ObservationError as e:   # schema problems; the message holds no value
            out.skips.append(mapping.Skip(m.gitlab_id, mapping.INVALID, str(e)))
            continue
        except ValueError as e:         # IdError and others may echo a value: class only
            out.skips.append(mapping.Skip(m.gitlab_id, mapping.INVALID, type(e).__name__))
            continue
        out.groups[m.top_group] += 1
        created_by[m.new_id] = m

    skipped_ids.update(s.gitlab_id for s in out.skips)
    out.skipped_with_entity = [(s.gitlab_id, s.reason) for s in out.skips
                               if s.gitlab_id in existing and s.reason != mapping.EXCLUDED
                               and s.reason not in mapping.ERROR_REASONS]
    report = run.apply(dry_run=dry_run)
    tr = report.t("repo")
    for s in out.skips:
        if s.reason in mapping.ERROR_REASONS:
            tr.skipped.append((f"gitlab_id={s.gitlab_id}", f"{s.reason}: {s.detail}"))
    for gid in out.excluded_with_entity:
        tr.warnings.append(f"gitlab_id={gid}: excluded by collect/gitlab/exclude.json but an "
                           "entity exists; left untouched and not reported as not seen")
    for gid, reason in out.skipped_with_entity:
        tr.warnings.append(f"gitlab_id={gid}: not collected ({reason}) but an entity exists; "
                           "left untouched and not reported as not seen")
    for new_id in tr.created:
        m = created_by.get(new_id)
        out.kind_deduced += bool(m and m.kind_group)
        for field, rule in (m.replaced if m else ()):
            out.replaced.append((m.gitlab_id, new_id, field, rule))
            tr.warnings.append(f"{new_id}: {field} from GitLab refused by redaction rule {rule}; "
                               "a neutral value was seeded and listed in unconfirmed")

    not_collected = []
    for reason, label in ((mapping.EXCLUDED, "excluded"),
                          (mapping.PERSONAL, "in personal namespaces"),
                          (mapping.PENDING_DELETION, "pending deletion"),
                          (mapping.EMPTY, "empty without a default branch")):
        n = out.count(reason)
        if n:
            not_collected.append(f"{n} {label}")
    note = f"{out.listed} projects listed"
    if not_collected:
        note += ", not collected: " + ", ".join(not_collected)
    if out.replaced:
        note += f"; {len(out.replaced)} seeded values replaced after redaction"
    if out.kind_deduced:
        note += f"; kind deduced from the GitLab group for {out.kind_deduced} new entities"
    if group:
        scope_label = "repo/" + "/".join(ids.gitlab_segment(s) for s in group.strip("/").split("/")) + "/"
        summary = "Refreshed the GitLab repositories of one group and its subgroups."
    elif namespaces:
        scope_label = "repo"
        summary = "Refreshed the GitLab repositories of the groups and users of atlas.json."
    else:
        scope_label = "repo"
        summary = "Refreshed the GitLab repositories of every group."
    entry = (run.write_log(report, summary, scope=scope_label, note=note) if write_log
             else report.log_entry(summary, scope_label, None, note))
    return report, out, entry


def describe(out: Outcome, requests: int = None, seconds: float = None) -> str:
    """Collector lines printed after the library summary. No name, no value."""
    lines = [f"gitlab: {out.listed} projects listed ({out.archived} archived)"
             + (f", {requests} GET requests" if requests is not None else "")
             + (f", {seconds:.0f} s" if seconds is not None else "")]
    lines.append(f"  not collected: {out.count(mapping.EXCLUDED)} excluded "
                 f"(collect/gitlab/exclude.json), {out.count(mapping.PERSONAL)} in personal namespaces, "
                 f"{out.count(mapping.PENDING_DELETION)} pending deletion, "
                 f"{out.count(mapping.EMPTY)} new and empty (no default branch)")
    lines.append(f"  skipped (errors): {out.count(mapping.REDACTION)} by redaction, "
                 f"{out.count(mapping.INVALID)} invalid (listed above as skipped)")
    if out.excluded_with_entity:
        lines.append(f"  excluded projects with an existing entity (left untouched): "
                     f"{len(out.excluded_with_entity)}")
    lines.append(f"  seeded values replaced after redaction: {len(out.replaced)}")
    lines.append(f"  kind deduced from the GitLab group (new entities): {out.kind_deduced}")
    lines.append(f"  person-name deny list: {out.names} entries in memory, "
                 f"{out.names_left_out} organisation names and {out.not_persons_left_out} "
                 "not-person names left out"
                 + ("" if out.users_listed else "; users not listed, personal namespaces only"))
    if out.groups:
        lines.append("  observed per top-level group: "
                     + ", ".join(f"{g} {n}" for g, n in sorted(out.groups.items())))
    return "\n".join(lines)


def _run_at(text):
    if text is None:
        return None
    try:
        at = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise argparse.ArgumentTypeError("--run-at needs an ISO 8601 timestamp") from None
    if at.tzinfo is None:
        raise argparse.ArgumentTypeError("--run-at needs an explicit UTC offset")
    return at


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="atlas collect gitlab",
        description="Collect repo entities from the GitLab API, GET only (ADR 0007). "
                    "Needs glab logged in to the host.")
    ap.add_argument("--dry-run", action="store_true",
                    help="compute and report everything, write nothing")
    ap.add_argument("--group", help="collect one group and its subgroups (full path); "
                                    "entities outside it are not reported as not seen")
    ap.add_argument("--root", default=None,
                    help="atlas root (default: the working directory or the first parent "
                         "that holds atlas.json)")
    ap.add_argument("--atlas", default=None,
                    help="bundle to write (default: atlas/ of the atlas root)")
    ap.add_argument("--host", default=None,
                    help="GitLab host (default: forges.gitlab.host of atlas.json)")
    ap.add_argument("--run-at", type=_run_at,
                    help="run instant, ISO 8601 with offset (default: now); "
                         "the same instant and data give no diff")
    args = ap.parse_args(argv)

    try:
        paths.set_root(args.root)
    except (paths.RootError, paths.ConfigError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    atlas_dir = Path(args.atlas) if args.atlas else paths.atlas_dir()
    if not (atlas_dir / "index.md").is_file():
        print(f"error: {atlas_dir} is not an atlas bundle (no index.md)", file=sys.stderr)
        return 2
    forge = paths.config().forges.get(mapping.FORGE)
    if forge is None:
        print(f"error: atlas.json declares no forge `{mapping.FORGE}`", file=sys.stderr)
        return 2
    # `collect` with `users`: an explicit choice of the atlas (ADR 0005, ADR 0001 decision 7).
    host = args.host or forge.host
    namespaces = () if args.group else tuple(forge.groups) + tuple(forge.users)
    try:
        config = config_mod.load()
    except config_mod.ConfigError as e:
        print(f"error: collect/gitlab/{e}; nothing read, nothing written", file=sys.stderr)
        return 2
    gl = api.GitLab(host)
    start = time.monotonic()
    try:
        data = api.fetch(gl, args.group, forge.groups, forge.users)
    except api.GitLabError as e:
        print(f"error: {e}; nothing written", file=sys.stderr)
        return 2
    report, out, entry = collect_projects(data, atlas_dir=atlas_dir, host=host,
                                          group=args.group, run_at=args.run_at,
                                          dry_run=args.dry_run, config=config,
                                          personal=forge.personal_namespaces,
                                          namespaces=namespaces)
    del data  # raw API responses never leave memory
    print(report.summary())
    print(describe(out, gl.requests, time.monotonic() - start))
    print("log entry" + (" (not written, dry run)" if args.dry_run else "") + ":")
    print(entry)
    return 1 if report.has_errors() else 0
