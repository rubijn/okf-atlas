"""`atlas home`: install the exports of atlases once per machine, for every agent (ADR 0012).

    atlas home install <source> [--channel private|public] [--profile P] [--version V]
                                [--no-agent-files] [--yes]
    atlas home update [<atlas>] [--yes]
    atlas home status [--quiet]
    atlas home lookup <name> [--atlas A] [--json]
    atlas home uninstall <atlas> [--purge] [--yes]
    atlas home links install <source> [--profile P]
    atlas home links status
    atlas home links uninstall <name>
    atlas home links check <source>

<source>: the folder `atlas exports` wrote, or one channel folder of it, as a path or a
`file://` URL; or `s3://<bucket>[/<prefix>]` (through the AWS CLI, `--profile`); or
`https://…`. A link layer source is a `links.json` file, or a folder holding one, given the same
ways. The home is `$OKF_ATLAS_HOME`, else `~/.config/okf-atlas`.

Changes outside the home (the managed block of the agent files, moving an atlas's
`local-repos.json`, rewriting a renamed entry) are shown first and applied after a yes: asked on
a terminal, given with `--yes` otherwise. Exit 0 ok, 1 refused or nothing found, 2 usage error.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Optional

from okf_atlas.home import agents, links as links_mod, lookup as lookup_mod, store


def _confirm(question: str, yes: bool) -> bool:
    if yes:
        return True
    if sys.stdin.isatty():
        try:
            return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")
        except EOFError:
            return False
    print(f"{question} Not applied: re-run with --yes to apply.")
    return False


def _refresh(home: Path, now) -> None:
    agents.write_okf(home)
    agents.write_agents_md(home, now, agents.command_form())


def _agent_blocks(home: Path, yes: bool, remove: bool = False) -> None:
    try:
        changes = agents.planned_changes(home, remove=remove)
    except store.HomeError as e:
        print(f"agent files: {e}")
        return
    if not changes:
        if not remove:
            print("agent files: the okf-atlas block is already in place (or no agent file exists).")
        return
    for af, old, new in changes:
        print(f"\n{af.agent}:")
        print(agents.diff(af.path, old, new), end="")
    names = ", ".join(store.display(af.path) for af, _, _ in changes)
    verb = "Remove the okf-atlas block from" if remove else "Write the okf-atlas block into"
    if _confirm(f"\n{verb} {names}?", yes):
        agents.apply_changes(changes)
        print(f"agent files: updated {names}.")


# --- local-repos.json migration (ADR 0012 §5) ------------------------------------------------


def _clone_candidates(source: store.Source, key: str) -> list:
    """Atlas clones that may hold the `local-repos.json` of atlas `key`."""
    from urllib.parse import unquote, urlparse
    starts = []
    if source.scheme == "file":
        starts.append(Path(unquote(urlparse(source.base).path)))
    if os.environ.get("OKF_ATLAS_ROOT"):
        starts.append(Path(os.environ["OKF_ATLAS_ROOT"]).expanduser())
    starts.append(Path.cwd())
    found = []
    for start in starts:
        for d in (start, *start.parents):
            cfg = d / "atlas.json"
            if cfg.is_file():
                try:
                    name = json.loads(cfg.read_text(encoding="utf-8")).get("name")
                except (OSError, ValueError, AttributeError):
                    name = None
                if name == key and d.resolve() not in found:
                    found.append(d.resolve())
                break
    return found


def _migrate(inst: store.Installed, source: store.Source, yes: bool) -> None:
    target = inst.local_repos
    for root in _clone_candidates(source, inst.key):
        old = root / store.LOCAL_REPOS
        if not old.is_file() or store.pointer_target(old):
            continue
        data = store.read_local_repos(old)
        if target.is_file():
            print(f"local-repos.json: both {old} and {target} exist; merge them by hand, then "
                  f"delete the first.")
            return
        print(f"\nlocal-repos.json ({len(data)} entr{'y' if len(data) == 1 else 'ies'}) moves to the home:"
              f"\n  {old}\n  -> {target}\n  (a one-line pointer stays at the old place until the next update)")
        if _confirm("Move it?", yes):
            store.write_atomic(target, store.render_local_repos(data))
            store.write_atomic(old, store.pointer_bytes(target),
                               mode=old.stat().st_mode & 0o777)
            info = dict(inst.info, migrated_from=str(root))
            store.write_atomic(inst.folder / store.INSTALLED, store.json_bytes(info))
            inst.info = info
            print(f"local-repos.json: moved to {target}.")
        return


def _drop_pointer(inst: store.Installed) -> None:
    root = inst.info.get("migrated_from")
    if not root:
        return
    old = Path(root) / store.LOCAL_REPOS
    if old.is_file() and store.pointer_target(old):
        old.unlink()
        print(f"local-repos.json: removed the pointer left in {root} at the migration.")
    info = {k: v for k, v in inst.info.items() if k != "migrated_from"}
    store.write_atomic(inst.folder / store.INSTALLED, store.json_bytes(info))
    inst.info = info


def _rewrite_aliases(inst: store.Installed, yes: bool) -> None:
    """Propose the new ID for each entry of local-repos.json whose ID became an alias."""
    path = inst.local_repos
    data = store.read_local_repos(path)
    if not data:
        return
    atlas = lookup_mod.AtlasData(inst)
    moves = {}
    for old in sorted(data):
        if old in atlas.entries:
            continue
        owners = [eid for eid, e in atlas.entries.items() if old in e.get("aliases", [])]
        if len(owners) == 1 and owners[0].startswith("repo/"):
            moves[old] = owners[0]
        else:
            print(f"local-repos.json: {old} is no longer an entity of {inst.key}"
                  + (f" (alias of several: {', '.join(owners)})" if owners else "")
                  + "; check it with /atlas:repos check.")
    if not moves:
        return
    print("\nlocal-repos.json: entries whose ID became an alias:")
    for old, new in moves.items():
        print(f"  {old} -> {new}")
    if _confirm("Rewrite them?", yes):
        out = {k: list(v) for k, v in data.items() if k not in moves}
        for old, new in moves.items():
            merged = out.get(new, [])
            out[new] = merged + [p for p in data[old] if p not in merged]
        store.write_atomic(path, store.render_local_repos(out))
        print(f"local-repos.json: {len(moves)} entr{'y' if len(moves) == 1 else 'ies'} rewritten.")


# --- commands ---------------------------------------------------------------------------------


def cmd_install(args, home: Path, now) -> int:
    source = store.parse_source(args.source, args.channel, args.profile)
    inst = store.install_version(home, source, args.version, now)
    _refresh(home, now)
    print(f"{inst.key}: installed {inst.version} ({inst.channel}) in {store.display(inst.folder)}; "
          f"cite its entities as {inst.key}:<id>.")
    _migrate(inst, source, args.yes)
    if args.no_agent_files:
        print("agent files: skipped (--no-agent-files).")
    else:
        _agent_blocks(home, args.yes)
    return 0


def cmd_update(args, home: Path, now) -> int:
    insts = [store.find_installed(home, args.atlas)] if args.atlas else store.installed(home)
    layers = [] if args.atlas else links_mod.installed(home)
    if not insts and not layers:
        print(f"no atlas installed in {home}; run `atlas home install <source>`.")
        return 1
    failed = 0
    for inst in insts:
        try:
            source = store.source_of(inst)
            desc = store.fetch_descriptor(source, None)
            if desc["atlas"] != inst.key:
                raise store.HomeError(f"the source now serves atlas {desc['atlas']!r}")
            if store.version_key(desc["version"]) > store.version_key(inst.version):
                inst = store.install_version(home, source, desc["version"], now)
                print(f"{inst.key}: updated to {inst.version}.")
            else:
                store.touch_checked(inst, now)
                print(f"{inst.key}: {inst.version} is the newest ({inst.channel}); checked.")
            _rewrite_aliases(inst, args.yes)
            _drop_pointer(inst)
        except store.HomeError as e:
            print(f"{inst.key}: {e}", file=sys.stderr)
            failed += 1
    for layer in layers:
        try:
            links_mod.install(home, layer.info["source"], layer.info.get("profile"), now)
        except (store.HomeError, KeyError) as e:
            print(f"links {layer.name}: {e}", file=sys.stderr)
            failed += 1
    _refresh(home, now)
    return 1 if failed else 0


def cmd_status(args, home: Path, now) -> int:
    insts = store.installed(home)
    layers = links_mod.installed(home)
    if args.quiet:
        for i in insts:
            if i.is_stale(now):
                print(f"okf-atlas: the {i.key} atlas install was checked {i.age_days(now)} day(s) ago; "
                      f"run `atlas home update` (answers from it may be out of date).")
        return 0
    print(f"home: {home}")
    if not insts:
        print("no atlas installed.")
    for i in insts:
        age = i.age_days(now)
        state = "STALE, run `atlas home update`" if i.is_stale(now) else "fresh"
        repos = len(store.read_local_repos(i.local_repos)) if i.local_repos.is_file() else 0
        zone, declared = store.effective_zone(i, insts)
        ztext = zone.text() if declared else (
            f"none declared: treated as the most restricted installed, {zone.text()}"
            if zone != store.UNDECLARED else "none declared, and no installed atlas declares one: "
            "nothing from it may be written anywhere else")
        print(f"{i.key}: {i.version} ({i.channel}), zone {ztext}, checked {age} day(s) ago, {state}; "
              f"source {i.info.get('source')}; {repos} local clone entr{'y' if repos == 1 else 'ies'}")
    _print_layers(layers, now)
    return 0


def _print_layers(layers: list, now) -> None:
    for layer in layers:
        state = "STALE, run `atlas home update`" if layer.is_stale(now) else "fresh"
        print(f"links {layer.name}: {len(layer.data['relations'])} relation(s) between "
              f"{', '.join(sorted(layer.zones))}, zone {layer.zone.text()}, {state}; "
              f"source {layer.info.get('source')}")


def cmd_links(args, home: Path, now) -> int:
    if args.links_command == "check":
        _, name, _, data = links_mod.fetch(args.source, getattr(args, "profile", None))
        print(f"{name}: valid link layer {data['name']} ({len(data['relations'])} relation(s)).")
        return 0
    if args.links_command == "status":
        layers = links_mod.installed(home)
        if not layers:
            print("no link layer installed.")
        _print_layers(layers, now)
        return 0
    store.check_location(home)
    if args.links_command == "install":
        links_mod.install(home, args.source, args.profile, now)
    else:
        links_mod.uninstall(home, args.name)
        print(f"links {args.name}: uninstalled.")
    if store.installed(home) or links_mod.installed(home):
        _refresh(home, now)
    return 0


def cmd_lookup(args, home: Path, now) -> int:
    hits = lookup_mod.lookup(home, args.name, args.atlas, now)
    if args.json:
        print(json.dumps(hits, indent=2, ensure_ascii=False))
        return 0 if hits else 1
    if not hits:
        print(f"no entity named {args.name!r} in the installed atlases "
              f"({', '.join(i.key for i in store.installed(home))}).")
        return 1
    print("\n\n".join(lookup_mod.render(h) for h in hits))
    return 0


def cmd_uninstall(args, home: Path, now) -> int:
    inst = store.find_installed(home, args.atlas)
    keep = inst.local_repos.is_file() and not args.purge
    what = "versions, current and installed.json" + ("" if keep else ", local-repos.json")
    if not _confirm(f"Remove {inst.key} from {home} ({what})?", args.yes):
        return 1
    for name in ("current", "versions", store.INSTALLED):
        store.remove_tree(inst.folder / name)
    if keep:
        print(f"{inst.key}: kept {inst.local_repos} (use --purge to delete it).")
    else:
        store.remove_tree(inst.folder)
    print(f"{inst.key}: uninstalled.")
    if store.installed(home):
        _refresh(home, now)
    else:
        store.remove_tree(home / "AGENTS.md")
        store.remove_tree(home / "okf")
        _agent_blocks(home, args.yes, remove=True)
    return 0


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="atlas home", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("install", help="install an export (file://, s3:// or https://)")
    p.add_argument("source")
    p.add_argument("--channel", choices=store.CHANNELS)
    p.add_argument("--profile", help="AWS CLI profile, for an s3:// source")
    p.add_argument("--version", help="an export version YYYY.MM.DD.N (default: the newest)")
    p.add_argument("--no-agent-files", action="store_true",
                   help="do not write the okf-atlas block into the agent files")
    p.add_argument("--yes", action="store_true", help="apply the changes shown, without asking")
    p = sub.add_parser("update", help="install the newest export of each installed atlas")
    p.add_argument("atlas", nargs="?")
    p.add_argument("--yes", action="store_true")
    p = sub.add_parser("status", help="installed atlases and their age")
    p.add_argument("--quiet", action="store_true", help="print only stale installs (for a hook)")
    p = sub.add_parser("lookup", help="a name to entities, citations, clones and relations")
    p.add_argument("name")
    p.add_argument("--atlas")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("uninstall", help="remove an installed atlas")
    p.add_argument("atlas")
    p.add_argument("--purge", action="store_true", help="also delete its local-repos.json")
    p.add_argument("--yes", action="store_true")
    p = sub.add_parser("links", help="link layers: relations between atlases that may not cite each other")
    lsub = p.add_subparsers(dest="links_command", required=True)
    q = lsub.add_parser("install", help="install or refresh a link layer")
    q.add_argument("source")
    q.add_argument("--profile", help="AWS CLI profile, for an s3:// source")
    lsub.add_parser("status", help="installed link layers")
    q = lsub.add_parser("uninstall", help="remove an installed link layer")
    q.add_argument("name")
    q = lsub.add_parser("check", help="check a links.json without installing it")
    q.add_argument("source")
    return ap


COMMANDS = {"install": cmd_install, "update": cmd_update, "status": cmd_status,
            "lookup": cmd_lookup, "uninstall": cmd_uninstall, "links": cmd_links}


def main(argv: Optional[list] = None, now=None) -> int:
    args = parser().parse_args(argv)
    home = store.home_dir()
    now = now or store.now_utc()
    try:
        if args.command in ("install", "update", "uninstall"):
            store.check_location(home)
        return COMMANDS[args.command](args, home, now)
    except store.HomeError as e:
        print(f"atlas home {args.command}: {e}", file=sys.stderr)
        return 1
    except OSError as e:
        print(f"atlas home {args.command}: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
