"""Existing entities and their natural-key index (ADR 0007 decision 3).

Entities are the `.md` files of `atlas/<type>/` found by `ci/lib/bundle.py`
and read with the CI reader. A file that does not parse stops the run
(`LoadError`): its natural key is unknown, so a collector could otherwise
create a duplicate of it.

Natural key: the tuple of the declared `natural_key` fields. A list value with
one item counts as that item, a longer list as the tuple of its items, so a
hand-written `hosts: [x]` matches a collected `hosts: x`. An entity missing a
key field is "unkeyed": it cannot be matched and is reported, so an admin can
complete it before the collector creates a duplicate.
"""
from __future__ import annotations

from pathlib import Path
from typing import NamedTuple, Optional

from okf_atlas.ci.lib import bundle
from okf_atlas.ci.lib import frontmatter as reader


class LoadError(ValueError):
    pass


class Entity(NamedTuple):
    id: str
    path: Path
    data: dict
    text: str


def load_type(atlas_dir, entity_type: str) -> list:
    """Every entity of `atlas/<entity_type>/`, sorted by ID."""
    out, errors = [], []
    root = Path(atlas_dir)
    if not root.is_dir():
        return out
    for ef in bundle.entity_files(root):
        if ef.folder != entity_type:
            continue
        try:
            text = ef.path.read_bytes().decode("utf-8")
            doc = reader.read_text(text, ef.id + ".md")
        except (UnicodeDecodeError, reader.FrontmatterError) as e:
            errors.append(str(e))
            continue
        out.append(Entity(ef.id, ef.path, doc.data, text))
    if errors:
        raise LoadError(f"{len(errors)} {entity_type} file(s) cannot be read; fix them "
                        "before collecting:\n  " + "\n  ".join(errors))
    return out


def key_part(value):
    if isinstance(value, list):
        return value[0] if len(value) == 1 else tuple(value)
    return value


def key_of(data: dict, natural_key) -> Optional[tuple]:
    """The natural key of a frontmatter dict, or None if a part is missing."""
    parts = []
    for f in natural_key:
        v = data.get(f)
        if v is None or v == "" or v == []:
            return None
        parts.append(key_part(v))
    return tuple(parts)


def format_key(natural_key, key: tuple) -> str:
    """`forge=gitlab, forge_id=42`, for reports. Natural keys hold no secret by construction
    (IDs, names, regions); hosts and account IDs may appear: reports stay local
    and go into the merge request description, never into a public file."""
    return ", ".join(f"{f}={v}" for f, v in zip(natural_key, key))


class Index(NamedTuple):
    by_key: dict        # key -> Entity (unique keys only)
    duplicates: dict    # key -> [ids] sharing that key
    unkeyed: list       # ids without a complete key
    ids: frozenset      # every entity ID of the type
    aliases: dict       # alias -> id of the entity that carries it


def build_index(entities, natural_key) -> Index:
    groups: dict = {}
    unkeyed = []
    aliases = {}
    for e in entities:
        k = key_of(e.data, natural_key)
        if k is None:
            unkeyed.append(e.id)
        else:
            groups.setdefault(k, []).append(e)
        for a in e.data.get("aliases", []) or []:
            if isinstance(a, str):
                aliases.setdefault(a, e.id)
    by_key = {k: v[0] for k, v in groups.items() if len(v) == 1}
    dups = {k: sorted(x.id for x in v) for k, v in groups.items() if len(v) > 1}
    return Index(by_key, dups, unkeyed, frozenset(e.id for e in entities), aliases)
