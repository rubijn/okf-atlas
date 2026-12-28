"""collect/gitlab: mapping (no network), the run end to end on a throwaway
atlas folder, and the GET-only API wrapper with a fake glab. Every value is
fictional."""
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from okf_atlas.ci.lib import frontmatter as reader
from okf_atlas.collect.gitlab import api, config as config_mod, mapping
from okf_atlas.collect.gitlab.collector import collect_projects, describe
from tests.collect.helpers import LATER, RUN_AT, TempAtlas

HOST = "gitlab.example.com"
PERSON = "Jane Example"
USERS = [
    {"id": 1, "name": PERSON, "username": "jexample", "bot": False},
    {"id": 2, "name": "Example Group", "username": "example-group", "bot": False},  # shared account
    {"id": 3, "name": "project_9_bot", "username": "project_9_bot_x", "bot": True},
]


def project(pid, path, *, name=None, description="", kind="group", default_branch="main",
            last="2026-11-12T08:42:10.000Z"):
    ns, leaf = path.rsplit("/", 1)
    return {"id": pid, "name": leaf if name is None else name, "path": leaf,
            "path_with_namespace": path, "description": description,
            "default_branch": default_branch, "last_activity_at": last,
            "web_url": f"https://{HOST}/{path}",
            "namespace": {"kind": kind, "path": ns.split("/")[-1], "name": ns.split("/")[-1],
                          "full_path": ns}}


def data(*projects, archived=(), users=USERS):
    return {"projects": list(projects), "archived_ids": set(archived), "users": users}


# Fictional data files: one excluded project, one service account, two group rules.
CONFIG = config_mod.Config(
    excluded={90: "Fictional: the project path is a person's first name."},
    not_persons=frozenset({"example-packager"}),
    kind_by_group={"example-infra": "iac", "example-infra/charts": "chart"})


class MappingTests(unittest.TestCase):
    def test_fields(self):
        m = mapping.map_project(project(42, "example-group/tools/fleetboard", name="FleetBoard",
                                        description="Shows the example fleet."), archived=False)
        self.assertIsInstance(m, mapping.Mapped)
        self.assertEqual(m.new_id, "repo/example-group/tools/fleetboard")
        self.assertEqual(m.sources, ["gl:example-group/tools/fleetboard"])
        self.assertEqual(m.fields, {
            "forge": "gitlab", "forge_id": 42,
            "resource": f"https://{HOST}/example-group/tools/fleetboard",
            "default_branch": "main", "last_activity": "2026-11-12T08:42:10.000Z",
            "archived": False, "title": "FleetBoard", "description": "Shows the example fleet."})
        self.assertEqual((m.unconfirmed, m.replaced, m.top_group, m.empty, m.reasons, m.kind_group),
                         ((), (), "example-group", False, (), None))

    def test_slug_normalisation_keeps_exact_path(self):
        path = "Example_Group/Sub.Group/My_Project.v2"
        m = mapping.map_project(project(7, path), archived=False)
        self.assertEqual(m.new_id, "repo/example-group/sub-group/my-project-v2")
        self.assertEqual(m.fields["resource"], f"https://{HOST}/{path}")
        self.assertEqual(m.sources, ["gl:" + path])

    def test_personal_and_pending_deletion_skipped(self):
        s = mapping.map_project(project(5, "jexample/sandbox", kind="user"), archived=False)
        self.assertEqual((s.gitlab_id, s.reason), (5, mapping.PERSONAL))
        self.assertNotIn("jexample", s.text())
        s = mapping.map_project(project(6, "example-group/old-deletion_scheduled-6"), archived=False)
        self.assertEqual(s.reason, mapping.PENDING_DELETION)

    def test_archived_starts_legacy(self):
        m = mapping.map_project(project(8, "example-group/old"), archived=True)
        self.assertEqual((m.fields["archived"], m.fields["lifecycle"]), (True, "legacy"))
        self.assertIn("lifecycle", m.unconfirmed)
        self.assertIn("archived in GitLab, so it starts as legacy", dict(m.reasons)["lifecycle"])

    def test_excluded_skipped_before_anything_else(self):
        s = mapping.map_project(project(90, "example-group/jane"), archived=False, config=CONFIG)
        self.assertEqual((s.gitlab_id, s.reason, s.detail), (90, mapping.EXCLUDED, ""))
        self.assertNotIn(mapping.EXCLUDED, mapping.ERROR_REASONS)
        s = mapping.map_project(project(90, "jane/sandbox", kind="user"), archived=False, config=CONFIG)
        self.assertEqual(s.reason, mapping.EXCLUDED)

    def test_kind_by_group_longest_prefix(self):
        for path, kind, group in (("example-infra/net/vpc", "iac", "example-infra"),
                                  ("Example-Infra/Charts/api", "chart", "example-infra/charts"),
                                  ("example-infra/chartsx/a", "iac", "example-infra")):
            m = mapping.map_project(project(20, path), archived=False, config=CONFIG)
            self.assertEqual((m.fields["kind"], m.kind_group), (kind, group))
            self.assertIn("kind", m.unconfirmed)
            self.assertEqual(dict(m.reasons)["kind"], f"deduced from the GitLab group `{group}` "
                                                      "(collect/gitlab/kind-by-group.json); confirm")
        m = mapping.map_project(project(21, "example-infrax/a"), archived=False, config=CONFIG)
        self.assertNotIn("kind", m.fields)
        self.assertNotIn("kind", m.unconfirmed)

    def test_description_cleaning(self):
        m = mapping.map_project(project(9, "example-group/a", description="Line one.\n\n  Line two."),
                                archived=False)
        self.assertEqual(m.fields["description"], "Line one. Line two.")
        m = mapping.map_project(project(9, "example-group/a", description="  "), archived=False)
        self.assertEqual(m.fields["description"], "GitLab repository a, with no description written yet.")
        self.assertEqual(m.unconfirmed, ("description",))
        why = dict(m.reasons)["description"]
        self.assertIn("GitLab has no description", why)
        self.assertNotIn("seeded", why)
        m = mapping.map_project(project(9, "example-group/a", description="word " * 100), archived=False)
        self.assertLessEqual(len(m.fields["description"]), mapping.MAX_DESCRIPTION + 1)
        self.assertIn("description", m.unconfirmed)
        self.assertIn("was cut", dict(m.reasons)["description"])

    def test_redaction_on_description_seeds_neutral_value(self):
        for desc, rule in ((f"Scripts written by {PERSON}.", "person-name"),
                           ("Mirror of 192.0.2.10 data.", "public-identifier")):
            m = mapping.map_project(project(10, "example-group/b", description=desc),
                                    archived=False, names=[PERSON])
            self.assertIsInstance(m, mapping.Mapped)
            self.assertEqual(m.replaced, (("description", rule),))
            self.assertIn("description", m.unconfirmed)
            self.assertNotIn("192.0.2", m.fields["description"])
            self.assertNotIn("Jane", m.fields["description"])
            why = dict(m.reasons)["description"]
            self.assertIn(f"refused by redaction rule {rule}", why)
            self.assertNotIn("Jane", why)

    def test_redaction_on_title_falls_back_to_path(self):
        m = mapping.map_project(project(11, "example-group/tools-c", name=f"{PERSON} tools"),
                                archived=False, names=[PERSON])
        self.assertEqual(m.fields["title"], "tools-c")
        self.assertEqual(m.replaced, (("title", "person-name"),))

    def test_redaction_on_id_or_collected_field_skips(self):
        s = mapping.map_project(project(12, "example-group/jane-example-tests"),
                                archived=False, names=[PERSON])
        self.assertEqual((s.reason, s.detail), (mapping.REDACTION, "field id, rule person-name"))
        s = mapping.map_project(project(13, "example-group/d", default_branch="jane-example"),
                                archived=False, names=[PERSON])
        self.assertEqual(s.detail, "field default_branch, rule person-name")
        self.assertNotIn("jane", s.text().lower())

    def test_personal_namespace_collected_by_choice(self):
        p = project(5, "example-user/sandbox", kind="user")
        m = mapping.map_project(p, archived=False, personal="collect")
        self.assertEqual((m.new_id, m.top_group), ("repo/example-user/sandbox", "example-user"))
        # Its name is then not a person name to refuse: it is in every ID and URL.
        names, left_out, _ = mapping.person_names(None, [p], HOST, personal="collect")
        self.assertEqual((names, left_out), (frozenset(), 2))   # its name and its path
        names, _, _ = mapping.person_names(None, [p], HOST)
        self.assertEqual(names, frozenset({"example-user"}))

    def test_person_names(self):
        names, left_out, not_persons = mapping.person_names(
            USERS, [project(1, "example-group/a"), project(2, "solo-user/x", kind="user")], HOST)
        self.assertIn(PERSON, names)
        self.assertIn("jexample", names)
        self.assertIn("solo-user", names)                  # personal namespace
        self.assertNotIn("project_9_bot", names)            # bot
        self.assertNotIn("example-group", names)            # organisation (top-level group)
        self.assertEqual((left_out, not_persons), (2, 0))   # its name and username
        names, _, _ = mapping.person_names([{"name": "Example", "username": "ex"}], [], HOST)
        self.assertNotIn("Example", names)                  # a label of the host

    def test_not_person_names_left_out(self):
        users = USERS + [{"id": 4, "name": "Example Packager", "username": "example_packager",
                          "bot": False}]
        projects = [project(30, "example-group/roles/example_packager")]
        deny = mapping.person_names(users, projects, HOST)
        self.assertIn("Example Packager", deny.names)
        s = mapping.map_project(project(30, "example-group/roles/example_packager"),
                                archived=False, names=deny.names)
        self.assertEqual((s.reason, s.detail), (mapping.REDACTION, "field id, rule person-name"))
        deny = mapping.person_names(users, projects, HOST, CONFIG.not_persons)
        self.assertEqual(deny.not_persons, 2)               # display name and username
        self.assertNotIn("Example Packager", deny.names)
        self.assertNotIn("example_packager", deny.names)
        self.assertIn(PERSON, deny.names)                    # real persons stay
        m = mapping.map_project(project(30, "example-group/roles/example_packager"),
                                archived=False, names=deny.names)
        self.assertIsInstance(m, mapping.Mapped)

    def test_in_group(self):
        pred = mapping.in_group(HOST, "Example-Group/Tools")
        ent = lambda r: type("E", (), {"data": {"resource": r}})
        self.assertTrue(pred(ent(f"https://{HOST}/example-group/tools/x")))
        self.assertTrue(pred(ent(f"https://{HOST}/example-group/tools/sub/x")))
        self.assertFalse(pred(ent(f"https://{HOST}/example-group/toolsx/x")))
        self.assertFalse(pred(ent("https://gitlab.other.example/example-group/tools/x")))


class CollectorTests(unittest.TestCase):
    def setUp(self):
        self.atlas = TempAtlas()
        self.addCleanup(self.atlas.cleanup)

    def collect(self, d, **kw):
        kw.setdefault("run_at", RUN_AT)
        kw.setdefault("config", CONFIG)
        return collect_projects(d, atlas_dir=self.atlas.root, host=HOST, **kw)

    def body(self, entity_id):
        return reader.read_text(self.atlas.read(entity_id)).body

    def entities(self):
        return {k: v for k, v in self.atlas.files().items() if k != "log.md"}

    def test_end_to_end(self):
        d = data(project(1, "example-group/tools/fleetboard", description="Fleet view."),
                 project(2, "example-group/old", description="Old."),
                 project(3, "jexample/sandbox", kind="user"),
                 project(4, "example-group/notes", description=f"Notes by {PERSON}."),
                 archived={2})
        rep, out, entry = self.collect(d)
        tr = rep.t("repo")
        self.assertEqual(sorted(tr.created), ["repo/example-group/notes", "repo/example-group/old",
                                              "repo/example-group/tools/fleetboard"])
        self.assertFalse(rep.has_errors())
        old = reader.read_text(self.atlas.read("repo/example-group/old")).data
        self.assertEqual((old["archived"], old["lifecycle"], old["status"]), (True, "legacy", "draft"))
        self.assertEqual(old["unconfirmed"], ["lifecycle", "kind"])
        self.assertEqual(old["sources"], [{"resource": "gl:example-group/old"},
                                          {"id": "owner", "resource": "user:2026-11-19",
                                           "title": "Default owning team of the example atlas"}])
        self.assertEqual(old["owner"], "example-platform-team")
        notes = reader.read_text(self.atlas.read("repo/example-group/notes")).data
        self.assertEqual(notes["unconfirmed"], ["description", "lifecycle", "kind"])
        self.assertEqual(notes["status"], "draft")
        body = self.body("repo/example-group/notes")
        self.assertIn("- `description`: the GitLab description was refused by redaction rule "
                      "person-name and replaced by a placeholder; write a description.", body)
        self.assertNotIn("- `owner`:", body)
        self.assertIn("- `lifecycle`: the project is archived in GitLab",
                      self.body("repo/example-group/old"))
        self.assertEqual(out.count(mapping.PERSONAL), 1)
        self.assertEqual(len(out.replaced), 1)
        # No person name or username anywhere: files, report, collector lines, log entry.
        printed = "\n".join([rep.summary(), describe(out, 3, 1.0), entry]
                            + list(self.atlas.files().values()))
        for s in ("Jane", "jexample"):
            self.assertNotIn(s, printed)
        self.assertIn("1 in personal namespaces", entry)

    def test_placeholder_description_bullet(self):
        self.collect(data(project(1, "example-group/bare")))
        d = reader.read_text(self.atlas.read("repo/example-group/bare"))
        self.assertEqual(d.data["description"],
                         "GitLab repository bare, with no description written yet.")
        self.assertIn("description", d.data["unconfirmed"])
        self.assertIn("- `description`: GitLab has no description for this project; the "
                      "placeholder sentence must be replaced by a description written by hand.",
                      d.body)
        self.assertNotIn("seeded by the gitlab collector", d.body)

    def test_excluded_project(self):
        rep, out, entry = self.collect(data(project(90, "example-group/jane"),
                                            project(1, "example-group/a")))
        tr = rep.t("repo")
        self.assertEqual(tr.created, ["repo/example-group/a"])
        self.assertFalse(rep.has_errors())
        self.assertEqual(out.count(mapping.EXCLUDED), 1)
        self.assertIn("not collected: 1 excluded", entry)
        self.assertIn("1 excluded (collect/gitlab/exclude.json)", describe(out))
        self.assertFalse(self.atlas.exists("repo/example-group/jane"))

    def test_excluded_project_with_existing_entity(self):
        # An entity written before the project was excluded: untouched, not "not seen".
        self.collect(data(project(90, "example-group/sandbox"), project(1, "example-group/a")),
                     config=config_mod.EMPTY)
        before = self.atlas.read("repo/example-group/sandbox")
        for d in (data(project(90, "example-group/sandbox"), project(1, "example-group/a")),
                  data(project(1, "example-group/a"))):
            rep, out, entry = self.collect(d, run_at=LATER)
            tr = rep.t("repo")
            self.assertEqual(tr.not_seen, [])
            self.assertFalse(rep.has_errors())
            self.assertEqual(self.atlas.read("repo/example-group/sandbox"), before)
            self.assertEqual(out.excluded_with_entity, [90])
            self.assertTrue(any(w.startswith("gitlab_id=90: excluded") for w in tr.warnings))
            self.assertNotIn("sandbox", "\n".join(tr.warnings) + describe(out))

    def test_kind_deduced_at_creation_only(self):
        rep, out, entry = self.collect(data(project(1, "example-infra/net/vpc"),
                                            project(2, "example-group/a")))
        d = reader.read_text(self.atlas.read("repo/example-infra/net/vpc"))
        self.assertEqual(d.data["kind"], "iac")
        self.assertEqual(d.data["unconfirmed"], ["description", "lifecycle", "kind"])
        self.assertEqual(d.data["status"], "draft")
        self.assertIn("- `kind`: deduced from the GitLab group `example-infra`", d.body)
        self.assertEqual(out.kind_deduced, 1)
        self.assertIn("kind deduced from the GitLab group for 1 new entities", entry)
        # Hand-edited afterwards: an update never rewrites it.
        path = self.atlas.root / "repo/example-infra/net/vpc.md"
        path.write_text(path.read_text(encoding="utf-8").replace("kind: iac", "kind: scripts"),
                        encoding="utf-8")
        rep, out, _ = self.collect(data(project(1, "example-infra/net/vpc")), run_at=LATER)
        self.assertEqual(reader.read_text(path.read_text(encoding="utf-8")).data["kind"], "scripts")
        self.assertEqual(out.kind_deduced, 0)

    def test_default_config_is_the_committed_files(self):
        with mock.patch.object(config_mod, "load", return_value=CONFIG) as load:
            rep, out, _ = collect_projects(data(project(90, "example-group/x")),
                                           atlas_dir=self.atlas.root, host=HOST, run_at=RUN_AT)
        load.assert_called_once()
        self.assertEqual(out.count(mapping.EXCLUDED), 1)

    def test_redaction_skip_is_a_reported_error(self):
        rep, out, entry = self.collect(data(project(5, "example-group/jane-example-tests"),
                                            project(6, "example-group/fine")))
        tr = rep.t("repo")
        self.assertEqual(tr.created, ["repo/example-group/fine"])
        self.assertEqual(tr.skipped, [("gitlab_id=5", "redaction: field id, rule person-name")])
        self.assertTrue(rep.has_errors())
        self.assertNotIn("jane", (rep.summary() + entry).lower())

    def test_skipped_project_with_entity_is_not_also_not_seen(self):
        # A project skipped on error (here its new path matches the person-name
        # deny list) is reported once, as skipped, never also as not seen.
        self.collect(data(project(5, "example-group/fine"), project(6, "example-group/other")))
        rep, out, entry = self.collect(data(project(5, "example-group/jane-example-tests"),
                                            project(6, "example-group/other")), run_at=LATER)
        tr = rep.t("repo")
        self.assertEqual(tr.skipped, [("gitlab_id=5", "redaction: field id, rule person-name")])
        self.assertEqual(tr.not_seen, [])
        self.assertIn("1 skipped", entry)
        self.assertNotIn("not found in the source", entry)
        self.assertNotIn("jane", (rep.summary() + entry).lower())
        self.assertTrue(self.atlas.exists("repo/example-group/fine"))

    def test_not_collected_project_with_entity_is_a_warning_not_not_seen(self):
        self.collect(data(project(7, "example-group/old-tool")))
        before = self.atlas.read("repo/example-group/old-tool")
        rep, out, _ = self.collect(
            data(project(7, "example-group/old-tool-deletion_scheduled-7")), run_at=LATER)
        tr = rep.t("repo")
        self.assertEqual(tr.not_seen, [])
        self.assertFalse(rep.has_errors())
        self.assertEqual(out.skipped_with_entity, [(7, mapping.PENDING_DELETION)])
        self.assertEqual(tr.warnings, ["gitlab_id=7: not collected (pending-deletion) but an "
                                       "entity exists; left untouched and not reported as not seen"])
        self.assertEqual(self.atlas.read("repo/example-group/old-tool"), before)
        # A project GitLab no longer returns at all is still not seen.
        rep, _, _ = self.collect(data(), run_at=LATER)
        self.assertEqual(rep.t("repo").not_seen, ["repo/example-group/old-tool"])

    def test_empty_repository(self):
        rep, out, _ = self.collect(data(project(7, "example-group/empty", default_branch=None)))
        self.assertEqual(rep.t("repo").created, [])
        self.assertEqual(out.count(mapping.EMPTY), 1)
        self.assertFalse(rep.has_errors())
        # An existing entity whose project became empty keeps its default_branch.
        self.collect(data(project(7, "example-group/empty")))
        rep, out, _ = self.collect(data(project(7, "example-group/empty", default_branch=None)),
                                   run_at=LATER)
        self.assertEqual(rep.t("repo").unchanged, ["repo/example-group/empty"])
        d = reader.read_text(self.atlas.read("repo/example-group/empty")).data
        self.assertEqual(d["default_branch"], "main")

    def test_moved_project_keeps_alias(self):
        self.collect(data(project(1, "example-group/tools/fleetboard")))
        rep, _, _ = self.collect(data(project(1, "example-group/platform/Fleet_Board")), run_at=LATER)
        new_id = "repo/example-group/platform/fleet-board"
        self.assertEqual(rep.t("repo").moved, [("repo/example-group/tools/fleetboard", new_id)])
        self.assertFalse(self.atlas.exists("repo/example-group/tools/fleetboard"))
        d = reader.read_text(self.atlas.read(new_id)).data
        self.assertEqual(d["aliases"], ["repo/example-group/tools/fleetboard"])
        self.assertEqual(d["resource"], f"https://{HOST}/example-group/platform/Fleet_Board")
        self.assertEqual(d["title"], "fleetboard")  # initial field: not rewritten on update

    def test_configured_groups_and_users(self):
        d = data(project(1, "example-group/a"), project(2, "example-user/x", kind="user"),
                 users=None)
        scope = ("example-group", "example-user")
        rep, out, entry = self.collect(d, personal="collect", namespaces=scope)
        self.assertEqual(sorted(rep.t("repo").created),
                         ["repo/example-group/a", "repo/example-user/x"])
        self.assertEqual(out.count(mapping.PERSONAL), 0)
        self.assertIn("the groups and users of atlas.json", entry)
        self.assertIn("users not listed", describe(out))
        # An entity outside the configured namespaces is not this run's to report.
        self.collect(data(project(3, "other-group/b")), run_at=LATER)
        rep, _, _ = self.collect(data(project(1, "example-group/a"), users=None),
                                 personal="collect", namespaces=scope, run_at=LATER)
        self.assertEqual(rep.t("repo").not_seen, ["repo/example-user/x"])

    def test_group_scope(self):
        self.collect(data(project(1, "example-group/a"), project(2, "other-group/b")))
        rep, _, entry = self.collect(data(project(1, "example-group/a")), group="example-group",
                                     run_at=LATER)
        self.assertEqual(rep.t("repo").not_seen, [])
        self.assertIn("scope: repo/example-group/", entry)
        rep, _, _ = self.collect(data(project(1, "example-group/a")), run_at=LATER)
        self.assertEqual(rep.t("repo").not_seen, ["repo/other-group/b"])

    def test_collision_reported(self):
        rep, _, _ = self.collect(data(project(1, "example-group/x_y"), project(2, "example-group/x.y")))
        self.assertEqual(len(rep.t("repo").collisions), 2)
        self.assertTrue(rep.has_errors())
        self.assertEqual(self.entities(), {})

    def test_idempotent(self):
        d = data(project(1, "example-group/a", description="A."), project(2, "example-group/b"),
                 archived={2})
        self.collect(d)
        first = self.entities()
        rep, _, _ = self.collect(d)
        self.assertEqual(self.entities(), first)
        self.assertEqual(rep.t("repo").modified, 0)

    def test_dry_run_writes_nothing(self):
        before = self.atlas.files()
        rep, _, _ = self.collect(data(project(1, "example-group/a")), dry_run=True)
        self.assertEqual(rep.t("repo").created, ["repo/example-group/a"])
        self.assertEqual(self.atlas.files(), before)


class ConfigTests(unittest.TestCase):
    """collect/gitlab/config.py: the three data files, validated at load."""
    GOOD = {
        config_mod.EXCLUDE: {"$comment": "x", "projects": [{"gitlab_id": 90, "reason": "Fictional."}]},
        config_mod.NOT_PERSONS: {"names": [{"name": "example-packager", "reason": "Tool account."}]},
        config_mod.KIND_BY_GROUP: {"groups": {"example-infra": "iac", "example-infra/charts": "chart"}},
    }

    def write(self, **over):
        d = Path(self.tmp.name)
        for name, content in self.GOOD.items():
            content = over.get(name, content)
            text = content if isinstance(content, str) else json.dumps(content)
            (d / name).write_text(text, encoding="utf-8")
        return d

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_committed_files_load(self):
        c = config_mod.load()
        self.assertIsInstance(c, config_mod.Config)
        self.assertTrue(c.excluded)
        kinds = set(config_mod.schema.type_info("repo").enum("kind"))
        self.assertTrue(set(c.kind_by_group.values()) <= kinds - {"unknown"})

    def test_good_files(self):
        c = config_mod.load(self.write())
        self.assertEqual(c, CONFIG._replace(excluded={90: "Fictional."}))
        self.assertEqual(c.kind_for("Example-Infra/Charts/api"), ("example-infra/charts", "chart"))
        self.assertIsNone(c.kind_for("example-group/a"))

    def assertRefused(self, name, content, fragment):
        with self.assertRaises(config_mod.ConfigError) as cm:
            config_mod.load(self.write(**{name: content}))
        self.assertIn(name, str(cm.exception))
        self.assertIn(fragment, str(cm.exception))

    def test_exclude_shape(self):
        E = config_mod.EXCLUDE
        self.assertRefused(E, "[]", "top level must be an object")
        self.assertRefused(E, "{", "not valid JSON")
        self.assertRefused(E, {"projects": {}}, "projects must be a list")
        self.assertRefused(E, {"projects": [], "extra": 1}, "unknown ['extra']")
        self.assertRefused(E, {"projects": [{"gitlab_id": 1}]}, "missing ['reason']")
        self.assertRefused(E, {"projects": [{"gitlab_id": True, "reason": "r"}]}, "positive integer")
        self.assertRefused(E, {"projects": [{"gitlab_id": "35", "reason": "r"}]}, "positive integer")
        self.assertRefused(E, {"projects": [{"gitlab_id": 1, "reason": "r"},
                                            {"gitlab_id": 1, "reason": "s"}]}, "listed twice")
        self.assertRefused(E, {"projects": [{"gitlab_id": 1, "reason": "a\nb"}]}, "one non-empty line")
        self.assertRefused(E, {"projects": [{"gitlab_id": 1, "reason": " "}]}, "one non-empty line")
        self.assertRefused(E, {"projects": [{"gitlab_id": 1, "reason": "ask jane@example.com"}]},
                           "redaction rule")
        self.assertRefused(E, '{"projects": [], "projects": []}', "duplicate key")

    def test_not_persons_shape(self):
        N = config_mod.NOT_PERSONS
        self.assertRefused(N, {"names": [{"name": "Example_Packager", "reason": "r"}]}, "lowercase")
        self.assertRefused(N, {"names": [{"name": "a--b", "reason": "r"}]}, "lowercase")
        self.assertRefused(N, {"names": [{"name": "a", "reason": "r"}, {"name": "a", "reason": "r"}]},
                           "listed twice")
        self.assertRefused(N, {"names": [{"name": "a", "reason": "r", "x": 1}]}, "unknown ['x']")
        self.assertRefused(N, {"names": "a"}, "names must be a list")

    def test_kind_by_group_shape(self):
        K = config_mod.KIND_BY_GROUP
        self.assertRefused(K, {"groups": {"example-infra": "infrastructure"}}, "repo kind values")
        self.assertRefused(K, {"groups": {"example-infra": "unknown"}}, "repo kind values")
        self.assertRefused(K, {"groups": {"Example-Infra": "iac"}}, "lowercase group path")
        self.assertRefused(K, {"groups": {"example-infra/": "iac"}}, "lowercase group path")
        self.assertRefused(K, {"groups": ["iac"]}, "groups must be an object")
        self.assertRefused(K, '{"groups": {"a": "iac", "a": "chart"}}', "duplicate key")

    def test_cli_stops_on_bad_config(self):
        from okf_atlas.collect.gitlab import collector
        with mock.patch.object(config_mod, "load", side_effect=config_mod.ConfigError("exclude.json: bad")), \
                mock.patch.object(api, "fetch") as fetch, \
                mock.patch("sys.stderr"):
            atlas = TempAtlas()
            self.addCleanup(atlas.cleanup)
            (atlas.root / "index.md").write_text("---\nokf_version: \"0.2\"\n---\n", encoding="utf-8")
            self.assertEqual(collector.main(["--atlas", str(atlas.root), "--dry-run"]), 2)
        fetch.assert_not_called()


class ApiTests(unittest.TestCase):
    def test_only_allowed_get_endpoints(self):
        gl = api.GitLab(HOST)
        for ep in ("projects/1", "projects?x=1;rm", "user", "groups/a/members?page=1"):
            with self.assertRaises(api.GitLabError):
                gl.get(ep)
        self.assertEqual(gl.requests, 0)

    def test_get_command_and_pagination(self):
        pages = {1: "[{\"id\": 1}, {\"id\": 2}]", 2: "[{\"id\": 3}]"}
        calls = []

        def fake_run(cmd, **kw):
            calls.append((cmd, kw["env"].get("GITLAB_HOST")))
            page = int(re.search(r"[?&]page=([0-9]+)", cmd[-1]).group(1))
            return mock.Mock(returncode=0, stdout=pages[page], stderr="")

        gl = api.GitLab(HOST)
        with mock.patch.object(api, "PER_PAGE", 2), mock.patch.object(api.subprocess, "run", fake_run):
            rows = gl.get_all(api.project_endpoint("example-group/sub"), {"simple": "true"})
        self.assertEqual([r["id"] for r in rows], [1, 2, 3])
        self.assertEqual(gl.requests, 2)
        for cmd, host in calls:
            self.assertEqual(cmd[:4], ["glab", "api", "--method", "GET"])
            self.assertEqual(len(cmd), 5)
            self.assertEqual(host, HOST)
        self.assertTrue(calls[0][0][4].startswith("groups/example-group%2Fsub/projects?simple=true"))

    def test_fetch_reads_only_the_configured_groups_and_users(self):
        calls = []

        def fake_get_all(endpoint, params):
            calls.append((endpoint, params.get("archived")))
            if params.get("archived"):
                return [{"id": 2}] if endpoint.startswith("groups/") else []
            return [{"id": 1}, {"id": 2}] if endpoint.startswith("groups/") else [{"id": 2}, {"id": 3}]

        gl = api.GitLab(HOST)
        with mock.patch.object(gl, "get_all", fake_get_all):
            d = api.fetch(gl, None, ("example-group/sub",), ("example-user",))
        self.assertEqual([p["id"] for p in d["projects"]], [1, 2, 3])
        self.assertEqual(d["archived_ids"], {2})
        self.assertIsNone(d["users"])       # the users of a shared host are never listed
        self.assertEqual([c[0] for c in calls],
                         ["groups/example-group%2Fsub/projects"] * 2 + ["users/example-user/projects"] * 2)
        for ep in ("users/example-user/projects?simple=true", "users?page=1"):
            self.assertTrue(api._ALLOWED.match(ep))
        self.assertFalse(api._ALLOWED.match("users/example-user/keys?page=1"))

    def test_fetch_of_one_group_lists_the_host_users_only_without_a_configured_scope(self):
        group = "groups/example-group/projects"
        for groups, users, expected in (((), (), [group, group, "users"]),
                                        (("example-group",), (), [group, group]),
                                        ((), ("example-user",), [group, group])):
            with self.subTest(groups=groups, users=users):
                calls = []

                def fake_get_all(endpoint, params):
                    calls.append(endpoint)
                    return [{"id": 1}]

                gl = api.GitLab(HOST)
                with mock.patch.object(gl, "get_all", fake_get_all):
                    d = api.fetch(gl, "example-group", groups, users)
                self.assertEqual(calls, expected)
                self.assertEqual([p["id"] for p in d["projects"]], [1])
                self.assertEqual(d["users"], [{"id": 1}] if "users" in expected else None)

    def test_failure_is_raised_without_body(self):
        def fake_run(cmd, **kw):
            return mock.Mock(returncode=1, stdout="{\"secret\": 1}", stderr="HTTP 401 Unauthorized\nmore")

        gl = api.GitLab(HOST)
        with mock.patch.object(api.subprocess, "run", fake_run):
            with self.assertRaises(api.GitLabError) as cm:
                gl.get("users?page=1")
        self.assertIn("401", str(cm.exception))
        self.assertNotIn("secret", str(cm.exception))
        self.assertEqual(gl.requests, 1)  # 401 is not retried


if __name__ == "__main__":
    unittest.main()
