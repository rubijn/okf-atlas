"""Link layers: relations between atlases that may not cite each other (ADR 0012, amendment of
2026-12-20). The format is in `okf_atlas/schemas/link-layer.md`.

A link layer is one JSON file, `links.json`, kept outside every atlas. It is installed with
`atlas home links install <source>` into `<home>/links/<name>/`, read-only, next to its
`installed.json`.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import urllib.parse
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from okf_atlas.ci.lib import bundle, schema_home, zones
from okf_atlas.home import store

FILE = "links.json"
FORMAT = 1
_NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_TOP = {"link_layer", "name", "atlases", "relations"}
_REL = {"source", "field", "target", "note"}


def relation_types() -> dict:
    """{entity type: {relation field: allowed target types, or "*"}} from the engine schemas."""
    base = schema_home.BASE_DIR
    common = json.loads((base / "common.schema.json").read_text(encoding="utf-8"))["properties"]
    out = {}
    for path in sorted(base.glob("*.schema.json")):
        if path.name == "common.schema.json":
            continue
        props = {**common, **json.loads(path.read_text(encoding="utf-8"))["properties"]}
        out[path.name[: -len(".schema.json")]] = {
            k: v["x-relation"] for k, v in props.items() if isinstance(v, dict) and "x-relation" in v}
    return out


def check(data: object) -> list:
    """The problems of a parsed `links.json`; empty when it is valid."""
    if not isinstance(data, dict):
        return ["links.json: not a JSON object"]
    problems = []
    if set(data) != _TOP:
        problems.append(f"links.json: keys are {', '.join(sorted(_TOP))}")
        return problems
    if data["link_layer"] != FORMAT or isinstance(data["link_layer"], bool):
        problems.append(f"link_layer: must be {FORMAT}")
    if not isinstance(data["name"], str) or not _NAME.match(data["name"]):
        problems.append("name: lowercase letters, digits and hyphens")
    atlases = data["atlases"]
    if not isinstance(atlases, dict) or len(atlases) < 2:
        problems.append("atlases: an object naming at least two atlases, each with its zone")
        atlases = {}
    for key, z in atlases.items():
        if not _NAME.match(key):
            problems.append(f"atlases.{key}: not an atlas key")
        try:
            zones.parse(f"atlases.{key}", z)
        except zones.ZoneError as e:
            problems.append(str(e))
    rels = data["relations"]
    if not isinstance(rels, list) or not rels:
        return problems + ["relations: a non-empty list"]
    types = relation_types()
    seen = set()
    for i, r in enumerate(rels):
        where = f"relations[{i}]"
        if not isinstance(r, dict) or not {"source", "field", "target"} <= set(r) or set(r) - _REL:
            problems.append(f"{where}: keys are source, field, target and optionally note")
            continue
        ends = {}
        for end in ("source", "target"):
            key, eid = bundle.split_target(r[end]) if isinstance(r[end], str) else (None, None)
            if key is None:
                problems.append(f"{where}.{end}: {r[end]!r} is not qualified as <atlas>:<id>")
            elif not bundle.ID_RE.match(eid):
                problems.append(f"{where}.{end}: {eid!r} is not a well-formed entity ID")
            elif key not in atlases:
                problems.append(f"{where}.{end}: atlas {key!r} is not declared in atlases")
            else:
                ends[end] = (key, eid)
        if len(ends) != 2:
            continue
        (skey, sid), (tkey, tid) = ends["source"], ends["target"]
        if skey == tkey:
            problems.append(f"{where}: both ends are in {skey}; a relation inside one atlas "
                            "belongs in that atlas")
        stype, ttype = sid.split("/", 1)[0], tid.split("/", 1)[0]
        allowed = types.get(stype, {}).get(r["field"])
        if allowed is None:
            known = ", ".join(sorted(types.get(stype, {}))) or "none"
            problems.append(f"{where}.field: {r['field']!r} is not a relation of a {stype} "
                            f"(known: {known})")
        elif allowed != "*" and ttype not in allowed:
            problems.append(f"{where}.target: a {r['field']} of a {stype} points to "
                            f"{', '.join(allowed)}, not to a {ttype}")
        if "note" in r and not isinstance(r["note"], str):
            problems.append(f"{where}.note: a string")
        k = (r["source"], r["field"], r["target"])
        if k in seen:
            problems.append(f"{where}: duplicate relation")
        seen.add(k)
    return problems


def layer_zones(data: dict) -> dict:
    return {k: zones.parse(k, z) for k, z in data["atlases"].items()}


# --- installed layers ---------------------------------------------------------------------


@dataclass
class Layer:
    name: str
    folder: Path
    info: dict
    data: dict

    @property
    def zones(self) -> dict:
        return layer_zones(self.data)

    @property
    def zone(self) -> zones.Zone:
        """The most restricted zone of its ends: the zone of the layer."""
        return zones.most_restricted(self.zones.values())

    def checked_at(self) -> Optional[datetime]:
        return store.parse_stamp(self.info.get("checked_at") or self.info.get("installed_at", ""))

    def is_stale(self, now: datetime) -> bool:
        t = self.checked_at()
        return t is None or now - t > store.STALE_AFTER

    def edges(self) -> list:
        """[(source atlas, source id, field, target atlas, target id)]."""
        out = []
        for r in self.data["relations"]:
            (sk, si), (tk, ti) = bundle.split_target(r["source"]), bundle.split_target(r["target"])
            out.append((sk, si, r["field"], tk, ti))
        return out


def installed(home: Path) -> list:
    out = []
    root = home / store.LINKS
    for d in sorted(root.iterdir()) if root.is_dir() else []:
        try:
            info = json.loads((d / store.INSTALLED).read_text(encoding="utf-8"))
            data = json.loads((d / FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not check(data):
            out.append(Layer(d.name, d, info, data))
    return out


def find(home: Path, name: str) -> Layer:
    for layer in installed(home):
        if layer.name == name:
            return layer
    names = ", ".join(l.name for l in installed(home)) or "none"
    raise store.HomeError(f"link layer {name!r} is not installed in {home} (installed: {names})")


def _source(text: str, profile: Optional[str]) -> tuple:
    """(Source, file name) of a link layer location: a `.json` file or a folder holding links.json."""
    scheme, base = store.parse_location(text, profile)
    if scheme == "file":
        path = Path(urllib.parse.unquote(urllib.parse.urlparse(base).path))
        if path.is_dir():
            return store.Source("file", path.as_uri(), "links", profile), FILE
        return store.Source("file", path.parent.as_uri(), "links", profile), path.name
    if base.endswith(".json"):
        head, name = base.rsplit("/", 1)
        return store.Source(scheme, head, "links", profile), name
    return store.Source(scheme, base, "links", profile), FILE


def fetch(text: str, profile: Optional[str]) -> tuple:
    """(Source, file name, raw bytes, parsed data), checked."""
    source, name = _source(text, profile)
    try:
        raw = source.read(name)
    except store.NotFound:
        raise store.HomeError(f"{source.url}/{name}: not found") from None
    try:
        data = json.loads(raw)
    except ValueError:
        raise store.HomeError(f"{source.url}/{name}: not JSON") from None
    problems = check(data)
    if problems:
        raise store.HomeError("not a valid link layer:\n  " + "\n  ".join(problems))
    return source, name, raw, data


def install(home: Path, text: str, profile: Optional[str], now: datetime,
            log: Callable[[str], None] = print) -> Layer:
    store.ensure_home(home)
    source, name, raw, data = fetch(text, profile)
    folder = home / store.LINKS / data["name"]
    (home / store.LINKS).mkdir(exist_ok=True, mode=0o700)
    incoming = Path(tempfile.mkdtemp(dir=home / store.LINKS, prefix=".incoming-"))
    try:
        (incoming / FILE).write_bytes(raw)
        os.chmod(incoming / FILE, 0o444)
        lz = layer_zones(data)
        info = {
            "checked_at": store.stamp(now),
            "installed_at": store.stamp(now),
            "name": data["name"],
            "relations": len(data["relations"]),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "source": f"{source.url}/{name}",
            "zone": zones.most_restricted(lz.values()).as_dict(),
            "zones": {k: z.as_dict() for k, z in sorted(lz.items())},
        }
        if profile:
            info["profile"] = profile
        (incoming / store.INSTALLED).write_bytes(store.json_bytes(info))
        old = home / store.LINKS / f".old-{data['name']}"
        store.remove_tree(old)
        if folder.exists():
            os.replace(folder, old)
        os.replace(incoming, folder)
        store.remove_tree(old)
    finally:
        store.remove_tree(incoming)
    layer = Layer(data["name"], folder, info, data)
    log(f"links {layer.name}: {len(data['relations'])} relation(s) between "
        f"{', '.join(sorted(lz))}; zone {layer.zone.text()}")
    for inst in store.installed(home):
        declared = lz.get(inst.key)
        if declared is not None and inst.zone is not None and declared != inst.zone:
            log(f"links {layer.name}: warning: it gives {inst.key} the zone {declared.text()}, "
                f"the installed export says {inst.zone.text()}")
    return layer


def uninstall(home: Path, name: str) -> None:
    store.remove_tree(find(home, name).folder)
