"""`atlas home lookup`: a name to the entities of every installed atlas (ADR 0012 §2).

Reads only the installed exports and their `local-repos.json`. A private export is read through
`index/names.json`, `index/catalog.jsonl` and `index/relations.jsonl` (ADR 0009); a public export
has no `index/`, so its names come from `catalogue.json` and its relations from the fields that
hold entity IDs.
"""
from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Optional

from okf_atlas.home import store

ID = re.compile(r"^(?:(?:alert|cloud-account|deployment|hosting-site|product|service|tool)"
                r"/[a-z0-9-]+|repo(?:/[a-z0-9-]+){2,})$")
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


def _ids_in(value) -> list:
    if isinstance(value, str):
        return [value] if ID.match(value) else []
    if isinstance(value, list):
        return [v for v in value if isinstance(v, str) and ID.match(v)]
    return []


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
        self.out: dict = {}           # id -> [(field, target)]
        self.into: dict = {}          # id -> [(field, source)]
        cat = self._json(self.root / "catalogue.json") or {}
        for e in cat.get("entities", []):
            self.entries[e["id"]] = e
        if self.private and (self.root / "index" / "catalog.jsonl").is_file():
            for line in (self.root / "index" / "catalog.jsonl").read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                rec = json.loads(line)
                self.fields[rec["id"]] = rec.get("fields", {})
                self.out[rec["id"]] = [(r["field"], r["target"]) for r in rec.get("relations", [])]
            for line in (self.root / "index" / "relations.jsonl").read_text(encoding="utf-8").splitlines() \
                    if (self.root / "index" / "relations.jsonl").is_file() else []:
                if line.strip():
                    r = json.loads(line)
                    self.into.setdefault(r["target"], []).append((r["field"], r["source"]))
            self.names = self._json(self.root / "index" / "names.json") or {}
        else:
            for f in sorted((self.root / "entities").glob("*.json")):
                for rec in (self._json(f) or {}).get("entities", []):
                    self.fields[rec["id"]] = rec.get("fields", {})
            for eid, fields in self.fields.items():
                rels = []
                for field, value in sorted(fields.items()):
                    for target in _ids_in(value):
                        if target != eid and target in self.entries:
                            rels.append((field, target))
                self.out[eid] = rels
                for field, target in rels:
                    self.into.setdefault(target, []).append((field, eid))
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

    def clones(self, eid: str) -> list:
        """[(repo id, [paths])] for the entity itself if a repo, else for its related repos."""
        if eid.startswith("repo/"):
            repos = [eid]
        else:
            related = [t for _, t in self.out.get(eid, [])] + [s for _, s in self.into.get(eid, [])]
            repos = sorted({r for r in related if r.startswith("repo/")})
        return [(r, self.local.get(r, [])) for r in repos]


def describe(data: AtlasData, eid: str, now: datetime) -> dict:
    e = data.entries.get(eid, {})
    fields = data.fields.get(eid, {})
    stale_after = e.get("stale_after") or fields.get("stale_after")
    t = _parse_instant(stale_after)
    entity_file = data.root / "atlas" / f"{eid}.md"
    clones = []
    for repo, paths in data.clones(eid):
        clones.append({"repo": repo, "paths": [{"path": p, "exists": Path(p).is_dir()} for p in paths]})
    return {
        "citation": f"{data.key}:{eid}",
        "atlas": data.key,
        "id": eid,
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
        "relations_out": [{"field": f, "id": t} for f, t in data.out.get(eid, [])],
        "relations_in": [{"field": f, "id": s} for f, s in sorted(data.into.get(eid, []))],
        "install_age_days": data.inst.age_days(now),
        "install_stale": data.inst.is_stale(now),
    }


def lookup(home: Path, name: str, atlas: Optional[str], now: datetime) -> list:
    insts = store.installed(home)
    if atlas:
        insts = [store.find_installed(home, atlas)]
    if not insts:
        raise store.HomeError(f"no atlas installed in {home}; run `atlas home install <source>`")
    keys = {i.key for i in insts}
    # A citation `<atlas>:<id>` selects its atlas.
    if ":" in name:
        prefix, rest = name.split(":", 1)
        if prefix in keys:
            insts, name = [i for i in insts if i.key == prefix], rest
    hits = []
    for inst in insts:
        data = AtlasData(inst)
        for eid in data.find(name):
            hits.append(describe(data, eid, now))
    return hits


def render(hit: dict) -> str:
    lines = [f"{hit['citation']}  ({hit['type']}; {hit['channel']} export {hit['version']})"]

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
        row("->", f"{r['field']}: {r['id']}")
    for r in hit["relations_in"]:
        row("<-", f"{r['id']} ({r['field']})")
    age = hit["install_age_days"]
    row("install", f"checked {age} day(s) ago" + (": STALE, run `atlas home update`"
                                                  if hit["install_stale"] else ""))
    return "\n".join(lines)
