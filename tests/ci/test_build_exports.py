"""Tests for ci/build_exports.py (ADR 0005, ADR 0006; schemas/export-format.md).

The fixture bundle in ci/tests/fixtures/bundle is fictional (example.com,
documentation IP ranges, account 123456789012). Secret-shaped strings needed
by negative tests are assembled at run time from fragments."""
import contextlib
import hashlib
import io
import json
import re
import shutil
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

from okf_atlas.ci.lib.schema_home import BASE_DIR as BASE  # noqa: E402  the engine's base schemas
CI = Path(__file__).resolve().parent.parent
REPO = Path(__file__).resolve().parents[1] / "fixtures" / "example-atlas"   # the fictional test atlas
from okf_atlas.ci import build_exports as B  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "bundle"
SCHEMAS = REPO / "schemas"
VERSION = "2026.11.13.1"
TYPES = ["alert", "cloud-account", "deployment", "hosting-site", "product", "repo",
         "service", "tool"]


def read_tar(path):
    with tarfile.open(path, "r:gz") as tar:
        return {m.name: tar.extractfile(m).read() for m in tar.getmembers()}


def records(members, etype):
    return {r["id"]: r for r in json.loads(members[f"entities/{etype}.json"])["entities"]}


class Workspace:
    """A writable copy of the fixture bundle and an output directory."""

    def __init__(self, tmp):
        self.root = Path(tmp)
        shutil.copytree(FIXTURE, self.root / "bundle")
        self.atlas = self.root / "bundle" / "atlas"
        self.index = self.root / "bundle" / "index"
        self.out = self.root / "out"

    def edit(self, rel, old, new):
        p = self.atlas / rel
        text = p.read_text(encoding="utf-8")
        assert old in text, (rel, old)
        p.write_text(text.replace(old, new, 1), encoding="utf-8")

    def build(self, version=VERSION, **kw):
        kw.setdefault("atlas_name", "example-atlas")
        return B.build(version, self.atlas, SCHEMAS, self.index, self.out, **kw)

    def archives(self, version=VERSION):
        return (read_tar(self.out / "private" / version / "atlas-private.tar.gz"),
                read_tar(self.out / "public" / version / "atlas-public.tar.gz"))


class FixtureExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.ws = Workspace(cls._tmp.name)
        cls.ws.build()
        cls.private, cls.public = cls.ws.archives()

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_archive_layout(self):
        entity_files = {f"entities/{t}.json" for t in TYPES}
        self.assertEqual(set(self.public), entity_files | {"manifest.json", "catalogue.json"})
        self.assertTrue(entity_files | {"manifest.json", "catalogue.json",
                                        "atlas/index.md", "atlas/log.md", "index/README.md",
                                        "atlas/repo/example-group/tools/fleetboard.md"}
                        <= set(self.private))
        for n in self.private:
            self.assertTrue(n in ("manifest.json", "catalogue.json")
                            or n.startswith(("atlas/", "index/", "entities/")), n)

    def test_manifest_and_latest(self):
        for name, members in (("private", self.private), ("public", self.public)):
            m = json.loads(members["manifest.json"])
            self.assertEqual(m["format"], "okf-atlas-export")
            self.assertEqual(m["atlas"], "example-atlas")
            self.assertEqual(m["format_version"], B.FORMAT_VERSION)
            self.assertEqual((m["export"], m["version"]), (name, VERSION))
            self.assertEqual(m["built_at"], "2026-11-13T00:00:00Z")
            self.assertEqual(m["okf_version"], "0.2")
            self.assertRegex(m["schemas_digest"], r"^sha256:[0-9a-f]{64}$")
            self.assertEqual(m["content_hash"]["covers_body"], name == "private")
            self.assertEqual(m["counts"]["total"], 7)
            self.assertEqual((m["counts"]["tool"], m["counts"]["service"],
                              m["counts"]["alert"]), (2, 2, 0))
            latest = json.loads((self.ws.out / name / "latest.json").read_text())
            archive = self.ws.out / name / VERSION / f"atlas-{name}.tar.gz"
            self.assertEqual(latest["version"], VERSION)
            self.assertEqual(latest["archive"], f"{VERSION}/atlas-{name}.tar.gz")
            self.assertEqual(latest["archive_sha256"],
                             hashlib.sha256(archive.read_bytes()).hexdigest())
            self.assertEqual(latest["archive_size"], archive.stat().st_size)
            self.assertEqual(latest["counts"], m["counts"])

    def test_per_version_descriptor(self):
        for name in ("private", "public"):
            desc = self.ws.out / name / VERSION / "export.json"
            latest = self.ws.out / name / "latest.json"
            # latest.json is a copy of the newest version's descriptor, byte for byte
            self.assertEqual(desc.read_bytes(), latest.read_bytes())
            d = json.loads(desc.read_text())
            archive = self.ws.out / name / d["archive"]
            self.assertEqual(archive, self.ws.out / name / VERSION / f"atlas-{name}.tar.gz")
            self.assertEqual(d["archive_sha256"], hashlib.sha256(archive.read_bytes()).hexdigest())
            self.assertEqual((d["format"], d["format_version"], d["export"], d["version"]),
                             ("okf-atlas-export", "2.0", name, VERSION))
            self.assertEqual(d["atlas"], "example-atlas")
        self.assertEqual(sorted(p.relative_to(self.ws.out).as_posix()
                                for p in self.ws.out.rglob("*") if p.is_file()),
                         [f"private/{VERSION}/atlas-private.tar.gz", f"private/{VERSION}/export.json",
                          "private/latest.json",
                          f"public/{VERSION}/atlas-public.tar.gz", f"public/{VERSION}/export.json",
                          "public/latest.json"])

    def test_older_version_keeps_its_descriptor(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Workspace(tmp)
            ws.build(version="2026.11.13.1")
            old = (ws.out / "public" / "2026.11.13.1" / "export.json").read_bytes()
            ws.build(version="2026.11.14.2")
            self.assertEqual((ws.out / "public" / "2026.11.13.1" / "export.json").read_bytes(), old)
            latest = json.loads((ws.out / "public" / "latest.json").read_text())
            self.assertEqual(latest["version"], "2026.11.14.2")
            self.assertEqual(json.loads(old)["version"], "2026.11.13.1")

    def test_archive_members_are_normalised(self):
        with tarfile.open(self.ws.out / "public" / VERSION / "atlas-public.tar.gz") as tar:
            ms = tar.getmembers()
        self.assertEqual([m.name for m in ms], sorted(m.name for m in ms))
        for m in ms:
            self.assertTrue(m.isfile())
            self.assertEqual((m.mtime, m.uid, m.gid, m.uname, m.gname, m.mode),
                             (0, 0, 0, "", "", 0o644))

    def test_public_keeps_publishable_fields_only(self):
        dep = records(self.public, "deployment")["deployment/example-tracker-prod"]
        self.assertEqual(set(dep["fields"]), {
            "type", "title", "description", "status", "lifecycle", "owner", "of",
            "environment", "runtime", "account", "region", "url", "unconfirmed", "stale_after",
            "verified_at"})
        self.assertEqual(dep["fields"]["url"], "https://tracker.example.com")
        acct = records(self.public, "cloud-account")["cloud-account/example-ground-prod"]
        self.assertNotIn("account_id", acct["fields"])
        self.assertEqual(acct["fields"]["account_name"], "example-ground-prod")
        repo = records(self.public, "repo")["repo/example-group/tools/fleetboard"]
        for private_only in ("forge_id", "default_branch", "ci", "last_activity", "verified",
                             "sources", "generated", "on_call"):
            self.assertNotIn(private_only, repo["fields"])

    def test_private_keeps_everything(self):
        dep = records(self.private, "deployment")["deployment/example-tracker-prod"]
        self.assertEqual(dep["fields"]["cluster"], "example-ground-eks")
        self.assertEqual(len(dep["fields"]["verified"]), 2)
        self.assertNotIn("verified_at", dep["fields"])
        self.assertEqual(dep["path"], "atlas/deployment/example-tracker-prod.md")
        self.assertIn(dep["path"], self.private)

    def test_derived_verified_at(self):
        for etype in TYPES:
            for rid, rec in records(self.public, etype).items():
                priv = records(self.private, etype)[rid]
                self.assertEqual(rec["fields"]["verified_at"], priv["fields"]["verified"][0]["at"])

    def test_unconfirmed_filtered(self):
        tool = records(self.public, "tool")["tool/example-tracker"]
        self.assertEqual(tool["fields"]["unconfirmed"], ["category"])
        dep = records(self.public, "deployment")["deployment/example-tracker-prod"]
        self.assertEqual(dep["fields"]["unconfirmed"], ["region"])
        priv = records(self.private, "tool")["tool/example-tracker"]
        self.assertEqual(priv["fields"]["unconfirmed"], ["category", "docs_url"])
        # unconfirmed naming only private fields disappears rather than staying empty
        draft = records(self.public, "service")["service/example-dpi-appliance"]
        self.assertEqual(draft["fields"]["unconfirmed"], ["owner", "lifecycle"])

    def test_body_never_public(self):
        for etype in TYPES:
            for rec in records(self.public, etype).values():
                self.assertEqual(set(rec), {"id", "type", "aliases", "content_hash", "fields"})
        self.assertFalse([n for n in self.public if n.endswith(".md")])
        priv = records(self.private, "service")["service/example-dx-link-eu"]
        self.assertTrue(priv["body"].startswith("# Layout\n"))
        self.assertTrue(priv["body"].endswith(".\n"))
        acct = records(self.private, "cloud-account")["cloud-account/example-ground-prod"]
        self.assertEqual(acct["body"], "")

    def test_identifiers_only_in_private(self):
        needles = [b"123456789012", b"192.0.2.15", b"198.51.100.20", b"203.0.113.10"]
        public_blob = b"".join(self.public.values())
        for n in needles:
            self.assertNotIn(n, public_blob)
        self.assertIn(b"123456789012", self.private["entities/deployment.json"])
        self.assertIn(b"192.0.2.15", self.private["entities/deployment.json"])
        self.assertIn(b"198.51.100.20", self.private["entities/deployment.json"])
        self.assertIn(b"123456789012", self.private["atlas/deployment/example-tracker-prod.md"])
        self.assertIn(b'"123456789012"', self.private["entities/cloud-account.json"])

    def test_draft_and_decommissioned_are_exported(self):
        cat = {c["id"]: c for c in json.loads(self.public["catalogue.json"])["entities"]}
        self.assertEqual((cat["tool/example-legacy-wiki"]["lifecycle"],
                          cat["tool/example-legacy-wiki"]["status"]),
                         ("decommissioned", "deprecated"))
        self.assertEqual(cat["service/example-dpi-appliance"]["status"], "draft")
        wiki = records(self.public, "tool")["tool/example-legacy-wiki"]
        self.assertNotIn("decommissioned_on", wiki["fields"])  # not publishable

    def test_catalogue(self):
        cat = json.loads(self.public["catalogue.json"])["entities"]
        self.assertEqual([c["id"] for c in cat], sorted(c["id"] for c in cat))
        self.assertEqual(len(cat), 7)
        by_id = {c["id"]: c for c in cat}
        tracker = by_id["tool/example-tracker"]
        self.assertEqual(set(tracker), {"id", "type", "title", "description", "lifecycle",
                                        "status", "tags", "category", "aliases", "stale_after",
                                        "unconfirmed", "content_hash", "file"})
        self.assertEqual(tracker["file"], "entities/tool.json")
        self.assertEqual(tracker["content_hash"],
                         records(self.public, "tool")["tool/example-tracker"]["content_hash"])
        self.assertEqual(by_id["service/example-dx-link-eu"]["aliases"], ["EXN-001"])
        self.assertEqual(by_id["deployment/example-tracker-prod"]["tags"], [])
        # catalogue content_hash equals the record's, for every entity of both exports
        for members in (self.public, self.private):
            for c in json.loads(members["catalogue.json"])["entities"]:
                self.assertEqual(c["content_hash"],
                                 records(members, c["type"])[c["id"]]["content_hash"])

    def test_catalogue_unconfirmed(self):
        pub = {c["id"]: c for c in json.loads(self.public["catalogue.json"])["entities"]}
        priv = {c["id"]: c for c in json.loads(self.private["catalogue.json"])["entities"]}
        # public: the already-filtered list, as in the record
        self.assertEqual(pub["tool/example-tracker"]["unconfirmed"], ["category"])
        self.assertEqual(pub["deployment/example-tracker-prod"]["unconfirmed"], ["region"])
        self.assertEqual(priv["tool/example-tracker"]["unconfirmed"], ["category", "docs_url"])
        for cat, members in ((pub, self.public), (priv, self.private)):
            for eid, c in cat.items():
                rec = records(members, c["type"])[eid]
                if "unconfirmed" in rec["fields"]:
                    self.assertEqual(c["unconfirmed"], rec["fields"]["unconfirmed"])
                else:  # omitted when there is none, as in the record
                    self.assertNotIn("unconfirmed", c)
        self.assertNotIn("unconfirmed", pub["tool/example-legacy-wiki"])

    def test_content_hash_recomputable_from_record(self):
        for name, members in (("private", self.private), ("public", self.public)):
            for etype in TYPES:
                for rec in records(members, etype).values():
                    obj = {"fields": {k: v for k, v in rec["fields"].items()
                                      if k not in ("verified", "verified_at", "stale_after",
                                                   "generated")}}
                    if name == "private":
                        obj["body"] = rec["body"]
                    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")
                    self.assertEqual(rec["content_hash"],
                                     "sha256:" + hashlib.sha256(raw).hexdigest())

    def test_private_and_public_hash_differ(self):
        pub = records(self.public, "tool")["tool/example-tracker"]["content_hash"]
        priv = records(self.private, "tool")["tool/example-tracker"]["content_hash"]
        self.assertNotEqual(pub, priv)


class HashTests(unittest.TestCase):
    # The worked example of schemas/export-format.md, byte for byte.
    WORKED_FIELDS = {
        "type": "tool",
        "title": "Example Legacy Wiki",
        "description": "Former team wiki – replaced by Example Tracker pages.",
        "status": "deprecated",
        "lifecycle": "decommissioned",
        "owner": "example-platform-team",
        "category": "example-category-docs",
        "origin": "third-party",
        "hosting_model": "saas",
        "stale_after": "2027-11-13T09:00:00+01:00",
        "verified_at": "2026-11-13T09:00:00+01:00",
    }
    WORKED_CANONICAL = (
        '{"fields":{"category":"example-category-docs","description":"Former team wiki '
        '– replaced by Example Tracker pages.","hosting_model":"saas","lifecycle":'
        '"decommissioned","origin":"third-party","owner":"example-platform-team","status":'
        '"deprecated","title":"Example Legacy Wiki","type":"tool"}}')
    WORKED_HASH = "sha256:0a93d588684ff1e59d347e26bf5596b9a979aee40874db079927130f52955e79"

    def test_worked_example(self):
        canonical = B.canonical_json({"fields": {k: v for k, v in self.WORKED_FIELDS.items()
                                                 if k not in B.HASH_EXCLUDED}})
        self.assertEqual(canonical, self.WORKED_CANONICAL.encode("utf-8"))
        self.assertEqual(len(canonical), 292)
        self.assertIn(b"\xe2\x80\x93", canonical)  # en dash written as raw UTF-8
        self.assertEqual(B.content_hash(self.WORKED_FIELDS), self.WORKED_HASH)

    def test_worked_example_matches_the_fixture_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Workspace(tmp)
            ws.build()
            _, public = ws.archives()
        rec = records(public, "tool")["tool/example-legacy-wiki"]
        self.assertEqual(rec["fields"], self.WORKED_FIELDS)
        self.assertEqual(rec["content_hash"], self.WORKED_HASH)

    def test_worked_example_is_in_the_spec(self):
        spec = (BASE / "export-format.md").read_text(encoding="utf-8")
        self.assertIn(self.WORKED_CANONICAL, spec)
        self.assertIn(self.WORKED_HASH, spec)

    def test_canonical_rejects_floats_and_none(self):
        for bad in (1.5, None, {"a": [1.0]}, 2 ** 53):
            with self.assertRaises(ValueError):
                B.canonical_json(bad)

    def test_body_normalisation(self):
        self.assertEqual(B.normalise_body("\n\n# A\n\ntext  \n\n\n"), "# A\n\ntext\n")
        self.assertEqual(B.normalise_body("\n \n"), "")


class ChangeTests(unittest.TestCase):
    """Hash behaviour across two builds of edited copies of the fixture."""

    TOOL = "tool/example-tracker.md"
    DEP = "deployment/example-tracker-prod.md"

    @classmethod
    def hashes(cls, edits=()):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Workspace(tmp)
            for rel, old, new in edits:
                ws.edit(rel, old, new)
            ws.build()
            private, public = ws.archives()
        out = {}
        for etype in TYPES:
            for rid, rec in records(public, etype).items():
                out[rid] = (records(private, etype)[rid]["content_hash"], rec["content_hash"])
        return out

    @classmethod
    def setUpClass(cls):
        cls.base = cls.hashes()

    def assertSame(self, after, eid, private, public):
        before = self.base[eid]
        self.assertEqual(before[0] == after[eid][0], private, "private hash")
        self.assertEqual(before[1] == after[eid][1], public, "public hash")

    def test_private_only_change(self):
        after = self.hashes([(self.DEP, "cluster: example-ground-eks", "cluster: example-dr-eks")])
        self.assertSame(after, "deployment/example-tracker-prod", private=False, public=True)

    def test_body_change_is_private_only(self):
        after = self.hashes([(self.DEP, "Redeploy through", "Redeploy only through")])
        self.assertSame(after, "deployment/example-tracker-prod", private=False, public=True)

    def test_publishable_change(self):
        after = self.hashes([(self.DEP, "region: eu-west-1", "region: eu-central-1")])
        self.assertSame(after, "deployment/example-tracker-prod", private=False, public=False)

    def test_unconfirmed_private_name_change(self):
        # Dropping a private field from unconfirmed: public unconfirmed is unchanged.
        after = self.hashes([(self.TOOL, "  - category\n  - docs_url\n", "  - category\n")])
        self.assertSame(after, "tool/example-tracker", private=False, public=True)

    def test_key_reordering_and_formatting(self):
        after = self.hashes([
            (self.TOOL, "origin: third-party\nhosting_model: self-hosted\n",
             "hosting_model: 'self-hosted'   # reordered and requoted\norigin: third-party\n"),
            (self.TOOL, "type: tool\ntitle: Example Tracker\n",
             "title: \"Example Tracker\"\ntype: tool\n"),
            (self.TOOL, "---\n\n# Layout", "---\n\n\n# Layout"),
        ])
        self.assertSame(after, "tool/example-tracker", private=True, public=True)

    def test_reverification_changes_no_hash(self):
        after = self.hashes([
            (self.DEP, "verified:\n", "verified:\n  - by: \"process:collect-aws\"\n"
                                      "    at: 2026-12-01T10:00:00+01:00\n"),
            (self.DEP, "stale_after: 2027-02-11T15:00:00+01:00",
             "stale_after: 2027-03-01T10:00:00+01:00"),
        ])
        self.assertSame(after, "deployment/example-tracker-prod", private=True, public=True)

    def test_status_change_changes_hash(self):
        after = self.hashes([("service/example-dpi-appliance.md", "status: draft",
                              "status: stable")])
        self.assertSame(after, "service/example-dpi-appliance", private=False, public=False)

    def test_other_entities_untouched(self):
        after = self.hashes([(self.DEP, "region: eu-west-1", "region: eu-central-1")])
        for eid in self.base:
            if eid != "deployment/example-tracker-prod":
                self.assertEqual(self.base[eid], after[eid], eid)


class DeterminismTests(unittest.TestCase):
    def test_two_builds_are_byte_identical(self):
        with tempfile.TemporaryDirectory() as t1, tempfile.TemporaryDirectory() as t2:
            a, b = Workspace(t1), Workspace(t2)
            a.build()
            b.build()
            for rel in (f"private/{VERSION}/atlas-private.tar.gz", "private/latest.json",
                        f"private/{VERSION}/export.json", f"public/{VERSION}/export.json",
                        f"public/{VERSION}/atlas-public.tar.gz", "public/latest.json"):
                self.assertEqual((a.out / rel).read_bytes(), (b.out / rel).read_bytes(), rel)

    def test_gzip_header_has_no_timestamp_or_name(self):
        with tempfile.TemporaryDirectory() as t:
            ws = Workspace(t)
            ws.build()
            head = (ws.out / "public" / VERSION / "atlas-public.tar.gz").read_bytes()[:10]
        self.assertEqual(head[:3], b"\x1f\x8b\x08")
        self.assertEqual(head[3], 0)              # FLG: no FNAME
        self.assertEqual(head[4:8], b"\0\0\0\0")  # MTIME 0

    def test_built_at(self):
        with tempfile.TemporaryDirectory() as t:
            ws = Workspace(t)
            ws.build(built_at="2026-11-13T14:05:00+01:00")
            _, public = ws.archives()
        self.assertEqual(json.loads(public["manifest.json"])["built_at"],
                         "2026-11-13T14:05:00+01:00")


class FailureTests(unittest.TestCase):
    def assertFails(self, edits, fragment, files=()):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Workspace(tmp)
            for rel, old, new in edits:
                ws.edit(rel, old, new)
            for rel, content in files:
                p = ws.atlas / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(content, encoding="utf-8")
            with self.assertRaises(B.BuildError) as cm:
                ws.build()
            self.assertFalse(ws.out.exists(), "nothing may be written on failure")
        joined = "\n".join(cm.exception.problems)
        self.assertIn(fragment, joined)
        return joined

    def test_value_guard_ip_in_publishable_field(self):
        msg = self.assertFails([("tool/example-tracker.md", 'url: "https://tracker.example.com"',
                                 'url: "https://192.0.2.44/tracker"')], "value-ipv4")
        self.assertIn("public:entities/tool.json", msg)
        self.assertNotIn("192.0.2.44", msg)  # findings are redacted

    def test_value_guard_account_id_in_publishable_field(self):
        self.assertFails([("tool/example-legacy-wiki.md", "title: Example Legacy Wiki",
                           "title: Example Legacy Wiki 1234" + "56789012")], "value-12-digit")

    def test_value_guard_ignores_private_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Workspace(tmp)
            ws.edit("tool/example-tracker.md", 'docs_url: "https://docs.example.net/tracker"',
                    'docs_url: "https://198.51.100.7/tracker"')
            ws.build()
            self.assertTrue((ws.out / "public" / "latest.json").exists())

    def test_secret_in_private_body_fails_both(self):
        token = "gl" + "pat-" + "Ab3dE6gH9jK2mN5pQ8sT"
        self.assertFails([("deployment/example-tracker-prod.md", "# Restart\n",
                           "# Restart\n\n- Deploy key " + token + "\n")], "gitlab-token")

    def test_vault_link_in_private_field_fails(self):
        link = "https://" + "vault" + ".example.net/ui/" + "vault/secrets"
        self.assertFails([("deployment/example-tracker-prod.md",
                           'logs: "CloudWatch log group',
                           f'deploy_ref: "{link}"\nlogs: "CloudWatch log group')],
                         "vault-link")

    def test_forbidden_file_in_bundle(self):
        self.assertFails([], "forbidden-file", files=[(".env", "X=1\n")])

    def test_stale_after_must_be_an_instant(self):
        self.assertFails([("tool/example-tracker.md", "stale_after: 2027-11-13T11:00:00+01:00",
                           'stale_after: "next year"')], "stale_after must be a timestamp")
        self.assertFails([("tool/example-tracker.md", "stale_after: 2027-11-13T11:00:00+01:00",
                           "stale_after: 2027-11-13T11:00:00")], "stale_after must be a timestamp")

    def test_verified_at_must_be_an_instant(self):
        self.assertFails([("tool/example-tracker.md", "at: 2026-11-13T11:00:00+01:00",
                           "at: 2026-11-13")], "verified[0].at must be a timestamp")

    def test_unknown_field(self):
        msg = self.assertFails([("tool/example-tracker.md", "origin: third-party",
                                 "origin: third-party\nflavour: vanilla")], "'flavour'")
        self.assertIn("unknown to schemas/tool.schema.json", msg)

    def test_derived_name_written_by_hand_is_unknown(self):
        self.assertFails([("tool/example-tracker.md", "origin: third-party",
                           "origin: third-party\nverified_at: 2026-11-13T11:00:00+01:00")],
                         "'verified_at'")

    def test_unknown_type_folder(self):
        self.assertFails([], "unknown type folder 'widget'",
                         files=[("widget/x.md", "---\ntype: widget\n---\n")])

    def test_entity_at_bundle_root(self):
        self.assertFails([], "(bundle root)", files=[("stray.md", "---\ntype: tool\n---\n")])

    def test_type_mismatch(self):
        self.assertFails([], "but the file is in tool/",
                         files=[("tool/misfiled.md", "---\ntype: repo\n---\n")])

    def test_parse_error_reports_file_and_line(self):
        msg = self.assertFails([("tool/example-tracker.md", "  - engineering\n  - support\n",
                                 "  - [engineering, support]\n")], "flow list")
        self.assertIn("atlas/tool/example-tracker.md:18:", msg)

    def test_all_problems_reported(self):
        msg = self.assertFails([("tool/example-tracker.md", "origin: third-party",
                                 "origin: third-party\nflavour: x"),
                                ("tool/example-legacy-wiki.md", "origin: third-party",
                                 "origin: third-party\ncolour: blue")], "'flavour'")
        self.assertIn("'colour'", msg)

    def test_bad_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Workspace(tmp)
            for v in ("2026.11.13", "2026.13.01.1", "2026.11.13.0", "26.11.13.1"):
                with self.assertRaises(B.UsageError):
                    ws.build(version=v)
            with self.assertRaises(B.UsageError):
                ws.build(built_at="2026-11-13 10:00")


class IdGrammarTests(unittest.TestCase):
    """The ID grammar of export-format.md §3, the code constant and the
    citation pattern of consumer-contract.md §3 must agree."""

    GOOD = ["tool/example-tracker", "deployment/example-tracker-prod", "tool/x",
            "repo/example-group/tools/fleetboard", "repo/group/project",
            "repo/my--group/x", "repo/-internal/tool-", "cloud-account/example-ground-prod",
            "hosting-site/a1", "alert/0"]
    BAD = ["tool", "tool/", "Tool/x", "tool/X", "tool/a_b", "tool/a.b", "tool/x.md",
           "tool/a/b", "repo/project", "repo/", "widget/x", "/tool/x", "tool/x/",
           "EXN-001", "ExampleDash", "repo/group//x"]

    def test_constant(self):
        from okf_atlas.ci.lib import bundle
        for i in self.GOOD:
            self.assertRegex(i, bundle.ID_RE, i)
        for i in self.BAD:
            self.assertNotRegex(i, bundle.ID_RE, i)

    def test_spec_states_the_constant(self):
        from okf_atlas.ci.lib import bundle
        spec = (BASE / "export-format.md").read_text(encoding="utf-8")
        self.assertIn(bundle.ID_PATTERN, spec)

    def test_every_exported_id_and_former_id(self):
        from okf_atlas.ci.lib import bundle
        with tempfile.TemporaryDirectory() as tmp:
            ws = Workspace(tmp)
            ws.build()
            _, public = ws.archives()
        cat = json.loads(public["catalogue.json"])["entities"]
        for c in cat:
            self.assertRegex(c["id"], bundle.ID_RE)
        aliases = {a for c in cat for a in c["aliases"]}
        self.assertEqual({a for a in aliases if bundle.ID_RE.match(a)}, set())  # names only
        self.assertIn("EXN-001", aliases)

    PREFIX = "example-atlas"

    def contract_patterns(self):
        """CITE and LINT of the consumer contract, with P the atlas name."""
        text = (BASE / "consumer-contract.md").read_text(encoding="utf-8")
        defs = dict(re.findall(r"^(S|CITE|LINT) +=\s(.+)$", text, re.M))
        self.assertEqual(set(defs), {"S", "CITE", "LINT"})
        slug = defs["S"].strip()
        p = re.escape(self.PREFIX)
        cite = re.compile(defs["CITE"].strip().replace("/S", "/" + slug).replace("P:", p + ":"))
        lint = re.compile(defs["LINT"].strip().replace("(?:P|", "(?:" + p + "|"))
        return slug, cite, lint

    def test_contract_citation_pattern(self):
        from okf_atlas.ci.lib import bundle
        slug, cite, lint = self.contract_patterns()
        P = self.PREFIX
        self.assertEqual(slug, "[a-z0-9-]+")
        for i in self.GOOD:
            m = cite.search(f"see {P}:{i}. Next")
            self.assertIsNotNone(m, i)
            self.assertEqual(m.group(1), i)
            self.assertRegex(m.group(1), bundle.ID_RE)
        accept = {
            f"{P}:tool/x, and": "tool/x",
            f"({P}:repo/a/b/c)": "repo/a/b/c",
            f'<li data-atlas="{P}:tool/x">': "tool/x",
            f"{P}:tool/a--b;": "tool/a--b",
        }
        for text, want in accept.items():
            m = cite.search(text)
            self.assertIsNotNone(m, text)
            self.assertEqual(m.group(1), want, text)
        malformed = [f"{P}:Tool/x", f"{P}:tool/", f"{P}:unknown-type/x", f"{P}:tool/x#url",
                     f"{P}:tool/x.md", f"{P}:tool/a_b", f"{P}:repo/project", f"{P}:tool/a/b",
                     "atlas:tool/x", "see (atlas:repo/a/b/c)"]   # contract 1 citations
        for text in malformed:
            self.assertIsNone(cite.search(text), text)
            self.assertIsNotNone(lint.search(text), text)
        for text in (f"{P}:<id>", f"x{P}:tool/x", f"{P}\\:tool/x", f"{P}&#58;tool/x",
                     "other-atlas:tool/x", "atlas:<id>"):
            self.assertIsNone(cite.search(text), text)
            self.assertIsNone(lint.search(text), text)


class EmptyBundleTests(unittest.TestCase):
    """A bundle with no entity: atlas/ has only index.md and log.md, index/ only a README."""

    def test_empty_bundle_shape(self):
        with tempfile.TemporaryDirectory() as tmp:
            atlas = Path(tmp) / "atlas"
            index = Path(tmp) / "index"
            atlas.mkdir()
            index.mkdir()
            (atlas / "index.md").write_text('---\nokf_version: "0.2"\n---\n', encoding="utf-8")
            (atlas / "log.md").write_text("", encoding="utf-8")
            (index / "README.md").write_text("# index/\n", encoding="utf-8")
            out = Path(tmp) / "out"
            B.build(VERSION, atlas, SCHEMAS, index, out, atlas_name="example-atlas")
            private = read_tar(out / "private" / VERSION / "atlas-private.tar.gz")
            public = read_tar(out / "public" / VERSION / "atlas-public.tar.gz")
        for members in (private, public):
            m = json.loads(members["manifest.json"])
            self.assertEqual(m["counts"]["total"], 0)
            self.assertEqual(json.loads(members["catalogue.json"]), {"entities": []})
            for t in TYPES:
                self.assertEqual(json.loads(members[f"entities/{t}.json"]),
                                 {"type": t, "entities": []})
        self.assertIn("index/README.md", private)
        self.assertIn("atlas/index.md", private)


class RealTreeTests(unittest.TestCase):
    """The repository's own atlas/ builds: the value guard and the scan accept it."""

    def test_real_tree_builds(self):
        atlas = REPO / "atlas"
        expected = sum(1 for p in atlas.rglob("*.md")
                       if p.name != "index.md" and p.relative_to(atlas).as_posix() != "log.md")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            B.build(VERSION, atlas, SCHEMAS, REPO / "index", out, atlas_name="example-atlas")
            private = read_tar(out / "private" / VERSION / "atlas-private.tar.gz")
            public = read_tar(out / "public" / VERSION / "atlas-public.tar.gz")
        for members in (private, public):
            m = json.loads(members["manifest.json"])
            self.assertEqual(m["counts"]["total"], expected)
            self.assertEqual(len(json.loads(members["catalogue.json"])["entities"]), expected)
        self.assertIn("index/README.md", private)
        self.assertIn("atlas/index.md", private)
        self.assertFalse(any(n.startswith(("atlas/", "index/")) for n in public))


class CliTests(unittest.TestCase):
    def run_main(self, args):
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = B.main(args)
        return code, err.getvalue()

    def test_exit_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Workspace(tmp)
            base = ["--atlas", str(ws.atlas), "--schemas", str(SCHEMAS),
                    "--index", str(ws.index), "--out", str(ws.out)]
            self.assertEqual(self.run_main(["--version", VERSION] + base)[0], 0)
            code, err = self.run_main(["--version", "bad"] + base)
            self.assertEqual(code, 2)
            ws.edit("tool/example-tracker.md", "title: Example Tracker",
                    "title: Example Tracker 203.0.113.9")
            shutil.rmtree(ws.out)
            code, err = self.run_main(["--version", VERSION] + base)
            self.assertEqual(code, 1)
            self.assertIn("value-ipv4", err)
            self.assertIn("nothing written", err)
            self.assertFalse((ws.out / "public").exists())
            self.assertIsNone(re.search(r"203\.0\.113\.9", err))


if __name__ == "__main__":
    unittest.main()
