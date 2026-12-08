"""collect/lib/ids.py and collect/lib/provenance.py."""
import unittest
from datetime import datetime, timedelta, timezone

from okf_atlas.collect.lib import ids, provenance as P
from tests.collect.helpers import RUN_AT


class IdTests(unittest.TestCase):
    def test_repo_id_amendment(self):
        self.assertEqual(ids.repo_id("Example_Group/Sub.Group/My_Project.js"),
                         "repo/example-group/sub-group/my-project-js")
        self.assertEqual(ids.repo_id("a__b/c"), "repo/a--b/c")
        with self.assertRaises(ids.IdError):
            ids.repo_id("single")  # a repo ID has two or more segments
        with self.assertRaises(ids.IdError):
            ids.repo_id("group/with space")

    def test_entity_ids(self):
        self.assertEqual(ids.cloud_account_id("Example SI_Dev"), "cloud-account/example-si-dev")
        self.assertEqual(ids.deployment_id("service/fleet-api", "prod", "eu-west-1"),
                         "deployment/fleet-api-prod-eu-west-1")
        self.assertEqual(ids.entity_id("hosting-site", "Example Lab"), "hosting-site/example-lab")
        with self.assertRaises(ids.IdError):
            ids.entity_id("repo", "x")
        with self.assertRaises(ids.IdError):
            ids.slugify("!!!")

    def test_ids_are_publishable(self):
        with self.assertRaises(ids.IdError):
            ids.entity_id("cloud-account", "acct 000000000000")
        with self.assertRaises(ids.IdError):
            ids.check_id("cloud-account/acct-000000000000")
        with self.assertRaises(ids.IdError):
            ids.check_id("repo/x/y", "tool")

    def test_sources(self):
        self.assertEqual(ids.gl_source("Example_Group/x", ".gitlab-ci.yml"),
                         "gl:Example_Group/x:.gitlab-ci.yml")
        self.assertEqual(ids.aws_source("Example-Prod", "eu-west-1", "eks:ListClusters"),
                         "aws:example-prod/eu-west-1:eks:ListClusters")
        self.assertEqual(ids.aws_source("example-prod", api_call="organizations:ListAccounts"),
                         "aws:example-prod/eu-west-3:organizations:ListAccounts")
        with self.assertRaises(ids.IdError):
            ids.aws_source("000000000000", "eu-west-1", "x")
        with self.assertRaises(ids.IdError):
            ids.aws_source("example-prod", "eu-west-1")
        self.assertEqual(ids.ovh_source("/dedicated/server"), "ovh:dedicated/server")


class ProvenanceTests(unittest.TestCase):
    A = "process:collect-gitlab"

    def test_prepend_and_keep_three(self):
        old = [{"by": "process:migrate-example-notes", "at": "2026-11-10T09:00:00+01:00"},
               {"by": "human:atlas-admin", "at": "2026-10-01T09:00:00+02:00"},
               {"by": "human:on-call", "at": "2026-09-01T09:00:00+02:00"}]
        out = P.merge_verified(old, self.A, RUN_AT)
        self.assertEqual(out[0], {"by": self.A, "at": "2026-11-13T10:00:00+00:00"})
        self.assertEqual([e["by"] for e in out], [self.A, "process:migrate-example-notes",
                                                  "human:atlas-admin"])

    def test_refresh_same_actor(self):
        old = [{"by": self.A, "at": "2026-11-01T10:00:00+00:00"},
               {"by": "human:atlas-admin", "at": "2026-10-01T09:00:00+02:00"}]
        out = P.merge_verified(old, self.A, RUN_AT)
        self.assertEqual(out, [{"by": self.A, "at": "2026-11-13T10:00:00+00:00"},
                               {"by": "human:atlas-admin", "at": "2026-10-01T09:00:00+02:00"}])

    def test_older_run_refused(self):
        old = [{"by": "human:atlas-admin", "at": "2026-12-01T09:00:00+01:00"}]
        with self.assertRaises(P.ProvenanceError):
            P.merge_verified(old, self.A, RUN_AT)

    def test_stale_after(self):
        self.assertEqual(P.stale_after(RUN_AT, P.stale_days("repo")), "2027-05-12T10:00:00+00:00")
        self.assertEqual(P.stale_days("deployment"), 90)
        self.assertEqual(P.stale_days("repo", 30), 30)
        self.assertEqual(P.stale_days("repo", {"repo": 10}), 10)
        self.assertEqual(P.stale_days("alert", {"repo": 10}), 90)

    def test_stale_days_read_the_thresholds_file(self):
        import json
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            for f in P.paths.schemas_dir().glob("*.schema.json"):
                (Path(d) / f.name).write_text(f.read_text(encoding="utf-8"), encoding="utf-8")
            with self.assertRaises(P.ProvenanceError):  # file missing
                P.stale_days("repo", schemas_dir=d)
            (Path(d) / "stale-thresholds.json").write_text(
                json.dumps({"thresholds": {"repo": 7}}), encoding="utf-8")
            with self.assertRaises(P.ProvenanceError):  # malformed: types missing
                P.stale_days("repo", schemas_dir=d)

    def test_run_time(self):
        t = P.run_time(datetime(2026, 1, 1, 0, 0, 0, 123456, tzinfo=timezone(timedelta(hours=1))))
        self.assertEqual(P.format_ts(t), "2026-01-01T00:00:00+01:00")
        with self.assertRaises(P.ProvenanceError):
            P.run_time(datetime(2026, 1, 1))

    def test_status(self):
        # ADR 0003 amendment of 2026-11-13, shared with ci/validate.py (ci/lib/status.py).
        coll = [{"by": self.A, "at": "2026-11-13T10:00:00+00:00"}]
        mig = [{"by": "process:migrate-example-notes", "at": "2026-11-13T10:00:00+00:00"}]
        self.assertEqual(P.status_for("active", coll, []), "stable")
        self.assertEqual(P.status_for("active", coll, None), "stable")
        self.assertEqual(P.status_for("unknown", coll, ["lifecycle"]), "draft")
        self.assertEqual(P.status_for("active", coll, ["owner"]), "draft")
        self.assertEqual(P.status_for("active", mig, []), "draft")
        self.assertEqual(P.status_for("decommissioned", coll, ["owner"]), "deprecated")

    def test_merge_sources(self):
        old = [{"id": "note", "resource": "user:2026-11-10"},
               {"id": "gl-ci", "resource": "gl:g/x:.gitlab-ci.yml", "title": "CI"},
               {"resource": "gl:g/old-name"},
               {"id": "gl-project", "resource": "gl:g/x", "title": "Hand title"}]
        new = [{"resource": "gl:g/x", "title": "API title", "id": "other"},
               {"resource": "gl:g/x:README.md", "id": "note"}]
        out = P.merge_sources(old, new, "gl:")
        self.assertEqual(out, [
            {"id": "note", "resource": "user:2026-11-10"},                     # kept, not ours
            {"id": "gl-ci", "resource": "gl:g/x:.gitlab-ci.yml", "title": "CI"},  # kept: has id
            {"id": "gl-project", "resource": "gl:g/x", "title": "API title"},  # updated, id kept
            {"resource": "gl:g/x:README.md"},                                  # new; id clash dropped
        ])


if __name__ == "__main__":
    unittest.main()
