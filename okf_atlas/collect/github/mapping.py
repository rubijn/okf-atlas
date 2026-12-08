"""From GitHub API dicts to `repo` observations. Pure: no network, no file.

Decisions (ADR 0007, amendment of 2026-12-08; ADR 0005, amendment of 2026-12-08):

* the natural key is `forge` (the key of this forge in atlas.json) + `forge_id`
  (the numeric repository ID), as for GitLab (ADR 0011 §2);
* forks are not collected: they are someone else's code;
* private repositories are collected only when the forge sets
  `include_private: true` (an ID and a `resource` are publishable);
* repositories of a user account are collected only when the forge sets
  `personal_namespaces: "collect"`; repositories of an organisation always;
* repositories listed in the atlas's `collect/github/exclude.json` are not
  collected;
* archived repositories are collected, `archived: true`, and a new entity
  starts as `lifecycle: legacy`, listed in `unconfirmed`;
* an empty repository (no default branch) is not created;
* `title` and `description` are seeded at creation only; a missing or refused
  description is replaced by a placeholder listed in `unconfirmed`; `kind`
  stays `unknown`.

A `Skip` carries the repository ID and a reason code, never a name or a path.
"""
from __future__ import annotations

from typing import Iterable, NamedTuple, Union

from okf_atlas.collect.lib import ids, redact, schema

from . import config as config_mod

MAX_DESCRIPTION = 300

EXCLUDED = "excluded"
FORK = "fork"
PRIVATE = "private"
PERSONAL = "personal-namespace"
EMPTY = "empty-repository"
REDACTION = "redaction"
INVALID = "invalid"
ERROR_REASONS = frozenset({REDACTION, INVALID})


class Skip(NamedTuple):
    forge_id: object
    reason: str
    detail: str = ""

    def text(self) -> str:
        return f"forge_id={self.forge_id}: {self.reason}" + (f" ({self.detail})" if self.detail else "")


class Mapped(NamedTuple):
    forge_id: int
    fields: dict
    sources: list
    new_id: str
    unconfirmed: tuple
    replaced: tuple
    owner: str
    empty: bool
    reasons: tuple = ()


def clean_text(value) -> str:
    return " ".join(str(value or "").split())


def _refused(field: str, value, names, publishable: bool):
    try:
        redact.check_value("repo", field, value, publishable=publishable, person_names=names)
    except redact.RedactionError as e:
        return e.rule
    return None


def map_repo(r: dict, *, forge: str, include_private: bool, personal: str,
             names: Iterable[str] = (), schemas_dir=None,
             config: config_mod.Config = config_mod.EMPTY) -> Union[Mapped, Skip]:
    rid = r.get("id")
    if not isinstance(rid, int) or isinstance(rid, bool):
        return Skip(rid, INVALID, "no integer repository ID")
    if rid in config.excluded:
        return Skip(rid, EXCLUDED)
    if r.get("fork"):
        return Skip(rid, FORK)
    if r.get("private") and not include_private:
        return Skip(rid, PRIVATE)
    owner = r.get("owner") or {}
    if owner.get("type") != "Organization" and personal != "collect":
        return Skip(rid, PERSONAL)
    names = tuple(names)
    pub = schema.type_info("repo", schemas_dir).publishable
    full_name = r.get("full_name")
    try:
        new_id = ids.repo_id(full_name)
        source = ids.gh_source(full_name)
    except (ids.IdError, AttributeError, TypeError):
        return Skip(rid, INVALID, "the GitHub name gives no valid atlas ID")
    archived = bool(r.get("archived"))
    collected = {
        "forge": forge,
        "forge_id": rid,
        "resource": r.get("html_url"),
        "default_branch": r.get("default_branch") or None,
        "last_activity": r.get("pushed_at") or None,
        "archived": archived,
    }
    if not isinstance(collected["resource"], str) or not collected["resource"]:
        return Skip(rid, INVALID, "no html_url")
    checks = [("id", new_id, True), ("sources", source, False)]
    checks += [(f, v, pub.get(f, True)) for f, v in collected.items() if isinstance(v, str)]
    for field, value, publishable in checks:
        rule = _refused(field, value, names, publishable)
        if rule:
            return Skip(rid, REDACTION, f"field {field}, rule {rule}")

    unconfirmed, replaced, reasons = [], [], {}
    title = clean_text(r.get("name")) or new_id.rsplit("/", 1)[1]
    rule = _refused("title", title, names, pub.get("title", True))
    if rule:
        return Skip(rid, REDACTION, f"field title, rule {rule}")
    description = clean_text(r.get("description"))
    placeholder = f"GitHub repository {title}, with no description written yet."
    if not description:
        description = placeholder
        unconfirmed.append("description")
        reasons["description"] = ("GitHub has no description for this repository; the placeholder "
                                  "sentence must be replaced by a description written by hand")
    else:
        rule = _refused("description", description, names, pub.get("description", True))
        if rule:
            replaced.append(("description", rule))
            description = placeholder
            unconfirmed.append("description")
            reasons["description"] = (f"the GitHub description was refused by redaction rule "
                                      f"{rule} and replaced by a placeholder; write a description")
        elif len(description) > MAX_DESCRIPTION:
            description = description[:MAX_DESCRIPTION].rsplit(" ", 1)[0].rstrip(" ,;:.") + "…"
            unconfirmed.append("description")
            reasons["description"] = (f"the GitHub description is longer than {MAX_DESCRIPTION} "
                                      "characters and was cut; review it")
    fields = {k: v for k, v in collected.items() if v is not None}
    fields.update(title=title, description=description)
    if archived:
        fields["lifecycle"] = "legacy"
        unconfirmed.append("lifecycle")
        reasons["lifecycle"] = ("the repository is archived on GitHub, so it starts as legacy; "
                                "confirm it (only an admin sets decommissioned)")
    return Mapped(rid, fields, [source], new_id, tuple(unconfirmed), tuple(replaced),
                  str(owner.get("login") or ""), collected["default_branch"] is None,
                  tuple(sorted(reasons.items())))
