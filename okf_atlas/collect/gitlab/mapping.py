"""From GitLab API dicts to `repo` observations. Pure: no network, no file.

`map_project` returns a `Mapped` (what `Run.observe` takes) or a `Skip` (why
the project is not collected). A `Skip` carries the GitLab project ID, a reason
code and, for redaction, the field and the rule: never a value, a path or a
name, so it can be printed and logged.

Decisions (collect/gitlab/README.md, ADR 0007 amendment of 2026-11-13):

* projects listed in `exclude.json` are not collected (`config.py`);
* personal (user) namespaces are not collected (personal data, ADR 0005),
  unless the forge sets `personal_namespaces: "collect"` and names the
  accounts in `users` (ADR 0005, amendment of 2026-12-08): their names are
  then not on the person-name deny list;
* projects pending deletion (GitLab renames them `<path>-deletion_scheduled-<id>`)
  are not collected; an existing entity then shows in the not-seen list;
* archived projects are collected, `archived: true`, and a new entity starts
  with `lifecycle: legacy`, listed in `unconfirmed` (ADR 0003 §2: still there,
  no longer developed; `decommissioned` is an admin's decision, ADR 0007 §5);
  other new entities start with `lifecycle: unknown` (library default);
* `kind` is deduced from the GitLab group through `kind-by-group.json` when a
  group matches, and listed in `unconfirmed`; otherwise `unknown` (library
  default);
* `title` and `description` are seeded at creation only (initial fields).
  An empty or redaction-refused description is replaced by the placeholder
  "GitLab repository <title>, with no description written yet." and an
  over-long one is cut; each is listed in `unconfirmed`. A refused title falls
  back to the project path segment, also listed. A refused collected field, ID
  or source skips the project: those cannot be replaced by a guess.
* Every seeded guess carries the reason its `# Open questions` bullet gives
  (`Mapped.reasons`, passed to `Run.observe(reasons=...)`).
"""
from __future__ import annotations

import re
from typing import Callable, Iterable, NamedTuple, Optional, Union
from urllib.parse import urlsplit

from okf_atlas.collect.lib import ids, redact, schema

from . import config as config_mod

MAX_DESCRIPTION = 300
_PENDING_DELETION = re.compile(r"-deletion_scheduled-\d+$")

# Skip reasons. Only `redaction` and `invalid` are errors of the run.
EXCLUDED = "excluded"
# The key of the forges table of atlas.json this collector reads; written as
# `forge` on every repo entity, the forge_id being the GitLab project ID (ADR 0011 §2).
FORGE = "gitlab"
PERSONAL = "personal-namespace"
PENDING_DELETION = "pending-deletion"
EMPTY = "empty-repository"
REDACTION = "redaction"
INVALID = "invalid"
ERROR_REASONS = frozenset({REDACTION, INVALID})


class Skip(NamedTuple):
    gitlab_id: object
    reason: str
    detail: str = ""        # "field <f>, rule <r>": never a value

    def text(self) -> str:
        return f"gitlab_id={self.gitlab_id}: {self.reason}" + (f" ({self.detail})" if self.detail else "")


class Mapped(NamedTuple):
    gitlab_id: int
    fields: dict
    sources: list
    new_id: str
    unconfirmed: tuple
    replaced: tuple         # ((field, rule), ...): seeded values refused by redaction
    top_group: str
    empty: bool             # no default branch (empty repository)
    reasons: tuple = ()     # ((field, why), ...): Open questions text of the unconfirmed guesses
    kind_group: Optional[str] = None   # kind-by-group.json key that gave `kind`, if any


def clean_text(value) -> str:
    """One line, single spaces."""
    return " ".join(str(value or "").split())


def host_tokens(host: str) -> set:
    return {t for t in re.split(r"[.-]", host.lower()) if t}


_norm = config_mod.norm_name   # `Example Group`, `example_group`, `example-group` compare equal


class DenyList(NamedTuple):
    names: frozenset        # in memory only, never printed
    organisation: int       # entries left out: a host label or a top-level group path
    not_persons: int        # entries left out: listed in not-person-names.json


def person_names(users: Optional[list], projects: list, host: str,
                 not_persons: Iterable[str] = (), personal: str = "skip") -> DenyList:
    """The person-name deny list and how many entries were left out.

    The deny list is the display name and username of every non-bot user the
    API lists, plus the name and path of every personal namespace seen in the
    projects. Compared on lowercase alphanumeric runs, an entry is left out
    when it equals a label of the GitLab host or a top-level group path (it
    names the organisation, a shared account, not a person, and would refuse
    every URL and ID), or a name of `not-person-names.json` (a service account
    or a tool name). Kept in memory only.

    With `personal` set to `collect`, a personal namespace is collected by an
    explicit choice of the atlas: its name is left out like a group path."""
    excluded = host_tokens(host)
    for p in projects:
        if not is_personal(p):
            excluded.add(_norm(str(p.get("path_with_namespace", "")).split("/")[0]))
        elif personal == "collect":
            ns = p.get("namespace") or {}
            excluded.update(_norm(str(ns.get(k) or "")) for k in ("name", "path"))
    excluded.discard("")
    allowed = {_norm(n) for n in not_persons}
    names, left_out, not_person = set(), 0, 0

    def add(v):
        nonlocal left_out, not_person
        if not isinstance(v, str) or not v.strip():
            return
        if _norm(v) in excluded:
            left_out += 1
            return
        if _norm(v) in allowed:
            not_person += 1
            return
        names.add(v.strip())

    for u in users or []:
        if isinstance(u, dict) and not u.get("bot"):
            add(u.get("name"))
            add(u.get("username"))
    for p in projects:
        if is_personal(p):
            ns = p.get("namespace") or {}
            add(ns.get("name"))
            add(ns.get("path"))
    return DenyList(frozenset(names), left_out, not_person)


def is_personal(p: dict) -> bool:
    return (p.get("namespace") or {}).get("kind") != "group"


def is_pending_deletion(p: dict) -> bool:
    return any(_PENDING_DELETION.search(s) for s in str(p.get("path_with_namespace", "")).split("/"))


def project_path(resource: str, host: str) -> Optional[str]:
    """GitLab path of a `resource` URL on `host`, or None."""
    try:
        u = urlsplit(str(resource))
    except ValueError:
        return None
    if (u.hostname or "").lower() != host.lower():
        return None
    return u.path.strip("/") or None


def in_group(host: str, group: str) -> Callable:
    """Scope predicate for `--group`: the entity's `resource` is in `group`
    or one of its subgroups (case-insensitive, as GitLab paths are)."""
    return in_namespaces(host, [group])


def in_namespaces(host: str, namespaces: Iterable[str]) -> Callable:
    """Scope predicate: the entity's `resource` is in one of `namespaces`
    (groups with their subgroups, or user accounts)."""
    prefixes = tuple(n.strip("/").lower() + "/" for n in namespaces)

    def pred(ent) -> bool:
        path = project_path(ent.data.get("resource", ""), host)
        return path is not None and path.lower().startswith(prefixes)
    return pred


def _refused(field: str, value, names, publishable: bool) -> Optional[str]:
    try:
        redact.check_value("repo", field, value, publishable=publishable, person_names=names)
    except redact.RedactionError as e:
        return e.rule
    return None


def map_project(p: dict, *, archived: bool, names: Iterable[str] = (),
                schemas_dir=None, config: config_mod.Config = config_mod.EMPTY,
                personal: str = "skip") -> Union[Mapped, Skip]:
    gid = p.get("id")
    if not isinstance(gid, int) or isinstance(gid, bool):
        return Skip(gid, INVALID, "no integer project ID")
    if gid in config.excluded:
        return Skip(gid, EXCLUDED)
    if is_personal(p) and personal != "collect":
        return Skip(gid, PERSONAL)
    if is_pending_deletion(p):
        return Skip(gid, PENDING_DELETION)
    names = tuple(names)
    pub = schema.type_info("repo", schemas_dir).publishable
    path = p.get("path_with_namespace")
    try:
        new_id = ids.repo_id(path)
        source = ids.gl_source(path)
    except (ids.IdError, AttributeError, TypeError):
        # The error text would echo the path: not shown.
        return Skip(gid, INVALID, "the GitLab path gives no valid atlas ID")

    collected = {
        "forge": FORGE,
        "forge_id": gid,
        "resource": p.get("web_url"),
        "default_branch": p.get("default_branch") or None,
        "last_activity": p.get("last_activity_at") or None,
        "archived": bool(archived),
    }
    if not isinstance(collected["resource"], str) or not collected["resource"]:
        return Skip(gid, INVALID, "no web_url")
    checks = [("id", new_id, True), ("sources", source, False)]
    checks += [(f, v, pub.get(f, True)) for f, v in collected.items() if isinstance(v, str)]
    for field, value, publishable in checks:
        rule = _refused(field, value, names, publishable)
        if rule:
            return Skip(gid, REDACTION, f"field {field}, rule {rule}")

    unconfirmed, replaced, reasons = [], [], {}
    title = clean_text(p.get("name"))
    rule = _refused("title", title, names, pub.get("title", True)) if title else "empty"
    if rule:
        title = p.get("path") or new_id.rsplit("/", 1)[1]
        if _refused("title", title, names, pub.get("title", True)):
            return Skip(gid, REDACTION, f"field title, rule {rule}")
        unconfirmed.append("title")
        if rule != "empty":
            replaced.append(("title", rule))
            reasons["title"] = (f"the GitLab project name was refused by redaction rule {rule}; "
                                "the last segment of the project path was used instead")
        else:
            reasons["title"] = ("GitLab gives no project name; the last segment of the project "
                                "path was used instead")

    description = clean_text(p.get("description"))
    placeholder = f"GitLab repository {title}, with no description written yet."
    if not description:
        description = placeholder
        unconfirmed.append("description")
        reasons["description"] = ("GitLab has no description for this project; the placeholder "
                                  "sentence must be replaced by a description written by hand")
    else:
        rule = _refused("description", description, names, pub.get("description", True))
        if rule:
            replaced.append(("description", rule))
            description = placeholder
            unconfirmed.append("description")
            reasons["description"] = (f"the GitLab description was refused by redaction rule "
                                      f"{rule} and replaced by a placeholder; write a description")
        elif len(description) > MAX_DESCRIPTION:
            description = description[:MAX_DESCRIPTION].rsplit(" ", 1)[0].rstrip(" ,;:.") + "…"
            unconfirmed.append("description")
            reasons["description"] = (f"the GitLab description is longer than {MAX_DESCRIPTION} "
                                      "characters and was cut; review it")

    fields = {k: v for k, v in collected.items() if v is not None}
    fields.update(title=title, description=description)
    if archived:
        fields["lifecycle"] = "legacy"
        unconfirmed.append("lifecycle")
        reasons["lifecycle"] = ("the project is archived in GitLab, so it starts as legacy; "
                                "confirm it (only an admin sets decommissioned)")
    deduced = config.kind_for(path)
    if deduced:
        group, fields["kind"] = deduced
        unconfirmed.append("kind")
        reasons["kind"] = (f"deduced from the GitLab group `{group}` "
                           "(collect/gitlab/kind-by-group.json); confirm")
    return Mapped(gid, fields, [source], new_id, tuple(unconfirmed), tuple(replaced),
                  path.split("/")[0], collected["default_branch"] is None,
                  tuple(sorted(reasons.items())), deduced[0] if deduced else None)
