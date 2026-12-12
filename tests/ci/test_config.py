"""Tests for ci/lib/config.py (atlas.json, ADR 0001, decision 7)."""
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

CI = Path(__file__).resolve().parents[1]

from okf_atlas.ci.lib import config as C  # noqa: E402

GOOD = {
    "atlas_config": 1,
    "name": "example-atlas",
    "citation_prefix": "example-atlas",
    "forges": {"gitlab": {"type": "gitlab", "host": "gitlab.example.org",
                          "personal_namespaces": "skip"}},
    "defaults": {"owner": "example-team",
                 "owner_source": {"id": "owner", "resource": "user:2026-01-01",
                                  "title": "Default team"},
                 "aws_region": "eu-west-1"},
    "collectors": ["gitlab", "aws"],
    "migration_sources": ["example-source"],
    "stale": {"label": "example-stale"},
    "review": {"second_admin": False},
}


class ParseTests(unittest.TestCase):
    def parse(self, data):
        return C.parse(data, Path("/example"))

    def bad(self, mutate, needle):
        data = copy.deepcopy(GOOD)
        mutate(data)
        with self.assertRaises(C.ConfigError) as cm:
            self.parse(data)
        self.assertIn(needle, str(cm.exception))

    def test_good(self):
        c = self.parse(GOOD)
        self.assertEqual(c.name, "example-atlas")
        self.assertEqual(c.forges["gitlab"].host, "gitlab.example.org")
        self.assertEqual(c.default_owner, "example-team")
        self.assertEqual(c.default_owner_source["resource"], "user:2026-01-01")
        self.assertEqual(c.default_aws_region, "eu-west-1")
        self.assertEqual(c.collectors, ("gitlab", "aws"))
        self.assertEqual(c.migration_sources, ("example-source",))
        self.assertEqual(c.stale_label, "example-stale")
        self.assertIs(c.second_admin, False)

    def test_gitlab_groups_and_users(self):
        data = copy.deepcopy(GOOD)
        data["forges"]["gitlab"].update(groups=["example-group", "other/sub.group"])
        f = self.parse(data).forges["gitlab"]
        self.assertEqual((f.groups, f.users), (("example-group", "other/sub.group"), ()))
        data["forges"]["gitlab"].update(users=["example-user"], personal_namespaces="collect")
        f = self.parse(data).forges["gitlab"]
        self.assertEqual((f.users, f.personal_namespaces), (("example-user",), "collect"))
        self.assertEqual(self.parse(GOOD).forges["gitlab"].groups, ())
        gl = lambda **kw: (lambda d: d["forges"]["gitlab"].update(**kw))
        self.bad(gl(users=["example-user"]), "collect exactly when users")
        self.bad(gl(personal_namespaces="collect"), "collect exactly when users")
        self.bad(gl(groups="example-group"), "groups: must be a list")
        self.bad(gl(groups=["a b"]), "groups[0]")
        self.bad(gl(groups=["/example-group"]), "groups[0]")
        self.bad(gl(groups=["Example", "example"]), "duplicate")
        self.bad(gl(users=["a/b"], personal_namespaces="collect"), "users[0]")

    def test_missing_and_unknown_keys(self):
        self.bad(lambda d: d.pop("name"), "missing key(s): name")
        self.bad(lambda d: d.update(extra=1), "unknown key(s): extra")
        self.bad(lambda d: d["defaults"].pop("aws_region"), "defaults: missing")
        self.bad(lambda d: d["forges"]["gitlab"].update(token="x"), "unknown key(s): token")

    def test_bad_values(self):
        self.bad(lambda d: d.update(atlas_config=2), "atlas_config must be 1")
        self.bad(lambda d: d.update(atlas_config=True), "atlas_config must be 1")
        self.bad(lambda d: d.update(name="Example Atlas"), "name")
        self.bad(lambda d: d.update(citation_prefix="other"), "citation_prefix must equal name")
        self.bad(lambda d: d.update(forges={}), "forges must be a non-empty object")
        self.bad(lambda d: d["forges"]["gitlab"].update(type="svn"), "type")
        self.bad(lambda d: d["forges"]["gitlab"].update(host="https://x"), "host")
        self.bad(lambda d: d["forges"]["gitlab"].update(personal_namespaces="collect"),
                 "personal_namespaces")
        self.bad(lambda d: d["defaults"].update(aws_region="paris"), "aws_region")
        self.bad(lambda d: d.update(collectors=[]), "collectors")
        self.bad(lambda d: d.update(collectors=["aws", "aws"]), "duplicate")
        self.bad(lambda d: d["review"].update(second_admin="yes"), "second_admin")
        self.bad(lambda d: d["defaults"]["owner_source"].update(title=""), "title")


class LoadTests(unittest.TestCase):
    def test_load(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / C.FILE).write_text(json.dumps(GOOD), encoding="utf-8")
            self.assertEqual(C.load(Path(d)).root, Path(d))

    def test_missing_and_malformed(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(C.ConfigError):
                C.load(Path(d))
            (Path(d) / C.FILE).write_text("{", encoding="utf-8")
            with self.assertRaises(C.ConfigError):
                C.load(Path(d))

    def test_the_atlas_json_of_the_test_atlas_is_valid(self):
        from tests import FIXTURE_ATLAS
        c = C.load(FIXTURE_ATLAS)
        self.assertEqual(c.name, "example-atlas")


if __name__ == "__main__":
    unittest.main()
