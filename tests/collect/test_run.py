"""collect/lib/run.py and report.py, end to end on a throwaway atlas folder."""
import difflib
import re
import unittest

from okf_atlas.ci.lib import frontmatter as reader
from okf_atlas.collect.lib import ids, report as report_mod
from okf_atlas.collect.lib.fields import DeclarationError
from okf_atlas.collect.lib.redact import RedactionError
from okf_atlas.collect.lib.run import ObservationError, Run, UndeclaredFieldError, field_in
from tests.collect.helpers import LATER, REPO_TEXT, RUN_AT, TempAtlas, j, repo_fields

REPO_ID = "repo/example-group/tools/fleetboard"
GL = "example-group/tools/fleetboard"


def body_of(text):
    lines = text.split("\n")
    return "\n".join(lines[lines.index("---", 1):])


class RunTestCase(unittest.TestCase):
    def setUp(self):
        self.atlas = TempAtlas()
        self.addCleanup(self.atlas.cleanup)

    def run_gitlab(self, observations, run_at=RUN_AT, dry_run=False, **kw):
        run = Run("gitlab", atlas_dir=self.atlas.root, run_at=run_at, **kw)
        for path, f in observations:
            run.observe("repo", f, [ids.gl_source(path)], new_id=ids.repo_id(path))
        return run, run.apply(dry_run=dry_run)


class CreateTests(RunTestCase):
    def test_new_entity(self):
        _, rep = self.run_gitlab([(GL, repo_fields())])
        self.assertEqual(rep.t("repo").created, [REPO_ID])
        doc = reader.read_text(self.atlas.read(REPO_ID))
        d = doc.data
        self.assertEqual(d["status"], "draft")                   # unconfirmed is not empty
        self.assertEqual(d["owner"], "example-platform-team")             # default team, not unconfirmed
        self.assertEqual(d["kind"], "unknown")
        self.assertEqual(d["unconfirmed"], ["lifecycle", "kind"])
        self.assertEqual(d["sources"][-1]["resource"], "user:2026-11-19")
        self.assertEqual(d["verified"], [{"by": "process:collect-gitlab",
                                          "at": "2026-11-13T10:00:00+00:00"}])
        self.assertEqual(d["stale_after"], "2027-05-12T10:00:00+00:00")
        self.assertEqual(d["generated"]["by"], "process:collect-gitlab")
        self.assertEqual(d["title"], "FleetBoard from the API")
        self.assertIn("# Open questions", doc.body)
        self.assertNotIn("- `owner`:", doc.body)

    def test_seeded_initial_and_unconfirmed(self):
        run = Run("gitlab", atlas_dir=self.atlas.root, run_at=RUN_AT)
        run.observe("repo", repo_fields(kind="app", lifecycle="active"), [ids.gl_source(GL)],
                    new_id=REPO_ID, unconfirmed=["kind"])
        run.apply()
        d = reader.read_text(self.atlas.read(REPO_ID)).data
        self.assertEqual(d["kind"], "app")
        self.assertEqual(d["unconfirmed"], ["kind"])

    def test_reasons_word_the_open_questions(self):
        run = Run("gitlab", atlas_dir=self.atlas.root, run_at=RUN_AT, person_names=["Jane Example"])
        run.observe("repo", repo_fields(kind="iac"), [ids.gl_source(GL)], new_id=REPO_ID,
                    unconfirmed=["description", "kind"],
                    reasons={"description": "the source has no description; write one."})
        run.apply()
        doc = reader.read_text(self.atlas.read(REPO_ID))
        self.assertIn("- `description`: the source has no description; write one.\n", doc.body)
        self.assertIn("- `kind`: seeded by the gitlab collector from the source; review it.", doc.body)
        self.assertIn("- `lifecycle`: not given by the gitlab collector; set it by hand.", doc.body)
        self.assertEqual(doc.data["status"], "draft")
        with self.assertRaises(ObservationError):     # only for fields of unconfirmed
            run.observe("repo", repo_fields(), [ids.gl_source(GL)], reasons={"kind": "why"})
        with self.assertRaises(ObservationError):     # one line
            run.observe("repo", repo_fields(), [ids.gl_source(GL)], unconfirmed=["kind"],
                        reasons={"kind": "one\ntwo"})
        with self.assertRaises(RedactionError) as cm:  # redacted like a field
            run.observe("repo", repo_fields(), [ids.gl_source(GL)], unconfirmed=["kind"],
                        reasons={"kind": "asked to Jane Example"})
        self.assertEqual(cm.exception.field, "reasons.kind")

    def test_missing_required_without_unknown_is_skipped(self):
        run = Run("aws", atlas_dir=self.atlas.root, run_at=RUN_AT)
        run.observe("deployment",
                    {"account": "cloud-account/example-dev", "region": "eu-west-1",
                     "cluster": "example-eks", "namespace": "fleet", "release": "fleet-api",
                     "runtime": "eks", "title": "Fleet API", "description": "Example."},
                    [ids.aws_source("example-dev", "eu-west-1", "eks:ListClusters")],
                    new_id="deployment/fleet-api-dev")
        rep = run.apply()
        self.assertEqual(rep.t("deployment").created, [])
        self.assertIn("of", rep.t("deployment").skipped[0][1])
        self.assertFalse(self.atlas.exists("deployment/fleet-api-dev"))

    def test_unknown_deployed_by_is_listed_in_unconfirmed(self):
        """deployment.deployed_by accepts unknown (ADR 0003 amendment of 2026-11-14), as
        the string or inside its list; the run lists it in unconfirmed either way."""
        for i, value in enumerate(("unknown", ["example pipeline", "unknown"])):
            with self.subTest(value=value):
                run = Run("aws", atlas_dir=self.atlas.root, run_at=RUN_AT)
                eid = f"deployment/fleet-api-dev{i}"
                run.observe("deployment",
                            {"account": "cloud-account/example-dev", "region": "eu-west-1",
                             "cluster": "example-eks", "namespace": f"fleet{i}",
                             "release": "fleet-api", "runtime": "eks", "of": "service/fleet-api",
                             "environment": "dev", "deployed_by": value,
                             "title": "Fleet API", "description": "Example."},
                            [ids.aws_source("example-dev", "eu-west-1", "eks:ListClusters")],
                            new_id=eid)
                rep = run.apply()
                self.assertEqual(rep.t("deployment").created, [eid])
                d = reader.read_text(self.atlas.read(eid)).data
                self.assertEqual(d["deployed_by"], value)
                self.assertIn("deployed_by", d["unconfirmed"])
                self.assertEqual(d["status"], "draft")

    def test_dry_run_writes_nothing(self):
        before = self.atlas.files()
        run, rep = self.run_gitlab([(GL, repo_fields())], dry_run=True)
        self.assertEqual(rep.t("repo").created, [REPO_ID])
        run.write_log(rep, "Dry run.")
        self.assertEqual(self.atlas.files(), before)


class UpdateTests(RunTestCase):
    def setUp(self):
        super().setUp()
        self.atlas.write(REPO_ID, REPO_TEXT)

    def test_only_collected_fields_change(self):
        _, rep = self.run_gitlab([(GL, repo_fields(title="Ignored on update"))])
        self.assertEqual(rep.t("repo").updated, [REPO_ID])
        out = self.atlas.read(REPO_ID)
        self.assertEqual(body_of(out), body_of(REPO_TEXT))
        old, new = reader.read_text(REPO_TEXT).data, reader.read_text(out).data
        changed = {k for k in set(old) | set(new) if old.get(k) != new.get(k)}
        self.assertEqual(changed, {"default_branch", "last_activity", "archived", "unconfirmed",
                                   "verified", "sources", "stale_after", "generated"})
        self.assertEqual(new["title"], "FleetBoard")             # initial field: not rewritten
        self.assertEqual(new["unconfirmed"], ["prod_ref"])       # default_branch confirmed
        self.assertEqual(new["status"], "draft")                 # prod_ref (hand-written) still open
        self.assertEqual([v["by"] for v in new["verified"]],
                         ["process:collect-gitlab", "process:migrate-example-notes", "human:atlas-admin"])
        self.assertEqual([s["resource"] for s in new["sources"]],
                         ["user:2026-11-10", "gl:example-group/tools/fleetboard:.gitlab-ci.yml",
                          "gl:example-group/tools/fleetboard"])
        # Hand-written lines, comments included, are byte-identical.
        for line in ("# owner confirmed by the platform team", "kind: app  # set by hand",
                     "stack:\n  - react\n\n  - node", "part_of:\n  - product/fleetboard-suite",
                     "on_call: true", "tags:\n  - example-tag-fleet"):
            self.assertIn(line, out)

    def test_status_follows_final_unconfirmed(self):
        # The run confirms the last unconfirmed field: draft -> stable.
        self.atlas.write(REPO_ID, REPO_TEXT.replace("  - default_branch\n  - prod_ref\n",
                                                    "  - default_branch\n"))
        self.run_gitlab([(GL, repo_fields())])
        new = reader.read_text(self.atlas.read(REPO_ID)).data
        self.assertNotIn("unconfirmed", new)
        self.assertEqual(new["status"], "stable")
        # A hand-written unconfirmed entry added later sends it back to draft at the next run.
        self.atlas.write(REPO_ID, self.atlas.read(REPO_ID).replace(
            "verified:", "unconfirmed:\n  - owner\nverified:", 1))
        self.run_gitlab([(GL, repo_fields())], run_at=LATER)
        new = reader.read_text(self.atlas.read(REPO_ID)).data
        self.assertEqual((new["unconfirmed"], new["status"]), (["owner"], "draft"))

    def test_idempotent_with_same_run_at(self):
        self.run_gitlab([(GL, repo_fields())])
        first = self.atlas.files()
        _, rep = self.run_gitlab([(GL, repo_fields())])
        self.assertEqual(self.atlas.files(), first)
        self.assertEqual(rep.t("repo").unchanged, [REPO_ID])
        self.assertEqual(rep.t("repo").modified, 0)

    def test_later_run_changes_only_provenance_timestamps(self):
        self.run_gitlab([(GL, repo_fields())])
        first = self.atlas.read(REPO_ID)
        _, rep = self.run_gitlab([(GL, repo_fields())], run_at=LATER)
        second = self.atlas.read(REPO_ID)
        diff = [l for l in difflib.unified_diff(first.split("\n"), second.split("\n"), n=0, lineterm="")
                if l[:1] in "+-" and not l.startswith(("+++", "---"))]
        self.assertEqual(len(diff), 6, diff)  # verified[0].at, stale_after, generated.at
        self.assertTrue(all(re.search(r"(at|stale_after): 2026-11-20T10|stale_after: 2027-05-19T10|"
                                      r"at: 2026-11-13T10|stale_after: 2027-05-12T10", l) for l in diff),
                        diff)
        self.assertEqual(rep.t("repo").unchanged, [REPO_ID])
        self.assertEqual(rep.t("repo").modified, 1)
        d = reader.read_text(second).data
        self.assertEqual(len(d["verified"]), 3)  # refreshed, not appended
        self.assertEqual(d["verified"][2]["by"], "human:atlas-admin")

    def test_undeclared_field_refused(self):
        run = Run("gitlab", atlas_dir=self.atlas.root, run_at=RUN_AT)
        with self.assertRaises(UndeclaredFieldError):
            run.observe("repo", repo_fields(language="Python"), [ids.gl_source(GL)])
        with self.assertRaises(UndeclaredFieldError):
            run.observe("repo", repo_fields(part_of=["product/x"]), [ids.gl_source(GL)])

    def test_schema_and_source_checks(self):
        run = Run("gitlab", atlas_dir=self.atlas.root, run_at=RUN_AT)
        with self.assertRaises(ObservationError):
            run.observe("repo", repo_fields(forge_id="4242"), [ids.gl_source(GL)])
        with self.assertRaises(ObservationError):
            run.observe("repo", repo_fields(), ["aws:example/eu-west-1:x"])
        with self.assertRaises(ObservationError):
            run.observe("repo", repo_fields(), [])
        with self.assertRaises(ObservationError):
            run.observe("repo", repo_fields(forge_id=None), [ids.gl_source(GL)])
        with self.assertRaises(DeclarationError):
            run.observe("cloud-account", {"account_id": "000000000000"}, ["gl:x/y"])

    def test_redaction_in_observe(self):
        run = Run("gitlab", atlas_dir=self.atlas.root, run_at=RUN_AT)
        bad = j("https://", "vault", ".example.com/ui/", "vault/x")
        with self.assertRaises(RedactionError) as cm:
            run.observe("repo", repo_fields(resource=bad), [ids.gl_source(GL)])
        self.assertNotIn("vault.example", str(cm.exception))
        run2 = Run("gitlab", atlas_dir=self.atlas.root, run_at=RUN_AT, person_names=["Jane Example"])
        with self.assertRaises(RedactionError):
            run2.observe("repo", repo_fields(title="Jane Example sandbox"), [ids.gl_source(GL)])
        with self.assertRaises(RedactionError) as cm:
            run2.observe("repo", repo_fields(), [ids.gl_source("jane-example/sandbox")],
                         new_id=ids.repo_id("jane-example/sandbox"))
        self.assertEqual(cm.exception.field, "id")

    def test_move_adds_alias(self):
        new_path = "example-group/platform/Fleet_Board"
        _, rep = self.run_gitlab([(new_path, repo_fields())])
        new_id = "repo/example-group/platform/fleet-board"
        self.assertEqual(rep.t("repo").moved, [(REPO_ID, new_id)])
        self.assertFalse(self.atlas.exists(REPO_ID))
        d = reader.read_text(self.atlas.read(new_id)).data
        self.assertEqual(d["aliases"], [REPO_ID])
        self.assertEqual(body_of(self.atlas.read(new_id)), body_of(REPO_TEXT))

    def test_move_collision_keeps_file_in_place(self):
        other = REPO_TEXT.replace("forge_id: 4242", "forge_id: 99")
        self.atlas.write("repo/example-group/platform/fleet-board", other)
        _, rep = self.run_gitlab([("example-group/platform/fleet-board", repo_fields())])
        tr = rep.t("repo")
        self.assertEqual(len(tr.collisions), 1)
        self.assertEqual(tr.moved, [])
        self.assertEqual(tr.updated, [REPO_ID])
        self.assertTrue(self.atlas.exists(REPO_ID))
        self.assertEqual(self.atlas.read("repo/example-group/platform/fleet-board"), other)

    def test_not_seen_reported_never_modified(self):
        gone = REPO_TEXT.replace("forge_id: 4242", "forge_id: 7")
        self.atlas.write("repo/example-group/tools/gone", gone)
        _, rep = self.run_gitlab([(GL, repo_fields())])
        self.assertEqual(rep.t("repo").not_seen, ["repo/example-group/tools/gone"])
        self.assertEqual(self.atlas.read("repo/example-group/tools/gone"), gone)
        # Out of scope: not reported.
        _, rep = self.run_gitlab([(GL, repo_fields())], scope={"repo": lambda e: "/tools/fl" in e.id})
        self.assertEqual(rep.t("repo").not_seen, [])
        _, rep = self.run_gitlab([(GL, repo_fields())], scope={"repo": False})
        self.assertEqual(rep.t("repo").not_seen, [])

    def test_scope_without_observation_reports_all(self):
        run = Run("gitlab", atlas_dir=self.atlas.root, run_at=RUN_AT, scope={"repo": None})
        rep = run.apply()
        self.assertEqual(rep.t("repo").not_seen, [REPO_ID])
        self.assertEqual(self.atlas.read(REPO_ID), REPO_TEXT)

    def test_decommissioned_not_reported_and_status_kept(self):
        text = (REPO_TEXT.replace("lifecycle: active", "lifecycle: decommissioned\ndecommissioned_on: 2026-11-01")
                .replace("status: draft", "status: deprecated"))
        self.atlas.write(REPO_ID, text)
        run = Run("gitlab", atlas_dir=self.atlas.root, run_at=RUN_AT, scope={"repo": None})
        self.assertEqual(run.apply().t("repo").not_seen, [])
        _, rep = self.run_gitlab([(GL, repo_fields())])
        self.assertEqual(reader.read_text(self.atlas.read(REPO_ID)).data["status"], "deprecated")
        self.assertTrue(any("decommissioned" in w for w in rep.t("repo").warnings))

    def test_duplicates_reported_not_written(self):
        self.atlas.write("repo/example-group/tools/copy", REPO_TEXT)
        _, rep = self.run_gitlab([(GL, repo_fields())])
        tr = rep.t("repo")
        self.assertEqual(tr.duplicates, [("forge=gitlab, forge_id=4242", ["repo/example-group/tools/copy", REPO_ID])])
        self.assertEqual(self.atlas.read(REPO_ID), REPO_TEXT)
        self.assertTrue(rep.has_errors())

    def test_unkeyed_and_slug_collision(self):
        unkeyed = REPO_TEXT.replace("forge_id: 4242\n", "")
        self.atlas.write("repo/example-group/tools/new-one", unkeyed)
        _, rep = self.run_gitlab([("example-group/tools/new-one", repo_fields(forge_id=5))])
        tr = rep.t("repo")
        self.assertEqual(tr.unkeyed, ["repo/example-group/tools/new-one"])
        self.assertEqual(tr.created, [])
        self.assertIn("another entity", tr.collisions[0][1])

    def test_collision_inside_run(self):
        _, rep = self.run_gitlab([("example-group/x_y", repo_fields(forge_id=1)),
                                  ("example-group/x.y", repo_fields(forge_id=2))])
        tr = rep.t("repo")
        self.assertEqual(len(tr.collisions), 2)
        self.assertEqual(tr.created, [])
        self.assertFalse(self.atlas.exists("repo/example-group/x-y"))

    def test_alias_is_never_reused(self):
        self.atlas.write(REPO_ID, REPO_TEXT.replace("tags:", "aliases:\n  - repo/example-group/old\ntags:"))
        _, rep = self.run_gitlab([("example-group/old", repo_fields(forge_id=8))])
        self.assertIn("alias", rep.t("repo").collisions[0][1])

    def test_same_key_observed_twice(self):
        run = Run("aws", atlas_dir=self.atlas.root, run_at=RUN_AT)
        f = {"alert_source": "cloudwatch", "name_pattern": "example-cpu-high", "has_action": True,
             "title": "CPU high", "description": "Example alarm.", "watches": "service/example"}
        run.observe("alert", f, [ids.aws_source("example-dev", "eu-west-1", "cloudwatch:DescribeAlarms")],
                    new_id="alert/example-cpu-high")
        run.observe("alert", f, [ids.aws_source("example-prod", "eu-west-1", "cloudwatch:DescribeAlarms")],
                    new_id="alert/example-cpu-high")
        rep = run.apply()
        d = reader.read_text(self.atlas.read("alert/example-cpu-high")).data
        self.assertEqual(len(d["sources"]), 3)                 # two places and the owner source
        self.assertEqual(d["severity"], "unknown")
        run.observe("alert", dict(f, has_action=False),
                    [ids.aws_source("example-lab", "eu-west-1", "cloudwatch:DescribeAlarms")])
        rep = run.apply()
        self.assertTrue(rep.t("alert").skipped)
        self.assertEqual(rep.t("deployment").created if "deployment" in rep.types else [], [])

    def test_field_in_scope(self):
        pred = field_in("account", ["cloud-account/example-dev"])
        self.assertTrue(pred(type("E", (), {"data": {"account": "cloud-account/example-dev"}})))
        self.assertFalse(pred(type("E", (), {"data": {"account": "cloud-account/other"}})))

    def test_unreadable_entity_stops_the_run(self):
        self.atlas.write("repo/example-group/broken", "---\nkind: yes\n---\n")
        run = Run("gitlab", atlas_dir=self.atlas.root, run_at=RUN_AT)
        run.observe("repo", repo_fields(), [ids.gl_source(GL)], new_id=REPO_ID)
        with self.assertRaises(Exception) as cm:
            run.apply()
        self.assertIn("cannot be read", str(cm.exception))


class LogTests(RunTestCase):
    def test_entry_format_and_order(self):
        self.atlas.write(REPO_ID, REPO_TEXT)
        self.atlas.write("repo/example-group/tools/gone", REPO_TEXT.replace("forge_id: 4242", "forge_id: 7"))
        run, rep = self.run_gitlab([(GL, repo_fields()),
                                    ("example-group/tools/new", repo_fields(forge_id=3))])
        entry = run.write_log(rep, "Refreshed example repositories.", scope="repo/example-group/")
        self.assertEqual(entry.split("\n")[:8], [
            "* **Collection**: Refreshed example repositories.",
            "  * actor: process:collect-gitlab",
            "  * collector: gitlab",
            "  * scope: repo/example-group/",
            "  * created: 1",
            "  * updated: 1",
            "  * decommissioned: 0",
            "  * by_type: repo 1/1/0",
        ])
        self.assertIn("1 not found in the source", entry)
        # Parsing rule of schemas/log-format.md.
        text = (self.atlas.root / "log.md").read_text(encoding="utf-8")
        runs, day = [], None
        for line in text.split("\n"):
            m = re.match(r"^## (\d{4}-\d{2}-\d{2})$", line)
            if m:
                day = m.group(1)
            m = re.match(r"^\* \*\*(\w+)\*\*: (.*)$", line)
            if m:
                runs.append({"day": day, "kind": m.group(1)})
            m = re.match(r"^  \* (\w+): (.*)$", line)
            if m:
                runs[-1][m.group(1)] = m.group(2)
        self.assertEqual(runs[0]["day"], "2026-11-13")
        self.assertEqual(int(runs[0]["created"]), 1)
        self.assertEqual(runs[0]["collector"], "gitlab")

    def test_append_order(self):
        log = self.atlas.root / "log.md"
        report_mod.append_log_entry(log, "2026-11-12", "* **Collection**: A.")
        report_mod.append_log_entry(log, "2026-11-14", "* **Collection**: C.")
        report_mod.append_log_entry(log, "2026-11-13", "* **Collection**: B.")
        report_mod.append_log_entry(log, "2026-11-14", "* **Collection**: D.")
        self.assertEqual(log.read_text(encoding="utf-8"),
                         "# Atlas Update Log\n\n"
                         "## 2026-11-14\n* **Collection**: D.\n* **Collection**: C.\n\n"
                         "## 2026-11-13\n* **Collection**: B.\n\n"
                         "## 2026-11-12\n* **Collection**: A.\n")

    def test_summary_lists_details(self):
        self.atlas.write(REPO_ID, REPO_TEXT)
        _, rep = self.run_gitlab([("example-group/platform/fleetboard", repo_fields())], dry_run=True)
        s = rep.summary()
        self.assertIn("dry run", s)
        self.assertIn("moved: " + REPO_ID, s)
        self.assertTrue(self.atlas.exists(REPO_ID))


if __name__ == "__main__":
    unittest.main()
