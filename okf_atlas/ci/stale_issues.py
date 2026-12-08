#!/usr/bin/env python3
"""Keep one GitLab issue per entity type listing its stale entities (ADR 0008).

Usage:
    atlas stale [--dry-run] [--now TIMESTAMP] [--atlas DIR]
                               [--schemas DIR] [--collect DIR] [--label NAME]
                               [--max-items N] [--summary FILE]
                               [--api-url URL] [--project-id ID]

Run weekly by the scheduled pipeline (`.gitlab-ci.yml`, job `stale-issues`)
and by hand with `atlas stale --dry-run` (dry run). It reads the frontmatter of the
entities under `atlas/` only (`stale_after`, `lifecycle`, and the type folder)
and needs no infrastructure access: its only network calls go to the issues
API of this GitLab project.

Stale (ADR 0008 section 2): `now >= stale_after`, `lifecycle: decommissioned`
exempt; the test is `ci/lib/stale.py`. The types are those of
`schemas/<type>.schema.json`, through `lib.stale.load_thresholds`.

One issue per type, titled exactly `Stale entities: <type>`, labelled
`--label` (default `$ATLAS_STALE_LABEL`, else `stale.label` of `atlas.json`). Per type:

    stale entities, no open issue      -> create one (title, body, label)
    stale entities, open issue         -> rewrite the body, only when it differs
                                          (or the label is missing)
    no stale entity, open issue        -> comment, then close it
    no stale entity, no open issue     -> nothing
    several open issues with the title -> keep the oldest (lowest iid), report
                                          the others, never close them: an
                                          admin closes them by hand
    a type with an unreadable entity   -> never closed (its list may be partial)

A closed issue is never reopened: a new one is created when the type has
stale entities again.

Body: a fixed header, then one checkbox per stale entity, oldest `stale_after`
first (ties by ID): entity ID, `stale_after` as written, collector. The
collector comes from `collect/*/fields.json` (the collector(s) declaring the
type), "hand-written" when none. Nothing depends on the clock or the run, so
an unchanged list gives a byte-identical body and no API write. At most
`--max-items` entities are listed (default 500), and the list also stops
before `BODY_BUDGET` characters; the body then gives the total and how many
are not shown. GitLab refuses descriptions over 1,048,576 characters; 500
lines of even 300 characters stay far below it.

GitLab access: `$CI_API_V4_URL` and `$CI_PROJECT_ID` (or `--api-url`,
`--project-id`), token in `$ATLAS_STALE_TOKEN` (a project access token, role
Reporter, scope `api`; docs/ci-fragment.md). The token is sent in the
`PRIVATE-TOKEN` header only, over HTTPS only, with redirects refused; it is
never printed, logged, put in a URL or in an error message.

Dry run: `--dry-run`, or no token in the environment. A dry run never writes.
With a token it reads the open issues (GET only) and prints the exact plan;
without one it calls nothing and prints the plan from the local files alone.

Output: one line per type (`<type>: <n> stale, <action>`), the duplicates,
then the total. `--summary FILE` also writes the same as JSON (the CI job
artifact). No field value other than the entity ID, the `stale_after` date,
the type and the collector is ever printed or written.

Exit status: 0 done (stale entities are not a failure, ADR 0008); 1 API
failure or unreadable input (an entity file that does not parse, a missing or
malformed `stale_after`, an unreadable thresholds or fields file); 2 usage.

Python standard library only (ADR 0009).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Callable, NamedTuple, Optional

CI = Path(__file__).resolve().parent
from okf_atlas.ci.lib import bundle, frontmatter  # noqa: E402
from okf_atlas.ci.lib import config as atlas_config  # noqa: E402
from okf_atlas.ci.lib import root as atlas_root  # noqa: E402
from okf_atlas.ci.lib import stale as stale_lib  # noqa: E402

TITLE_PREFIX = "Stale entities: "
TOKEN_ENV = "ATLAS_STALE_TOKEN"
LABEL_ENV = "ATLAS_STALE_LABEL"
HAND_WRITTEN = "hand-written"
DEFAULT_MAX_ITEMS = 500
# Hard stop on the list, whatever the IDs' length: a quarter of GitLab's
# default description limit (1,048,576 characters).
BODY_BUDGET = 250_000
MAX_PAGES = 100
TIMEOUT = 30

# Plan actions.
CREATE, UPDATE, CLOSE, NONE = "create", "update", "close", "none"
KEEP_OPEN = "keep-open"            # unreadable entity of that type: not closed
LOCAL_STALE = "create-or-update"   # dry run without API access
LOCAL_CLEAN = "close-if-open"


class InputError(Exception):
    """Unreadable local input: exit 1."""


class ApiError(Exception):
    """A GitLab API call failed: exit 1. The message never holds the token."""


class StaleEntity(NamedTuple):
    id: str
    stale_after: str     # as written
    sort_key: datetime


class TypeReport(NamedTuple):
    stale: list          # StaleEntity, oldest first
    errors: list         # entity IDs that could not be read


# ---------------------------------------------------------------------------
# Local inputs

def collectors_by_type(collect_dir: Path) -> dict:
    """type -> sorted collector names, from collect/*/fields.json."""
    out: dict = {}
    for path in sorted(Path(collect_dir).glob("*/fields.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise InputError(f"{path}: cannot read: {type(e).__name__}") from None
        name = data.get("collector") if isinstance(data, dict) else None
        types = data.get("types") if isinstance(data, dict) else None
        if not isinstance(name, str) or not isinstance(types, dict):
            raise InputError(f"{path}: expected 'collector' (string) and 'types' (object)")
        for t in types:
            out.setdefault(t, set()).add(name)
    return {t: sorted(names) for t, names in out.items()}


def _sort_key(stale_after: str) -> datetime:
    # is_stale has accepted the value: it has an offset and fromisoformat reads it.
    v = stale_after[:-1] + "+00:00" if stale_after.endswith("Z") else stale_after
    return datetime.fromisoformat(v)


def scan_atlas(atlas: Path, types, now: datetime) -> tuple:
    """({type: TypeReport}, [unreadable entity lines]). Error lines never hold a value."""
    reports = {t: TypeReport([], []) for t in types}
    problems = []
    for ef in bundle.entity_files(atlas):
        if ef.folder not in reports:
            problems.append(f"{ef.id}: not in a folder of a known type")
            continue
        rep = reports[ef.folder]
        try:
            data = frontmatter.read_file(ef.path).data
        except (frontmatter.FrontmatterError, OSError):
            rep.errors.append(ef.id)
            problems.append(f"{ef.id}: frontmatter does not parse (run atlas validate)")
            continue
        lifecycle = data.get("lifecycle")
        value = data.get("stale_after")
        try:
            if lifecycle == "decommissioned":
                continue
            if not stale_lib.is_stale(value, lifecycle, now):
                continue
        except ValueError:
            rep.errors.append(ef.id)
            problems.append(f"{ef.id}: stale_after missing or not a timestamp with an offset")
            continue
        rep.stale.append(StaleEntity(ef.id, value, _sort_key(value)))
    for rep in reports.values():
        rep.stale.sort(key=lambda s: (s.sort_key, s.id))
    return reports, problems


# ---------------------------------------------------------------------------
# Issue body

def title_for(etype: str) -> str:
    return TITLE_PREFIX + etype


def collector_label(etype: str, collectors: dict) -> str:
    names = collectors.get(etype)
    return ", ".join(names) if names else HAND_WRITTEN


def render_body(etype: str, stale: list, collectors: dict, threshold: Optional[int],
                max_items: int = DEFAULT_MAX_ITEMS) -> str:
    """Deterministic issue body: depends only on its arguments."""
    coll = collector_label(etype, collectors)
    total = len(stale)
    lines = [
        f"Entities of type `{etype}` whose `stale_after` has passed (ADR 0008). "
        "This issue is written by the weekly stale job (`ci/stale_issues.py`): "
        "it rewrites this description on each run and closes the issue when the list "
        "is empty. Edits to the description are overwritten; comment instead.",
        "",
    ]
    if coll == HAND_WRITTEN:
        lines.append("No collector writes this type: review each entity, then add a "
                     "`verified` entry and move `stale_after`, in a merge request.")
    else:
        lines.append(f"Refreshed by the `{coll}` collector: re-run it and open its merge "
                     "request. An entity it does not refresh (outside its scope) is "
                     "hand-written: review it, then add a `verified` entry and move "
                     "`stale_after`.")
    if threshold:
        lines.append(f"Threshold for `{etype}`: {threshold} days after the newest "
                     "verification (`schemas/stale-thresholds.json`).")
    lines += [
        "Procedure: `collect/README.md`, section \"Handling a stale-entity issue\". "
        "Ticking a box is optional.",
        "",
        f"**{total} stale {'entity' if total == 1 else 'entities'}**, oldest first:",
        "",
    ]
    size = sum(len(x) + 1 for x in lines)
    shown = 0
    for s in stale[:max(0, max_items)]:
        line = f"- [ ] `{s.id}` · stale since `{s.stale_after}` · collector: {coll}"
        if size + len(line) + 1 > BODY_BUDGET:
            break
        lines.append(line)
        size += len(line) + 1
        shown += 1
    if shown < total:
        lines += ["", f"{total - shown} more not shown: this list is capped at the "
                      f"oldest {shown}. They appear here as the listed ones are refreshed."]
    return "\n".join(lines)


def normalise(text: Optional[str]) -> str:
    """Compare bodies the way GitLab may store them (CRLF, trailing blanks)."""
    if not text:
        return ""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return "\n".join(x.rstrip() for x in lines).strip("\n")


def close_note(etype: str) -> str:
    return (f"No stale `{etype}` entity left: closed by the weekly stale job "
            "(`ci/stale_issues.py`, ADR 0008). A new issue is opened if entities "
            "become stale again.")


# ---------------------------------------------------------------------------
# GitLab API

Transport = Callable[[str, str, dict, Optional[bytes]], tuple]
"""(method, url, headers, body) -> (status, headers {lowercase: value}, body bytes)."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # a redirect is an error: the token header must not follow it


def urllib_transport(method: str, url: str, headers: dict, body: Optional[bytes]) -> tuple:
    opener = urllib.request.build_opener(_NoRedirect())
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with opener.open(req, timeout=TIMEOUT) as resp:
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in (e.headers or {}).items()}, b""
    except (urllib.error.URLError, OSError) as e:
        reason = getattr(e, "reason", None)
        raise ApiError(f"{method} request failed: {type(reason or e).__name__}") from None


class GitLab:
    def __init__(self, api_url: str, project_id: str, token: Optional[str],
                 transport: Transport = urllib_transport):
        self.base = (api_url.rstrip("/") + "/projects/"
                     + urllib.parse.quote(str(project_id), safe=""))
        self._token = token
        self.transport = transport
        self.writes = 0

    def _clean(self, text: str) -> str:
        return text.replace(self._token, "[token]") if self._token else text

    def call(self, method: str, path: str, params: Optional[dict] = None,
             form: Optional[dict] = None) -> tuple:
        url = self.base + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        headers = {"Accept": "application/json"}
        if self._token:
            headers["PRIVATE-TOKEN"] = self._token
        body = None
        if form is not None:
            body = urllib.parse.urlencode(form).encode("utf-8")
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        if method != "GET":
            self.writes += 1
        try:
            status, rheaders, rbody = self.transport(method, url, headers, body)
        except ApiError as e:
            raise ApiError(self._clean(str(e))) from None
        except Exception as e:  # a transport must not leak its request in a traceback
            raise ApiError(f"{method} {path}: {type(e).__name__}") from None
        if not 200 <= status < 300:
            hint = {401: " (token missing, expired or revoked)",
                    403: " (token role too low: Reporter is needed)",
                    404: " (wrong project id, or the token cannot see the project)"}
            raise ApiError(f"{method} {path}: HTTP {status}{hint.get(status, '')}")
        try:
            data = json.loads(rbody.decode("utf-8")) if rbody else None
        except ValueError:
            raise ApiError(f"{method} {path}: response is not JSON") from None
        return data, rheaders

    def open_stale_issues(self) -> list:
        """Every open issue whose title starts with the prefix, all pages."""
        out, page = [], "1"
        for _ in range(MAX_PAGES):
            data, headers = self.call("GET", "/issues", params={
                "state": "opened", "search": TITLE_PREFIX.strip().rstrip(":"),
                "in": "title", "per_page": "100", "page": page,
                "order_by": "created_at", "sort": "asc"})
            if not isinstance(data, list):
                raise ApiError("GET /issues: unexpected response shape")
            out.extend(i for i in data if isinstance(i, dict)
                       and str(i.get("title", "")).startswith(TITLE_PREFIX))
            page = (headers.get("x-next-page") or "").strip()
            if not page:
                return out
        raise ApiError(f"GET /issues: more than {MAX_PAGES} pages")

    def create_issue(self, title: str, body: str, label: str) -> dict:
        data, _ = self.call("POST", "/issues",
                            form={"title": title, "description": body, "labels": label})
        return data if isinstance(data, dict) else {}

    def update_issue(self, iid: int, body: str, label: Optional[str]) -> None:
        form = {"description": body}
        if label:
            form["add_labels"] = label
        self.call("PUT", f"/issues/{int(iid)}", form=form)

    def close_issue(self, iid: int, note: str) -> None:
        self.call("POST", f"/issues/{int(iid)}/notes", form={"body": note})
        self.call("PUT", f"/issues/{int(iid)}", form={"state_event": "close"})


# ---------------------------------------------------------------------------
# Plan and sync

class TypePlan(NamedTuple):
    type: str
    stale: int
    listed: int
    action: str
    iid: Optional[int]
    duplicates: list     # iids of the extra open issues, not touched
    body: str


def plan_type(etype: str, report: TypeReport, body: str, listed: int,
              open_issues: Optional[list], label: str) -> TypePlan:
    """open_issues None: no API access (local dry run)."""
    n = len(report.stale)
    if open_issues is None:
        if n:
            return TypePlan(etype, n, listed, LOCAL_STALE, None, [], body)
        return TypePlan(etype, n, listed, KEEP_OPEN if report.errors else LOCAL_CLEAN,
                        None, [], body)
    title = title_for(etype)
    same = sorted((i for i in open_issues if i.get("title") == title),
                  key=lambda i: int(i.get("iid", 0)))
    keep = same[0] if same else None
    dups = [int(i["iid"]) for i in same[1:]]
    iid = int(keep["iid"]) if keep else None
    if n:
        if keep is None:
            action = CREATE
        elif (normalise(keep.get("description")) != normalise(body)
              or label not in (keep.get("labels") or [])):
            action = UPDATE
        else:
            action = NONE
    elif keep is None:
        action = NONE
    else:
        action = KEEP_OPEN if report.errors else CLOSE
    return TypePlan(etype, n, listed, action, iid, dups, body)


def execute(plan: TypePlan, api: GitLab, label: str) -> TypePlan:
    if plan.action == CREATE:
        created = api.create_issue(title_for(plan.type), plan.body, label)
        iid = created.get("iid")
        return plan._replace(iid=int(iid) if isinstance(iid, int) else None)
    if plan.action == UPDATE:
        api.update_issue(plan.iid, plan.body, label)
    elif plan.action == CLOSE:
        api.close_issue(plan.iid, close_note(plan.type))
    return plan


def run(atlas: Path, schemas: Path, collect: Path, now: datetime, label: str,
        max_items: int, api: Optional[GitLab], dry_run: bool, out=None) -> tuple:
    """Returns (exit code, summary dict). Never writes when dry_run."""
    out = out or sys.stdout
    try:
        thresholds = stale_lib.load_thresholds(schemas)
        collectors = collectors_by_type(collect)
    except (stale_lib.StaleError, InputError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1, {"error": "input"}
    types = sorted(thresholds)
    reports, problems = scan_atlas(atlas, types, now)
    for p in problems:
        print(f"error: {p}", file=sys.stderr)

    open_issues = None
    failures = []
    if api is not None:
        try:
            open_issues = api.open_stale_issues()
        except ApiError as e:
            print(f"error: listing the open issues: {e}", file=sys.stderr)
            return 1, {"error": "api"}

    plans = []
    for t in types:
        rep = reports[t]
        body = render_body(t, rep.stale, collectors, thresholds.get(t), max_items)
        listed = body.count("\n- [ ] ")
        plan = plan_type(t, rep, body, listed, open_issues, label)
        if not dry_run and api is not None:
            try:
                plan = execute(plan, api, label)
            except ApiError as e:
                failures.append(t)
                print(f"error: {t}: {plan.action} failed: {e}", file=sys.stderr)
                plan = plan._replace(action=plan.action + "-failed")
        plans.append(plan)

    mode = "dry run" if dry_run else "sync"
    verb = "would" if dry_run else "did"
    print(f"stale entities at {now.isoformat()} ({mode}; label {label}):", file=out)
    for p in plans:
        ref = f" #{p.iid}" if p.iid else ""
        cap = f" ({p.listed} listed)" if p.listed < p.stale else ""
        print(f"  {p.type}: {p.stale} stale{cap}, {verb}: {p.action}{ref}", file=out)
        if p.duplicates:
            print(f"  {p.type}: WARNING {len(p.duplicates)} more open issue(s) titled "
                  f"'{title_for(p.type)}' left untouched, close by hand: "
                  + ", ".join(f"#{d}" for d in p.duplicates), file=out)
    total = sum(p.stale for p in plans)
    print(f"total: {total} stale, {len(problems)} unreadable", file=out)

    summary = {
        "now": now.isoformat(),
        "dry_run": dry_run,
        "api": api is not None,
        "label": label,
        "total_stale": total,
        "unreadable": len(problems),
        "types": {p.type: {"stale": p.stale, "listed": p.listed, "action": p.action,
                           "issue_iid": p.iid, "duplicate_iids": p.duplicates}
                  for p in plans},
    }
    code = 1 if (failures or problems) else 0
    return code, summary


# ---------------------------------------------------------------------------
# CLI

def _parse_now(value: str) -> Optional[datetime]:
    if not re.search(r"(Z|[+-][0-9]{2}:[0-9]{2})$", value):
        return None
    try:
        return datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    except ValueError:
        return None


def main(argv=None, environ=None, transport: Transport = urllib_transport) -> int:
    env = os.environ if environ is None else environ
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dry-run", action="store_true",
                    help="never write; the default when the token variable is not set")
    ap.add_argument("--now", default=None, help="instant to test against (ISO 8601 with offset)")
    ap.add_argument("--root", type=Path, default=None,
                    help="atlas root (default: the working directory or the first parent "
                         "that holds atlas.json)")
    ap.add_argument("--atlas", type=Path, default=None,
                    help="bundle (default: atlas/ of the atlas root)")
    ap.add_argument("--schemas", type=Path, default=None,
                    help="schemas folder (default: schemas/ of the atlas root)")
    ap.add_argument("--collect", type=Path, default=CI.parent / "collect",
                    help="folder of the collectors' fields.json files (default: the one "
                         "next to this tool)")
    ap.add_argument("--label", default=None,
                    help=f"issue label (default ${LABEL_ENV}, else stale.label of atlas.json)")
    ap.add_argument("--max-items", type=int, default=DEFAULT_MAX_ITEMS,
                    help="entities listed per issue, oldest first")
    ap.add_argument("--summary", type=Path, default=None, help="also write a JSON summary here")
    ap.add_argument("--api-url", default=None, help="GitLab API v4 URL (default $CI_API_V4_URL)")
    ap.add_argument("--project-id", default=None, help="project ID (default $CI_PROJECT_ID)")
    try:
        args = ap.parse_args(argv)
    except SystemExit as e:
        return 0 if e.code == 0 else 2

    if args.now:
        now = _parse_now(args.now)
        if now is None:
            print("error: --now must be an ISO 8601 timestamp with an offset", file=sys.stderr)
            return 2
    else:
        now = datetime.now().astimezone()
    try:
        config = atlas_root.find_config(args.root)
    except (atlas_root.RootError, atlas_config.ConfigError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    args.atlas = args.atlas or config.root / "atlas"
    args.schemas = args.schemas or config.root / "schemas"
    if not args.atlas.is_dir():
        print(f"error: {args.atlas}: no such folder", file=sys.stderr)
        return 2
    if args.max_items < 1:
        print("error: --max-items must be at least 1", file=sys.stderr)
        return 2
    label = args.label or env.get(LABEL_ENV) or config.stale_label
    if "," in label or not label.strip():
        print("error: --label must be one non-empty label name without a comma", file=sys.stderr)
        return 2

    token = env.get(TOKEN_ENV) or None
    dry_run = args.dry_run or token is None
    api = None
    if token is None:
        print(f"{TOKEN_ENV} is not set: dry run from the local files only, "
              "no GitLab call, nothing written")
    else:
        api_url = args.api_url or env.get("CI_API_V4_URL")
        project = args.project_id or env.get("CI_PROJECT_ID")
        if not api_url or not project:
            print("error: the GitLab API URL and project ID are needed with a token "
                  "(--api-url/--project-id or CI_API_V4_URL/CI_PROJECT_ID)", file=sys.stderr)
            return 2
        if urllib.parse.urlsplit(api_url).scheme != "https":
            print("error: the GitLab API URL must use https", file=sys.stderr)
            return 2
        api = GitLab(api_url, project, token, transport)
        if dry_run:
            print("dry run: open issues are read, nothing is written")

    code, summary = run(args.atlas, args.schemas, args.collect, now, label,
                        args.max_items, api, dry_run)
    if args.summary is not None:
        try:
            args.summary.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n",
                                    encoding="utf-8")
        except OSError as e:
            print(f"error: cannot write the summary: {e.strerror}", file=sys.stderr)
            return 1
    return code


if __name__ == "__main__":
    sys.exit(main())
