"""Tests for ci/build_index.py (ADR 0009 §1; index/README.md).

Works on a copy of the fictional bundle of ci/tests/fixtures/validate/valid.
Secret-shaped strings needed by negative tests are assembled at run time."""
import contextlib
import io
import json
import shutil
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

CI = Path(__file__).resolve().parent.parent
REPO = Path(__file__).resolve().parents[1] / "fixtures" / "example-atlas"   # the fictional test atlas
from okf_atlas.ci import build_exports  # noqa: E402
from okf_atlas.ci import build_index as B  # noqa: E402
from okf_atlas.ci.lib import bundle  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "validate" / "valid" / "atlas"
SCHEMAS = REPO / "schemas"

REPO_ENTITY = """---
type: repo
title: {title}
description: {description}
resource: "https://gitlab.example.com/{path}"
status: draft
lifecycle: unknown
owner: unknown
forge: gitlab
forge_id: {gitlab_id}
kind: unknown
default_branch: main
archived: true
unconfirmed:
  - lifecycle
  - owner
  - kind
verified:
  - by: "process:collect-gitlab"
    at: 2026-11-13T10:00:00+01:00
sources:
  - resource: "gl:{path}"
stale_after: 2027-05-12T10:00:00+01:00
---
"""


class Workspace:
    def __init__(self, tmp):
        self.root = Path(tmp)
        self.atlas = self.root / "atlas"
        self.index = self.root / "index"
        shutil.copytree(FIXTURE, self.atlas)
        self.index.mkdir()
        (self.index / "README.md").write_text("# index/\n", encoding="utf-8")

    def run(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = B.main(["--atlas", str(self.atlas), "--index", str(self.index),
                         "--schemas", str(SCHEMAS), *extra])
        return rc, out.getvalue(), err.getvalue()

    def add(self, rel, text):
        p = self.atlas / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def add_repo(self, path, gitlab_id, title="nested-tool",
                 description="Fictional nested repository."):
        self.add(f"repo/{path}.md", REPO_ENTITY.format(path=path, gitlab_id=gitlab_id,
                                                       title=title, description=description))

    def snapshot(self):
        return {rel: p.read_bytes() for rel, p in bundle.tree_files(self.root)}

    def text(self, rel):
        return (self.root / rel).read_text(encoding="utf-8")

    def jsonl(self, name):
        return [json.loads(x) for x in self.text(f"index/{name}").splitlines()]


class BuildIndexTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.ws = Workspace(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def build(self):
        rc, out, err = self.ws.run()
        self.assertEqual(rc, 0, err)
        return out

    # -- formats --------------------------------------------------------------

    def test_root_index(self):
        self.build()
        text = self.ws.text("atlas/index.md")
        self.assertTrue(text.startswith('---\nokf_version: "0.2"\n---\n# Atlas\n'))
        self.assertIn(B.MARKER, text)
        self.assertIn("* [tool](/tool/index.md) - 2 entities: an internal or third-party "
                      "tool\n", text)
        self.assertIn("* [repo](/repo/index.md) - 1 entity: a repository on a forge (GitLab, GitHub)", text)
        self.assertIn("* [Update log](/log.md) - ", text)
        self.assertTrue(text.endswith("\n") and not text.endswith("\n\n"))

    def test_type_index_lines(self):
        self.build()
        text = self.ws.text("atlas/tool/index.md")
        self.assertTrue(text.startswith("# tool\n\n" + B.MARKER))
        self.assertIn("\n* [Example Tracker](/tool/example-tracker.md) - Fictional issue "
                      "tracker that the example teams run on their own servers. (category: "
                      "development-collaboration, lifecycle: active, status: stable)\n", text)
        dep = self.ws.text("atlas/deployment/index.md")
        self.assertIn("(environment: prod, runtime: ecs-fargate, lifecycle: active, "
                      "status: stable)", dep)

    def test_index_md_uses_publishable_fields_only(self):
        self.build()
        texts = [p.read_text(encoding="utf-8") for _, p in bundle.tree_files(self.ws.atlas)
                 if p.name == "index.md"]
        joined = "\n".join(texts)
        for private in ("123456789012", "example-cluster", "criticality", "medium",
                        "example-api-db-credentials", "owner"):
            self.assertNotIn(private, joined)
        self.assertNotIn("criticality", self.ws.text("atlas/product/index.md"))

    def test_nested_repo_sections_and_unknown_left_out(self):
        self.ws.add_repo("example-group/tools/deep/nested-tool", 202)
        self.build()
        text = self.ws.text("atlas/repo/index.md")
        self.assertIn("2 entities in 1 top-level group", text)
        self.assertIn("\n## example-group/apps\n\n* [example-api](/repo/example-group/apps/"
                      "example-api.md)", text)
        self.assertIn("\n## example-group/tools/deep\n\n* [nested-tool](/repo/example-group/"
                      "tools/deep/nested-tool.md) - Fictional nested repository. "
                      "(status: draft, archived: true)\n", text)
        self.assertLess(text.index("## example-group/apps"),
                        text.index("## example-group/tools/deep"))
        self.assertNotIn("unknown", text.split("\n## ", 1)[1])
        self.assertFalse((self.ws.atlas / "repo" / "example-group" / "index.md").exists())

    def test_link_text_is_escaped(self):
        self.ws.add_repo("example-group/tools/odd", 203, title='"odd [beta]"')
        self.build()
        self.assertIn("* [odd \\[beta\\]](/repo/example-group/tools/odd.md)",
                      self.ws.text("atlas/repo/index.md"))

    def test_catalog(self):
        self.build()
        rows = self.ws.jsonl("catalog.jsonl")
        ids = [r["id"] for r in rows]
        self.assertEqual(ids, sorted(ids))
        self.assertEqual(len(rows), 11)
        line = self.ws.text("index/catalog.jsonl").splitlines()[0]
        self.assertTrue(line.startswith('{"id":"alert/example-api-errors","type":"alert",'
                                        '"relations":[{"field":"watches","target":'
                                        '"deployment/example-api-prod"}],"fields":{'))
        api = rows[ids.index("service/example-api")]
        self.assertEqual(api["type"], "service")
        self.assertEqual(api["relations"], [
            {"field": "depends_on", "target": "tool/example-tracker"},
            {"field": "product", "target": "product/example-suite"},
        ])
        self.assertEqual(list(api["fields"]), sorted(api["fields"]))
        self.assertEqual(api["fields"]["verified"][0],
                         {"at": "2026-11-13T10:00:00+01:00", "by": "human:on-call"})
        self.assertEqual(rows[ids.index("cloud-account/example-prod")]["relations"], [])

    def test_names(self):
        self.build()
        names = json.loads(self.ws.text("index/names.json"))
        self.assertEqual(list(names), sorted(names))
        self.assertTrue(all(isinstance(v, list) and v == sorted(v) for v in names.values()))
        # duplicate name: the slug of the repo and of the service, and the service title
        self.assertEqual(names["example-api"],
                         ["repo/example-group/apps/example-api", "service/example-api"])
        # aliases map to the entity that carries them
        self.assertEqual(names["tool/example-wiki"], ["tool/example-old-wiki"])
        self.assertEqual(names["exl-001"], ["service/example-link"])
        # title, slug and full ID
        self.assertEqual(names["example-lab-link"], ["service/example-link"])
        self.assertEqual(names["example-link"], ["service/example-link"])
        self.assertEqual(names["service/example-link"], ["service/example-link"])
        self.assertEqual(names["example-api-error-rate"], ["alert/example-api-errors"])
        # a repository is also found by its GitLab path
        self.assertEqual(names["example-group/apps/example-api"],
                         ["repo/example-group/apps/example-api"])

    def test_normalise_name(self):
        n = B.normalise_name
        self.assertEqual(n("FleetBoard"), "fleetboard")
        self.assertEqual(n("Sky Dash"), "sky-dash")
        self.assertEqual(n("  Sky__Dash.v2 "), "sky-dash-v2")
        self.assertEqual(n("Example API (v2)"), "example-api-v2")
        self.assertEqual(n("repo/Example_Group/My.Project"), "repo/example-group/my-project")
        self.assertEqual(n("a - / - b"), "a/b")
        self.assertEqual(n("EXL-001"), "exl-001")
        self.assertEqual(n("ＦｌｅｅｔＢｏａｒｄ"), "fleetboard")  # NFKC
        self.assertEqual(n("--"), "")

    def test_relations(self):
        self.build()
        rows = self.ws.jsonl("relations.jsonl")
        keys = [(r["target"], r["field"], r["source"]) for r in rows]
        self.assertEqual(keys, sorted(set(keys)))
        self.assertIn({"target": "service/example-api", "field": "of",
                       "source": "deployment/example-api-prod"}, rows)
        self.assertIn({"target": "deployment/example-api-prod", "field": "watches",
                       "source": "alert/example-api-errors"}, rows)
        self.assertIn({"target": "product/example-suite", "field": "product",
                       "source": "service/example-link"}, rows)
        self.assertIn({"target": "service/example-api", "field": "part_of",
                       "source": "repo/example-group/apps/example-api"}, rows)
        self.assertEqual(list(rows[0]), ["target", "field", "source"])

    def test_part_of_list_gives_one_relation_per_target(self):
        """repo.part_of is a list (ADR 0003 amendment of 2026-11-14): one row per target."""
        rel = self.ws.atlas / "repo/example-group/apps/example-api.md"
        text = rel.read_text(encoding="utf-8")
        old = "part_of:\n  - service/example-api\n"
        self.assertIn(old, text)
        rel.write_text(text.replace(old, old + "  - product/example-suite\n"), encoding="utf-8")
        self.build()
        src = "repo/example-group/apps/example-api"
        rows = [r for r in self.ws.jsonl("relations.jsonl") if r["source"] == src]
        self.assertEqual(rows, [
            {"target": "product/example-suite", "field": "part_of", "source": src},
            {"target": "service/example-api", "field": "part_of", "source": src}])
        cat = {r["id"]: r for r in self.ws.jsonl("catalog.jsonl")}
        self.assertEqual(cat[src]["relations"], [
            {"field": "part_of", "target": "product/example-suite"},
            {"field": "part_of", "target": "service/example-api"}])

    def test_empty_bundle(self):
        for d in list(self.ws.atlas.iterdir()):
            if d.is_dir():
                shutil.rmtree(d)
        self.build()
        self.assertEqual(self.ws.text("index/catalog.jsonl"), "")
        self.assertEqual(self.ws.text("index/relations.jsonl"), "")
        self.assertEqual(self.ws.text("index/names.json"), "{}\n")
        self.assertIn("# Entity types\n\nNo entity yet.\n", self.ws.text("atlas/index.md"))

    # -- determinism and writing ----------------------------------------------

    def test_deterministic(self):
        self.build()
        first = self.ws.snapshot()
        with tempfile.TemporaryDirectory() as other:
            ws2 = Workspace(other)
            self.assertEqual(ws2.run()[0], 0)
            self.assertEqual(ws2.snapshot(), first)
        out = self.build()
        self.assertIn("0 written, 0 removed", out)
        self.assertEqual(self.ws.snapshot(), first)
        for data in first.values():
            self.assertNotIn(str(self.ws.root).encode(), data)

    def test_readme_kept(self):
        self.build()
        self.assertEqual(self.ws.text("index/README.md"), "# index/\n")

    def test_index_dir_created(self):
        shutil.rmtree(self.ws.index)
        self.build()
        self.assertTrue((self.ws.index / "names.json").is_file())

    def test_stale_type_index_removed(self):
        self.build()
        for p in (self.ws.atlas / "tool").glob("*.md"):
            if p.name != "index.md":
                p.unlink()
        for rel in ("deployment/example-tracker-lab.md",):
            (self.ws.atlas / rel).unlink()
        self.ws.run()  # the remaining links are not the index's business
        self.assertFalse((self.ws.atlas / "tool" / "index.md").exists())
        self.assertNotIn("/tool/index.md", self.ws.text("atlas/index.md"))
        self.assertTrue((self.ws.atlas / "deployment" / "index.md").exists())
        self.assertEqual(self.ws.run("--check")[0], 0)

    def test_hand_written_index_md_stops_the_build(self):
        self.build()
        before = self.ws.snapshot()
        self.ws.add("repo/example-group/index.md", "# hand-written\n")
        self.ws.add_repo("example-group/apps/other", 204)
        rc, _, err = self.ws.run()
        self.assertEqual(rc, 2)
        self.assertIn("repo/example-group/index.md: index.md not generated", err)
        after = self.ws.snapshot()
        del after["atlas/repo/example-group/index.md"]
        del after["atlas/repo/example-group/apps/other.md"]
        self.assertEqual(after, before)

    # -- --check --------------------------------------------------------------

    def test_check_fresh(self):
        self.build()
        rc, out, _ = self.ws.run("--check")
        self.assertEqual(rc, 0)
        self.assertIn("up to date", out)

    def test_check_missing_extra_different(self):
        self.build()
        before = self.ws.snapshot()
        (self.ws.index / "names.json").unlink()
        self.ws.add("hosting-site/sub/index.md", f"# x\n\n{B.MARKER}\n")
        p = self.ws.atlas / "tool" / "index.md"
        p.write_text(p.read_text(encoding="utf-8") + "* hand edit\n", encoding="utf-8")
        rc, out, err = self.ws.run("--check")
        self.assertEqual(rc, 1)
        self.assertIn("atlas index", err)
        lines = [x.strip() for x in err.splitlines()[1:]]
        root = self.ws.root.as_posix()
        self.assertEqual(lines, sorted([f"{root}/atlas/hosting-site/sub/index.md: extra",
                                        f"{root}/atlas/tool/index.md: different",
                                        f"{root}/index/names.json: missing"]))
        # --check wrote nothing
        snap = self.ws.snapshot()
        self.assertNotIn("index/names.json", snap)
        self.assertNotEqual(snap["atlas/tool/index.md"], before["atlas/tool/index.md"])
        # a write repairs everything, including the generated stray index.md
        self.build()
        self.assertEqual(self.ws.snapshot(), before)

    def test_check_before_any_build(self):
        rc, _, err = self.ws.run("--check")
        self.assertEqual(rc, 1)
        self.assertIn("atlas/index.md: different", err)
        self.assertIn("atlas/repo/index.md: missing", err)
        self.assertIn("index/catalog.jsonl: missing", err)

    # -- refusals -------------------------------------------------------------

    def test_unparsable_entity_writes_nothing(self):
        before = self.ws.snapshot()
        self.ws.add("tool/broken.md", "---\ntype: tool\ntitle: [a, b]\n---\n")
        rc, out, err = self.ws.run()
        self.assertEqual(rc, 2)
        self.assertIn("tool/broken.md:3: flow list not allowed", err)
        self.assertIn("nothing written", err)
        after = self.ws.snapshot()
        del after["atlas/tool/broken.md"]
        self.assertEqual(after, before)
        self.assertEqual(self.ws.run("--check")[0], 2)

    def test_parser_message_values_redacted(self):
        self.ws.add("tool/broken.md", "---\ntype: tool\ntitle: Yes\n---\n")
        self.ws.add("tool/broken2.md", "---\ntype: tool\ntitle: 0x1234abcd\n---\n")
        rc, _, err = self.ws.run()
        self.assertEqual(rc, 2)
        self.assertNotIn("0x1234abcd", err)
        self.assertIn("tool/broken2.md:3:", err)

    def test_entity_outside_type_folder(self):
        self.ws.add("misc/thing.md", "---\ntype: tool\n---\n")
        rc, _, err = self.ws.run()
        self.assertEqual(rc, 2)
        self.assertIn("misc/thing.md: not in a type folder", err)

    def test_generated_content_scanned(self):
        before = self.ws.snapshot()
        mail = "jane.doe" + "@" + "corp-mail" + ".io"
        p = self.ws.atlas / "tool" / "example-tracker.md"
        text = p.read_text(encoding="utf-8").replace(
            "description: Fictional issue tracker that the example teams run on their own "
            "servers.",
            f"description: Fictional tracker run by {mail}  # scan:allow personal-email")
        p.write_text(text, encoding="utf-8")
        rc, _, err = self.ws.run()
        self.assertEqual(rc, 2)
        self.assertIn("personal-email", err)
        self.assertNotIn(mail, err)
        after = self.ws.snapshot()
        self.assertEqual(set(after), set(before))

    def test_usage_errors(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = B.main(["--atlas", str(self.ws.root / "nope"), "--index", str(self.ws.index)])
            self.assertEqual(B.main(["--bogus"]), 2)
        self.assertEqual(rc, 2)
        self.assertIn("nope: not a directory", err.getvalue())

    # -- consumers of the bundle ----------------------------------------------

    def test_generated_index_md_is_not_an_entity(self):
        self.ws.add_repo("example-group/tools/deep/nested-tool", 202)
        self.build()
        ids = [e.id for e in bundle.entity_files(self.ws.atlas)]
        self.assertFalse([i for i in ids if i.endswith("index") or i.endswith("log")])
        self.assertEqual(len(ids), 12)

    def test_exports_after_build(self):
        self.build()
        out = self.ws.root / "exports"
        written = build_exports.build("2026.11.13.1", self.ws.atlas, SCHEMAS, self.ws.index, out,
                                      atlas_name="example-atlas")

        def members(path):
            with tarfile.open(path, "r:gz") as tar:
                return {m.name for m in tar.getmembers()}
        private, public = members(written["private"]), members(written["public"])
        for name in ("atlas/index.md", "atlas/repo/index.md", "index/catalog.jsonl",
                     "index/names.json", "index/relations.jsonl"):
            self.assertIn(name, private)
        self.assertFalse([m for m in public if m.startswith(("atlas/", "index/"))])
        with tarfile.open(written["private"], "r:gz") as tar:
            cat = json.loads(tar.extractfile("catalogue.json").read())
        self.assertEqual(len(cat["entities"]), 11)


if __name__ == "__main__":
    unittest.main()
