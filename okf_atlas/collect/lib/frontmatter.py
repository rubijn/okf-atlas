"""Deterministic writing and in-place editing of entity frontmatter (ADR 0007 decision 4).

Reading is done by `ci/lib/frontmatter.py`, the strict reader of the CI: the
same parser decides what a file means for the collectors and for validation.
Every text this module produces is re-read with it and compared with the
intended data before it is returned, so a written file is always readable by
the CI.

Editing an existing file (`Editor`)
-----------------------------------
The frontmatter is cut into top-level field blocks: a key line at column 0 and
every following line up to the last indented content line before the next key.
Blank lines and comments between two blocks belong to neither. Only the blocks
of the fields that are set or removed are rewritten; every other line, the
order of the other fields, comments between blocks and the body (everything
after the closing `---`) come back byte-identical. A field set to a value equal
to the one already in the file (as the CI reader parses it) is left as written,
with its comments and quoting. A rewritten block loses a trailing comment on
its own lines. A new field is inserted after the nearest field that precedes it
in the canonical order, or before the nearest field that follows it.

Layout of a new file (`render_document`)
----------------------------------------
Keys in the order of `schemas/entity-writing-guide.md` §2.2 (`schema.TypeInfo.order`),
two-space indentation, block lists, the body after a blank line.

Scalars
-------
* `true` / `false`; integers as digits.
* A string is written plain when the CI reader reads it back unchanged as a
  string (so ISO dates and timestamps stay unquoted, as the guide asks);
  otherwise double-quoted with YAML escapes. Always double-quoted: actors
  (`by`), `resource`, `account_id`, any value containing `://` (URLs) or `#`
  (guide §2.3).
* Empty lists and empty mappings cannot be written (the subset has no flow
  style): a field whose value would be empty is removed instead.
"""
from __future__ import annotations

import re
from typing import Any, Iterable, NamedTuple, Optional

from okf_atlas.ci.lib import frontmatter as reader

INDENT = "  "
FORCE_QUOTE_KEYS = frozenset({"by", "resource", "account_id"})
SUB_KEY_ORDER = {
    "verified": ("by", "at"),
    "generated": ("by", "at"),
    "sources": ("id", "resource", "title", "author", "last_modified"),
}
_KEY_LINE = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*):(?: |$)")


class WriteError(ValueError):
    """A value the subset cannot hold, or an edit whose result does not read back."""


# -- scalars ---------------------------------------------------------------------

def _plain_ok(value: str) -> bool:
    if not value or value != value.strip(" ") or "\n" in value:
        return False
    try:
        return reader.loads("k: " + value) == {"k": value}
    except reader.FrontmatterError:
        return False


def _double_quoted(value: str) -> str:
    out = []
    for ch in value:
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        elif ch in "\x85  " or (ch != " " and not ch.isprintable()):
            code = ord(ch)
            out.append(f"\\x{code:02x}" if code < 0x100 else
                       f"\\u{code:04x}" if code < 0x10000 else f"\\U{code:08x}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def render_scalar(value: Any, key: Optional[str] = None) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if not isinstance(value, str):
        raise WriteError(f"{key}: unsupported value type {type(value).__name__}")
    if (key not in FORCE_QUOTE_KEYS and "://" not in value and "#" not in value
            and _plain_ok(value)):
        return value
    return _double_quoted(value)


# -- blocks ----------------------------------------------------------------------

def _ordered_items(key: str, mapping: dict) -> list:
    order = SUB_KEY_ORDER.get(key, ())
    keys = [k for k in order if k in mapping] + [k for k in mapping if k not in order]
    return [(k, mapping[k]) for k in keys]


def _is_empty(value: Any) -> bool:
    return value is None or (isinstance(value, (list, dict)) and not value)


def render_field(key: str, value: Any) -> list:
    """Lines of one top-level field."""
    if _is_empty(value):
        raise WriteError(f"{key}: empty value; remove the field instead")
    if isinstance(value, list):
        lines = [f"{key}:"]
        for item in value:
            if isinstance(item, dict):
                if not item:
                    raise WriteError(f"{key}: empty mapping in a list")
                for n, (k, v) in enumerate(_ordered_items(key, item)):
                    if isinstance(v, (list, dict)):
                        raise WriteError(f"{key}.{k}: nested collections are not written")
                    prefix = INDENT + ("- " if n == 0 else "  ")
                    lines.append(f"{prefix}{k}: {render_scalar(v, k)}")
            elif isinstance(item, list):
                raise WriteError(f"{key}: lists of lists are not allowed")
            else:
                lines.append(f"{INDENT}- {render_scalar(item, key)}")
        return lines
    if isinstance(value, dict):
        lines = [f"{key}:"]
        for k, v in _ordered_items(key, value):
            if isinstance(v, (list, dict)):
                raise WriteError(f"{key}.{k}: nested collections are not written")
            lines.append(f"{INDENT}{k}: {render_scalar(v, k)}")
        return lines
    return [f"{key}: {render_scalar(value, key)}"]


def render_frontmatter(data: dict, order: Iterable[str]) -> list:
    """Lines of a frontmatter (without the `---` lines), keys in `order` first,
    then any other key in the order of `data`. Empty values are skipped."""
    order = list(order)
    keys = [k for k in order if k in data] + [k for k in data if k not in order]
    lines = []
    for k in keys:
        if not _is_empty(data[k]):
            lines += render_field(k, data[k])
    return lines


def render_document(data: dict, order: Iterable[str], body: str = "") -> str:
    """Text of a new entity file. `body` is written after a blank line."""
    lines = ["---"] + render_frontmatter(data, order) + ["---"]
    text = "\n".join(lines) + "\n"
    if body:
        text += "\n" + body.lstrip("\n")
        if not text.endswith("\n"):
            text += "\n"
    doc = reader.read_text(text)
    expected = {k: v for k, v in data.items() if not _is_empty(v)}
    if doc.data != expected:
        raise WriteError("rendered frontmatter does not read back as the intended data")
    return text


# -- editing ---------------------------------------------------------------------

class _Seg(NamedTuple):
    key: Optional[str]   # None for blank lines and comments between blocks
    lines: list


def _segments(fm_lines: list) -> list:
    segs: list = []
    cur: Optional[_Seg] = None
    pending: list = []
    for line in fm_lines:
        stripped = line.strip(" ")
        if stripped == "" or stripped.startswith("#"):
            pending.append(line)
        elif not line.startswith(" "):
            m = _KEY_LINE.match(line)
            if not m:  # the CI reader accepted the file, so this cannot happen
                raise WriteError("unexpected top-level line in the frontmatter")
            if cur is not None:
                segs.append(cur)
            if pending:
                segs.append(_Seg(None, pending))
                pending = []
            cur = _Seg(m.group(1), [line])
        else:
            if cur is None:
                raise WriteError("indented content before the first key")
            cur.lines.extend(pending)
            cur.lines.append(line)
            pending = []
    if cur is not None:
        segs.append(cur)
    if pending:
        segs.append(_Seg(None, pending))
    return segs


class Editor:
    """Edit the frontmatter of one existing entity file in place.

        ed = Editor(text, order)        # order: TypeInfo.order
        ed.data                         # what the CI reader reads
        ed.set("default_branch", "main")
        ed.remove("archived")
        new_text = ed.text()            # verified by re-reading
    """

    def __init__(self, text: str, order: Iterable[str], path=None):
        self.path = path
        self.original = text
        self.data = reader.read_text(text, path).data   # raises FrontmatterError
        lines = text.split("\n")
        close = lines.index("---", 1)
        self._head = lines[:1]
        self._tail = lines[close:]          # closing '---' and the body, untouched
        self._segs = _segments(lines[1:close])
        self._order = list(order)
        self._expected = dict(self.data)

    def keys(self) -> list:
        return [s.key for s in self._segs if s.key]

    def _index(self, key: str) -> int:
        for i, s in enumerate(self._segs):
            if s.key == key:
                return i
        return -1

    def set(self, key: str, value: Any) -> bool:
        """Set a field; an empty value (None, [], {}) removes it. Returns True
        if the file changes."""
        if _is_empty(value):
            return self.remove(key)
        if key in self._expected and self._expected[key] == value:
            return False
        lines = render_field(key, value)
        i = self._index(key)
        if i >= 0:
            self._segs[i] = _Seg(key, lines)
        else:
            self._segs.insert(self._insert_at(key), _Seg(key, lines))
        self._expected[key] = value
        return True

    def remove(self, key: str) -> bool:
        i = self._index(key)
        if i < 0:
            return False
        del self._segs[i]
        self._expected.pop(key, None)
        return True

    def _rank(self, key: str) -> Optional[int]:
        return self._order.index(key) if key in self._order else None

    def _insert_at(self, key: str) -> int:
        rank = self._rank(key)
        fields = [(i, s.key) for i, s in enumerate(self._segs) if s.key]
        if rank is not None:
            before = [i for i, k in fields if self._rank(k) is not None and self._rank(k) < rank]
            if before:
                return before[-1] + 1
            after = [i for i, k in fields if self._rank(k) is not None and self._rank(k) > rank]
            if after:
                i = after[0]
                # Keep a comment or blank lines that sit just above the next key
                # with that key, unless they open the frontmatter.
                if i > 0 and self._segs[i - 1].key is None and i - 1 > 0:
                    return i - 1
                return i
        # Unknown rank or no field at all: after the last field.
        return fields[-1][0] + 1 if fields else len(self._segs)

    def text(self) -> str:
        lines = list(self._head)
        for s in self._segs:
            lines.extend(s.lines)
        lines.extend(self._tail)
        text = "\n".join(lines)
        doc = reader.read_text(text, self.path)
        if doc.data != self._expected:
            raise WriteError("edited frontmatter does not read back as the intended data")
        if not text.endswith("\n".join(self._tail)):
            raise WriteError("edit changed the body")
        return text

    @property
    def expected(self) -> dict:
        """The frontmatter data after the edits (what `text()` reads back as)."""
        return dict(self._expected)

    def changed(self) -> bool:
        return self.text() != self.original
