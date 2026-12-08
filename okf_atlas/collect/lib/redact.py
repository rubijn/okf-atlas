"""Redaction at write time (ADR 0007 decision 8, ADR 0005 rules 6 to 9).

Every collected dict goes through `redact()` before it is written (`Run.observe`
calls it; a collector may call it earlier). Nothing is silently dropped: a value
that must not be written raises `RedactionError`, which names the entity type,
the field (with the list index) and the rule, never the value.

Rules, applied to every string at any depth:

* everything `ci/scan_secrets.py` flags (private keys, AWS / GitLab / GitHub /
  Slack tokens, JWTs, secret assignments, Vault links, share-key URLs,
  credentials in URLs, home-directory paths, personal e-mails), reused by import;
* `scan-marker`: the text `scan:allow`, which would hide a line from that scanner;
* `email`: any e-mail address, including `noreply@` and documentation domains
  (collectors have no reason to write one; AWS root e-mails are never collected).
  `git@host:` ssh syntax is not an e-mail;
* `env-value`: an environment variable assignment `NAME=value`;
* `local-path`: home directories, `~/`, macOS volumes and temporary folders,
  Windows drive paths, `file:` URLs;
* `person-name`: a name from the `person_names` deny list the collector builds
  from the API it reads (GitLab members and usernames, IAM or SSO users), as
  whole words, case-insensitive, any separator between its parts. Personal
  names are not otherwise detectable;
* `public-identifier`: a 12-digit number or an IP address in a field marked
  `publishable: true` in the schema (it would break the public build, ADR 0005
  rule 6). Allowed in non-publishable fields (`account_id`, `hosts`...).

Names of secrets are fine: `secret_refs: [db-password]` passes, and so does a bare
HashiCorp Vault path written as a name (`secret/example/app/db`, ADR 0005
amendment of 2026-11-14). A Vault link or URL is refused by `vault-link`.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any, Iterable, Iterator, Optional

from okf_atlas.ci import scan_secrets
from okf_atlas.ci.value_guard import check_values

from . import schema


class RedactionError(ValueError):
    def __init__(self, entity_type: str, field: str, rule: str):
        self.entity_type = entity_type
        self.field = field
        self.rule = rule
        super().__init__(f"{entity_type}.{field}: value refused by redaction rule "
                         f"{rule!r} (value not shown)")


_EMAIL = re.compile(r"(?<![\w.%+-])([A-Za-z0-9][A-Za-z0-9._%+-]*)@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
_ENV = re.compile(r"(?:^|[\s;,&|(])(?:export\s+)?[A-Z][A-Z0-9_]*=[^\s=]")
_LOCAL_PATH = re.compile(
    r"(?<![\w.-])(?:/Users/[^/\s]|/home/[^/\s]|/root/|/Volumes/|/private/(?:var|tmp)/"
    r"|/var/folders/|/tmp/|~/|[A-Za-z]:\\)|\bfile:", re.IGNORECASE)


def check_string(value: str, person_names: Iterable[str] = ()) -> Optional[str]:
    """The id of the first rule `value` breaks, or None."""
    if "scan:allow" in value:
        return "scan-marker"
    for line in value.splitlines() or [value]:
        hits = scan_secrets.scan_line(line)
        if hits:
            return hits[0].rule
    for m in _EMAIL.finditer(value):
        if m.group(1).lower() != "git":
            return "email"
    if _ENV.search(value):
        return "env-value"
    if _LOCAL_PATH.search(value):
        return "local-path"
    low = value.lower()
    for name in person_names:
        tokens = re.findall(r"[a-z0-9]+", name.lower())
        if not tokens or len("".join(tokens)) < 3:
            continue
        # "Jane Example" also matches jane-example, jane_example, jane.example.
        pattern = r"(?<![a-z0-9])" + r"[^a-z0-9]+".join(map(re.escape, tokens)) + r"(?![a-z0-9])"
        if re.search(pattern, low):
            return "person-name"
    return None


def normalize(value: Any, where: str = "value") -> Any:
    """datetime/date -> ISO 8601 string (a datetime needs an offset); tuple -> list.
    Floats, None inside collections and other types are refused."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise ValueError(f"{where}: datetime without a UTC offset (ADR 0004)")
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, (list, tuple)):
        out = []
        for i, v in enumerate(value):
            if v is None:
                raise ValueError(f"{where}[{i}]: None inside a list")
            out.append(normalize(v, f"{where}[{i}]"))
        return out
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if not isinstance(k, str) or v is None:
                raise ValueError(f"{where}: mapping keys must be strings and values not None")
            out[k] = normalize(v, f"{where}.{k}")
        return out
    raise ValueError(f"{where}: unsupported value type {type(value).__name__}")


def _strings(where: str, value: Any) -> Iterator[tuple]:
    if isinstance(value, str):
        yield where, value
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _strings(f"{where}[{i}]", v)
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from _strings(f"{where}.{k}", v)


def check_value(entity_type: str, field: str, value: Any, *, publishable: bool,
                person_names: Iterable[str] = ()) -> None:
    """Raise RedactionError if any string inside `value` breaks a rule."""
    names = tuple(person_names)
    for where, s in _strings(field, value):
        rule = check_string(s, names)
        if rule:
            raise RedactionError(entity_type, where, rule)
        if publishable and check_values(s):
            raise RedactionError(entity_type, where, "public-identifier")


def redact(entity_type: str, fields: dict, *, person_names: Iterable[str] = (),
           schemas_dir=None) -> dict:
    """Normalized copy of `fields`, or RedactionError. A None value (remove the
    field) passes through."""
    info = schema.type_info(entity_type, schemas_dir)
    names = tuple(person_names)
    out = {}
    for field, value in fields.items():
        if value is None:
            out[field] = None
            continue
        v = normalize(value, field)
        check_value(entity_type, field, v, publishable=info.publishable.get(field, True),
                    person_names=names)
        out[field] = v
    return out
