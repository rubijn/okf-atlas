"""The OVH collector run and its command line (ADR 0007).

    python3 -m collect.ovh --dry-run                 # writes nothing
    python3 -m collect.ovh                           # writes atlas/hosting-site/
    python3 -m collect.ovh --provider soyoustart --dry-run
    python3 -m collect.ovh --key ovh < name.txt      # key of a server for neutral-names.json

One `hosting-site` entity per dedicated server of OVH and SoYouStart. The ID
of an entity never comes from the name of its server: `neutral-names.json`
gives it, and a server without an entry there is reported, never created.

Fetching (`api.fetch`) is separate from the run (`collect_servers`), which
takes the fetched data and is tested without any access.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

from okf_atlas.collect.lib import entities, ids, paths
from okf_atlas.collect.lib.redact import RedactionError
from okf_atlas.collect.lib.run import ObservationError, Run

from . import api

NEUTRAL_NAMES = "neutral-names.json"   # in the atlas's collect/ovh/ (paths.tables_dir)
TYPE = "hosting-site"
LIST_SOURCE = "dedicated/server"
DETAIL_SOURCE = "dedicated/server/{serviceName}"    # the template, never a server name
_KEY = re.compile(r"^[0-9a-f]{64}$")
SHORT = 12      # characters of a key shown in a report


class ConfigError(ValueError):
    pass


def server_key(provider: str, service_name: str) -> str:
    """Key of a server in `neutral-names.json`: SHA-256 of `<provider>:<service name>`."""
    if provider not in api.PROVIDERS:
        raise ConfigError("unknown provider")
    if not isinstance(service_name, str) or not service_name.strip():
        raise ConfigError("empty server name")
    return hashlib.sha256(f"{provider}:{service_name.strip()}".encode("utf-8")).hexdigest()


def load_neutral_names(path: Path = None) -> dict:
    """{server key: entity ID}. No message repeats a key or a value."""
    if path is None:
        path = paths.tables_dir("ovh") / NEUTRAL_NAMES
    name = Path(path).name
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ConfigError(f"{name} is missing or is not JSON") from None
    if not isinstance(raw, dict):
        raise ConfigError(f"{name} must be an object")
    out = {}
    for key, value in raw.items():
        if key.startswith("$"):
            continue
        if not _KEY.match(key):
            raise ConfigError(f"{name}: a key is not a SHA-256 in lowercase hexadecimal; a server "
                              "name is never written in this file (see README.md)")
        try:
            ids.check_id(value, TYPE)
        except ids.IdError:
            raise ConfigError(f"{name}: each entry maps a server key to a hosting-site ID") from None
        out[key] = value
    if len(set(out.values())) != len(out):
        raise ConfigError(f"{name}: two servers are mapped to the same entity ID")
    return out


def repeats_host_name(entity_id: str, service_name: str) -> bool:
    """The neutral name holds the server name or its first label. Short labels
    (under four characters) are not compared: they would match by chance."""
    slug = entity_id.split("/", 1)[-1]
    low = service_name.lower()
    for part in (low, low.split(".", 1)[0]):
        token = re.sub(r"[^a-z0-9]+", "-", part).strip("-")
        if len(token) >= 4 and token in slug:
            return True
    return False


class Outcome:
    """What a run did, beyond the library report."""

    def __init__(self):
        self.listed = {}            # provider -> servers listed (providers read only)
        self.skipped = []           # providers without credentials
        self.errors = []            # (provider, message): could not be read
        self.unmapped = []          # (key, provider, service name): not in the table
        self.held = []              # (entity ID, key, provider, service name, why)
        self.invalid = 0

    def read(self) -> list:
        return sorted(self.listed)


def collect_servers(data: dict, *, atlas_dir, run_at=None, dry_run: bool = False,
                    schemas_dir=None, write_log: bool = True, neutral_names: dict = None):
    """Map and write. `data` is what `api.fetch` returns. Returns
    (report, outcome, log entry text)."""
    if neutral_names is None:
        neutral_names = load_neutral_names()
    out = Outcome()
    for provider in sorted(data["providers"]):
        state = data["providers"][provider]
        if state.get("skipped"):
            out.skipped.append(provider)
        elif state.get("error") or state.get("servers") is None:
            out.errors.append((provider, state.get("error") or "not read"))
        else:
            out.listed[provider] = len(state["servers"])
    read = set(out.listed)
    if not read:
        raise api.OvhError("no provider could be read")

    existing = entities.load_type(atlas_dir, TYPE)
    by_id = {e.id: e for e in existing}
    by_key = {}
    for e in existing:
        hosts = entities.key_part(e.data.get("hosts"))
        if isinstance(hosts, str):
            by_key[(e.data.get("provider"), hosts)] = e

    # Entities of the providers read; the others (lab, on-prem, a provider not
    # read in this run) are neither written nor reported as not seen.
    run = Run("ovh", atlas_dir=atlas_dir, schemas_dir=schemas_dir, run_at=run_at,
              scope={TYPE: lambda ent: ent.data.get("provider") in read})
    skipped = []
    for provider in sorted(read):
        label = api.LABELS[provider]
        sources = [{"resource": ids.ovh_source(LIST_SOURCE),
                    "title": f"{label} API, list of the dedicated servers"}]
        detail = {"resource": ids.ovh_source(DETAIL_SOURCE),
                  "title": f"{label} API, description of the dedicated server"}
        for server in sorted(data["providers"][provider]["servers"],
                             key=lambda s: s["service_name"]):
            name, datacenter = server["service_name"], server.get("datacenter")
            key = server_key(provider, name)
            short = f"{provider} server {key[:SHORT]}"
            mapped = neutral_names.get(key)
            matched = by_key.get((provider, name))
            if matched is None and mapped is None:
                out.unmapped.append((key, provider, name))
                continue
            if matched is None and mapped in by_id:
                # The table names an entity whose hosts is not this server name:
                # what an admin wrote there is not replaced. See README.md.
                ent = by_id[mapped]
                if ent.data.get("provider") != provider:
                    why = f"its provider is not {provider}"
                elif ent.data.get("hosts") in (None, "", []):
                    why = "it has no hosts"
                else:
                    why = "its hosts is not the service name of the server"
                out.held.append((mapped, key, provider, name, why))
                continue
            if matched is None and repeats_host_name(mapped, name):
                skipped.append((short, "the neutral name repeats the name of the server; "
                                       "choose another one (IDs are publishable, ADR 0005)"))
                continue
            fields = {"provider": provider, "hosts": name}
            if datacenter:          # absent: a location written by hand is kept
                fields["location"] = datacenter
            if matched is None:     # initial fields, used only for a creation
                neutral = mapped.split("/", 1)[1]
                fields.update({"title": f"{label} dedicated server {neutral}",
                               "description": f"Dedicated server at {label}.",
                               "lifecycle": "active", "operator": "unknown"})
            try:
                run.observe(TYPE, fields, sources + ([detail] if datacenter else []),
                            new_id=mapped)
            except RedactionError as e:
                skipped.append((short, f"redaction: field {e.field}, rule {e.rule}"))
            except ObservationError:
                skipped.append((short, "invalid: a value is refused by the schema"))
            except ValueError as e:     # may echo a value: class only
                skipped.append((short, f"invalid: {type(e).__name__}"))
    out.invalid = len(skipped)

    report = run.apply(dry_run=dry_run)
    tr = report.t(TYPE)
    tr.skipped.extend(skipped)
    held_ids = {h[0] for h in out.held}
    tr.not_seen[:] = [i for i in tr.not_seen if i not in held_ids]
    # Sites of other providers (lab, on-prem...) have no hosts and are not this
    # collector's: only the keyless entities of the providers read are reported.
    tr.unkeyed[:] = [i for i in tr.unkeyed
                     if i not in held_ids and by_id[i].data.get("provider") in read]
    for entity_id, key, provider, _name, why in out.held:
        tr.warnings.append(
            f"{entity_id}: neutral-names.json maps {provider} server {key[:SHORT]} to it, but "
            f"{why}; not written. To let the collector refresh it, an admin writes the service "
            "name of the server in hosts by hand and moves the former value to the body "
            "(collect/ovh/README.md)")
    for key, provider, _name in out.unmapped:
        tr.warnings.append(f"{provider} server {key[:SHORT]}: not in neutral-names.json; "
                           "reported, not created")
    for provider, message in out.errors:
        tr.warnings.append(f"{provider}: not read ({message}); its entities are left as they are")

    parts = [f"{api.LABELS[p]}: {out.listed[p]} servers listed" for p in out.read()]
    parts += [f"{api.LABELS[p]}: not read (no credentials)" for p in out.skipped]
    parts += [f"{api.LABELS[p]}: not read (error)" for p, _ in out.errors]
    if out.unmapped:
        parts.append(f"{len(out.unmapped)} servers without a neutral name, not created")
    if out.held:
        parts.append(f"{len(out.held)} servers mapped to an entity whose hosts differs, "
                     "not written")
    summary = "Refreshed the OVH and SoYouStart dedicated servers."
    note = "; ".join(parts)
    entry = (run.write_log(report, summary, scope=TYPE, note=note) if write_log
             else report.log_entry(summary, TYPE, None, note))
    return report, out, entry


def describe(out: Outcome, requests: int = None, seconds: float = None,
             show_names: bool = False) -> str:
    """Collector lines printed after the library summary. Server names only
    with `show_names`; never a credential."""
    lines = ["ovh: " + (", ".join(f"{p} {out.listed[p]} servers" for p in out.read()))
             + (f", {requests} API calls" if requests is not None else "")
             + (f", {seconds:.0f} s" if seconds is not None else "")]
    for p in out.skipped:
        names = ", ".join(api.ENV[p])
        lines.append(f"  {p}: skipped, no credentials in the environment ({names})")
    for p, message in out.errors:
        lines.append(f"  {p}: not read: {message}")
    lines.append(f"  without a neutral name (not created): {len(out.unmapped)}")
    for key, provider, name in out.unmapped:
        lines.append(f"    {provider} {key}" + (f"  {name}" if show_names else ""))
    lines.append(f"  mapped to an entity whose hosts differs (not written): {len(out.held)}")
    for entity_id, key, provider, name, _why in out.held:
        lines.append(f"    {entity_id}  {provider} {key}" + (f"  {name}" if show_names else ""))
    if (out.unmapped or out.held) and not show_names:
        lines.append("  (--show-names adds the server names, for your terminal only: "
                     "do not paste them outside atlas/)")
    lines.append(f"  skipped (errors): {out.invalid} (listed above as skipped)")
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


def _main_key(provider: str, stdin) -> int:
    name = (stdin.readline() or "").strip()
    try:
        print(server_key(provider, name))
    except ConfigError as e:
        print(f"error: {e}: give the service name of the server on the standard input",
              file=sys.stderr)
        return 2
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="python3 -m collect.ovh",
        description="Collect the dedicated servers of OVH and SoYouStart, read-only (ADR 0007): "
                    "refreshes the hosting-site entities. Credentials come from environment "
                    "variables only (collect/ovh/README.md); a provider without them is skipped.")
    ap.add_argument("--provider", choices=api.PROVIDERS + ("all",), default="all",
                    help="which API to read (default: all)")
    ap.add_argument("--dry-run", action="store_true",
                    help="compute and report everything, write nothing")
    ap.add_argument("--root", default=None,
                    help="atlas root (default: the working directory or the first parent "
                         "that holds atlas.json)")
    ap.add_argument("--atlas", default=None,
                    help="bundle to write (default: atlas/ of the atlas root)")
    ap.add_argument("--run-at", type=_run_at,
                    help="run instant, ISO 8601 with offset (default: now); "
                         "the same instant and data give no diff")
    ap.add_argument("--show-names", action="store_true",
                    help="also print the name of the servers that are not written "
                         "(terminal only)")
    ap.add_argument("--key", choices=api.PROVIDERS, metavar="PROVIDER",
                    help="read one server service name on the standard input, print its key "
                         "for neutral-names.json and stop; calls nothing")
    args = ap.parse_args(argv)
    if args.key:
        return _main_key(args.key, sys.stdin)

    try:
        paths.set_root(args.root)
    except (paths.RootError, paths.ConfigError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    atlas_dir = Path(args.atlas) if args.atlas else paths.atlas_dir()
    if not (atlas_dir / "index.md").is_file():
        print(f"error: {atlas_dir} is not an atlas bundle (no index.md)", file=sys.stderr)
        return 2
    providers = api.PROVIDERS if args.provider == "all" else (args.provider,)
    start = time.monotonic()
    try:
        neutral = load_neutral_names()
    except ConfigError as e:
        print(f"error: collect/ovh/{e}; nothing read, nothing written", file=sys.stderr)
        return 2
    data = api.fetch(providers)
    requests = data["requests"]
    states = data["providers"]
    if not any(s["servers"] is not None for s in states.values()):
        for p in providers:
            s = states[p]
            why = ("no credentials in the environment (" + ", ".join(api.ENV[p]) + ")"
                   if s["skipped"] else s["error"])
            print(f"error: {p}: not read: {why}", file=sys.stderr)
        print("error: no provider could be read; nothing written", file=sys.stderr)
        return 2
    try:
        report, out, entry = collect_servers(data, atlas_dir=atlas_dir, run_at=args.run_at,
                                             dry_run=args.dry_run, neutral_names=neutral)
    except api.OvhError as e:
        print(f"error: {e}; nothing written", file=sys.stderr)
        return 2
    except entities.LoadError as e:     # names entity files, not servers
        print(f"error: {e}\nnothing written", file=sys.stderr)
        return 2
    del data  # what was read from the APIs never leaves memory
    print(report.summary())
    print(describe(out, requests, time.monotonic() - start, args.show_names))
    print("log entry" + (" (not written, dry run)" if args.dry_run else "") + ":")
    print(entry)
    return 1 if report.has_errors() or out.errors else 0
