#!/usr/bin/env python3
"""Value guard for the public export (ADR 0005 rule 6).

The public build fails if any exported value matches a 12-digit number (AWS
account ID) or an IP address, whatever the field. This module is imported by
the build (`check_values`) and also runs standalone on a directory or a
JSON / JSONL / Markdown file.

Scope. Only 12-digit numbers and IP addresses. Infrastructure host names are
NOT checked here: ADR 0005 keeps them out of the public export through the
allow-list of publishable fields (rule 2), not through this guard. Secrets,
Vault links, local paths and e-mails are `ci/scan_secrets.py`'s job.
There is no allowlist and no inline marker: the rule is "whatever the field".

Matching decisions:
  * 12-digit number: exactly 12 digits not adjacent to another digit, so a
    13-digit number or a 10/13-digit epoch does not match. Also the console
    form `1234-5678-9012`. Not matched: a run inside a hex token of 32+
    characters (a hash), and a fraction or integer part of a decimal number
    (`0.123456789012`, `123456789012.5`). Fail-closed side effects: a
    12-digit `YYYYMMDDHHMM` stamp matches.
  * IPv4: four dotted octets 0-255, not part of a longer dotted number, so
    `1.2.3` and `1.2.3.4.5` do not match but `192.0.2.10` does. Also matched
    in a CIDR (`192.0.2.0/24`), with a port (`192.0.2.10:443`) and inside a
    URL (`https://192.0.2.10/x`). A four-part version (`4.0.1.2`) matches
    (fail closed). Decimal/hex-encoded hosts are not detected.
  * IPv6: any token that `ipaddress.IPv6Address` accepts, with at least two
    colons: full, compressed (`2001:db8::1`), loopback (`::1`), IPv4-mapped
    (`::ffff:192.0.2.1`), CIDR (`2001:db8::/32`), bracketed in a URL
    (`http://[2001:db8::1]:8080/`). MAC addresses, times and `Foo::Bar` do
    not match.

Findings never carry the full value: only the first 4 characters then `…`.

Standard library only (ADR 0009).
"""
from __future__ import annotations

import ipaddress
import json
import re
import sys
from pathlib import Path
from typing import Any, Iterator, NamedTuple

TEXT_SUFFIXES = {".json", ".jsonl", ".md"}
SKIP_DIRS = {".git", "tmp", "__pycache__", "node_modules"}

RULES = {
    "value-12-digit": "12-digit number (AWS account ID)",
    "value-ipv4": "IPv4 address",
    "value-ipv6": "IPv6 address",
}


class Finding(NamedTuple):
    location: str  # "line 12", or "$.regions[0]" / "line 3 $.x" for JSON
    rule: str
    redacted: str


def redact(value: str) -> str:
    return value[:4] + "…"


_DIGITS12 = re.compile(r"(?<!\d)\d{12}(?!\d)")
_DIGITS12_DASHED = re.compile(r"(?<!\d)(?<!\d-)\d{4}-\d{4}-\d{4}(?!\d)(?!-\d)")
_OCTET = r"(?:25[0-5]|2[0-4]\d|[01]?\d{1,2})"
_IPV4 = re.compile(rf"(?<!\d)(?<!\d\.){_OCTET}(?:\.{_OCTET}){{3}}(?!\d)(?!\.\d)")
_IPV6_CAND = re.compile(r"(?<![\w:.])[0-9A-Fa-f.]*(?::[0-9A-Fa-f.]*){2,}(?![\w:])")
_TOKEN = re.compile(r"[A-Za-z0-9]+")


def _hash_spans(text: str) -> list[tuple[int, int]]:
    """Spans of hex tokens of 32+ characters that contain a letter: hashes."""
    spans = []
    for m in _TOKEN.finditer(text):
        t = m.group(0)
        if len(t) >= 32 and re.fullmatch(r"[0-9A-Fa-f]+", t) and re.search(r"[A-Fa-f]", t):
            spans.append(m.span())
    return spans


def _decimal_fraction(text: str, start: int, end: int) -> bool:
    return (start >= 2 and text[start - 1] == "." and text[start - 2].isdigit()) or \
           (end + 1 < len(text) and text[end] == "." and text[end + 1].isdigit())


def _scan_line(line: str) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    hashes = _hash_spans(line)

    def in_hash(s: int, e: int) -> bool:
        return any(a <= s and e <= b for a, b in hashes)

    v6_spans: list[tuple[int, int]] = []
    for m in _IPV6_CAND.finditer(line):
        cand = m.group(0).rstrip(".")
        if not re.search(r"[0-9A-Fa-f]", cand):
            continue  # "::" alone
        try:
            ipaddress.IPv6Address(cand)
        except ValueError:
            continue
        found.append(("value-ipv6", cand))
        v6_spans.append(m.span())

    for m in _IPV4.finditer(line):
        if any(a <= m.start() and m.end() <= b for a, b in v6_spans):
            continue  # already reported as part of an IPv6 address
        found.append(("value-ipv4", m.group(0)))

    for rx in (_DIGITS12, _DIGITS12_DASHED):
        for m in rx.finditer(line):
            if in_hash(*m.span()) or _decimal_fraction(line, *m.span()):
                continue
            found.append(("value-12-digit", m.group(0)))
    return found


def _walk(obj: Any, path: str) -> Iterator[tuple[str, Any]]:
    """Yield (json-path, scalar) for every string and integer, keys included."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield f"{path}.{k}(key)", str(k)
            yield from _walk(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            yield from _walk(v, f"{path}[{i}]")
    elif isinstance(obj, bool) or obj is None:
        return
    elif isinstance(obj, int):
        yield path, str(obj)
    elif isinstance(obj, str):
        yield path, obj


def check_values(obj_or_text: Any) -> list[Finding]:
    """Findings for a text or a JSON-like structure (dict/list/str/int).

    A string is scanned line by line (location `line N`). A structure is
    walked: every string value, every dict key and every integer is checked
    (location is the JSON path; `line N $.path` when a string has several
    lines). Returns [] when clean."""
    out: list[Finding] = []
    if isinstance(obj_or_text, str):
        for n, line in enumerate(obj_or_text.splitlines() or [""], 1):
            for rule, val in _scan_line(line):
                out.append(Finding(f"line {n}", rule, redact(val)))
        return out
    for path, text in _walk(obj_or_text, "$"):
        multi = "\n" in text
        for n, line in enumerate(text.splitlines() or [""], 1):
            for rule, val in _scan_line(line):
                out.append(Finding(f"line {n} {path}" if multi else path, rule, redact(val)))
    return out


def check_file(path: Path) -> list[Finding]:
    """JSON is walked, JSONL is walked per line, anything else is text. A file
    that fails to parse is scanned as text (fail closed)."""
    text = path.read_text(encoding="utf-8", errors="replace")
    suffix = path.suffix.lower()
    try:
        if suffix == ".json":
            return check_values(json.loads(text))
        if suffix == ".jsonl":
            out = []
            for n, line in enumerate(text.splitlines(), 1):
                if line.strip():
                    out += [Finding(f"line {n} {f.location}", f.rule, f.redacted)
                            for f in check_values(json.loads(line))]
            return out
    except ValueError:
        pass
    return check_values(text)


def iter_files(paths: list[Path]) -> Iterator[Path]:
    for p in paths:
        if p.is_file():
            yield p
        else:
            for f in sorted(p.rglob("*")):
                if f.is_file() and f.suffix.lower() in TEXT_SUFFIXES \
                        and not (set(f.relative_to(p).parts[:-1]) & SKIP_DIRS):
                    yield f


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if not args or args[0] in ("-h", "--help"):
        print("usage: value_guard.py PATH ...   (dir: *.json, *.jsonl, *.md; file: any)")
        return 0 if args else 2
    paths = [Path(a) for a in args]
    for p in paths:
        if not p.exists():
            print(f"error: no such path: {p}", file=sys.stderr)
            return 2
    total = 0
    for f in iter_files(paths):
        for fd in check_file(f):
            print(f"{f.as_posix()}:{fd.location}: {fd.rule}: {RULES[fd.rule]} [{fd.redacted}]")
            total += 1
    if total:
        print(f"{total} finding(s)", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
