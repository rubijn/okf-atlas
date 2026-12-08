"""Read-only access to the GitHub REST API, standard library only.

Every request is a GET built here, on an allow-listed path, to the API host of
the forge (`api.github.com` for `github.com`). The token, when there is one, is
read from `$ATLAS_GITHUB_TOKEN` (a fine-grained token with read-only access to
repository metadata), sent in the `Authorization` header only, and never
printed: an error gives the path and the HTTP status, never a body or a
header. Responses stay in memory. Redirects are refused, so the token never
goes to another host.

Pagination: pages of 100 until a short page.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from typing import Callable, Optional

TOKEN_ENV = "ATLAS_GITHUB_TOKEN"
PER_PAGE = 100
MAX_PAGES = 100          # 10 000 repositories per owner: stops a runaway loop
TIMEOUT_S = 60
RETRIES = 2

_ALLOWED = re.compile(r"^/(users/[A-Za-z0-9-]+(/repos)?|orgs/[A-Za-z0-9-]+/repos|user/repos|user)$")


class GitHubError(RuntimeError):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _urllib_transport(url: str, headers: dict) -> tuple:
    """(status, body bytes) of one GET."""
    opener = urllib.request.build_opener(_NoRedirect)
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with opener.open(req, timeout=TIMEOUT_S) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, b""


def api_host(host: str) -> str:
    """The API host of a GitHub host: api.github.com, or <host>/api/v3 for an Enterprise server."""
    return "api.github.com" if host == "github.com" else f"{host}/api/v3"


class GitHub:
    """GET-only client. `requests` counts the HTTP calls made."""

    def __init__(self, host: str, token: Optional[str] = None,
                 transport: Callable = _urllib_transport):
        if not re.fullmatch(r"[a-z0-9.-]+", host):
            raise GitHubError("invalid GitHub host name")
        self.base = "https://" + api_host(host)
        self.token = token
        self.transport = transport
        self.requests = 0

    def get(self, path: str, params: Optional[dict] = None):
        if not _ALLOWED.match(path):
            raise GitHubError(f"path not allowed by the collector: {path}")
        query = "&".join(f"{k}={v}" for k, v in (params or {}).items())
        url = self.base + path + ("?" + query if query else "")
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
                   "User-Agent": "okf-atlas-collector"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        last = None
        for attempt in range(RETRIES + 1):
            self.requests += 1
            try:
                status, body = self.transport(url, headers)
            except (urllib.error.URLError, OSError, TimeoutError) as e:
                status, body, last = None, b"", type(e).__name__
            if status == 200:
                try:
                    return json.loads(body)
                except ValueError:
                    last = "response is not JSON"
            elif status is not None:
                last = f"HTTP {status}"
                if status in (401, 403, 404):
                    break           # not transient
            if attempt < RETRIES:
                time.sleep(2 * (attempt + 1))
        raise GitHubError(f"GET {path} failed: {last}")

    def get_all(self, path: str, params: dict) -> list:
        rows, seen = [], set()
        for page in range(1, MAX_PAGES + 1):
            batch = self.get(path, dict(params, per_page=PER_PAGE, page=page))
            if not isinstance(batch, list):
                raise GitHubError(f"GET {path}: expected a list")
            for row in batch:
                if isinstance(row, dict) and row.get("id") not in seen:
                    seen.add(row.get("id"))
                    rows.append(row)
            if len(batch) < PER_PAGE:
                return rows
        raise GitHubError(f"GET {path}: more than {MAX_PAGES} pages")


def fetch(api: GitHub, owners, include_private: bool) -> dict:
    """The repositories of every owner, in memory.

    An organisation lists its repositories with `/orgs/<org>/repos`. A user
    lists its public ones with `/users/<user>/repos`; with `include_private`
    and a token of that same user, `/user/repos?affiliation=owner` lists the
    private ones too (GitHub gives another user's private repositories to no
    one). Returns {"repos": [...], "owners": {login: "User" | "Organization"}}."""
    me = None
    if include_private and api.token:
        me = (api.get("/user") or {}).get("login")
    repos, kinds = [], {}
    for owner in owners:
        info = api.get(f"/users/{owner}")
        kind = info.get("type") if isinstance(info, dict) else None
        kinds[owner] = kind
        if kind == "Organization":
            rows = api.get_all(f"/orgs/{owner}/repos",
                               {"type": "all" if include_private else "public", "sort": "full_name"})
        elif me and me.lower() == owner.lower():
            rows = api.get_all("/user/repos", {"affiliation": "owner", "visibility": "all",
                                               "sort": "full_name"})
        else:
            rows = api.get_all(f"/users/{owner}/repos", {"type": "owner", "sort": "full_name"})
        repos.extend(rows)
    return {"repos": repos, "owners": kinds}
