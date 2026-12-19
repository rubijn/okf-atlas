"""Tests of `atlas home` (ADR 0012), on exports of the fictional atlas of tests/fixtures/, built
into a temporary folder and installed into a temporary $OKF_ATLAS_HOME and $HOME.

    python3 -m unittest tests.home.test_home -v
"""
from __future__ import annotations

import contextlib
import gzip
import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import tarfile
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from okf_atlas.ci import build_exports
from okf_atlas.home import agents, cli, lookup, store
from tests import FIXTURE_ATLAS

NOW = datetime(2026, 12, 19, 12, 0, 0, tzinfo=timezone.utc)
FLEET = "repo/example-group/tools/fleetboard"


def build(out: Path, version: str, atlas_dir: Path = FIXTURE_ATLAS) -> Path:
    build_exports.build(version, atlas_dir / "atlas", atlas_dir / "schemas", atlas_dir / "index",
                        out, atlas_name="example-atlas")
    return out


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name).resolve()
        self.home = self.tmp / "home"
        self.user = self.tmp / "user"
        self.user.mkdir()
        self._env = {k: os.environ.get(k) for k in ("OKF_ATLAS_HOME", "HOME", "OKF_ATLAS_ROOT")}
        os.environ["OKF_ATLAS_HOME"] = str(self.home)
        os.environ["HOME"] = str(self.user)
        os.environ.pop("OKF_ATLAS_ROOT", None)
        self.clone = self.tmp / "clone"
        shutil.copytree(FIXTURE_ATLAS, self.clone)
        self.exports = build(self.clone / "exports", "2026.12.19.1")
        self._cwd = os.getcwd()
        os.chdir(self.tmp)

    def tearDown(self) -> None:
        os.chdir(self._cwd)
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        store.make_writable(self.home)
        self._tmp.cleanup()

    def run_cli(self, *argv: str, now: datetime = NOW) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = cli.main(list(argv), now=now)
        return code, out.getvalue()

    def install(self, *extra: str, source: str | None = None) -> tuple[int, str]:
        return self.run_cli("install", source or self.exports.as_uri(), "--no-agent-files", *extra)


class Install(Base):
    def test_layout_and_installed_json(self) -> None:
        code, out = self.install()
        self.assertEqual(code, 0, out)
        folder = self.home / "example-atlas"
        self.assertEqual(os.readlink(folder / "current"), "versions/2026.12.19.1")
        self.assertTrue((folder / "current" / "manifest.json").is_file())
        self.assertTrue((folder / "current" / "atlas" / f"{FLEET}.md").is_file())
        info = json.loads((folder / "installed.json").read_text())
        self.assertEqual(info["version"], "2026.12.19.1")
        self.assertEqual(info["channel"], "private")
        self.assertEqual(info["installed_at"], "2026-12-19T12:00:00Z")
        self.assertEqual(info["source"], (self.exports / "private").as_uri())
        desc = json.loads((self.exports / "private" / "latest.json").read_text())
        self.assertEqual(info["archive_sha256"], desc["archive_sha256"])
        self.assertEqual(stat.S_IMODE(self.home.stat().st_mode), 0o700)
        self.assertTrue((self.home / "AGENTS.md").is_file())
        self.assertTrue((self.home / "okf" / "export-format.md").is_file())
        self.assertTrue((self.home / "okf" / "entity-writing-guide.md").is_file())
        self.assertTrue((self.home / "okf" / "adr" / "0012-atlas-home.md").is_file())

    def test_extracted_version_is_read_only(self) -> None:
        self.install()
        f = self.home / "example-atlas" / "current" / "manifest.json"
        self.assertFalse(os.access(f, os.W_OK))
        self.assertFalse(os.access(f.parent, os.W_OK))

    def test_bare_path_and_channel_folder(self) -> None:
        code, out = self.install(source=str(self.exports / "public"))
        self.assertEqual(code, 0, out)
        info = json.loads((self.home / "example-atlas" / "installed.json").read_text())
        self.assertEqual(info["channel"], "public")
        code, out = self.install("--channel", "private", source=str(self.exports / "public"))
        self.assertEqual(code, 1)
        self.assertIn("--channel private but the source is the public folder", out)

    def test_explicit_version(self) -> None:
        build(self.exports, "2026.12.20.2")
        code, out = self.install("--version", "2026.12.19.1")
        self.assertEqual(code, 0, out)
        self.assertEqual(os.readlink(self.home / "example-atlas" / "current"), "versions/2026.12.19.1")
        code, out = self.install("--version", "2026.12.21.9")
        self.assertEqual(code, 1)
        self.assertIn("version not available", out)

    def test_checksum_mismatch_installs_nothing(self) -> None:
        archive = self.exports / "private" / "2026.12.19.1" / "atlas-private.tar.gz"
        archive.write_bytes(archive.read_bytes() + b"\0")
        code, out = self.install()
        self.assertEqual(code, 1)
        self.assertIn("sha256", out)
        self.assertFalse((self.home / "example-atlas" / "current").exists())

    def _rewrite_descriptor(self, **changes) -> None:
        for name in ("latest.json", "2026.12.19.1/export.json"):
            p = self.exports / "private" / name
            d = json.loads(p.read_text())
            d.update(changes)
            p.write_text(json.dumps(d))

    def test_unknown_major_is_refused(self) -> None:
        self._rewrite_descriptor(format_version="3.0")
        code, out = self.install()
        self.assertEqual(code, 1)
        self.assertIn("MAJOR 2", out)

    def test_other_format_is_refused(self) -> None:
        self._rewrite_descriptor(format="another-export")
        code, out = self.install()
        self.assertEqual(code, 1)
        self.assertIn("format", out)

    def test_manifest_must_agree_with_descriptor(self) -> None:
        self._rewrite_descriptor(atlas="second-atlas")
        code, out = self.install()
        self.assertEqual(code, 1)
        self.assertIn("manifest: atlas", out)
        self.assertFalse((self.home / "second-atlas" / "current").exists())

    def test_unsafe_archive_member_is_refused(self) -> None:
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            info = tarfile.TarInfo("../escape.txt")
            info.size = 1
            tar.addfile(info, io.BytesIO(b"x"))
        with self.assertRaises(store.HomeError):
            store.extract(buf.getvalue(), self.tmp / "x")
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            info = tarfile.TarInfo("link")
            info.type = tarfile.SYMTYPE
            info.linkname = "/etc/passwd"
            tar.addfile(info)
        with self.assertRaises(store.HomeError):
            store.extract(buf.getvalue(), self.tmp / "y")

    def test_home_in_git_tree_is_refused(self) -> None:
        tree = self.tmp / "repo"
        (tree / ".git").mkdir(parents=True)
        os.environ["OKF_ATLAS_HOME"] = str(tree / "home")
        code, out = self.install()
        self.assertEqual(code, 1)
        self.assertIn("Git working tree", out)
        self.assertFalse((tree / "home").exists())

    def test_synced_folder_is_refused(self) -> None:
        for synced in ("Library/Mobile Documents/com~apple~CloudDocs", "Dropbox", "OneDrive - Example",
                       "Library/CloudStorage/GoogleDrive-x", "Google Drive"):
            os.environ["OKF_ATLAS_HOME"] = str(self.tmp / synced / "okf-atlas")
            code, out = self.install()
            self.assertEqual(code, 1, synced)
            self.assertIn("synced folder", out)

    def test_unsupported_sources(self) -> None:
        for src, msg in (("ftp://example.com/x", "unsupported"), ("http://example.com/x", "unsupported"),
                         ("https://user:pw@example.com/x", "no credential"),
                         (str(self.tmp / "missing"), "not a folder")):
            code, out = self.install(source=src)
            self.assertEqual(code, 1, src)
            self.assertIn(msg, out)
        code, out = self.install("--profile", "p")
        self.assertIn("s3:// source only", out)

    def test_s3_source_goes_through_the_aws_cli(self) -> None:
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        fake = bin_dir / "aws"
        # A fake AWS CLI that serves the exports folder: `aws s3 cp s3://bucket/<rel> - ...`.
        fake.write_text("#!/bin/sh\n"
                        f"rel=${{3#s3://example-bucket/atlas/}}\n"
                        f"f='{self.exports}'/$rel\n"
                        "echo \"$@\" >> \"$(dirname \"$0\")/calls\"\n"
                        "if [ -f \"$f\" ]; then cat \"$f\"; else echo 'An error occurred (404)' >&2; exit 1; fi\n")
        fake.chmod(0o755)
        old = os.environ["PATH"]
        os.environ["PATH"] = f"{bin_dir}{os.pathsep}{old}"
        try:
            code, out = self.install("--profile", "example-profile", source="s3://example-bucket/atlas")
        finally:
            os.environ["PATH"] = old
        self.assertEqual(code, 0, out)
        calls = (bin_dir / "calls").read_text()
        self.assertIn("--profile example-profile", calls)
        info = json.loads((self.home / "example-atlas" / "installed.json").read_text())
        self.assertEqual(info["source"], "s3://example-bucket/atlas/private")
        self.assertEqual(info["profile"], "example-profile")

    def test_https_source(self) -> None:
        served = []

        def fake(url: str) -> bytes:
            served.append(url)
            rel = url.removeprefix("https://exports.example.com/atlas/")
            path = self.exports / rel
            if not path.is_file():
                raise store.NotFound(url)
            return path.read_bytes()

        old = store._read_https
        store._read_https = fake
        try:
            code, out = self.install(source="https://exports.example.com/atlas")
        finally:
            store._read_https = old
        self.assertEqual(code, 0, out)
        self.assertEqual(served[0], "https://exports.example.com/atlas/private/latest.json")
        info = json.loads((self.home / "example-atlas" / "installed.json").read_text())
        self.assertEqual(info["source"], "https://exports.example.com/atlas/private")


class Update(Base):
    def test_update_installs_newer_and_keeps_three(self) -> None:
        self.install()
        for v in ("2026.12.20.2", "2026.12.21.3", "2026.12.22.4"):
            build(self.exports, v)
            code, out = self.run_cli("update")
            self.assertEqual(code, 0, out)
        folder = self.home / "example-atlas"
        self.assertEqual(os.readlink(folder / "current"), "versions/2026.12.22.4")
        self.assertEqual(sorted(p.name for p in (folder / "versions").iterdir()),
                         ["2026.12.20.2", "2026.12.21.3", "2026.12.22.4"])

    def test_up_to_date_refreshes_checked_at(self) -> None:
        self.install()
        later = NOW + timedelta(days=10)
        code, out = self.run_cli("update", now=later)
        self.assertEqual(code, 0, out)
        self.assertIn("is the newest", out)
        info = json.loads((self.home / "example-atlas" / "installed.json").read_text())
        self.assertEqual(info["checked_at"], store.stamp(later))
        self.assertEqual(info["installed_at"], store.stamp(NOW))

    def test_update_of_unknown_atlas(self) -> None:
        self.install()
        code, out = self.run_cli("update", "second-atlas")
        self.assertEqual(code, 1)
        self.assertIn("not installed", out)

    def test_renamed_repo_entry_is_rewritten_after_yes(self) -> None:
        self.install()
        local = self.home / "example-atlas" / "local-repos.json"
        local.write_text(json.dumps({"repo/example-group/legacy/fleetboard": "/path/to/fleetboard"}))
        # The next export gives fleetboard that former ID as an alias.
        entity = self.clone / "atlas" / f"{FLEET}.md"
        text = entity.read_text()
        entity.write_text(text.replace("type: repo\n", "type: repo\naliases:\n  - repo/example-group/legacy/fleetboard\n", 1))
        subprocess.run(["python3", "-m", "okf_atlas", "--root", str(self.clone), "index"],
                       check=True, capture_output=True, cwd=Path(__file__).resolve().parents[2])
        build(self.exports, "2026.12.20.2", self.clone)
        code, out = self.run_cli("update")
        self.assertIn(f"repo/example-group/legacy/fleetboard -> {FLEET}", out)
        self.assertIn("re-run with --yes", out)
        self.assertIn("legacy", local.read_text())
        code, out = self.run_cli("update", "--yes")
        self.assertEqual(json.loads(local.read_text()), {FLEET: "/path/to/fleetboard"})


class Migration(Base):
    def test_root_file_moves_and_pointer_goes_at_next_update(self) -> None:
        root_file = self.clone / "local-repos.json"
        root_file.write_text(json.dumps({FLEET: "/path/to/fleetboard"}))
        code, out = self.install()
        self.assertIn("moves to the home", out)
        self.assertIn("re-run with --yes", out)
        self.assertEqual(json.loads(root_file.read_text()), {FLEET: "/path/to/fleetboard"})
        code, out = self.install("--yes")
        target = self.home / "example-atlas" / "local-repos.json"
        self.assertEqual(json.loads(target.read_text()), {FLEET: "/path/to/fleetboard"})
        self.assertEqual(store.pointer_target(root_file), str(target))
        self.assertEqual(len(root_file.read_text().splitlines()), 1)
        code, out = self.run_cli("update")
        self.assertEqual(code, 0, out)
        self.assertFalse(root_file.exists())
        self.assertIn("removed the pointer", out)

    def test_both_files_are_never_merged_silently(self) -> None:
        self.install()
        (self.home / "example-atlas" / "local-repos.json").write_text("{}\n")
        (self.clone / "local-repos.json").write_text(json.dumps({FLEET: "/x"}))
        code, out = self.install("--yes")
        self.assertIn("merge them by hand", out)
        self.assertEqual(json.loads((self.clone / "local-repos.json").read_text()), {FLEET: "/x"})


class AgentFiles(Base):
    def setUp(self) -> None:
        super().setUp()
        (self.user / ".claude").mkdir()
        (self.user / ".codex").mkdir()
        self.claude = self.user / ".claude" / "CLAUDE.md"
        self.codex = self.user / ".codex" / "AGENTS.md"
        self.claude.write_text("# Mine\n\nkeep this\n")
        self.codex.write_text("# Codex\n")

    def test_shown_then_written_only_after_yes(self) -> None:
        code, out = self.run_cli("install", self.exports.as_uri())
        self.assertIn("+@", out)
        self.assertIn("re-run with --yes", out)
        self.assertNotIn(agents.BEGIN, self.claude.read_text())
        self.assertFalse((self.user / ".gemini").exists())   # only files that exist
        code, out = self.run_cli("install", self.exports.as_uri(), "--yes")
        claude = self.claude.read_text()
        self.assertTrue(claude.startswith("# Mine\n\nkeep this\n\n" + agents.BEGIN))
        self.assertIn(f"@{self.home / 'AGENTS.md'}", claude)
        codex = self.codex.read_text()
        self.assertIn(f"read `{self.home / 'AGENTS.md'}`", codex)
        self.assertEqual(len(codex.split(agents.BEGIN)[1].split(agents.END)[0].strip().splitlines()), 2)

    def test_idempotent_and_removed_by_uninstall(self) -> None:
        self.run_cli("install", self.exports.as_uri(), "--yes")
        once = self.claude.read_text()
        code, out = self.run_cli("install", self.exports.as_uri(), "--yes")
        self.assertEqual(self.claude.read_text(), once)
        self.assertIn("already in place", out)
        code, out = self.run_cli("uninstall", "example-atlas", "--yes")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.claude.read_text(), "# Mine\n\nkeep this\n")
        self.assertEqual(self.codex.read_text(), "# Codex\n")
        self.assertFalse((self.home / "AGENTS.md").exists())

    def test_no_agent_files(self) -> None:
        code, out = self.run_cli("install", self.exports.as_uri(), "--no-agent-files", "--yes")
        self.assertIn("skipped", out)
        self.assertNotIn(agents.BEGIN, self.claude.read_text())

    def test_tilde_form_under_the_user_home(self) -> None:
        os.environ["OKF_ATLAS_HOME"] = str(self.user / ".config" / "okf-atlas")
        self.home = self.user / ".config" / "okf-atlas"
        self.run_cli("install", self.exports.as_uri(), "--yes")
        self.assertIn("@~/.config/okf-atlas/AGENTS.md", self.claude.read_text())

    def test_symlinked_agent_file_stays_a_symlink(self) -> None:
        real = self.tmp / "dotfiles" / "CLAUDE.md"
        real.parent.mkdir()
        real.write_text("# Dotfile\n")
        self.claude.unlink()
        self.claude.symlink_to(real)
        self.run_cli("install", self.exports.as_uri(), "--yes")
        self.assertTrue(self.claude.is_symlink())
        self.assertIn(agents.BEGIN, real.read_text())

    def test_malformed_block_is_left_alone(self) -> None:
        self.claude.write_text(f"# Mine\n{agents.BEGIN}\nhalf a block\n")
        code, out = self.run_cli("install", self.exports.as_uri(), "--yes")
        self.assertIn("malformed", out)
        self.assertEqual(self.claude.read_text(), f"# Mine\n{agents.BEGIN}\nhalf a block\n")


class AgentsMd(Base):
    def test_protocol_and_atlases(self) -> None:
        self.install()
        text = (self.home / "AGENTS.md").read_text()
        self.assertIn("| `example-atlas` | `example-atlas:` | undeclared (nothing from it may be written "
                      "elsewhere) | 2026.12.19.1 | private | 2026-12-19 |", text)
        for phrase in ("home lookup <name>", "index/names.json", "Cite it as `<atlas>:<id>`",
                       "`AGENTS.md` or `CLAUDE.md`, then its\n   `docs/okf/`", "Not cloned here",
                       "`unconfirmed`", "`stale_after`", "more than 7 days ago", "Never",
                       "Edit, move or delete anything", "Before you write in a repository",
                       "rank(A) <= rank(B)", "okf/"):
            self.assertIn(phrase, text)
        self.assertNotIn(str(self.clone), text)

    def test_public_install_says_bodies_are_missing(self) -> None:
        self.install(source=str(self.exports / "public"))
        self.assertIn("no entity body", (self.home / "AGENTS.md").read_text())


class Status(Base):
    def test_fresh_then_stale(self) -> None:
        self.install()
        code, out = self.run_cli("status")
        self.assertIn("example-atlas: 2026.12.19.1 (private), zone none declared", out)
        self.assertIn("checked 0 day(s) ago, fresh", out)
        code, out = self.run_cli("status", "--quiet")
        self.assertEqual(out, "")
        code, out = self.run_cli("status", "--quiet", now=NOW + timedelta(days=8))
        self.assertIn("checked 8 day(s) ago", out)
        code, out = self.run_cli("status", now=NOW + timedelta(days=8))
        self.assertIn("STALE", out)

    def test_nothing_installed(self) -> None:
        code, out = self.run_cli("status")
        self.assertIn("no atlas installed", out)


class Lookup(Base):
    def test_by_name_slug_title_and_citation(self) -> None:
        self.install()
        for name in ("fleetboard", "FleetBoard", "Fleet Board", FLEET, f"example-atlas:{FLEET}"):
            hits = lookup.lookup(self.home, name, None, NOW)
            self.assertEqual([h["id"] for h in hits], [FLEET], name)
        hit = hits[0]
        self.assertEqual(hit["citation"], f"example-atlas:{FLEET}")
        self.assertTrue(hit["entity_file"].endswith(f"current/atlas/{FLEET}.md"))
        self.assertEqual([(r["field"], r["citation"], r["via"], r["found"]) for r in hit["relations_out"]],
                         [("part_of", "example-atlas:product/fleetboard-suite", "example-atlas", True)])
        self.assertEqual(hit["clones"], [{"repo": f"example-atlas:{FLEET}", "paths": []}])

    def test_clone_and_reverse_relations(self) -> None:
        self.install()
        clone = self.tmp / "src" / "fleetboard"
        clone.mkdir(parents=True)
        (self.home / "example-atlas" / "local-repos.json").write_text(json.dumps({FLEET: str(clone)}))
        code, out = self.run_cli("lookup", "fleetboard-suite")
        self.assertEqual(code, 0, out)
        self.assertIn(f"clone        example-atlas:{FLEET}: {clone}", out)
        self.assertIn(f"<-           example-atlas:{FLEET}  FleetBoard (part_of)", out)
        code, out = self.run_cli("lookup", "fleetboard")
        self.assertIn(f"clone        example-atlas:{FLEET}: {clone}", out)

    def test_json_and_not_found(self) -> None:
        self.install()
        code, out = self.run_cli("lookup", "fleetboard", "--json")
        self.assertEqual(json.loads(out)[0]["citation"], f"example-atlas:{FLEET}")
        code, out = self.run_cli("lookup", "no-such-thing")
        self.assertEqual(code, 1)
        self.assertIn("no entity named", out)

    def test_public_install_has_no_body(self) -> None:
        self.install(source=str(self.exports / "public"))
        code, out = self.run_cli("lookup", "fleetboard")
        self.assertEqual(code, 0, out)
        self.assertIn("body not available (public export)", out)
        self.assertIn("part_of: example-atlas:product/fleetboard-suite", out)

    def test_stale_install_is_said(self) -> None:
        self.install()
        code, out = self.run_cli("lookup", "fleetboard", now=NOW + timedelta(days=9))
        self.assertIn("STALE, run `atlas home update`", out)

    def test_several_atlases(self) -> None:
        self.install()
        second = self.tmp / "second"
        shutil.copytree(FIXTURE_ATLAS, second)
        cfg = json.loads((second / "atlas.json").read_text())
        cfg["name"] = cfg["citation_prefix"] = "second-atlas"
        (second / "atlas.json").write_text(json.dumps(cfg))
        build_exports.build("2026.12.19.1", second / "atlas", second / "schemas", second / "index",
                            second / "exports", atlas_name="second-atlas")
        self.install(source=str(second / "exports"))
        hits = lookup.lookup(self.home, "fleetboard", None, NOW)
        self.assertEqual(sorted(h["citation"] for h in hits),
                         [f"example-atlas:{FLEET}", f"second-atlas:{FLEET}"])
        hits = lookup.lookup(self.home, f"second-atlas:{FLEET}", None, NOW)
        self.assertEqual([h["atlas"] for h in hits], ["second-atlas"])
        hits = lookup.lookup(self.home, "fleetboard", "example-atlas", NOW)
        self.assertEqual([h["atlas"] for h in hits], ["example-atlas"])
        self.assertIn("second-atlas", (self.home / "AGENTS.md").read_text())

    def test_nothing_installed(self) -> None:
        code, out = self.run_cli("lookup", "fleetboard")
        self.assertEqual(code, 1)
        self.assertIn("no atlas installed", out)


class Uninstall(Base):
    def test_keeps_local_repos_unless_purged(self) -> None:
        self.install()
        local = self.home / "example-atlas" / "local-repos.json"
        local.write_text("{}\n")
        code, out = self.run_cli("uninstall", "example-atlas")
        self.assertEqual(code, 1)
        self.assertIn("re-run with --yes", out)
        code, out = self.run_cli("uninstall", "example-atlas", "--yes")
        self.assertEqual(code, 0, out)
        self.assertTrue(local.is_file())
        self.assertFalse((self.home / "example-atlas" / "versions").exists())
        self.install()
        code, out = self.run_cli("uninstall", "example-atlas", "--purge", "--yes")
        self.assertFalse((self.home / "example-atlas").exists())

    def test_leaves_other_files_of_the_home(self) -> None:
        self.install()
        (self.home / "company-literals.txt").write_text("# a maintainer's own file\n")
        self.run_cli("uninstall", "example-atlas", "--yes")
        self.assertTrue((self.home / "company-literals.txt").is_file())


class Cli(unittest.TestCase):
    def test_atlas_home_needs_no_atlas_root(self) -> None:
        from okf_atlas import cli as top
        out = io.StringIO()
        old = os.environ.pop("OKF_ATLAS_ROOT", None)
        cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as d:
            os.chdir(d)
            try:
                with contextlib.redirect_stdout(out):
                    code = top.main(["home", "status"])
            finally:
                os.chdir(cwd)
                if old is not None:
                    os.environ["OKF_ATLAS_ROOT"] = old
        self.assertEqual(code, 0)
        self.assertIn("home:", out.getvalue())


if __name__ == "__main__":
    unittest.main()
