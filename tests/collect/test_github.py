"""Tests of the GitHub collector. Every owner, repository and value is fictional;
no test reaches the network."""
from __future__ import annotations

import contextlib
import io
import json
import unittest
from pathlib import Path

from okf_atlas.ci.lib import config as atlas_config
from okf_atlas.ci.lib import frontmatter as reader
from okf_atlas.collect.github import api, config as config_mod, mapping
from okf_atlas.collect.github.collector import collect_repos, describe, main, owner_of
from tests.collect.helpers import LATER, RUN_AT, TempAtlas

HOST = "github.com"
FORGE = "github"
ORG, USER = "example-org", "example-user"
TOKEN = "".join(["github_pat_", "EXAMPLE", "0" * 30])   # fictional, assembled


def repo(rid, full_name, *, owner_type="Organization", description="", default_branch="main",
         fork=False, private=False, archived=False):
    owner = full_name.split("/")[0]
    return {"id": rid, "name": full_name.split("/")[1], "full_name": full_name,
            "owner": {"login": owner, "type": owner_type}, "html_url": f"https://{HOST}/{full_name}",
            "description": description, "default_branch": default_branch, "fork": fork,
            "private": private, "archived": archived, "pushed_at": "2026-11-12T08:42:10Z"}


def data(*repos):
    return {"repos": list(repos), "owners": {ORG: "Organization", USER: "User"}}


class ConfigTests(unittest.TestCase):
    BASE = {"atlas_config": 1, "name": "example-atlas", "citation_prefix": "example-atlas",
            "defaults": {"owner": "example-platform-team", "aws_region": "eu-west-3",
                         "owner_source": {"id": "owner", "resource": "user:2026-11-19", "title": "t"}},
            "collectors": ["github"], "migration_sources": ["example-inventory"],
            "stale": {"label": "atlas-stale"}, "review": {"second_admin": True}}

    def parse(self, forge):
        return atlas_config.parse(dict(self.BASE, forges={"github": forge}), Path("."))

    def test_github_forge(self):
        c = self.parse({"type": "github", "host": HOST, "personal_namespaces": "collect",
                        "owners": [ORG, USER]})
        f = c.forges["github"]
        self.assertEqual((f.owners, f.include_private, f.personal_namespaces),
                         ((ORG, USER), False, "collect"))

    def test_refused(self):
        good = {"type": "github", "host": HOST, "personal_namespaces": "skip", "owners": [ORG]}
        for bad in (dict(good, owners=[]), dict(good, owners=["bad login"]),
                    dict(good, owners=[ORG, ORG.upper()]), dict(good, include_private="yes"),
                    {k: v for k, v in good.items() if k != "owners"}, dict(good, extra=1),
                    {"type": "gitlab", "host": "gitlab.example.com", "personal_namespaces": "collect"},
                    {"type": "gitlab", "host": "gitlab.example.com", "personal_namespaces": "skip",
                     "owners": [ORG]}):
            with self.subTest(bad=bad), self.assertRaises(atlas_config.ConfigError):
                self.parse(bad)

    def test_exclude_table(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(config_mod.load(d).excluded, {})
            (Path(d) / "exclude.json").write_text(json.dumps(
                {"repositories": [{"forge_id": 7, "reason": "fictional"}]}))
            self.assertEqual(config_mod.load(d).excluded, {7: "fictional"})
            for bad in ({"repositories": [{"forge_id": "7", "reason": "x"}]},
                        {"repositories": [{"forge_id": 7, "reason": ""}]}, {"other": []}):
                (Path(d) / "exclude.json").write_text(json.dumps(bad))
                with self.assertRaises(config_mod.ConfigError):
                    config_mod.load(d)


class MappingTests(unittest.TestCase):
    def map(self, r, **kw):
        kw.setdefault("forge", FORGE)
        kw.setdefault("include_private", False)
        kw.setdefault("personal", "skip")
        return mapping.map_repo(r, **kw)

    def test_organisation_repository(self):
        m = self.map(repo(11, f"{ORG}/Fleet_Board.App", description="Fleet view."))
        self.assertEqual(m.new_id, f"repo/{ORG}/fleet-board-app")
        self.assertEqual(m.sources, [f"gh:{ORG}/Fleet_Board.App"])
        self.assertEqual((m.fields["forge"], m.fields["forge_id"], m.fields["last_activity"]),
                         (FORGE, 11, "2026-11-12T08:42:10Z"))
        self.assertEqual(m.unconfirmed, ())

    def test_skips(self):
        cases = {
            mapping.FORK: repo(1, f"{ORG}/a", fork=True),
            mapping.PRIVATE: repo(2, f"{ORG}/b", private=True),
            mapping.PERSONAL: repo(3, f"{USER}/c", owner_type="User"),
            mapping.EXCLUDED: repo(4, f"{ORG}/d"),
            mapping.INVALID: dict(repo(5, f"{ORG}/e"), id="5"),
        }
        cfg = config_mod.Config({4: "fictional"})
        for reason, r in cases.items():
            with self.subTest(reason=reason):
                self.assertEqual(self.map(r, config=cfg).reason, reason)

    def test_choices_of_the_atlas(self):
        self.assertIsInstance(self.map(repo(2, f"{ORG}/b", private=True), include_private=True),
                              mapping.Mapped)
        self.assertIsInstance(self.map(repo(3, f"{USER}/c", owner_type="User"), personal="collect"),
                              mapping.Mapped)

    def test_seeded_values(self):
        m = self.map(repo(6, f"{ORG}/old", archived=True, description=""))
        self.assertEqual(m.fields["lifecycle"], "legacy")
        self.assertEqual(m.unconfirmed, ("description", "lifecycle"))
        self.assertTrue(m.fields["description"].startswith("GitHub repository old,"))
        long = self.map(repo(7, f"{ORG}/long", description="word " * 100))
        self.assertTrue(long.fields["description"].endswith("…"))
        self.assertTrue(self.map(repo(8, f"{ORG}/empty", default_branch=None)).empty)


class FakeTransport:
    """Answers the allowed GETs from a table; records URLs and headers."""

    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def __call__(self, url, headers):
        self.calls.append((url, dict(headers)))
        path = url.split("api.github.com", 1)[1].split("?")[0]
        if path not in self.routes:
            return 404, b""
        body = self.routes[path]
        if isinstance(body, list) and "page=2" in url:
            body = []
        return 200, json.dumps(body).encode()


ROUTES = {
    f"/users/{ORG}": {"login": ORG, "type": "Organization"},
    f"/users/{USER}": {"login": USER, "type": "User"},
    f"/orgs/{ORG}/repos": [repo(11, f"{ORG}/fleetboard", description="Fleet view.")],
    f"/users/{USER}/repos": [repo(21, f"{USER}/notes", owner_type="User", description="Notes.")],
    "/user": {"login": USER},
    "/user/repos": [repo(21, f"{USER}/notes", owner_type="User", description="Notes."),
                    repo(22, f"{USER}/secret-project", owner_type="User", private=True)],
}


class ApiTests(unittest.TestCase):
    def test_get_only_on_allowed_paths(self):
        gh = api.GitHub(HOST, None, transport=FakeTransport(ROUTES))
        for bad in ("/repos/x/y/contents", "/orgs/x/members", "/users/../admin"):
            with self.subTest(bad=bad), self.assertRaises(api.GitHubError):
                gh.get(bad)

    def test_token_only_in_the_header_and_never_in_errors(self):
        t = FakeTransport({})
        gh = api.GitHub(HOST, TOKEN, transport=t)
        with self.assertRaises(api.GitHubError) as cm:
            gh.get(f"/users/{ORG}")
        self.assertNotIn(TOKEN, str(cm.exception))
        self.assertEqual(t.calls[0][1]["Authorization"], "Bearer " + TOKEN)
        self.assertNotIn(TOKEN, t.calls[0][0])
        self.assertEqual(len(t.calls), 1)        # 404 is not retried

    def test_redirects_are_refused(self):
        self.assertIsNone(api._NoRedirect().redirect_request(None, None, 302, "Found", {}, "https://elsewhere"))

    def test_fetch_public_and_private(self):
        public = api.fetch(api.GitHub(HOST, None, transport=FakeTransport(ROUTES)), [ORG, USER], False)
        self.assertEqual(sorted(r["id"] for r in public["repos"]), [11, 21])
        t = FakeTransport(ROUTES)
        private = api.fetch(api.GitHub(HOST, TOKEN, transport=t), [ORG, USER], True)
        self.assertEqual(sorted(r["id"] for r in private["repos"]), [11, 21, 22])
        self.assertTrue(any("/orgs/example-org/repos?type=all" in u for u, _ in t.calls))

    def test_enterprise_api_host(self):
        self.assertEqual(api.api_host("github.example.com"), "github.example.com/api/v3")


class CollectorTests(unittest.TestCase):
    def setUp(self):
        self.atlas = TempAtlas()
        self.addCleanup(self.atlas.cleanup)

    def collect(self, d, **kw):
        kw.setdefault("run_at", RUN_AT)
        kw.setdefault("config", config_mod.EMPTY)
        kw.setdefault("personal", "collect")
        return collect_repos(d, atlas_dir=self.atlas.root, forge=FORGE, host=HOST,
                             owners=[ORG, USER], **kw)

    def test_end_to_end_and_idempotent(self):
        d = data(repo(11, f"{ORG}/fleetboard", description="Fleet view."),
                 repo(12, f"{ORG}/fork", fork=True),
                 repo(21, f"{USER}/notes", owner_type="User", description="Notes."))
        rep, out, entry = self.collect(d)
        self.assertEqual(sorted(rep.t("repo").created), [f"repo/{ORG}/fleetboard", f"repo/{USER}/notes"])
        self.assertFalse(rep.has_errors())
        fm = reader.read_text(self.atlas.read(f"repo/{ORG}/fleetboard")).data
        self.assertEqual((fm["forge"], fm["forge_id"], fm["sources"][0]),
                         (FORGE, 11, {"resource": f"gh:{ORG}/fleetboard"}))
        self.assertIn("1 forks", entry)
        before = self.atlas.files()
        rep2, _, _ = self.collect(d, run_at=RUN_AT, write_log=False)
        self.assertEqual(rep2.t("repo").created, [])
        self.assertEqual({k: v for k, v in self.atlas.files().items() if k != "log.md"},
                         {k: v for k, v in before.items() if k != "log.md"})
        self.assertIn("github: 3 repositories listed", describe(out))

    def test_not_seen_only_in_scope(self):
        self.collect(data(repo(11, f"{ORG}/fleetboard", description="Fleet view.")))
        rep, _, _ = self.collect(data(), run_at=LATER)
        self.assertEqual(rep.t("repo").not_seen, [f"repo/{ORG}/fleetboard"])

    def test_skipped_repository_with_entity_is_not_also_not_seen(self):
        self.collect(data(repo(11, f"{ORG}/fleetboard", description="Fleet view.")))
        rep, out, _ = self.collect(data(repo(11, f"{ORG}/fleetboard", fork=True)), run_at=LATER)
        tr = rep.t("repo")
        self.assertEqual(tr.not_seen, [])
        self.assertEqual(out.skipped_with_entity, [(11, mapping.FORK)])
        self.assertEqual(tr.warnings, ["forge_id=11: not collected (fork) but an entity exists; "
                                       "left untouched and not reported as not seen"])

    def test_owner_of(self):
        self.assertEqual(owner_of(f"https://{HOST}/{ORG}/x", HOST), ORG)
        self.assertIsNone(owner_of("https://gitlab.example.com/example-group/x", HOST))

    def test_dry_run_writes_nothing(self):
        before = self.atlas.files()
        self.collect(data(repo(11, f"{ORG}/fleetboard", description="Fleet view.")), dry_run=True)
        self.assertEqual(self.atlas.files(), before)


class MainTests(unittest.TestCase):
    def test_main_dry_run_on_the_test_atlas(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["--dry-run", "--run-at", "2026-11-13T10:00:00+00:00"], environ={},
                        transport=FakeTransport(ROUTES))
        self.assertEqual(code, 0, err.getvalue())
        self.assertIn("github: 2 repositories listed", out.getvalue())
        self.assertIn("(not written, dry run)", out.getvalue())

    def test_unknown_owner_is_refused(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(["--dry-run", "--owner", "someone-else"], environ={},
                                  transport=FakeTransport(ROUTES)), 2)


if __name__ == "__main__":
    unittest.main()
