"""Strict reader for the YAML frontmatter of atlas entity files.

Python standard library only (ADR 0009). It reads the YAML subset that
`schemas/entity-writing-guide.md` §2.3 prescribes and rejects everything else
with the file name and line number, instead of guessing. PyYAML is not used:
`ci/` scripts must run with the standard library alone.

API
---
    read_file(path) -> Document          # file on disk
    read_text(text, path=None) -> Document
    split(text, path=None) -> (yaml_text, yaml_first_line, body, body_first_line)
    loads(yaml_text, path=None, first_line=1) -> dict
    FrontmatterError                     # .path, .line, .message; str() = "path:line: message"

`Document.data` is the frontmatter as a dict, `Document.body` the text after
the closing `---` line, exactly as written, `Document.body_line` the line
number where the body starts.

The file
--------
* UTF-8, no byte order mark, LF line endings (a CR anywhere is an error).
* First line exactly `---`; the frontmatter ends at the next line that is
  exactly `---`. Everything after that line is the body (not parsed here).

The YAML subset
---------------
* Indentation with spaces only. A tab anywhere in the frontmatter is an error.
* Blank lines and full-line comments (`# ...`, any indentation) are ignored.
  A trailing comment needs a space before `#`: `kind: app  # comment`.
* The top level is a block mapping. Keys are plain words
  (`[A-Za-z_][A-Za-z0-9_-]*`) followed by `:` and a space or the end of line.
  Quoted keys, `? ` complex keys and duplicate keys are errors.
* A value is either a scalar on the same line as its key, or a nested block
  (mapping or list) on the following lines, indented MORE than its key.
  `key:` with nothing nested is an error (YAML would read null: omit the key).
* Block lists: `- item`, exactly one space after the dash. An item is a
  scalar or a mapping whose first key sits on the dash line, the other keys
  aligned under it (`verified`, `sources`):
      verified:
        - by: "process:collect-gitlab"
          at: 2026-11-12T10:00:00+01:00
  Lists of lists (`- - x`) and bare `-` items are errors.
* Scalars:
  - double-quoted, with the YAML escapes (`\\" \\\\ \\/ \\n \\t \\uXXXX` ...),
    or single-quoted (`''` for a quote); both must close on the same line;
  - `true` / `false` -> bool. Any other YAML 1.1 boolean spelling
    (`yes`, `no`, `on`, `off`, `True`, `FALSE` ...) is an error: quote it;
  - `-?(0|[1-9][0-9]*)` -> int. Any other number YAML would resolve
    (float, octal, hex, `1_000`, `+1`, sexagesimal `1:30`, `.inf`) is an
    error: quote it;
  - unquoted ISO dates and timestamps, `YYYY-MM-DD` and
    `YYYY-MM-DDThh:mm:ss[.f][Z|+hh:mm|-hh:mm]`, are KEPT AS STRINGS exactly
    as written (PyYAML would build date objects); the date must be a real
    calendar date. Any other spelling YAML resolves as a timestamp (space
    separator, lowercase `t`, one-digit month, `+01` offset) is an error;
  - any other plain scalar is a string, trimmed. A plain scalar must not
    start with one of  [ ] { } , & * ! | > % @ and the backquote, nor with
    `- `, `? ` or `: `; it must not contain `: ` or end with `:`. Quote it
    instead.
* Rejected outright: null (`~`, `null`, empty values), flow collections
  (`[a, b]`, `{a: b}`), anchors `&`, aliases `*`, tags `!`, merge keys `<<`,
  block scalars `|` / `>`, multi-line plain or quoted scalars, directives
  `%`, document markers `---` / `...` inside the frontmatter.

Result types: dict, list, str, int, bool. Never float, None or date objects.
"""
from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import Any, NamedTuple, Optional, Union

__all__ = ["Document", "FrontmatterError", "loads", "read_file", "read_text", "split"]


class FrontmatterError(ValueError):
    """A file or text outside the supported subset. str() is `path:line: message`."""

    def __init__(self, message: str, path: Optional[Union[str, Path]] = None,
                 line: Optional[int] = None):
        self.message = message
        self.path = str(path) if path is not None else "<string>"
        self.line = line
        super().__init__(str(self))

    def __str__(self) -> str:
        if self.line is None:
            return f"{self.path}: {self.message}"
        return f"{self.path}:{self.line}: {self.message}"


class Document(NamedTuple):
    data: dict
    body: str
    body_line: int


class _Line(NamedTuple):
    no: int
    indent: int
    text: str


# Resolvers of PyYAML (YAML 1.1), used to refuse plain scalars that a YAML
# library would turn into something other than what this reader returns.
_YAML_BOOL = re.compile(r"^(?:yes|Yes|YES|no|No|NO|true|True|TRUE|false|False|FALSE"
                        r"|on|On|ON|off|Off|OFF|y|Y|n|N)$")
_YAML_NULL = re.compile(r"^(?:~|null|Null|NULL)$")
_YAML_INT = re.compile(r"^(?:[-+]?0b[0-1_]+|[-+]?0[0-7_]+|[-+]?(?:0|[1-9][0-9_]*)"
                       r"|[-+]?0x[0-9a-fA-F_]+|[-+]?[1-9][0-9_]*(?::[0-5]?[0-9])+)$")
_YAML_FLOAT = re.compile(r"^(?:[-+]?(?:[0-9][0-9_]*)\.[0-9_]*(?:[eE][-+][0-9]+)?"
                         r"|\.[0-9_]+(?:[eE][-+][0-9]+)?"
                         r"|[-+]?[0-9][0-9_]*(?::[0-5]?[0-9])+\.[0-9_]*"
                         r"|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN))$")
_YAML_TIMESTAMP = re.compile(r"^(?:[0-9]{4}-[0-9]{2}-[0-9]{2}"
                             r"|[0-9]{4}-[0-9]{1,2}-[0-9]{1,2}(?:[Tt]|[ \t]+)[0-9]{1,2}"
                             r":[0-9]{2}:[0-9]{2}(?:\.[0-9]*)?"
                             r"(?:[ \t]*(?:Z|[-+][0-9]{1,2}(?::[0-9]{2})?))?)$")

_INT = re.compile(r"^-?(?:0|[1-9][0-9]*)$")
_DATE = re.compile(r"^([0-9]{4})-([0-9]{2})-([0-9]{2})$")
_DATETIME = re.compile(r"^([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})"
                       r"(?:\.[0-9]+)?(?:Z|[+-]([0-9]{2}):([0-9]{2}))?$")
_KEY_LINE = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*):(?: (.*))?$")

_FIRST_CHAR_INDICATORS = set("[]{},&*!|>%@`")
_DQ_ESCAPES = {
    "0": "\0", "a": "\a", "b": "\b", "t": "\t", "n": "\n", "v": "\v", "f": "\f",
    "r": "\r", "e": "\x1b", " ": " ", '"': '"', "/": "/", "\\": "\\",
    "N": "\x85", "_": "\xa0", "L": " ", "P": " ",
}
_DQ_HEX = {"x": 2, "u": 4, "U": 8}


def split(text: str, path=None) -> tuple:
    """Split an entity file into (yaml_text, yaml_first_line, body, body_first_line)."""
    if text.startswith("﻿"):
        raise FrontmatterError("UTF-8 byte order mark; save the file without it", path, 1)
    if "\r" in text:
        line = text.count("\n", 0, text.index("\r")) + 1
        raise FrontmatterError("CR line ending; use LF only", path, line)
    lines = text.split("\n")
    if lines[0] != "---":
        raise FrontmatterError("the file must start with a '---' line (YAML frontmatter)", path, 1)
    for k in range(1, len(lines)):
        if lines[k] == "---":
            return ("\n".join(lines[1:k]), 2, "\n".join(lines[k + 1:]), k + 2)
    raise FrontmatterError("frontmatter is not closed by a '---' line", path, 1)


def read_text(text: str, path=None) -> Document:
    yaml_text, first, body, body_line = split(text, path)
    return Document(loads(yaml_text, path, first), body, body_line)


def read_file(path) -> Document:
    p = Path(path)
    try:
        text = p.read_bytes().decode("utf-8")
    except UnicodeDecodeError as e:
        raise FrontmatterError(f"not valid UTF-8 ({e.reason} at byte {e.start})", p) from None
    return read_text(text, p)


def loads(text: str, path=None, first_line: int = 1) -> dict:
    """Parse the YAML subset (see module docstring) into a dict."""
    lines = []
    for offset, raw in enumerate(text.split("\n")):
        no = first_line + offset
        if "\t" in raw:
            raise FrontmatterError("tab character; indent with spaces and do not use tabs", path, no)
        body = raw.lstrip(" ")
        if body == "" or body.startswith("#"):
            continue
        content = body.rstrip(" ")
        if content in ("---", "...") or content.startswith("%"):
            raise FrontmatterError(f"YAML document marker or directive {content[:3]!r} "
                                   "inside the frontmatter", path, no)
        lines.append(_Line(no, len(raw) - len(body), content))
    if not lines:
        raise FrontmatterError("empty frontmatter", path, first_line)
    parser = _Parser(lines, path)
    if lines[0].indent != 0:
        raise FrontmatterError("the first key must not be indented", path, lines[0].no)
    if _is_item(lines[0].text):
        raise FrontmatterError("the frontmatter must be a mapping of keys, not a list", path, lines[0].no)
    return parser.mapping(0)


def _is_item(text: str) -> bool:
    return text == "-" or text.startswith("- ")


class _Parser:
    def __init__(self, lines: list, path):
        self.lines = lines
        self.path = path
        self.i = 0

    def error(self, message: str, line: _Line):
        raise FrontmatterError(message, self.path, line.no)

    def _check_no_continuation(self, indent: int, line: _Line):
        if self.i < len(self.lines) and self.lines[self.i].indent > indent:
            self.error("indented line after a scalar value: multi-line scalars and "
                       "values on the next line are not allowed", self.lines[self.i])

    def node(self, indent: int):
        if _is_item(self.lines[self.i].text):
            return self.sequence(indent)
        return self.mapping(indent)

    def mapping(self, indent: int) -> dict:
        result: dict = {}
        while self.i < len(self.lines):
            line = self.lines[self.i]
            if line.indent < indent:
                break
            if line.indent > indent:
                self.error("unexpected indentation", line)
            if _is_item(line.text):
                self.error("list item where a key was expected (lists must be indented "
                           "under their key)", line)
            m = _KEY_LINE.match(line.text)
            if not m:
                if line.text[:1] in "\"'":
                    self.error("quoted keys are not allowed", line)
                if line.text.startswith("?"):
                    self.error("complex keys ('? ') are not allowed", line)
                self.error("expected 'key: value' (a plain key, a colon, then a space "
                           "or the end of the line)", line)
            key, rest = m.group(1), m.group(2)
            if _YAML_BOOL.match(key) or _YAML_NULL.match(key):
                self.error(f"key {key!r} would be read as a boolean or null by YAML", line)
            if key in result:
                self.error(f"duplicate key {key!r}", line)
            self.i += 1
            rest = (rest or "").strip(" ")
            if rest == "" or rest.startswith("#"):
                if self.i < len(self.lines) and self.lines[self.i].indent > indent:
                    result[key] = self.node(self.lines[self.i].indent)
                else:
                    self.error(f"key {key!r} has no value (YAML null); omit the key, or "
                               "indent its list or mapping under it", line)
            else:
                result[key] = self.scalar(rest, line)
                self._check_no_continuation(indent, line)
        return result

    def sequence(self, indent: int) -> list:
        items: list = []
        while self.i < len(self.lines):
            line = self.lines[self.i]
            if line.indent < indent:
                break
            if line.indent > indent:
                self.error("unexpected indentation", line)
            if not _is_item(line.text):
                self.error("expected a list item '- ...' (a list and keys cannot be mixed "
                           "at the same indentation)", line)
            if line.text == "-":
                self.error("empty list item; nested blocks under a bare '-' are not allowed", line)
            rest = line.text[2:]
            if rest.startswith(" "):
                self.error("exactly one space is allowed after '-'", line)
            if rest == "-" or rest.startswith("- "):
                self.error("lists of lists are not allowed", line)
            if rest.startswith("#"):
                self.error("empty list item", line)
            if _KEY_LINE.match(rest):
                # A mapping item: reinterpret the rest of the dash line as the
                # mapping's first key line, indented two columns further.
                self.lines[self.i] = _Line(line.no, indent + 2, rest)
                items.append(self.mapping(indent + 2))
            else:
                self.i += 1
                items.append(self.scalar(rest, line))
                self._check_no_continuation(indent, line)
        return items

    # -- scalars --------------------------------------------------------------

    def scalar(self, text: str, line: _Line) -> Any:
        c = text[0]
        if c == '"':
            value, end = self._double_quoted(text, line)
        elif c == "'":
            value, end = self._single_quoted(text, line)
        else:
            return self._plain(text, line)
        tail = text[end:]
        if tail.strip(" ") and not (tail.startswith(" ") and tail.lstrip(" ").startswith("#")):
            self.error("text after the closing quote", line)
        return value

    def _double_quoted(self, text: str, line: _Line):
        out = []
        i = 1
        while i < len(text):
            ch = text[i]
            if ch == '"':
                return "".join(out), i + 1
            if ch == "\\":
                if i + 1 >= len(text):
                    break
                esc = text[i + 1]
                if esc in _DQ_ESCAPES:
                    out.append(_DQ_ESCAPES[esc])
                    i += 2
                    continue
                if esc in _DQ_HEX:
                    n = _DQ_HEX[esc]
                    digits = text[i + 2:i + 2 + n]
                    if len(digits) != n or not re.fullmatch(r"[0-9A-Fa-f]+", digits):
                        self.error(f"invalid \\{esc} escape in a double-quoted string", line)
                    out.append(chr(int(digits, 16)))
                    i += 2 + n
                    continue
                self.error(f"unknown escape \\{esc} in a double-quoted string", line)
            out.append(ch)
            i += 1
        self.error("double-quoted string not closed on the same line "
                   "(multi-line scalars are not allowed)", line)

    def _single_quoted(self, text: str, line: _Line):
        out = []
        i = 1
        while i < len(text):
            ch = text[i]
            if ch == "'":
                if text[i + 1:i + 2] == "'":
                    out.append("'")
                    i += 2
                    continue
                return "".join(out), i + 1
            out.append(ch)
            i += 1
        self.error("single-quoted string not closed on the same line "
                   "(multi-line scalars are not allowed)", line)

    def _plain(self, text: str, line: _Line) -> Any:
        cut = text.find(" #")
        value = (text if cut < 0 else text[:cut]).rstrip(" ")
        c = value[0]
        if c in _FIRST_CHAR_INDICATORS:
            names = {"[": "flow list", "{": "flow mapping", "&": "anchor", "*": "alias",
                     "!": "tag", "|": "block scalar", ">": "block scalar"}
            what = names.get(c, f"indicator {c!r}")
            self.error(f"{what} not allowed; quote the value if it is text", line)
        if c in "-?:" and (len(value) == 1 or value[1] == " "):
            self.error(f"value starting with {c!r} followed by a space; quote it", line)
        if ": " in value or value.endswith(":"):
            self.error("plain value contains ': ' or ends with ':'; quote it", line)
        if value in ("<<", "="):
            self.error(f"YAML special key {value!r} not allowed", line)
        if value == "true":
            return True
        if value == "false":
            return False
        if _YAML_BOOL.match(value):
            self.error(f"{value!r} is a YAML 1.1 boolean; write true or false, or quote it", line)
        if _YAML_NULL.match(value):
            self.error("null values are not allowed; omit the key", line)
        if _INT.match(value):
            return int(value)
        if _YAML_INT.match(value) or _YAML_FLOAT.match(value):
            self.error(f"{value!r} would be read as a number other than a plain integer; "
                       "quote it", line)
        if _YAML_TIMESTAMP.match(value):
            if not self._real_date(value):
                self.error(f"{value!r}: dates are YYYY-MM-DD and timestamps "
                           "YYYY-MM-DDThh:mm:ss[.f] with Z or +hh:mm, and must be real; "
                           "quote the value if it is text", line)
        return value

    @staticmethod
    def _real_date(value: str) -> bool:
        m = _DATE.match(value) or _DATETIME.match(value)
        if not m:
            return False
        g = m.groups()
        try:
            date(int(g[0]), int(g[1]), int(g[2]))
        except ValueError:
            return False
        if len(g) > 3:
            hh, mm, ss = int(g[3]), int(g[4]), int(g[5])
            if hh > 23 or mm > 59 or ss > 59:
                return False
            if g[6] is not None and (int(g[6]) > 23 or int(g[7]) > 59):
                return False
        return True
