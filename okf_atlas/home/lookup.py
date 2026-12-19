"""`atlas home lookup`: a name to the entities of every installed atlas (ADR 0012 §2), with the
relations of every installed atlas and link layer merged, in both directions (amendment of
2026-12-20).

Reads only the installed exports, the installed link layers and the `local-repos.json` files of
the home. A private export is read through `index/names.json` and `index/catalog.jsonl`
(ADR 0009); a public export has no `index/`, so its names come from `catalogue.json` and its
relations from the fields that hold entity IDs.
"""
from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Optional

from okf_atlas.ci.lib import bundle
from okf_atlas.home import links as links_mod
from okf_atlas.home import store

ID = bundle.ID_RE
_NAME_SEP = re.compile(r"(?:[^\w/]|_)+")


def normalise_name(name: str) -> str:
    """The key of `index/names.json` (the same rule as `atlas index`, index/README.md)."""
    s = unicodedata.normalize("NFKC", name).casefold()
    s = _NAME_SEP.sub("-", s)
    s = re.sub(r"-*/-*", "/", s)
    return s.strip("-")


def _parse_instant(text: object) -> Optional[datetime]:
    if not isinstance(text, str):
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def _targets_in(value) -> list:
    """Relation-shaped values of a public field: bare IDs and `<atlas>:<id>`."""
    values = value if isinstance(value, list) else [value]
    return [v for v in values if isinstance(v, str) and ID.match(bundle.split_target(v)[1])]


class AtlasData:
    """The installed export of one atlas, read once."""

    def __init__(self, inst: store.Installed) -> None:
        self.inst = inst
        self.key = inst.key
        self.root = inst.current
        self.private = inst.channel == "private"
        self.entries: dict = {}       # id -> catalogue entry
        self.fields: dict = {}        # id -> fields (private: frontmatter; public: public fields)
        self.names: dict = {}         # normalised name -> [ids]
        self.out: dict = {}           # id -> [(field, target as written: bare or <atlas>:<id>)]
        cat = self._json(self.root / "catalogue.json") or {}
        for e in cat.get("entities", []):
            self.entries[e["id"]] = e
        catalog = self.root / "index" / "catalog.jsonl"
        if self.private and catalog.is_file():
            for line in catalog.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    rec = json.loads(line)
                    self.fields[rec["id"]] = rec.get("fields", {})
                    self.out[rec["id"]] = [(r["field"], r["target"]) for r in rec.get("relations", [])]
            self.names = self._json(self.root / "index" / "names.json") or {}
        else:
            for f in sorted((self.root / "entities").glob("*.json")):
                for rec in (self._json(f) or {}).get("entities", []):
                    self.fields[rec["id"]] = rec.get("fields", {})
            for eid, fields in self.fields.items():
                self.out[eid] = [(field, t) for field, value in sorted(fields.items())
                                 for t in _targets_in(value)
                                 if t != eid and (bundle.split_target(t)[0] or t in self.entries)]
        # Names from the catalogue too: ID, slug, title, aliases (both channels).
        for eid, e in self.entries.items():
            for name in [eid, eid.rsplit("/", 1)[-1], e.get("title", ""), *e.get("aliases", [])]:
                if isinstance(name, str) and name:
                    hits = self.names.setdefault(normalise_name(name), [])
                    if eid not in hits:
                        hits.append(eid)
        self.local = store.read_local_repos(inst.local_repos)

    @staticmethod
    def _json(path: Path):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def find(self, name: str) -> list:
        if name in self.entries:
            return [name]
        key = normalise_name(name)
        hits = self.names.get(key)
        if not hits:   # "Fleet Board" finds "FleetBoard": compare without the hyphens
            compact = key.replace("-", "")
            hits = sorted({h for k, ids in self.names.items() if k.replace("-", "") == compact
                           for h in ids})
        return sorted(hits or [])


class Home:
    """Every installed atlas and link layer, and the relations between them, both ways."""

    def __init__(self, home: Path) -> None:
        self.home = home
        self.insts = store.installed(home)
        self.atlases = {i.key: AtlasData(i) for i in self.insts}
        self.layers = links_mod.installed(home)
        self.out: dict = {}     # (atlas, id) -> [edge]
        self.into: dict = {}    # (atlas, id) -> [edge]
        for key, data in self.atlases.items():
            for eid, rels in data.out.items():
                for field, target in rels:
                    tkey, tid = bundle.split_target(target)
                    self._edge(key, eid, field, tkey or key, tid, key)
        for layer in self.layers:
            for sk, si, field, tk, ti in layer.edges():
                self._edge(sk, si, field, tk, ti, f"links:{layer.name}")

    def _edge(self, sk, si, field, tk, ti, via) -> None:
        edge = {"source": (sk, si), "field": field, "target": (tk, ti), "via": via}
        self.out.setdefault((sk, si), []).append(edge)
        self.into.setdefault((tk, ti), []).append(edge)

    def zone_of(self, key: str) -> dict:
        inst = self.atlases[key].inst
        zone, declared = store.effective_zone(inst, self.insts)
        return {**zone.as_dict(), "declared": declared}

    def end(self, key: str, eid: str) -> dict:
        """A related entity: its citation, whether its atlas is installed here and has it."""
        data = self.atlases.get(key)
        out = {"citation": f"{key}:{eid}", "atlas": key, "id": eid, "installed": data is not None}
        if data is not None:
            out["found"] = eid in data.entries
            if out["found"] and data.entries[eid].get("title"):
                out["title"] = data.entries[eid]["title"]
        return out

    def relations(self, key: str, eid: str) -> tuple:
        rel_out = [{"field": e["field"], "via": e["via"], **self.end(*e["target"])}
                   for e in self.out.get((key, eid), [])]
        rel_in = [{"field": e["field"], "via": e["via"], **self.end(*e["source"])}
                  for e in self.into.get((key, eid), [])]
        order = lambda r: (r["field"], r["citation"], r["via"])   # noqa: E731
        return sorted(rel_out, key=order), sorted(rel_in, key=order)

    def clones(self, key: str, eid: str, related: list) -> list:
        """[(repo citation, [paths])] for the entity if a repo, else for its related repos."""
        if eid.startswith("repo/"):
            repos = [(key, eid)]
        else:
            repos = sorted({(r["atlas"], r["id"]) for r in related
                            if r["id"].startswith("repo/") and r["installed"]})
        return [(f"{k}:{i}", self.atlases[k].local.get(i, [])) for k, i in repos]


def describe(home: Home, key: str, eid: str, now: datetime) -> dict:
    data = home.atlases[key]
    e = data.entries.get(eid, {})
    fields = data.fields.get(eid, {})
    stale_after = e.get("stale_after") or fields.get("stale_after")
    t = _parse_instant(stale_after)
    entity_file = data.root / "atlas" / f"{eid}.md"
    rel_out, rel_in = home.relations(key, eid)
    clones = [{"repo": repo, "paths": [{"path": p, "exists": Path(p).is_dir()} for p in paths]}
              for repo, paths in home.clones(key, eid, rel_out + rel_in)]
    return {
        "citation": f"{key}:{eid}",
        "atlas": key,
        "id": eid,
        "zone": home.zone_of(key),
        "type": e.get("type") or eid.split("/", 1)[0],
        "title": e.get("title"),
        "description": e.get("description"),
        "status": e.get("status"),
        "lifecycle": e.get("lifecycle"),
        "unconfirmed": e.get("unconfirmed", []),
        "stale_after": stale_after,
        "entity_stale": bool(t and t <= now),
        "aliases": e.get("aliases", []),
        "channel": data.inst.channel,
        "version": data.inst.version,
        "entity_file": str(entity_file) if data.private and entity_file.is_file() else None,
        "record_file": str(data.root / e["file"]) if e.get("file") else None,
        "body_available": data.private,
        "clones": clones,
        "relations_out": rel_out,
        "relations_in": rel_in,
        "install_age_days": data.inst.age_days(now),
        "install_stale": data.inst.is_stale(now),
    }


def lookup(home_dir: Path, name: str, atlas: Optional[str], now: datetime) -> list:
    home = Home(home_dir)
    if atlas:
        store.find_installed(home_dir, atlas)
    if not home.insts:
        raise store.HomeError(f"no atlas installed in {home_dir}; run `atlas home install <source>`")
    keys = [atlas] if atlas else sorted(home.atlases)
    # A citation `<atlas>:<id>` selects its atlas.
    key, rest = bundle.split_target(name)
    if key is not None and key in home.atlases:
        keys, name = [key], rest
    hits = []
    for k in keys:
        for eid in home.atlases[k].find(name):
            hits.append(describe(home, k, eid, now))
    return hits


def _rel_text(r: dict) -> str:
    where = "" if r["via"] == r["atlas"] else f"  [via {r['via']}]"
    if not r["installed"]:
        state = "  (atlas not installed here)"
    elif not r.get("found"):
        state = f"  (not found in {r['atlas']})"
    else:
        state = f"  {r['title']}" if r.get("title") else ""
    return f"{r['citation']}{state}{where}"


def render(hit: dict) -> str:
    z = hit["zone"]
    zone = f"{z['name']} (rank {z['rank']}" + (f", side {z['side']})" if z.get("side") else ")")
    if z["name"] == store.UNDECLARED.name and not z["declared"]:
        zone = "not declared, and no installed atlas declares one: nothing from it may be written elsewhere"
    elif not z["declared"]:
        zone += ", not declared: treated as the most restricted installed"
    lines = [f"{hit['citation']}  ({hit['type']}; {hit['channel']} export {hit['version']}; zone {zone})"]

    def row(label, value):
        lines.append(f"  {label:<12} {value}")

    for key in ("title", "description"):
        if hit.get(key):
            row(key, hit[key])
    facts = [f"{k} {hit[k]}" for k in ("status", "lifecycle") if hit.get(k)]
    if hit.get("stale_after"):
        facts.append(f"stale_after {hit['stale_after']}" + (" (STALE)" if hit["entity_stale"] else ""))
    if facts:
        row("facts", ", ".join(facts))
    if hit["unconfirmed"]:
        row("unconfirmed", ", ".join(hit["unconfirmed"]) + " (to be confirmed)")
    if hit["aliases"]:
        row("aliases", ", ".join(hit["aliases"]))
    if hit["entity_file"]:
        row("entity", hit["entity_file"])
    else:
        row("entity", "body not available (public export); public fields in "
            + (hit["record_file"] or "entities/"))
    if not hit["clones"]:
        row("clone", "no repo entity related" if not hit["id"].startswith("repo/") else "not cloned here")
    for c in hit["clones"]:
        if not c["paths"]:
            row("clone", f"{c['repo']}: not cloned here")
        for i, p in enumerate(c["paths"]):
            flags = (" (canonical)" if i == 0 and len(c["paths"]) > 1 else "") + \
                    ("" if p["exists"] else " (missing)")
            row("clone", f"{c['repo']}: {p['path']}{flags}")
    for r in hit["relations_out"]:
        row("->", f"{r['field']}: {_rel_text(r)}")
    for r in hit["relations_in"]:
        row("<-", f"{_rel_text(r)} ({r['field']})")
    age = hit["install_age_days"]
    row("install", f"checked {age} day(s) ago" + (": STALE, run `atlas home update`"
                                                  if hit["install_stale"] else ""))
    return "\n".join(lines)
