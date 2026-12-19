#!/usr/bin/env python3
"""Build the private and public atlas exports (ADR 0005, ADR 0006).

Usage:
    atlas exports --version YYYY.MM.DD.N [--built-at TIMESTAMP]
        [--atlas atlas] [--schemas schemas] [--index index] [--out exports]

Writes:
    <out>/private/<version>/atlas-private.tar.gz
    <out>/private/<version>/export.json      (immutable descriptor of that version)
    <out>/private/latest.json                (same bytes as the newest export.json)
    <out>/public/<version>/atlas-public.tar.gz
    <out>/public/<version>/export.json
    <out>/public/latest.json

The format of the archives, the records and `content_hash` is specified in
`schemas/export-format.md`; this script is its reference implementation.

Checks, all run before anything is written:
  * every entity file parses (strict frontmatter reader, `ci/lib/frontmatter.py`),
    sits in a type folder with a schema, has a matching `type`, has no
    field unknown to its schema, and has RFC 3339 timestamps with an offset
    in `stale_after` and `verified[0].at` (consumers parse them as instants);
  * `ci/scan_secrets.py` on both exports (forbidden everywhere);
  * `ci/value_guard.py` on the public export (no 12-digit number, no IP).
Any failure: every problem is printed, nothing is written under <out>, exit 1.
Usage errors exit 2. The build does not validate entities against the schemas
(that is `ci/validate.py`, ADR 0009).

Determinism: the same inputs, `--version` and `--built-at` give byte-identical
archives (sorted members, mtime 0, uid/gid 0, fixed modes, gzip without name
or timestamp). `--built-at` defaults to `<version date>T00:00:00Z`; the wall
clock is never read.

Python standard library only (ADR 0009).
"""
from __future__ import annotations

import argparse
import fnmatch
import gzip
import hashlib
import io
import json
import os
import re
import sys
import tarfile
from datetime import date
from pathlib import Path
from typing import Any, NamedTuple, Optional
from okf_atlas.ci import scan_secrets  # noqa: E402
from okf_atlas.ci import value_guard  # noqa: E402
from okf_atlas.ci.lib import bundle, frontmatter  # noqa: E402
from okf_atlas.ci.lib import config as atlas_config  # noqa: E402
from okf_atlas.ci.lib import root as atlas_root  # noqa: E402
from okf_atlas.ci.lib import schemas as schema_lib  # noqa: E402

# Export format 2.0 (ADR 0011 §4): a format id that names no atlas, and the
# `atlas` key (the `name` of atlas.json) in every manifest and descriptor.
FORMAT = "okf-atlas-export"
# 2.1 (ADR 0012, amendment of 2026-12-20): the optional key `zone` in manifests and
# descriptors; relation values `<atlas>:<id>` in private records only.
FORMAT_VERSION = "2.1"

# Fields left out of content_hash: they move on every re-verification without
# any fact changing (schemas/export-format.md, "content_hash").
HASH_EXCLUDED = ("generated", "stale_after", "verified", "verified_at")
# Catalogue keys copied from the exported fields when present.
CATALOGUE_FIELDS = ("title", "description", "lifecycle", "status", "tags", "category",
                    "stale_after", "unconfirmed")
# Timestamps consumers parse as instants (schemas/export-format.md §3).
INSTANT_FIELDS = ("stale_after",)
MAX_SAFE_INT = 2 ** 53 - 1

_VERSION = re.compile(r"^([0-9]{4})\.([0-9]{2})\.([0-9]{2})\.([1-9][0-9]*)$")
_TIMESTAMP = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
                        r"(?:\.[0-9]+)?(?:Z|[+-][0-9]{2}:[0-9]{2})$")


class BuildError(Exception):
    def __init__(self, problems):
        self.problems = list(problems)
        super().__init__("\n".join(self.problems))


class UsageError(BuildError):
    """Bad arguments (exit 2)."""


class Entity(NamedTuple):
    id: str
    type: str
    source: str        # "atlas/<id>.md": path in the private archive and allowlist key
    fields: dict       # frontmatter as written
    body: str          # normalised body


class Export(NamedTuple):
    name: str          # "private" | "public"
    members: dict      # archive path -> bytes
    manifest: dict
    sources: dict      # archive path -> logical source path, for the allowlist


# ---------------------------------------------------------------------------
# content_hash

def _check_canonical(value: Any, where: str) -> None:
    if isinstance(value, bool) or isinstance(value, str):
        return
    if isinstance(value, int):
        if abs(value) > MAX_SAFE_INT:
            raise ValueError(f"{where}: integer outside +/-(2^53-1)")
        return
    if isinstance(value, list):
        for i, v in enumerate(value):
            _check_canonical(v, f"{where}[{i}]")
        return
    if isinstance(value, dict):
        for k, v in value.items():
            if not isinstance(k, str):
                raise ValueError(f"{where}: non-string key")
            _check_canonical(v, f"{where}.{k}")
        return
    raise ValueError(f"{where}: {type(value).__name__} is not allowed in an export")


def canonical_json(value: Any) -> bytes:
    """Canonical form hashed by content_hash: UTF-8 JSON, keys sorted by code
    point, no whitespace, non-ASCII characters written as is."""
    _check_canonical(value, "$")
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def content_hash(fields: dict, body: Optional[str] = None) -> str:
    """`sha256:<hex>` of {"fields": fields minus HASH_EXCLUDED} (public), or of
    {"body": body, "fields": ...} (private)."""
    obj = {"fields": {k: v for k, v in fields.items() if k not in HASH_EXCLUDED}}
    if body is not None:
        obj["body"] = body
    return "sha256:" + hashlib.sha256(canonical_json(obj)).hexdigest()


def normalise_body(body: str) -> str:
    """Leading blank lines and trailing whitespace removed; one final LF unless empty."""
    body = re.sub(r"\A(?:[ \t]*\n)+", "", body).rstrip()
    return body + "\n" if body else ""


# ---------------------------------------------------------------------------
# Reading the bundle

def load_entities(atlas_dir: Path, types: dict) -> list:
    problems, entities = [], []
    for ef in bundle.entity_files(atlas_dir):
        where = f"{atlas_dir.name}/{ef.id}.md"
        if ef.folder not in types:
            problems.append(f"{where}: unknown type folder {ef.folder or '(bundle root)'!r}; "
                            f"known: {', '.join(sorted(types))}")
            continue
        try:
            doc = frontmatter.read_file(ef.path)
        except frontmatter.FrontmatterError as e:
            problems.append(f"{where}:{e.line}: {e.message}" if e.line else f"{where}: {e.message}")
            continue
        fields, ts = doc.data, types[ef.folder]
        local = []
        if fields.get("type") != ef.folder:
            local.append(f"type is {fields.get('type')!r} but the file is in {ef.folder}/")
        for key in fields:
            if key not in ts.fields:
                local.append(f"field {key!r} is unknown to schemas/{ef.folder}.schema.json "
                             "and common.schema.json")
        for key in ("aliases", "unconfirmed"):
            v = fields.get(key, [])
            if not (isinstance(v, list) and all(isinstance(x, str) for x in v)):
                local.append(f"{key} must be a list of strings")
        instants = [(k, fields[k]) for k in INSTANT_FIELDS if k in fields]
        try:
            instants += [("verified[0].at", schema_lib.resolve_path(fields, "verified[0].at"))]
        except KeyError:
            pass
        for k, v in instants:
            if not (isinstance(v, str) and _TIMESTAMP.match(v)):
                local.append(f"{k} must be a timestamp YYYY-MM-DDThh:mm:ss[.f] with Z or "
                             "+hh:mm (RFC 3339)")
        try:
            _check_canonical(fields, "$")
        except ValueError as e:
            local.append(str(e))
        if local:
            problems += [f"{where}: {p}" for p in local]
            continue
        entities.append(Entity(ef.id, ef.folder, f"atlas/{ef.id}.md", fields,
                               normalise_body(doc.body)))
    if problems:
        raise BuildError(problems)
    return entities


def public_fields(fields: dict, ts: schema_lib.TypeSchema) -> dict:
    """Publishable fields only, the x-public-derived fields, and `unconfirmed`
    restricted to publishable field names (dropped when that leaves it empty)."""
    out = {k: v for k, v in fields.items() if ts.fields[k].publishable}
    # A relation to another atlas names an entity of that atlas: it travels in the private
    # export only (ADR 0012, amendment of 2026-12-20).
    for k in [k for k in out if ts.fields[k].relation]:
        v = out[k]
        if isinstance(v, str) and bundle.split_target(v)[0] is not None:
            del out[k]
        elif isinstance(v, list):
            kept = [x for x in v if not (isinstance(x, str) and bundle.split_target(x)[0] is not None)]
            if len(kept) != len(v):
                if kept:
                    out[k] = kept
                else:
                    del out[k]
    for d in ts.derived:
        try:
            out[d["name"]] = schema_lib.resolve_path(fields, d["from"])
        except KeyError:
            pass
    if "unconfirmed" in out:
        kept = [n for n in out["unconfirmed"] if n in ts.fields and ts.fields[n].publishable]
        if kept:
            out["unconfirmed"] = kept
        else:
            del out["unconfirmed"]
    return out


# ---------------------------------------------------------------------------
# Building the exports in memory

def _json_bytes(obj: Any) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def _record(e: Entity, fields: dict, private: bool) -> dict:
    rec = {
        "id": e.id,
        "type": e.type,
        "aliases": list(fields.get("aliases", [])),
        "content_hash": content_hash(fields, e.body if private else None),
        "fields": fields,
    }
    if private:
        rec["body"] = e.body
        rec["path"] = e.source
    return rec


def _catalogue_entry(rec: dict) -> dict:
    entry = {"id": rec["id"], "type": rec["type"], "aliases": rec["aliases"],
             "content_hash": rec["content_hash"], "file": f"entities/{rec['type']}.json"}
    for k in CATALOGUE_FIELDS:
        if k in rec["fields"]:
            entry[k] = rec["fields"][k]
    entry.setdefault("tags", [])
    return entry


def build_export(name: str, entities: list, types: dict, meta: dict,
                 extra_trees: tuple = ()) -> Export:
    private = name == "private"
    members, sources = {}, {}
    by_type = {t: [] for t in types}
    for e in entities:
        fields = e.fields if private else public_fields(e.fields, types[e.type])
        by_type[e.type].append(_record(e, fields, private))
    catalogue = []
    for t, recs in sorted(by_type.items()):
        recs.sort(key=lambda r: r["id"])
        members[f"entities/{t}.json"] = _json_bytes({"type": t, "entities": recs})
        catalogue += [_catalogue_entry(r) for r in recs]
    catalogue.sort(key=lambda c: c["id"])
    members["catalogue.json"] = _json_bytes({"entities": catalogue})
    counts = {t: len(r) for t, r in sorted(by_type.items())}
    counts["total"] = len(entities)
    manifest = {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "atlas": meta["atlas"],
        "export": name,
        "version": meta["version"],
        "built_at": meta["built_at"],
        "okf_version": meta["okf_version"],
        "schemas_digest": meta["schemas_digest"],
        "content_hash": {"algorithm": "sha256", "covers_body": private,
                         "excluded_fields": list(HASH_EXCLUDED)},
        "counts": counts,
    }
    if meta.get("zone"):
        manifest["zone"] = meta["zone"]
    members["manifest.json"] = _json_bytes(manifest)
    for prefix, root in extra_trees:
        for rel, path in bundle.tree_files(root):
            members[f"{prefix}/{rel}"] = path.read_bytes()
            sources[f"{prefix}/{rel}"] = f"{prefix}/{rel}"
    return Export(name, members, manifest, sources)


def tar_gz(members: dict) -> bytes:
    """Deterministic .tar.gz: sorted regular files only, mtime 0, uid/gid 0,
    no owner names, mode 0644, PAX format; gzip level 9, no name, mtime 0."""
    buf = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buf, compresslevel=9, mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode="w", format=tarfile.PAX_FORMAT) as tar:
            for name in sorted(members):
                data = members[name]
                info = tarfile.TarInfo(name)
                info.size, info.mtime, info.mode = len(data), 0, 0o644
                info.uid = info.gid = 0
                info.uname = info.gname = ""
                tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Guards

def _walk_strings(obj: Any, path: str = "$"):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield f"{path}.{k}(key)", k
            yield from _walk_strings(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk_strings(v, f"{path}[{i}]")
    elif isinstance(obj, str):
        yield path, obj


def _allowed(logical: Optional[str], rule: str, allowlist) -> bool:
    return logical is not None and any(
        rule == r and fnmatch.fnmatch(logical, g) for g, r in allowlist)


def secret_findings(export: Export, allowlist) -> list:
    """scan_secrets rules on every member. JSON members are walked string by
    string (a body keeps its lines); records are checked against the
    allowlist under their source path (atlas/<id>.md), like `atlas scan`."""
    out = []
    for name in sorted(export.members):
        if scan_secrets.is_forbidden_name(name.rsplit("/", 1)[-1]):
            out.append(f"{export.name}:{name}: forbidden-file")
            continue
        data = export.members[name]
        if name.endswith(".json"):
            obj = json.loads(data.decode("utf-8"))
            units = []
            if isinstance(obj, dict) and isinstance(obj.get("entities"), list):
                for i, rec in enumerate(obj["entities"]):
                    units.append((f"$.entities[{i}]", rec, f"atlas/{rec.get('id')}.md"))
                rest = {k: v for k, v in obj.items() if k != "entities"}
                units.append(("$", rest, None))
            else:
                units.append(("$", obj, None))
            for base, unit, logical in units:
                for path, text in _walk_strings(unit, base):
                    for n, hit in scan_secrets.scan_text(text):
                        if not _allowed(logical, hit.rule, allowlist):
                            loc = f"{path} line {n}" if "\n" in text else path
                            out.append(f"{export.name}:{name}:{loc}: {hit.rule} "
                                       f"[{scan_secrets.redact(hit.value)}]")
        else:
            text = data.decode("utf-8", errors="replace")
            for n, hit in scan_secrets.scan_text(text):
                if not _allowed(export.sources.get(name), hit.rule, allowlist):
                    out.append(f"{export.name}:{name}:{n}: {hit.rule} "
                               f"[{scan_secrets.redact(hit.value)}]")
    return out


def guard_findings(export: Export) -> list:
    out = []
    for name in sorted(export.members):
        data = export.members[name].decode("utf-8")
        obj = json.loads(data) if name.endswith(".json") else data
        for f in value_guard.check_values(obj):
            out.append(f"{export.name}:{name}:{f.location}: {f.rule}: "
                       f"{value_guard.RULES[f.rule]} [{f.redacted}]")
    return out


def forbidden_in_trees(trees: tuple) -> list:
    """Forbidden file names (.env, *.pem ...) anywhere in the bundled trees,
    hidden files included; such a file is never read."""
    out = []
    for prefix, root in trees:
        for rel, _ in bundle.tree_files(root, hidden=True):
            if scan_secrets.is_forbidden_name(rel.rsplit("/", 1)[-1]):
                out.append(f"{prefix}/{rel}: forbidden-file (never bundled, never read)")
    return out


# ---------------------------------------------------------------------------
# Writing

def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def descriptor(export: Export, archive_rel: str, archive: bytes) -> dict:
    """Content of <version>/export.json, and of latest.json for the newest version."""
    m = export.manifest
    out = {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "atlas": m["atlas"],
        "export": export.name,
        "version": m["version"],
        "built_at": m["built_at"],
        "archive": archive_rel,
        "archive_sha256": hashlib.sha256(archive).hexdigest(),
        "archive_size": len(archive),
        "counts": m["counts"],
    }
    if "zone" in m:
        out["zone"] = m["zone"]
    return out


# ---------------------------------------------------------------------------

def build(version: str, atlas: Path, schemas: Path, index: Path, out: Path,
          built_at: Optional[str] = None, *, atlas_name: str,
          zone: Optional[dict] = None) -> dict:
    """Build both exports of the atlas named `atlas_name` (the `name` of its
    atlas.json) and write them under `out`. Returns {name: archive path}.
    Raises BuildError (nothing written) on any problem."""
    m = _VERSION.match(version)
    if not m:
        raise UsageError([f"--version {version!r}: expected YYYY.MM.DD.N (N >= 1)"])
    try:
        vdate = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        raise UsageError([f"--version {version!r}: not a real date"]) from None
    built_at = built_at or f"{vdate.isoformat()}T00:00:00Z"
    if not _TIMESTAMP.match(built_at):
        raise UsageError([f"--built-at {built_at!r}: expected YYYY-MM-DDThh:mm:ss with Z "
                          "or +hh:mm"])
    for label, d in (("--atlas", atlas), ("--schemas", schemas), ("--index", index)):
        if not d.is_dir():
            raise UsageError([f"{label} {d}: not a directory"])

    try:
        types = schema_lib.load(schemas)
    except schema_lib.SchemaError as e:
        raise BuildError([str(e)]) from None
    root_index = atlas / "index.md"
    try:
        okf = frontmatter.read_file(root_index).data.get("okf_version")
    except (OSError, frontmatter.FrontmatterError) as e:
        raise BuildError([f"{root_index}: cannot read okf_version: {e}"]) from None
    if not isinstance(okf, str):
        raise BuildError([f"{root_index}: okf_version must be a quoted string"])

    trees = (("atlas", atlas), ("index", index))
    problems = forbidden_in_trees(trees)
    if problems:
        raise BuildError(problems)
    entities = load_entities(atlas, types)
    meta = {"atlas": atlas_name, "version": version, "built_at": built_at, "okf_version": okf,
            "schemas_digest": schema_lib.schemas_digest(schemas), "zone": zone}
    private = build_export("private", entities, types, meta, extra_trees=trees)
    public = build_export("public", entities, types, meta)

    try:
        allowlist = scan_secrets.allowlist_for(Path(atlas))
    except scan_secrets.AllowlistError as e:
        raise BuildError([f"secret-scan allowlist: {e}"]) from None
    problems = secret_findings(private, allowlist) + secret_findings(public, allowlist)
    problems += guard_findings(public)
    if problems:
        raise BuildError(problems)

    # Same order as the publish job: archives, then the per-version
    # descriptors, then the latest.json pointers.
    written, descriptors = {}, []
    for exp in (private, public):
        archive = tar_gz(exp.members)
        rel = f"{version}/atlas-{exp.name}.tar.gz"
        path = out / exp.name / rel
        _write_atomic(path, archive)
        written[exp.name] = path
        descriptors.append((exp.name, _json_bytes(descriptor(exp, rel, archive))))
    for name, data in descriptors:
        _write_atomic(out / name / version / "export.json", data)
    for name, data in descriptors:
        _write_atomic(out / name / "latest.json", data)
    return written


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--version", required=True, help="export version YYYY.MM.DD.N")
    ap.add_argument("--built-at", help="build time recorded in the exports "
                    "(default: <version date>T00:00:00Z)")
    ap.add_argument("--atlas", type=Path, default=Path("atlas"))
    ap.add_argument("--schemas", type=Path, default=Path("schemas"))
    ap.add_argument("--index", type=Path, default=Path("index"))
    ap.add_argument("--out", type=Path, default=Path("exports"))
    ap.add_argument("--root", type=Path, default=None,
                    help="atlas root, whose atlas.json names the atlas (default: the working "
                         "directory or the first parent that holds atlas.json)")
    args = ap.parse_args(argv)
    try:
        config = atlas_root.find_config(args.root)
    except (atlas_root.RootError, atlas_config.ConfigError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    try:
        written = build(args.version, args.atlas, args.schemas, args.index, args.out,
                        args.built_at, atlas_name=config.name,
                        zone=config.zone.as_dict() if config.zone else None)
    except BuildError as e:
        for p in e.problems:
            print(f"error: {p}", file=sys.stderr)
        print(f"build_exports: {len(e.problems)} problem(s); nothing written", file=sys.stderr)
        return 2 if isinstance(e, UsageError) else 1
    for name, path in written.items():
        print(f"{name}: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
