"""Tests for ci/stale_issues.py (ADR 0008).

No network: every GitLab call goes through FakeGitLab, an injected transport
that records the calls and serves an in-memory issue list. Entities are
written into a temporary bundle with fictional IDs; the schemas are the real
ones (for the types and the thresholds)."""
import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

from okf_atlas.ci.lib.schema_home import BASE_DIR as BASE  # noqa: E402  the engine's base schemas
CI = Path(__file__).resolve().parent.parent
REPO = Path(__file__).resolve().parents[1] / "fixtures" / "example-atlas"   # the fictional test atlas
from okf_atlas.ci import stale_issues as S  # noqa: E402

SCHEMAS = REPO / "schemas"
NOW = "2026-11-13T12:00:00Z"
NOW_DT = datetime(2026, 11, 13, 12, tzinfo=timezone.utc)
API = "https://gitlab.example.com/api/v4"
# Built at run time so no token-shaped literal sits in the repo.
TOKEN = "-".join(["fake", "stale", "token", "x9Q2"]) + "Zk7"


def entity(stale_after, lifecycle="active"):
    return ("---\n"
            f"lifecycle: {lifecycle}\n"
            f"stale_after: {stale_after}\n"
            "---\n\nBody.\n")


class FakeGitLab:
    """In-memory project issues API. Pages of `page_size` issues, X-Next-Page."""

    def __init__(self, issues=None, page_size=100, fail_on=None):
        self.issues = [dict(i) for i in (issues or [])]
        self.page_size = page_size
        self.fail_on = fail_on    # (method, path suffix) answered with HTTP 500
        self.calls = []           # (method, path, params, form, headers)

    @property
    def writes(self):
        return [c for c in self.calls if c[0] != "GET"]

    def __call__(self, method, url, headers, body):
        parts = urllib.parse.urlsplit(url)
        assert url.startswith(API + "/projects/42/"), url
        path = parts.path[len("/api/v4/projects/42"):]
        params = dict(urllib.parse.parse_qsl(parts.query))
        form = dict(urllib.parse.parse_qsl(body.decode())) if body else {}
        self.calls.append((method, path, params, form, dict(headers)))
        if self.fail_on and method == self.fail_on[0] and path.endswith(self.fail_on[1]):
            return 500, {}, b'{"message":"boom"}'
        if method == "GET" and path == "/issues":
            hits = [i for i in self.issues if i["state"] == "opened"
                    and params["search"].lower() in i["title"].lower()]
            page = int(params.get("page", "1"))
            chunk = hits[(page - 1) * self.page_size: page * self.page_size]
            nxt = str(page + 1) if page * self.page_size < len(hits) else ""
            return 200, {"x-next-page": nxt}, json.dumps(chunk).encode()
        if method == "POST" and path == "/issues":
            iid = max([i["iid"] for i in self.issues] + [0]) + 1
            issue = {"iid": iid, "title": form["title"], "description": form["description"],
                     "labels": form["labels"].split(","), "state": "opened"}
            self.issues.append(issue)
            return 201, {}, json.dumps(issue).encode()
        if path.startswith("/issues/"):
            iid = int(path.split("/")[2])
            issue = next(i for i in self.issues if i["iid"] == iid)
            if method == "POST" and path.endswith("/notes"):
                return 201, {}, b'{"id": 1}'
            if method == "PUT":
                if "description" in form:
                    issue["description"] = form["description"]
                if "add_labels" in form and form["add_labels"] not in issue["labels"]:
                    issue["labels"].append(form["add_labels"])
                if form.get("state_event") == "close":
                    issue["state"] = "closed"
                return 200, {}, json.dumps(issue).encode()
        return 404, {}, b"{}"


def issue(iid, etype, description="old", labels=("atlas-stale",)):
    return {"iid": iid, "title": S.title_for(etype), "description": description,
            "labels": list(labels), "state": "opened"}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.atlas = self.tmp / "atlas"
        self.atlas.mkdir()
        (self.atlas / "index.md").write_text('---\nokf_version: "0.2"\n---\n')
        (self.atlas / "log.md").write_text("# Log\n")
        self.collect = self.tmp / "collect"
        (self.collect / "gitlab").mkdir(parents=True)
        (self.collect / "gitlab" / "fields.json").write_text(json.dumps(
            {"collector": "gitlab", "types": {"repo": {}}}))
        (self.collect / "aws").mkdir()
        (self.collect / "aws" / "fields.json").write_text(json.dumps(
            {"collector": "aws", "types": {"deployment": {}, "alert": {}}}))

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def add(self, eid, stale_after, lifecycle="active"):
        p = self.atlas / (eid + ".md")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(entity(stale_after, lifecycle))

    def main(self, *extra, token=TOKEN, fake=None, label_env=None):
        env = {"CI_API_V4_URL": API, "CI_PROJECT_ID": "42"}
        if token:
            env[S.TOKEN_ENV] = token
        if label_env:
            env[S.LABEL_ENV] = label_env
        argv = ["--atlas", str(self.atlas), "--schemas", str(SCHEMAS),
                "--collect", str(self.collect), "--now", NOW, *extra]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = S.main(argv, environ=env, transport=fake or FakeGitLab())
        return code, out.getvalue(), err.getvalue()


class BodyTests(Base):
    def test_order_oldest_first_and_ties_by_id(self):
        self.add("repo/g/p/b", "2026-06-01T00:00:00Z")
        self.add("repo/g/p/a", "2026-06-01T02:00:00+02:00")   # same instant as b
        self.add("repo/g/p/c", "2026-01-01T00:00:00+01:00")
        self.add("repo/g/p/fresh", "2027-01-01T00:00:00Z")
        reports, problems = S.scan_atlas(self.atlas, ["repo"], NOW_DT)
        self.assertEqual(problems, [])
        self.assertEqual([s.id for s in reports["repo"].stale],
                         ["repo/g/p/c", "repo/g/p/a", "repo/g/p/b"])
        body = S.render_body("repo", reports["repo"].stale, {"repo": ["gitlab"]}, 180)
        items = [x for x in body.split("\n") if x.startswith("- [ ] ")]
        self.assertEqual(items[0], "- [ ] `repo/g/p/c` · stale since "
                                   "`2026-01-01T00:00:00+01:00` · collector: gitlab")
        self.assertEqual(len(items), 3)
        self.assertIn("**3 stale entities**", body)
        self.assertIn("collect/README.md", body)
        self.assertNotIn("`repo/g/p/fresh`", body)

    def test_now_equal_to_stale_after_is_stale(self):
        self.add("tool/x", NOW)
        reports, _ = S.scan_atlas(self.atlas, ["tool"], NOW_DT)
        self.assertEqual(len(reports["tool"].stale), 1)

    def test_decommissioned_exempt(self):
        self.add("tool/old", "2020-01-01T00:00:00Z", lifecycle="decommissioned")
        self.add("tool/live", "2020-01-01T00:00:00Z")
        reports, _ = S.scan_atlas(self.atlas, ["tool"], NOW_DT)
        self.assertEqual([s.id for s in reports["tool"].stale], ["tool/live"])

    def test_hand_written_and_collector_names(self):
        collectors = S.collectors_by_type(self.collect)
        self.assertEqual(collectors, {"repo": ["gitlab"], "deployment": ["aws"],
                                      "alert": ["aws"]})
        self.assertEqual(S.collector_label("tool", collectors), "hand-written")
        self.add("tool/x", "2020-01-01T00:00:00Z")
        reports, _ = S.scan_atlas(self.atlas, ["tool"], NOW_DT)
        body = S.render_body("tool", reports["tool"].stale, collectors, 365)
        self.assertIn("· collector: hand-written", body)
        self.assertIn("No collector writes this type", body)

    def test_real_fields_files(self):
        c = S.collectors_by_type(BASE.parent / "collect")
        self.assertEqual(c.get("repo"), ["github", "gitlab"])
        self.assertEqual(c.get("hosting-site"), ["ovh"])
        self.assertNotIn("tool", c)

    def test_deterministic(self):
        self.add("repo/g/p/a", "2026-01-01T00:00:00Z")
        r1, _ = S.scan_atlas(self.atlas, ["repo"], NOW_DT)
        r2, _ = S.scan_atlas(self.atlas, ["repo"], datetime(2026, 12, 1, tzinfo=timezone.utc))
        b1 = S.render_body("repo", r1["repo"].stale, {}, 180)
        b2 = S.render_body("repo", r2["repo"].stale, {}, 180)
        self.assertEqual(b1, b2)

    def test_cap(self):
        for k in range(12):
            self.add(f"tool/t{k:02d}", f"2026-01-{k + 1:02d}T00:00:00Z")
        reports, _ = S.scan_atlas(self.atlas, ["tool"], NOW_DT)
        body = S.render_body("tool", reports["tool"].stale, {}, 365, max_items=5)
        items = [x for x in body.split("\n") if x.startswith("- [ ] ")]
        self.assertEqual(len(items), 5)
        self.assertIn("`tool/t00`", items[0])
        self.assertIn("`tool/t04`", items[-1])
        self.assertIn("**12 stale entities**", body)
        self.assertIn("7 more not shown", body)

    def test_body_budget_holds_with_long_ids(self):
        stale = [S.StaleEntity("repo/g/" + "x" * 900 + f"/p{k:04d}", "2026-01-01T00:00:00Z",
                               NOW_DT) for k in range(2000)]
        body = S.render_body("repo", stale, {}, 180, max_items=2000)
        self.assertLessEqual(len(body), S.BODY_BUDGET + 500)
        self.assertLess(len(body.encode()), 1_048_576)
        self.assertIn("more not shown", body)

    def test_default_cap_stays_under_gitlab_limit(self):
        stale = [S.StaleEntity("repo/" + "y" * 200 + f"/p{k:05d}", "2026-01-01T00:00:00+05:30",
                               NOW_DT) for k in range(1300)]
        body = S.render_body("repo", stale, {"repo": ["gitlab"]}, 180)
        self.assertEqual(body.count("\n- [ ] "), S.DEFAULT_MAX_ITEMS)
        self.assertIn("**1300 stale entities**", body)
        self.assertIn("800 more not shown", body)
        self.assertLess(len(body), 1_048_576)

    def test_unreadable_entities_reported_without_value(self):
        self.add("tool/bad", "not-a-date")
        (self.atlas / "tool" / "broken.md").write_text("---\nkey: [a, b]\n---\n")
        reports, problems = S.scan_atlas(self.atlas, ["tool"], NOW_DT)
        self.assertEqual(sorted(reports["tool"].errors), ["tool/bad", "tool/broken"])
        self.assertNotIn("not-a-date", "\n".join(problems))
        self.assertNotIn("[a, b]", "\n".join(problems))


class SyncTests(Base):
    def test_create_when_stale_and_no_issue(self):
        self.add("repo/g/p/a", "2026-01-01T00:00:00Z")
        fake = FakeGitLab()
        code, out, _ = self.main(fake=fake)
        self.assertEqual(code, 0)
        posts = [c for c in fake.writes if c[1] == "/issues"]
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0][3]["title"], "Stale entities: repo")
        self.assertEqual(posts[0][3]["labels"], "atlas-stale")
        self.assertIn("repo: 1 stale, did: create #1", out)
        self.assertEqual(len(fake.writes), 1)

    def test_no_write_when_body_unchanged(self):
        self.add("repo/g/p/a", "2026-01-01T00:00:00Z")
        fake = FakeGitLab()
        self.main(fake=fake)
        # GitLab may store CRLF and trailing blanks: still no write.
        fake.issues[0]["description"] = fake.issues[0]["description"].replace("\n", "\r\n") + "\n"
        fake.calls.clear()
        code, out, _ = self.main(fake=fake)
        self.assertEqual(code, 0)
        self.assertEqual(fake.writes, [])
        self.assertIn("repo: 1 stale, did: none #1", out)

    def test_update_when_body_differs(self):
        self.add("repo/g/p/a", "2026-01-01T00:00:00Z")
        fake = FakeGitLab([issue(7, "repo", description="stale list from last week")])
        code, out, _ = self.main(fake=fake)
        self.assertEqual(code, 0)
        self.assertEqual([(c[0], c[1]) for c in fake.writes], [("PUT", "/issues/7")])
        self.assertIn("`repo/g/p/a`", fake.issues[0]["description"])
        self.assertIn("did: update #7", out)

    def test_update_when_label_missing(self):
        self.add("repo/g/p/a", "2026-01-01T00:00:00Z")
        fake = FakeGitLab()
        self.main(fake=fake)
        fake.issues[0]["labels"] = []
        fake.calls.clear()
        self.main(fake=fake)
        self.assertEqual(len(fake.writes), 1)
        self.assertEqual(fake.writes[0][3]["add_labels"], "atlas-stale")

    def test_close_with_note_when_list_empty(self):
        self.add("tool/x", "2027-01-01T00:00:00Z")
        fake = FakeGitLab([issue(3, "tool")])
        code, out, _ = self.main(fake=fake)
        self.assertEqual(code, 0)
        self.assertEqual([(c[0], c[1]) for c in fake.writes],
                         [("POST", "/issues/3/notes"), ("PUT", "/issues/3")])
        self.assertEqual(fake.writes[1][3], {"state_event": "close"})
        self.assertIn("tool: 0 stale, did: close #3", out)

    def test_nothing_when_clean_and_no_issue(self):
        self.add("tool/x", "2027-01-01T00:00:00Z")
        fake = FakeGitLab()
        code, out, _ = self.main(fake=fake)
        self.assertEqual(code, 0)
        self.assertEqual(fake.writes, [])
        self.assertIn("tool: 0 stale, did: none", out)

    def test_new_issue_after_close(self):
        fake = FakeGitLab([dict(issue(3, "tool"), state="closed")])
        self.add("tool/x", "2026-01-01T00:00:00Z")
        self.main(fake=fake)
        self.assertEqual([(c[0], c[1]) for c in fake.writes], [("POST", "/issues")])

    def test_duplicates_keep_oldest_and_report_others(self):
        self.add("tool/x", "2026-01-01T00:00:00Z")
        fake = FakeGitLab([issue(9, "tool"), issue(4, "tool"), issue(12, "tool")])
        summary = self.tmp / "s.json"
        code, out, _ = self.main("--summary", str(summary), fake=fake)
        self.assertEqual(code, 0)
        self.assertEqual([(c[0], c[1]) for c in fake.writes], [("PUT", "/issues/4")])
        self.assertIn("2 more open issue(s)", out)
        self.assertIn("#9, #12", out)
        data = json.loads(summary.read_text())
        self.assertEqual(data["types"]["tool"]["issue_iid"], 4)
        self.assertEqual(data["types"]["tool"]["duplicate_iids"], [9, 12])

    def test_duplicates_not_closed_when_clean(self):
        fake = FakeGitLab([issue(4, "tool"), issue(9, "tool")])
        self.main(fake=fake)
        self.assertEqual([(c[0], c[1]) for c in fake.writes],
                         [("POST", "/issues/4/notes"), ("PUT", "/issues/4")])
        self.assertEqual(fake.issues[1]["state"], "opened")

    def test_similar_titles_ignored(self):
        self.add("tool/x", "2027-01-01T00:00:00Z")
        fake = FakeGitLab([dict(issue(5, "tool"), title="Stale entities: tool (old)"),
                           dict(issue(6, "tool"), title="Stale entities: tools")])
        self.main(fake=fake)
        self.assertEqual(fake.writes, [])

    def test_pagination(self):
        self.add("tool/x", "2027-01-01T00:00:00Z")
        noise = [dict(issue(k, "tool"), title=f"Stale entities: other {k}") for k in range(1, 6)]
        fake = FakeGitLab(noise + [issue(6, "tool")], page_size=2)
        self.main(fake=fake)
        pages = [c[2]["page"] for c in fake.calls if c[0] == "GET"]
        self.assertEqual(pages, ["1", "2", "3"])
        self.assertEqual([(c[0], c[1]) for c in fake.writes],
                         [("POST", "/issues/6/notes"), ("PUT", "/issues/6")])

    def test_unreadable_type_not_closed_and_exit_1(self):
        self.add("tool/bad", "garbage")
        fake = FakeGitLab([issue(3, "tool")])
        code, out, err = self.main(fake=fake)
        self.assertEqual(code, 1)
        self.assertEqual(fake.writes, [])
        self.assertIn("tool/bad", err)
        self.assertNotIn("garbage", out + err)
        self.assertIn("keep-open", out)

    def test_label_option_and_env(self):
        self.add("tool/x", "2026-01-01T00:00:00Z")
        fake = FakeGitLab()
        self.main(fake=fake, label_env="stale-from-env")
        self.assertEqual(fake.writes[0][3]["labels"], "stale-from-env")
        fake2 = FakeGitLab()
        self.main("--label", "custom", fake=fake2, label_env="stale-from-env")
        self.assertEqual(fake2.writes[0][3]["labels"], "custom")
        code, _, _ = self.main("--label", "a,b")
        self.assertEqual(code, 2)


class DryRunAndSafetyTests(Base):
    def test_dry_run_with_token_reads_but_never_writes(self):
        self.add("repo/g/p/a", "2026-01-01T00:00:00Z")
        self.add("tool/x", "2027-01-01T00:00:00Z")
        fake = FakeGitLab([issue(3, "tool"), issue(4, "deployment", description="x")])
        code, out, _ = self.main("--dry-run", fake=fake)
        self.assertEqual(code, 0)
        self.assertEqual(fake.writes, [])
        self.assertTrue(all(c[0] == "GET" for c in fake.calls))
        self.assertIn("repo: 1 stale, would: create", out)
        self.assertIn("tool: 0 stale, would: close #3", out)

    def test_no_token_is_local_dry_run_without_any_call(self):
        self.add("repo/g/p/a", "2026-01-01T00:00:00Z")
        fake = FakeGitLab()
        summary = self.tmp / "s.json"
        code, out, _ = self.main("--summary", str(summary), token=None, fake=fake)
        self.assertEqual(code, 0)
        self.assertEqual(fake.calls, [])
        self.assertIn("ATLAS_STALE_TOKEN is not set", out)
        self.assertIn("repo: 1 stale, would: create-or-update", out)
        self.assertIn("tool: 0 stale, would: close-if-open", out)
        data = json.loads(summary.read_text())
        self.assertTrue(data["dry_run"])
        self.assertEqual(data["total_stale"], 1)
        self.assertEqual(set(data["types"]), set(S.stale_lib.load_thresholds(SCHEMAS)))

    def test_token_only_in_header(self):
        self.add("repo/g/p/a", "2026-01-01T00:00:00Z")
        fake = FakeGitLab()
        code, out, err = self.main(fake=fake)
        self.assertEqual(code, 0)
        for method, path, params, form, headers in fake.calls:
            self.assertEqual(headers.get("PRIVATE-TOKEN"), TOKEN)
            self.assertNotIn(TOKEN, path + json.dumps(params) + json.dumps(form))
        self.assertNotIn(TOKEN, out + err)

    def test_token_never_in_errors(self):
        self.add("repo/g/p/a", "2026-01-01T00:00:00Z")

        def leaky(method, url, headers, body):
            raise RuntimeError("connection reset while sending " + headers["PRIVATE-TOKEN"])

        code, out, err = self.main(fake=leaky)
        self.assertEqual(code, 1)
        self.assertNotIn(TOKEN, out + err)

        def leaky_api_error(method, url, headers, body):
            raise S.ApiError("failed with " + headers["PRIVATE-TOKEN"])

        code, out, err = self.main(fake=leaky_api_error)
        self.assertEqual(code, 1)
        self.assertNotIn(TOKEN, out + err)

    def test_api_failure_exit_1_and_other_types_continue(self):
        self.add("repo/g/p/a", "2026-01-01T00:00:00Z")
        self.add("tool/x", "2026-01-01T00:00:00Z")
        fake = FakeGitLab([issue(2, "repo")], fail_on=("PUT", "/issues/2"))
        code, out, err = self.main(fake=fake)
        self.assertEqual(code, 1)
        self.assertIn("repo: update failed", err)
        self.assertIn("HTTP 500", err)
        self.assertIn("tool: 1 stale, did: create", out)
        self.assertNotIn(TOKEN, out + err)

    def test_listing_failure_exit_1_no_write(self):
        self.add("repo/g/p/a", "2026-01-01T00:00:00Z")
        fake = FakeGitLab(fail_on=("GET", "/issues"))
        code, _, err = self.main(fake=fake)
        self.assertEqual(code, 1)
        self.assertEqual(fake.writes, [])
        self.assertIn("listing the open issues", err)

    def test_usage_errors(self):
        self.assertEqual(self.main("--now", "2026-11-13")[0], 2)
        self.assertEqual(self.main("--max-items", "0")[0], 2)
        self.assertEqual(self.main("--atlas", str(self.tmp / "nope"))[0], 2)
        self.assertEqual(self.main("--api-url", "http://gitlab.example.com/api/v4")[0], 2)
        self.assertEqual(self.main("--bogus")[0], 2)

    def test_redirect_handler_refuses(self):
        h = S._NoRedirect()
        self.assertIsNone(h.redirect_request(None, None, 302, "Found", {}, "https://elsewhere"))

    def test_empty_real_bundle(self):
        code, _ = S.run(REPO / "atlas", SCHEMAS, BASE.parent / "collect", NOW_DT, "atlas-stale",
                        500, None, True, out=io.StringIO())
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
