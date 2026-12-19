"""Tests of plugins/atlas/skills/repos/scripts/atlas_repos.py, on fictional data only: a
throw-away atlas and Git clones in a temp dir. The fixture atlas is never touched.

    python3 -m unittest tests.plugin.test_atlas_repos -v
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = (Path(__file__).resolve().parents[2] / "plugins" / "atlas" / "skills" / "repos"
          / "scripts" / "atlas_repos.py")
_spec = importlib.util.spec_from_file_location("atlas_repos", SCRIPT)
ar = importlib.util.module_from_spec(_spec)
sys.modules["atlas_repos"] = ar
_spec.loader.exec_module(ar)

HOST = "https://gitlab.example.com"
FLEET = "repo/example-group/tools/fleetboard"
CABIN = "repo/example-group/portal/cabin-portal-api"
HUB = "repo/example-org/fleetboard-cli"
CATALOG = [
    {"id": CABIN, "type": "repo", "relations": [], "fields": {
        "type": "repo", "title": "Cabin Portal API",
        "resource": f"{HOST}/example-group/portal/Cabin_Portal_API",
        "aliases": ["repo/example-group/legacy/cabin-api"]}},
    {"id": FLEET, "type": "repo", "relations": [], "fields": {
        "type": "repo", "title": "FleetBoard", "resource": f"{HOST}/example-group/tools/fleetboard"}},
    {"id": HUB, "type": "repo", "relations": [], "fields": {
        "type": "repo", "title": "FleetBoard CLI",
        "resource": "https://github.com/example-org/FleetBoard-CLI/tree/main"}},
    {"id": "tool/example-tracker", "type": "tool", "relations": [], "fields": {"type": "tool"}},
]
NAMES = {
    "cabin-api": [CABIN], "cabin-portal-api": [CABIN], CABIN: [CABIN],
    "repo/example-group/legacy/cabin-api": [CABIN],
    "fleetboard": [FLEET], FLEET: [FLEET],
    "fleetboard-cli": [HUB], HUB: [HUB],
    "example-tracker": ["tool/example-tracker"], "tool/example-tracker": ["tool/example-tracker"],
}
CONFIG = {
    "atlas_config": 1, "name": "example-atlas", "citation_prefix": "example-atlas",
    "forges": {
        "gitlab": {"type": "gitlab", "host": "gitlab.example.com"},
        "github": {"type": "github", "host": "github.com", "owners": ["example-org"]},
    },
}


def sh(*args: str, cwd: Path) -> None:
    subprocess.run(args, cwd=cwd, check=True, capture_output=True)


def make_clone(path: Path, remote: str | None, extra: dict[str, str] | None = None) -> Path:
    path.mkdir(parents=True)
    sh("git", "init", "-q", cwd=path)
    if remote:
        sh("git", "remote", "add", "origin", remote, cwd=path)
    for name, url in (extra or {}).items():
        sh("git", "remote", "add", name, url, cwd=path)
    return path.resolve()


def make_atlas(root: Path, catalog: list[dict] | None, names: dict, ignored: bool = True) -> Path:
    (root / "atlas").mkdir(parents=True)
    (root / "atlas" / "index.md").write_text('---\nokf_version: "0.2"\n---\n')
    (root / "atlas.json").write_text(json.dumps(CONFIG, indent=2) + "\n")
    if catalog is not None:
        (root / "index").mkdir()
        (root / "index" / "catalog.jsonl").write_text("".join(json.dumps(e) + "\n" for e in catalog))
        (root / "index" / "names.json").write_text(json.dumps(names))
    if ignored:
        (root / ".gitignore").write_text("local-repos.json\n")
    sh("git", "init", "-q", cwd=root)
    return root.resolve()


@contextlib.contextmanager
def no_env_root():
    """Run without $OKF_ATLAS_ROOT (tests/__init__.py sets it to the fixture atlas)."""
    old = os.environ.pop(ar.ENV_ROOT, None)
    try:
        yield
    finally:
        if old is not None:
            os.environ[ar.ENV_ROOT] = old


class Base(unittest.TestCase):
    catalog = CATALOG
    names = NAMES

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name).resolve()
        self.atlas = make_atlas(self.tmp / "example-atlas", self.catalog, self.names)
        self.file = self.atlas / ar.LOCAL_FILE

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def run_cli(self, *argv: str, atlas: bool = True) -> tuple[int, str]:
        out, err = io.StringIO(), io.StringIO()
        args = (["--atlas", str(self.atlas)] if atlas else []) + list(argv)
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = ar.main(args)
        return code, out.getvalue() + err.getvalue()

    def local(self) -> dict:
        return json.loads(self.file.read_text())


class Normalise(unittest.TestCase):
    def test_remote_forms_agree(self) -> None:
        want = "gitlab.example.com/example-group/portal/cabin_portal_api"
        for url in (
            "git@gitlab.example.com:example-group/portal/Cabin_Portal_API.git",
            "ssh://git@gitlab.example.com:2222/example-group/portal/cabin_portal_api.git",
            "https://gitlab.example.com/Example-Group/portal/Cabin_Portal_API/",
            "https://ci-user:" + "not-a-token" + "@gitlab.example.com/example-group/portal/cabin_portal_api.git",  # assembled: no credential-shaped literal
            "https://gitlab.example.com/example-group/portal/cabin_portal_api/-/tree/main",
            "http://GITLAB.example.com/example-group/portal/cabin_portal_api.git/",
        ):
            self.assertEqual(ar.normalise_remote(url), want, url)

    def test_github_forms_agree(self) -> None:
        want = "github.com/example-org/fleetboard-cli"
        for url in (
            "git@github.com:example-org/FleetBoard-CLI.git",
            "ssh://git@github.com/example-org/fleetboard-cli.git",
            "https://github.com/example-org/fleetboard-cli",
            "https://x-access-token:" + "not-a-token" + "@github.com/example-org/fleetboard-cli.git",  # assembled
            "https://github.com/example-org/fleetboard-cli/tree/main/src",
            "https://github.com/example-org/fleetboard-cli/blob/main/README.md",
        ):
            self.assertEqual(ar.normalise_remote(url), want, url)

    def test_github_enterprise_host_from_config(self) -> None:
        url = "https://github.example.com/example-org/fleetboard/pulls"
        self.assertEqual(ar.normalise_remote(url), "github.example.com/example-org/fleetboard/pulls")
        self.assertEqual(ar.normalise_remote(url, {"github.example.com"}),
                         "github.example.com/example-org/fleetboard")

    def test_local_remotes_never_match(self) -> None:
        for url in ("/path/to/bare.git", "./sibling", "file:///path/to/bare.git", "", None):
            self.assertIsNone(ar.normalise_remote(url))

    def test_name_and_slug(self) -> None:
        self.assertEqual(ar.normalise_name("Cabin Portal API"), "cabin-portal-api")
        self.assertEqual(ar.normalise_name("Example_Group/My.Project"), "example-group/my-project")
        self.assertEqual(ar.slug_id("gitlab.example.com/example-group/portal/cabin_portal_api"), CABIN)
        self.assertEqual(ar.slug_id("github.com/example-org/fleetboard-cli"), HUB)

    def test_render_is_sorted_and_collapses_single_paths(self) -> None:
        text = ar.render({"repo/b": ["/path/to/b"], "repo/a": ["/path/to/a1", "/path/to/a2"], "repo/c": []})
        self.assertEqual(text, '{\n  "repo/a": [\n    "/path/to/a1",\n    "/path/to/a2"\n  ],\n'
                               '  "repo/b": "/path/to/b"\n}\n')


class FindAtlas(Base):
    def context(self, project: Path, deps: dict, env: str = "") -> Path:
        project.mkdir(parents=True, exist_ok=True)
        (project / "context.json").write_text(json.dumps({"dependencies": deps}))
        if env:
            (project / ".env").write_text(env)
        return project

    def test_explicit_wins_and_must_hold_atlas_json(self) -> None:
        self.assertEqual(ar.find_atlas(str(self.atlas), self.tmp), (self.atlas, "--atlas"))
        with self.assertRaises(ar.Refused):
            ar.find_atlas(str(self.tmp), self.tmp)

    def test_env_root_comes_before_the_working_directory(self) -> None:
        other = make_atlas(self.tmp / "other-atlas", [], {})
        with no_env_root():
            os.environ[ar.ENV_ROOT] = str(other)
            self.assertEqual(ar.find_atlas(None, self.atlas)[0], other)

    def test_cwd_inside_atlas(self) -> None:
        sub = self.atlas / "atlas"
        with no_env_root():
            self.assertEqual(ar.find_atlas(None, sub)[0], self.atlas)

    def test_any_folder_with_atlas_json_is_an_atlas(self) -> None:
        bare = self.tmp / "handbook"
        bare.mkdir()
        (bare / "atlas.json").write_text("{}\n")
        with no_env_root():
            self.assertEqual(ar.find_atlas(None, bare)[0], bare)

    def test_linked_repo_from_context_json(self) -> None:
        project = self.context(self.tmp / "other-project", {
            "handbook": {"name": "handbook", "local": "${EXAMPLE_ATLAS_PATH}",
                         "url": "git@gitlab.example.com:example-group/handbook.git"},
            "tools": {"name": "tools", "local": "../other-project"},
        }, "EXAMPLE_ATLAS_PATH=../example-atlas\n")
        with no_env_root():
            root, how = ar.find_atlas(None, project / "src")
        self.assertEqual(root, self.atlas)
        self.assertIn("handbook", how)

    def test_several_linked_atlases_are_refused(self) -> None:
        make_atlas(self.tmp / "second-atlas", [], {})
        project = self.context(self.tmp / "other-project", {
            "one": {"local": "../example-atlas"}, "two": {"local": "../second-atlas"}})
        with no_env_root(), self.assertRaises(ar.Refused) as ctx:
            ar.find_atlas(None, project)
        self.assertIn("several atlases", str(ctx.exception))
        self.assertIn("--atlas", str(ctx.exception))

    def test_unset_variable_is_named(self) -> None:
        project = self.context(self.tmp / "other-project", {
            "handbook": {"local": "${EXAMPLE_UNSET_ATLAS_PATH}"}})
        with no_env_root(), self.assertRaises(ar.Refused) as ctx:
            ar.find_atlas(None, project)
        self.assertIn("EXAMPLE_UNSET_ATLAS_PATH", str(ctx.exception))

    def test_nothing_found(self) -> None:
        lone = self.tmp / "lone"
        lone.mkdir()
        with no_env_root(), self.assertRaises(ar.Refused):
            ar.find_atlas(None, lone)


class MissingIndex(Base):
    catalog = None

    def test_says_to_run_atlas_index(self) -> None:
        code, out = self.run_cli("check")
        self.assertEqual(code, 1)
        self.assertIn("atlas index", out)


class EmptyCatalog(Base):
    catalog: list = []
    names: dict = {}

    def test_every_mode_says_so_without_crashing(self) -> None:
        clone = make_clone(self.tmp / "src" / "fleetboard", f"{HOST}/example-group/tools/fleetboard.git")
        code, out = self.run_cli("scan", str(self.tmp / "src"))
        self.assertEqual(code, 0)
        self.assertIn("no repo entity yet", out)
        code, out = self.run_cli("add", FLEET, str(clone))
        self.assertEqual(code, 1)
        self.assertIn("no repo entity yet", out)
        code, out = self.run_cli("resolve", "fleetboard")
        self.assertEqual(code, 1)
        code, out = self.run_cli("check")
        self.assertEqual(code, 0)
        self.assertFalse(self.file.exists())


class AddRemove(Base):
    def setUp(self) -> None:
        super().setUp()
        self.fleet = make_clone(self.tmp / "src" / "fleetboard", f"{HOST}/example-group/tools/fleetboard.git")
        self.cabin1 = make_clone(self.tmp / "src" / "cabin",
                                 "git@gitlab.example.com:example-group/portal/Cabin_Portal_API.git")
        self.cabin2 = make_clone(self.tmp / "work" / "cabin-2",
                                 "https://gitlab.example.com/example-group/portal/cabin_portal_api")

    def test_dry_run_writes_nothing(self) -> None:
        code, out = self.run_cli("add", "FleetBoard", str(self.fleet))
        self.assertEqual(code, 0)
        self.assertIn("Dry run", out)
        self.assertFalse(self.file.exists())

    def test_add_second_checkout_then_remove_it(self) -> None:
        self.assertEqual(self.run_cli("add", CABIN, str(self.cabin1), "--write")[0], 0)
        self.assertEqual(self.local(), {CABIN: str(self.cabin1)})
        self.assertEqual(self.run_cli("add", "cabin-api", str(self.cabin2 / "."), "--write")[0], 0)
        self.assertEqual(self.local(), {CABIN: [str(self.cabin1), str(self.cabin2)]})
        self.run_cli("add", CABIN, str(self.cabin2), "--canonical", "--write")
        self.assertEqual(self.local()[CABIN][0], str(self.cabin2))
        self.assertEqual(self.run_cli("remove", CABIN, str(self.cabin2), "--write")[0], 0)
        self.assertEqual(self.local(), {CABIN: str(self.cabin1)})
        self.assertEqual(self.run_cli("remove", "Cabin Portal API", "--write")[0], 0)
        self.assertEqual(self.local(), {})

    def test_add_a_github_clone(self) -> None:
        hub = make_clone(self.tmp / "src" / "cli", "git@github.com:example-org/FleetBoard-CLI.git")
        code, out = self.run_cli("add", "fleetboard-cli", str(hub), "--write")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.local(), {HUB: str(hub)})
        self.assertEqual(self.run_cli("add", HUB, str(self.fleet))[0], 1)

    def test_add_refuses_a_clone_of_something_else(self) -> None:
        code, out = self.run_cli("add", FLEET, str(self.cabin1), "--write")
        self.assertEqual(code, 1)
        self.assertIn("not a clone of", out)
        self.assertFalse(self.file.exists())

    def test_add_refuses_a_non_repo_and_a_non_repo_entity(self) -> None:
        plain = self.tmp / "plain"
        plain.mkdir()
        self.assertEqual(self.run_cli("add", FLEET, str(plain))[0], 1)
        self.assertEqual(self.run_cli("add", "tool/example-tracker", str(self.fleet))[0], 1)

    def test_add_accepts_a_matching_upstream_remote(self) -> None:
        fork = make_clone(self.tmp / "fork", "git@gitlab.example.com:someone/fleetboard.git",
                          {"upstream": f"{HOST}/example-group/tools/fleetboard"})
        self.assertEqual(self.run_cli("add", FLEET, str(fork), "--write")[0], 0)

    def test_refuses_when_not_git_ignored(self) -> None:
        (self.atlas / ".gitignore").write_text("")
        code, out = self.run_cli("add", FLEET, str(self.fleet), "--write")
        self.assertEqual(code, 1)
        self.assertIn("not git-ignored", out)
        self.assertFalse(self.file.exists())

    def test_resolve_both_ways(self) -> None:
        self.run_cli("add", FLEET, str(self.fleet), "--write")
        code, out = self.run_cli("resolve", "fleetboard")
        self.assertEqual(code, 0)
        self.assertIn(f"{FLEET}\t{self.fleet}", out)
        (self.fleet / "src").mkdir()
        code, out = self.run_cli("resolve", str(self.fleet / "src"))
        self.assertEqual(code, 0)
        self.assertIn(f"mapped  {FLEET}", out)
        code, out = self.run_cli("resolve", str(self.cabin1))
        self.assertEqual(code, 0)
        self.assertIn(f"remote  {CABIN}", out)


class Scan(Base):
    def test_scan_proposes_then_writes(self) -> None:
        src = self.tmp / "src"
        fleet = make_clone(src / "group" / "fleetboard", f"{HOST}/example-group/tools/fleetboard.git")
        cabin = make_clone(src / "cabin", "git@gitlab.example.com:example-group/portal/cabin_portal_api.git")
        make_clone(src / "node_modules" / "dep", f"{HOST}/example-group/tools/fleetboard.git")
        make_clone(src / "tmp" / "shallow", f"{HOST}/example-group/tools/fleetboard.git")
        make_clone(src / "a" / "b" / "c" / "d" / "e" / "deep", f"{HOST}/example-group/tools/fleetboard.git")
        make_clone(src / "personal", "git@gitlab.example.com:someone/scratch.git")
        hub_other = make_clone(src / "hub-other", "https://github.com/example-org/other-tool.git")
        make_clone(src / "elsewhere", "https://code.example.org/x/y.git")
        make_clone(src / "nothing", None)
        moved = make_clone(src / "moved", f"{HOST}/example-group/legacy/cabin-api.git")

        code, out = self.run_cli("scan", str(src))
        self.assertEqual(code, 0)
        self.assertIn(f"{FLEET}\t{fleet}", out)
        self.assertIn(f"{CABIN}\t{cabin}", out)
        for skipped in ("node_modules", "shallow", "deep"):
            self.assertNotIn(skipped, out)
        self.assertIn("no entity", out)
        # github.com is a forge of atlas.json: a known host, even with no entity on it yet.
        self.assertIn(f"{hub_other}\tremote github.com/example-org/other-tool: no entity", out)
        self.assertIn("host not in the atlas", out)
        self.assertIn("no remote", out)
        self.assertIn(f"{moved}\tremote", out)
        self.assertIn("former path of", out)
        self.assertFalse(self.file.exists())

        self.assertEqual(self.run_cli("scan", str(src), "--only", FLEET, "--write")[0], 0)
        self.assertEqual(self.local(), {FLEET: str(fleet)})
        code, out = self.run_cli("scan", str(src), "--write")
        self.assertEqual(self.local(), {CABIN: str(cabin), FLEET: str(fleet)})
        code, out = self.run_cli("scan", str(src))
        self.assertIn("Already recorded: 2", out)
        self.assertIn("Nothing to propose", out)


class Check(Base):
    def test_reports_missing_moved_and_renamed(self) -> None:
        fleet = make_clone(self.tmp / "fleetboard", f"{HOST}/example-group/tools/fleetboard.git")
        cabin = make_clone(self.tmp / "cabin", f"{HOST}/example-group/portal/cabin_portal_api.git")
        self.file.write_text(json.dumps({
            FLEET: [str(fleet), "/path/to/gone"],
            "repo/example-group/legacy/cabin-api": str(cabin),
            "repo/example-group/never-existed": "/path/to/never",
        }))
        sh("git", "remote", "set-url", "origin", f"{HOST}/example-group/other.git", cwd=fleet)
        code, out = self.run_cli("check")
        self.assertEqual(code, 1)
        self.assertIn("/path/to/gone: path no longer exists", out)
        self.assertIn("remote no longer matches", out)
        self.assertIn(f"now an alias of {CABIN}", out)
        self.assertIn(f"fix: add {CABIN} {cabin}", out)
        self.assertIn("fix: remove repo/example-group/legacy/cabin-api", out)
        self.assertIn("no such entity", out)

    def test_clean_file_passes(self) -> None:
        fleet = make_clone(self.tmp / "fleetboard", f"{HOST}/example-group/tools/fleetboard")
        self.file.write_text(json.dumps({FLEET: str(fleet)}))
        code, out = self.run_cli("check")
        self.assertEqual(code, 0)
        self.assertIn(f"{FLEET}  OK", out)


# --- the atlas home (ADR 0012) ------------------------------------------------------------


def install_fake(home: Path, key: str, catalog: list[dict], names: dict, public: bool = False) -> Path:
    """A minimal installed export, as `atlas home install` lays it out."""
    folder = home / key
    version = folder / "versions" / "2026.12.19.1"
    if public:
        (version / "entities").mkdir(parents=True)
        cat = [{"id": e["id"], "type": e["type"], "aliases": e["fields"].get("aliases", []),
                "title": e["fields"].get("title", "")} for e in catalog]
        (version / "catalogue.json").write_text(json.dumps({"entities": cat}))
        repos = [{"id": e["id"], "type": "repo", "fields": e["fields"]} for e in catalog if e["type"] == "repo"]
        (version / "entities" / "repo.json").write_text(json.dumps({"type": "repo", "entities": repos}))
    else:
        (version / "index").mkdir(parents=True)
        (version / "index" / "catalog.jsonl").write_text("".join(json.dumps(e) + "\n" for e in catalog))
        (version / "index" / "names.json").write_text(json.dumps(names))
    os.symlink("versions/2026.12.19.1", folder / "current")
    (folder / "installed.json").write_text(json.dumps(
        {"atlas": key, "channel": "public" if public else "private", "version": "2026.12.19.1"}))
    return folder


class Home(Base):
    def setUp(self) -> None:
        super().setUp()
        self.home = self.tmp / "okf-home"
        self._old_home = os.environ.get(ar.ENV_HOME)
        os.environ[ar.ENV_HOME] = str(self.home)
        self.folder = install_fake(self.home, "example-atlas", CATALOG, NAMES)
        self.home_file = self.folder / ar.LOCAL_FILE
        self.fleet = make_clone(self.tmp / "src" / "fleetboard", f"{HOST}/example-group/tools/fleetboard.git")
        self.outside = self.tmp / "elsewhere"
        self.outside.mkdir()

    def tearDown(self) -> None:
        if self._old_home is None:
            os.environ.pop(ar.ENV_HOME, None)
        else:
            os.environ[ar.ENV_HOME] = self._old_home
        super().tearDown()

    def cli_in(self, cwd: Path, *argv: str) -> tuple[int, str]:
        old = os.getcwd()
        os.chdir(cwd)
        try:
            with no_env_root():
                return self.run_cli(*argv, atlas=False)
        finally:
            os.chdir(old)

    def test_outside_any_clone_the_only_installed_atlas_is_used(self) -> None:
        code, out = self.cli_in(self.outside, "add", "fleetboard", str(self.fleet), "--write")
        self.assertEqual(code, 0, out)
        self.assertIn("the only atlas installed", out)
        self.assertEqual(json.loads(self.home_file.read_text()), {FLEET: str(self.fleet)})
        self.assertFalse(self.file.exists())
        code, out = self.cli_in(self.outside, "resolve", "fleetboard")
        self.assertIn(str(self.fleet), out)
        code, out = self.cli_in(self.outside, "check")
        self.assertEqual(code, 0, out)

    def test_inside_the_clone_the_home_copy_wins(self) -> None:
        code, out = self.cli_in(self.atlas, "add", FLEET, str(self.fleet), "--write")
        self.assertEqual(code, 0, out)
        self.assertIn("installed in", out)
        self.assertTrue(self.home_file.is_file())
        self.assertFalse(self.file.exists())

    def test_old_root_file_is_reported(self) -> None:
        self.file.write_text(json.dumps({FLEET: str(self.fleet)}))
        code, out = self.cli_in(self.atlas, "check")
        self.assertIn("still at the atlas root and is not read", out)

    def test_atlas_key_and_several_installed(self) -> None:
        install_fake(self.home, "second-atlas", CATALOG, NAMES)
        code, out = self.cli_in(self.outside, "check")
        self.assertEqual(code, 1)
        self.assertIn("several atlases are installed", out)
        code, out = self.cli_in(self.outside, "--atlas", "second-atlas", "add", FLEET, str(self.fleet), "--write")
        self.assertEqual(code, 0, out)
        self.assertTrue((self.home / "second-atlas" / ar.LOCAL_FILE).is_file())

    def test_public_install_is_read_from_the_catalogue(self) -> None:
        shutil.rmtree(self.home)
        install_fake(self.home, "example-atlas", CATALOG, NAMES, public=True)
        code, out = self.cli_in(self.outside, "add", "FleetBoard", str(self.fleet), "--write")
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads(self.home_file.read_text()), {FLEET: str(self.fleet)})

    def test_scan_works_outside_a_clone(self) -> None:
        code, out = self.cli_in(self.outside, "scan", str(self.tmp / "src"))
        self.assertEqual(code, 0, out)
        self.assertIn(f"{FLEET}\t{self.fleet}", out)

    def test_home_inside_a_git_tree_is_refused(self) -> None:
        (self.home / ".git").mkdir()
        code, out = self.cli_in(self.outside, "add", FLEET, str(self.fleet), "--write")
        self.assertEqual(code, 1)
        self.assertIn("Git working tree", out)

    def test_root_pointer_is_followed_when_not_installed(self) -> None:
        shutil.rmtree(self.home)
        target = self.tmp / "moved" / "local-repos.json"
        self.file.write_text(json.dumps({ar.POINTER_KEY: str(target)}) + "\n")
        code, out = self.run_cli("add", FLEET, str(self.fleet), "--write")
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads(target.read_text()), {FLEET: str(self.fleet)})
        self.assertIn(ar.POINTER_KEY, self.file.read_text())


if __name__ == "__main__":
    unittest.main()
