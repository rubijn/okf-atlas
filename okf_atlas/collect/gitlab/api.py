"""Read-only access to the GitLab REST API through the `glab` CLI.

Every request is `glab api --method GET <endpoint>`: no other method is ever
built, no field flag is ever passed (a field would turn the request into a
POST), and the endpoint is checked against an allow-list before the call.
The token stays in glab: this module never reads glab's configuration, `.env`
or a token variable, and never prints a response. Responses are kept in memory
only; nothing is cached on disk.

Pagination: offset pages of 100, ordered by ID ascending, until a short page.
`simple=true` is used for projects: the full representation that an
administrator receives carries the runner registration token and the import
URL (which can hold credentials), and the collector needs neither.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from urllib.parse import quote

PER_PAGE = 100
MAX_PAGES = 1000          # 100 000 rows: far above the instance, stops a runaway loop
TIMEOUT_S = 180
RETRIES = 2

# Endpoints this module may call; anything else is refused before glab runs.
_ALLOWED = re.compile(r"^(projects|groups/[^/?]+/projects|users/[^/?]+/projects|users)"
                      r"\?[A-Za-z0-9_=&%.-]*$")


class GitLabError(RuntimeError):
    pass


class GitLab:
    """GET-only client. `requests` counts the HTTP calls made."""

    def __init__(self, host: str, glab: str = "glab"):
        if not re.fullmatch(r"[a-z0-9.-]+", host):
            raise GitLabError("invalid GitLab host name")
        self.host = host
        self.glab = glab
        self.requests = 0

    def get(self, endpoint: str):
        """One GET; the decoded JSON body."""
        if not _ALLOWED.match(endpoint):
            raise GitLabError(f"endpoint not allowed by the collector: {endpoint.split('?')[0]}")
        env = dict(os.environ, GITLAB_HOST=self.host, NO_COLOR="1")
        cmd = [self.glab, "api", "--method", "GET", endpoint]
        last = None
        for attempt in range(RETRIES + 1):
            self.requests += 1
            try:
                r = subprocess.run(cmd, env=env, capture_output=True, text=True,
                                   timeout=TIMEOUT_S, stdin=subprocess.DEVNULL)
            except FileNotFoundError:
                raise GitLabError("glab is not installed or not on PATH") from None
            except subprocess.TimeoutExpired:
                last = "timeout"
            else:
                if r.returncode == 0:
                    try:
                        return json.loads(r.stdout)
                    except ValueError:
                        last = "response is not JSON"
                else:
                    # First stderr line only: glab's message (HTTP status), never a body.
                    last = (r.stderr.strip().splitlines() or ["no message"])[0][:200]
                    if re.search(r"\b(401|403|404)\b", last):
                        break  # not transient
            if attempt < RETRIES:
                time.sleep(2 * (attempt + 1))
        raise GitLabError(f"GET {endpoint.split('?')[0]} failed: {last}")

    def get_all(self, endpoint: str, params: dict) -> list:
        """Every row of a paginated list endpoint."""
        rows, seen = [], set()
        for page in range(1, MAX_PAGES + 1):
            q = dict(params, per_page=PER_PAGE, page=page, order_by="id", sort="asc")
            batch = self.get(endpoint + "?" + "&".join(f"{k}={v}" for k, v in q.items()))
            if not isinstance(batch, list):
                raise GitLabError(f"GET {endpoint}: expected a list")
            for row in batch:
                # A row inserted during the run can shift a page: skip repeats.
                if isinstance(row, dict) and row.get("id") not in seen:
                    seen.add(row.get("id"))
                    rows.append(row)
            if len(batch) < PER_PAGE:
                return rows
        raise GitLabError(f"GET {endpoint}: more than {MAX_PAGES} pages")


def project_endpoint(group: str = None) -> str:
    """`projects`, or the projects of one group and its subgroups."""
    if group is None:
        return "projects"
    return "groups/" + quote(group.strip("/"), safe="") + "/projects"


def user_endpoint(user: str) -> str:
    """The projects in the namespace of one user account."""
    return "users/" + quote(user, safe="") + "/projects"


def fetch(api: GitLab, group: str = None, groups=(), users=()) -> dict:
    """Everything a run needs, in memory:
    projects (all visible, archived included), the IDs of the archived ones,
    and the users (for the person-name deny list; None if not readable).

    With `groups` or `users` (the forge entry of atlas.json), only their
    projects are read: each group with its subgroups, and the projects in each
    user's own namespace; `group` narrows the run to that group. The users of
    the host are then never listed, with or without `group`: on a shared host
    they are other people, not members of the organisation, and too many to read."""
    shared_host = bool(groups or users)
    if group is None and shared_host:
        projects, archived_ids, seen = [], set(), set()
        places = [(project_endpoint(g), {"simple": "true", "include_subgroups": "true",
                                         "with_shared": "false"}) for g in groups]
        places += [(user_endpoint(u), {"simple": "true"}) for u in users]
        for ep, params in places:
            for p in api.get_all(ep, params):
                if p.get("id") not in seen:
                    seen.add(p.get("id"))
                    projects.append(p)
            archived_ids.update(p["id"] for p in api.get_all(ep, dict(params, archived="true")))
        return {"projects": projects, "archived_ids": archived_ids, "users": None}
    ep = project_endpoint(group)
    params = {"simple": "true"}
    if group is not None:
        params.update(include_subgroups="true", with_shared="false")
    projects = api.get_all(ep, params)
    archived = api.get_all(ep, dict(params, archived="true"))
    host_users = None
    if not shared_host:
        try:
            host_users = api.get_all("users", {"exclude_internal": "true"})
        except GitLabError:
            pass
    return {"projects": projects, "archived_ids": {p["id"] for p in archived}, "users": host_users}
