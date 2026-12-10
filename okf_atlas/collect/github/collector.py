"""The GitHub collector run and its command line (ADR 0007, amendment of 2026-12-08).

    atlas collect github --dry-run              # every owner of atlas.json, writes nothing
    atlas collect github                        # writes atlas/ and atlas/log.md
    atlas collect github --owner example-org    # one owner only

The forge is the entry of type `github` in the `forges` table of atlas.json
(`--forge KEY` when there are several). A read-only fine-grained token goes in
`$ATLAS_GITHUB_TOKEN`; without it, only public repositories can be read, at a
low rate. Fetching (`api.fetch`) is separate from the run (`collect_repos`),
which is tested without network.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from okf_atlas.collect.lib import entities, paths
from okf_atlas.collect.lib.redact import RedactionError
from okf_atlas.collect.lib.run import ObservationError, Run

from . import api, config as config_mod, mapping


class Outcome:
    """What a run did, beyond the library report. Counts and repository IDs only."""

    def __init__(self):
        self.listed = 0
        self.archived = 0
        self.skips = []
        self.replaced = []
        self.owners = Counter()
        self.excluded_with_entity = []
        self.skipped_with_entity = []   # (forge_id, reason): other skipped repositories with an entity

    def count(self, reason: str) -> int:
        return sum(1 for s in self.skips if s.reason == reason)


def owner_of(resource: str, host: str):
    """The owner login of a `resource` URL on `host`, or None."""
    try:
        u = urlsplit(str(resource))
    except ValueError:
        return None
    if (u.hostname or "").lower() != host.lower():
        return None
    parts = u.path.strip("/").split("/")
    return parts[0] if len(parts) == 2 and parts[0] else None


def _scope(forge: str, host: str, owners, excluded: dict, skipped=frozenset()):
    """The existing entities the run covers for the not-seen report: those of
    this forge and of the owners read, minus the excluded repositories and
    the repositories the run listed but skipped. `skipped` is read when the
    run applies, so the caller may fill it after building the predicate."""
    wanted = {o.lower() for o in owners}

    def pred(ent) -> bool:
        if ent.data.get("forge") != forge:
            return False
        key = entities.key_part(ent.data.get("forge_id"))
        if key in excluded or key in skipped:
            return False            # the forge returned it: it is not "not seen"
        owner = owner_of(ent.data.get("resource", ""), host)
        return owner is not None and owner.lower() in wanted
    return pred


def collect_repos(data: dict, *, atlas_dir, forge: str, host: str, owners,
                  include_private: bool = False, personal: str = "skip",
                  run_at=None, dry_run: bool = False, schemas_dir=None, write_log: bool = True,
                  config: config_mod.Config = None):
    """Map and write. `data` is what `api.fetch` returns. Returns
    (report, outcome, log entry text)."""
    if config is None:
        config = config_mod.load()
    repos = sorted(data["repos"], key=lambda r: r["id"] if isinstance(r.get("id"), int) else -1)
    out = Outcome()
    out.listed = len(repos)
    skipped_ids = set()     # filled below, read by the scope when the run applies
    run = Run("github", atlas_dir=atlas_dir, schemas_dir=schemas_dir, run_at=run_at,
              scope={"repo": _scope(forge, host, owners, config.excluded, skipped_ids)})
    existing = {entities.key_part(e.data.get("forge_id"))
                for e in entities.load_type(atlas_dir, "repo") if e.data.get("forge") == forge}
    out.excluded_with_entity = sorted(i for i in config.excluded if i in existing)
    created_by = {}
    for r in repos:
        out.archived += bool(r.get("archived"))
        m = mapping.map_repo(r, forge=forge, include_private=include_private, personal=personal,
                             schemas_dir=schemas_dir, config=config)
        if isinstance(m, mapping.Skip):
            out.skips.append(m)
            continue
        if m.empty and m.forge_id not in existing:
            out.skips.append(mapping.Skip(m.forge_id, mapping.EMPTY))
            continue
        try:
            run.observe("repo", m.fields, m.sources, new_id=m.new_id, unconfirmed=m.unconfirmed,
                        reasons=dict(m.reasons))
        except RedactionError as e:
            out.skips.append(mapping.Skip(m.forge_id, mapping.REDACTION,
                                          f"field {e.field}, rule {e.rule}"))
            continue
        except ObservationError as e:
            out.skips.append(mapping.Skip(m.forge_id, mapping.INVALID, str(e)))
            continue
        except ValueError as e:
            out.skips.append(mapping.Skip(m.forge_id, mapping.INVALID, type(e).__name__))
            continue
        out.owners[m.owner] += 1
        created_by[m.new_id] = m

    skipped_ids.update(s.forge_id for s in out.skips)
    out.skipped_with_entity = [(s.forge_id, s.reason) for s in out.skips
                               if s.forge_id in existing and s.reason != mapping.EXCLUDED
                               and s.reason not in mapping.ERROR_REASONS]
    report = run.apply(dry_run=dry_run)
    tr = report.t("repo")
    for s in out.skips:
        if s.reason in mapping.ERROR_REASONS:
            tr.skipped.append((f"forge_id={s.forge_id}", f"{s.reason}: {s.detail}"))
    for i in out.excluded_with_entity:
        tr.warnings.append(f"forge_id={i}: excluded by collect/github/exclude.json but an "
                           "entity exists; left untouched and not reported as not seen")
    for i, reason in out.skipped_with_entity:
        tr.warnings.append(f"forge_id={i}: not collected ({reason}) but an entity exists; "
                           "left untouched and not reported as not seen")
    for new_id in tr.created:
        m = created_by.get(new_id)
        for field, rule in (m.replaced if m else ()):
            out.replaced.append((m.forge_id, new_id, field, rule))
            tr.warnings.append(f"{new_id}: {field} from GitHub refused by redaction rule {rule}; "
                               "a neutral value was seeded and listed in unconfirmed")
    not_collected = [f"{out.count(r)} {label}" for r, label in (
        (mapping.EXCLUDED, "excluded"), (mapping.FORK, "forks"), (mapping.PRIVATE, "private"),
        (mapping.PERSONAL, "in personal namespaces"),
        (mapping.EMPTY, "empty without a default branch")) if out.count(r)]
    note = f"{out.listed} repositories listed"
    if not_collected:
        note += ", not collected: " + ", ".join(not_collected)
    if out.replaced:
        note += f"; {len(out.replaced)} seeded values replaced after redaction"
    summary = ("Refreshed the GitHub repositories of " +
               (f"{len(owners)} owners." if len(owners) != 1 else "one owner."))
    entry = (run.write_log(report, summary, scope="repo", note=note) if write_log
             else report.log_entry(summary, "repo", None, note))
    return report, out, entry


def describe(out: Outcome, requests: int = None, seconds: float = None) -> str:
    """Collector lines printed after the library summary. No name, no value."""
    lines = [f"github: {out.listed} repositories listed ({out.archived} archived)"
             + (f", {requests} GET requests" if requests is not None else "")
             + (f", {seconds:.0f} s" if seconds is not None else "")]
    lines.append(f"  not collected: {out.count(mapping.EXCLUDED)} excluded, "
                 f"{out.count(mapping.FORK)} forks, {out.count(mapping.PRIVATE)} private, "
                 f"{out.count(mapping.PERSONAL)} in personal namespaces, "
                 f"{out.count(mapping.EMPTY)} new and empty")
    lines.append(f"  skipped (errors): {out.count(mapping.REDACTION)} by redaction, "
                 f"{out.count(mapping.INVALID)} invalid")
    lines.append(f"  seeded values replaced after redaction: {len(out.replaced)}")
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


def main(argv=None, environ=None, transport=None) -> int:
    environ = os.environ if environ is None else environ
    ap = argparse.ArgumentParser(
        prog="atlas collect github",
        description="Collect repo entities from the GitHub API, GET only (ADR 0007). "
                    f"A read-only token goes in ${api.TOKEN_ENV}.")
    ap.add_argument("--dry-run", action="store_true", help="compute and report everything, write nothing")
    ap.add_argument("--owner", action="append", help="read this owner only (repeatable); "
                                                     "it must be one of the forge's owners")
    ap.add_argument("--forge", help="key of the GitHub forge in atlas.json, when there are several")
    ap.add_argument("--root", default=None, help="atlas root")
    ap.add_argument("--atlas", default=None, help="bundle to write (default: atlas/ of the atlas root)")
    ap.add_argument("--run-at", type=_run_at, help="run instant, ISO 8601 with offset (default: now)")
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
    github = {k: f for k, f in paths.config().forges.items() if f.type == "github"}
    if args.forge:
        github = {k: f for k, f in github.items() if k == args.forge}
    if len(github) != 1:
        print("error: atlas.json must declare exactly one forge of type github, "
              "or name one with --forge", file=sys.stderr)
        return 2
    (key, forge), = github.items()
    owners = list(forge.owners)
    if args.owner:
        unknown = [o for o in args.owner if o.lower() not in {x.lower() for x in owners}]
        if unknown:
            print("error: --owner must be one of the owners of the forge in atlas.json", file=sys.stderr)
            return 2
        owners = args.owner
    try:
        config = config_mod.load()
    except config_mod.ConfigError as e:
        print(f"error: collect/github/{e}; nothing read, nothing written", file=sys.stderr)
        return 2
    token = environ.get(api.TOKEN_ENV) or None
    if forge.include_private and not token:
        print(f"note: include_private is set but ${api.TOKEN_ENV} is not: public repositories only",
              file=sys.stderr)
    gh = api.GitHub(forge.host, token, **({"transport": transport} if transport else {}))
    start = time.monotonic()
    try:
        data = api.fetch(gh, owners, forge.include_private)
    except api.GitHubError as e:
        print(f"error: {e}; nothing written", file=sys.stderr)
        return 2
    report, out, entry = collect_repos(
        data, atlas_dir=atlas_dir, forge=key, host=forge.host, owners=owners,
        include_private=forge.include_private, personal=forge.personal_namespaces,
        run_at=args.run_at, dry_run=args.dry_run, config=config)
    del data
    print(report.summary())
    print(describe(out, gh.requests, time.monotonic() - start))
    print("log entry" + (" (not written, dry run)" if args.dry_run else "") + ":")
    print(entry)
    return 1 if report.has_errors() else 0
