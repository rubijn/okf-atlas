"""Tests of zones, cross-atlas relations and link layers (ADR 0012, amendment of 2026-12-20), on
four fictional atlases copied from tests/fixtures/example-atlas, installed in a temporary
$OKF_ATLAS_HOME:

    example-atlas   zone team    (rank 1, side alpha)
    deep-atlas      zone sealed  (rank 2, side alpha)   cites example-atlas and open-atlas
    side-atlas      zone own     (rank 1, side beta)
    open-atlas      zone open    (rank 0, no side)       a public atlas

    python3 -m unittest tests.home.test_zones_links -v
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from okf_atlas import cli as top_cli
from okf_atlas.ci import build_exports
from okf_atlas.ci.lib import config as config_mod
from okf_atlas.ci.lib.zones import Zone, all_flow, may_flow, most_restricted
from okf_atlas.home import cli, links, lookup, store
from tests import FIXTURE_ATLAS

NOW = datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)
FLEET = "repo/example-group/tools/fleetboard"
SUITE = "product/fleetboard-suite"
ZONES = {
    "example-atlas": {"name": "team", "rank": 1, "side": "alpha"},
    "deep-atlas": {"name": "sealed", "rank": 2, "side": "alpha"},
    "side-atlas": {"name": "own", "rank": 1, "side": "beta"},
    "open-atlas": {"name": "open", "rank": 0},
}


class Flow(unittest.TestCase):
    def test_rule(self) -> None:
        team, sealed = Zone("team", 1, "alpha"), Zone("sealed", 2, "alpha")
        own, open_ = Zone("own", 1, "beta"), Zone("open", 0)
        self.assertTrue(may_flow(team, sealed))
        self.assertFalse(may_flow(sealed, team))         # higher rank
        self.assertFalse(may_flow(team, own))            # other side
        self.assertTrue(may_flow(open_, own) and may_flow(open_, team))   # no side
        self.assertFalse(may_flow(team, Zone("wide", 5)))  # a side never flows to no side
        self.assertEqual(most_restricted([team, own, open_]), own)   # tie: by side name
        self.assertEqual(most_restricted([team, sealed]), sealed)
        self.assertFalse(all_flow([team, own], sealed))

    def test_config_keys(self) -> None:
        cfg = json.loads((FIXTURE_ATLAS / "atlas.json").read_text())
        parsed = config_mod.parse({**cfg, "name": "deep-atlas", "citation_prefix": "deep-atlas",
                                   "zone": ZONES["deep-atlas"],
                                   "cites": {"example-atlas": ZONES["example-atlas"]}}, FIXTURE_ATLAS)
        self.assertEqual(parsed.zone, Zone("sealed", 2, "alpha"))
        self.assertEqual(parsed.cites["example-atlas"].side, "alpha")
        for bad in ({"zone": {"name": "x"}}, {"zone": {"name": "x", "rank": -1}},
                    {"cites": {"example-atlas": ZONES["example-atlas"]}},          # no own zone
                    {"zone": ZONES["example-atlas"], "cites": {"example-atlas": ZONES["open-atlas"]}}):
            with self.assertRaises(config_mod.ConfigError, msg=bad):
                config_mod.parse({**cfg, **bad}, FIXTURE_ATLAS)


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name).resolve()
        self.home = self.tmp / "home"
        self._env = {k: os.environ.get(k) for k in ("OKF_ATLAS_HOME", "HOME", "OKF_ATLAS_ROOT")}
        os.environ["OKF_ATLAS_HOME"] = str(self.home)
        os.environ["HOME"] = str(self.tmp / "user")
        self._cwd = os.getcwd()

    def tearDown(self) -> None:
        os.chdir(self._cwd)
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        store.make_writable(self.home)
        self._tmp.cleanup()

    def atlas(self, key: str, zone: bool = True, cites: tuple = (), part_of: tuple = ()) -> Path:
        """A copy of the fixture atlas named `key`; `part_of` adds relation targets to fleetboard."""
        root = self.tmp / key
        shutil.copytree(FIXTURE_ATLAS, root)
        cfg = json.loads((root / "atlas.json").read_text())
        cfg["name"] = cfg["citation_prefix"] = key
        if zone:
            cfg["zone"] = ZONES[key]
        if cites:
            cfg["cites"] = {c: ZONES[c] for c in cites}
        (root / "atlas.json").write_text(json.dumps(cfg, indent=2))
        if part_of:
            f = root / "atlas" / f"{FLEET}.md"
            extra = "".join(f"  - {t}\n" for t in part_of)
            f.write_text(f.read_text().replace(f"part_of:\n  - {SUITE}\n", f"part_of:\n  - {SUITE}\n{extra}"))
        return root

    def atlas_cmd(self, root: Path, *argv: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = top_cli.main(["--root", str(root), *argv])
        os.chdir(self._cwd)
        return code, out.getvalue()

    def export(self, root: Path) -> Path:
        code, out = self.atlas_cmd(root, "index")
        self.assertEqual(code, 0, out)
        cfg = config_mod.load(root)
        build_exports.build("2026.12.20.1", root / "atlas", root / "schemas", root / "index",
                            root / "exports", atlas_name=cfg.name,
                            zone=cfg.zone.as_dict() if cfg.zone else None)
        return root / "exports"

    def home_cmd(self, *argv: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = cli.main(list(argv), now=NOW)
        return code, out.getvalue()

    def install(self, root: Path, *extra: str) -> None:
        code, out = self.home_cmd("install", str(self.export(root)), "--no-agent-files", *extra)
        self.assertEqual(code, 0, out)

    def write_links(self, relations: list, atlases=("example-atlas", "side-atlas"),
                    name: str = "bridge") -> Path:
        path = self.tmp / "links" / f"{name}.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps({"link_layer": 1, "name": name,
                                    "atlases": {a: ZONES.get(a, {"name": "far", "rank": 3})
                                                for a in atlases},
                                    "relations": relations}))
        return path


class CrossAtlasCheck(Base):
    def test_relation_into_a_more_restricted_zone_of_the_same_side_is_accepted(self) -> None:
        deep = self.atlas("deep-atlas", cites=("example-atlas", "open-atlas"),
                          part_of=(f"example-atlas:{SUITE}", "open-atlas:product/open-suite"))
        code, out = self.atlas_cmd(deep, "check")
        self.assertNotIn("relation-cross-atlas", out)
        self.assertEqual(code, 0, out)

    def test_relation_from_another_side_or_a_higher_rank_is_refused(self) -> None:
        ex = self.atlas("example-atlas", cites=("side-atlas", "deep-atlas"),
                        part_of=(f"side-atlas:{SUITE}", f"deep-atlas:{SUITE}"))
        code, out = self.atlas_cmd(ex, "check")
        self.assertEqual(code, 1, out)
        self.assertIn("may not flow into this atlas's zone team (rank 1, side alpha)", out)
        self.assertIn("own (rank 1, side beta)", out)
        self.assertIn("sealed (rank 2, side alpha)", out)
        self.assertIn("[relation-cross-atlas]", out)

    def test_undeclared_cited_atlas_and_own_key_are_refused(self) -> None:
        ex = self.atlas("example-atlas", part_of=(f"open-atlas:{SUITE}", f"example-atlas:{SUITE}"))
        code, out = self.atlas_cmd(ex, "validate")
        self.assertEqual(code, 1, out)
        self.assertIn("is not declared in cites", out)
        self.assertIn("names this atlas; write the bare ID", out)

    def test_the_type_still_applies(self) -> None:
        deep = self.atlas("deep-atlas", cites=("example-atlas",),
                          part_of=(f"example-atlas:{FLEET}",))
        code, out = self.atlas_cmd(deep, "check")
        self.assertEqual(code, 1, out)

    def test_index_and_exports(self) -> None:
        deep = self.atlas("deep-atlas", cites=("example-atlas",), part_of=(f"example-atlas:{SUITE}",))
        exports = self.export(deep)
        rel = [json.loads(l) for l in (deep / "index" / "relations.jsonl").read_text().splitlines()]
        self.assertIn({"target": f"example-atlas:{SUITE}", "field": "part_of", "source": FLEET}, rel)
        desc = json.loads((exports / "private" / "latest.json").read_text())
        self.assertEqual(desc["zone"], ZONES["deep-atlas"])
        self.assertEqual(desc["format_version"], "2.1")
        self.install(deep)
        info = json.loads((self.home / "deep-atlas" / "installed.json").read_text())
        self.assertEqual(info["zone"], ZONES["deep-atlas"])
        # The public export keeps only the relations inside the atlas.
        self.home_cmd("uninstall", "deep-atlas", "--yes")
        self.home_cmd("install", str(exports / "public"), "--no-agent-files")
        hit = lookup.lookup(self.home, FLEET, None, NOW)[0]
        self.assertEqual([r["citation"] for r in hit["relations_out"]], [f"deep-atlas:{SUITE}"])


class LinksAndLookup(Base):
    def setUp(self) -> None:
        super().setUp()
        self.install(self.atlas("example-atlas"))
        self.install(self.atlas("side-atlas"))
        self.install(self.atlas("deep-atlas", cites=("example-atlas",), part_of=(f"example-atlas:{SUITE}",)))
        self.install(self.atlas("open-atlas"), "--channel", "public")

    def test_cross_atlas_relation_in_both_directions(self) -> None:
        hit = lookup.lookup(self.home, f"example-atlas:{SUITE}", None, NOW)[0]
        incoming = [(r["citation"], r["via"]) for r in hit["relations_in"]]
        self.assertIn((f"deep-atlas:{FLEET}", "deep-atlas"), incoming)
        self.assertIn((f"example-atlas:{FLEET}", "example-atlas"), incoming)
        hit = lookup.lookup(self.home, f"deep-atlas:{FLEET}", None, NOW)[0]
        self.assertIn((f"example-atlas:{SUITE}", "deep-atlas", True),
                      [(r["citation"], r["via"], r["found"]) for r in hit["relations_out"]])

    def test_link_layer_merged_both_ways(self) -> None:
        layer = self.write_links([{"source": f"side-atlas:{FLEET}", "field": "part_of",
                                   "target": f"example-atlas:{SUITE}", "note": "fictional"}])
        code, out = self.home_cmd("links", "install", str(layer))
        self.assertEqual(code, 0, out)
        self.assertIn("zone own (rank 1, side beta)", out)
        hit = lookup.lookup(self.home, f"example-atlas:{SUITE}", None, NOW)[0]
        self.assertIn((f"side-atlas:{FLEET}", "links:bridge"),
                      [(r["citation"], r["via"]) for r in hit["relations_in"]])
        code, out = self.home_cmd("lookup", f"side-atlas:{FLEET}")
        self.assertIn(f"->           part_of: example-atlas:{SUITE}  FleetBoard suite  [via links:bridge]", out)
        code, out = self.home_cmd("lookup", f"side-atlas:{FLEET}", "--json")
        rel = [r for r in json.loads(out)[0]["relations_out"] if r["via"] == "links:bridge"]
        self.assertEqual(rel[0]["atlas"], "example-atlas")
        info = json.loads((self.home / "links" / "bridge" / "installed.json").read_text())
        self.assertEqual(info["zone"], ZONES["side-atlas"])   # the most restricted end
        code, out = self.home_cmd("links", "status")
        self.assertIn("links bridge: 1 relation(s) between example-atlas, side-atlas", out)
        code, out = self.home_cmd("links", "uninstall", "bridge")
        self.assertEqual(code, 0, out)
        hit = lookup.lookup(self.home, f"example-atlas:{SUITE}", None, NOW)[0]
        self.assertNotIn("links:bridge", [r["via"] for r in hit["relations_in"]])

    def test_target_whose_atlas_is_not_installed(self) -> None:
        layer = self.write_links([{"source": f"example-atlas:{FLEET}", "field": "part_of",
                                   "target": "far-atlas:tool/example-far-tool"}],
                                 atlases=("example-atlas", "far-atlas"), name="far-links")
        code, out = self.home_cmd("links", "install", str(layer))
        self.assertEqual(code, 0, out)
        code, out = self.home_cmd("lookup", f"example-atlas:{FLEET}")
        self.assertEqual(code, 0, out)
        self.assertIn("far-atlas:tool/example-far-tool  (atlas not installed here)  [via links:far-links]", out)
        hit = lookup.lookup(self.home, f"example-atlas:{FLEET}", None, NOW)[0]
        far = [r for r in hit["relations_out"] if r["atlas"] == "far-atlas"][0]
        self.assertFalse(far["installed"])

    def test_agents_md_zones_layers_and_flows(self) -> None:
        self.home_cmd("links", "install", str(self.write_links([
            {"source": f"side-atlas:{FLEET}", "field": "part_of", "target": f"example-atlas:{SUITE}"}])))
        text = (self.home / "AGENTS.md").read_text()
        self.assertIn("| `deep-atlas` | `deep-atlas:` | sealed (2, alpha) |", text)
        self.assertIn("| `open-atlas` | `open-atlas:` | open (0) |", text)
        self.assertIn("| `bridge` | `example-atlas`, `side-atlas` | own (1, beta) | 1 |", text)
        self.assertIn("| atlas `example-atlas` | team (1, alpha), sealed (2, alpha) |", text)
        self.assertIn("| atlas `deep-atlas` | sealed (2, alpha) |", text)
        self.assertIn("| atlas `open-atlas` | open (0), team (1, alpha), own (1, beta), sealed (2, alpha) |", text)
        self.assertIn("| link layer `bridge` | none of the installed zones |", text)
        self.assertIn("Never write there a name, ID, citation, entity body or fact", text)
        self.assertIn("ask the user for its zone", text)

    def test_undeclared_zone_is_the_most_restricted_installed(self) -> None:
        self.install(self.atlas("plain-atlas", zone=False))
        code, out = self.home_cmd("status")
        self.assertIn("plain-atlas: 2026.12.20.1 (private), zone none declared: treated as the most "
                      "restricted installed, sealed (rank 2, side alpha)", out)
        hit = lookup.lookup(self.home, "plain-atlas:" + FLEET, None, NOW)[0]
        self.assertEqual(hit["zone"], {"name": "sealed", "rank": 2, "side": "alpha", "declared": False})


class LinkLayerChecks(Base):
    def test_problems_are_listed_and_nothing_installed(self) -> None:
        layer = self.write_links([
            {"source": FLEET, "field": "part_of", "target": f"example-atlas:{SUITE}"},
            {"source": f"side-atlas:{FLEET}", "field": "owns", "target": f"example-atlas:{SUITE}"},
            {"source": f"side-atlas:{FLEET}", "field": "part_of", "target": "example-atlas:cloud-account/x"},
            {"source": f"side-atlas:{FLEET}", "field": "part_of", "target": f"side-atlas:{SUITE}"},
            {"source": f"side-atlas:{FLEET}", "field": "part_of", "target": f"nowhere-atlas:{SUITE}"},
        ])
        code, out = self.home_cmd("links", "check", str(layer))
        self.assertEqual(code, 1)
        for msg in ("is not qualified as <atlas>:<id>", "'owns' is not a relation of a repo",
                    "points to service, tool, product, not to a cloud-account", "both ends are in side-atlas",
                    "atlas 'nowhere-atlas' is not declared in atlases"):
            self.assertIn(msg, out)
        code, out = self.home_cmd("links", "install", str(layer))
        self.assertEqual(code, 1)
        self.assertFalse((self.home / "links").exists())

    def test_folder_source_and_check_ok(self) -> None:
        layer = self.write_links([{"source": f"side-atlas:{FLEET}", "field": "part_of",
                                   "target": f"example-atlas:{SUITE}"}])
        folder = layer.parent / "repo"
        folder.mkdir()
        shutil.copy(layer, folder / "links.json")
        code, out = self.home_cmd("links", "check", folder.as_uri())
        self.assertEqual(code, 0, out)
        self.assertIn("valid link layer bridge", out)
        repo_to_repo = self.write_links([{"source": f"side-atlas:{FLEET}", "field": "depends_on",
                                          "target": f"example-atlas:{FLEET}"}])
        code, out = self.home_cmd("links", "check", str(repo_to_repo))
        self.assertEqual(code, 0, out)
        self.assertEqual(links.check({"link_layer": 2}), [
            "links.json: keys are atlases, link_layer, name, relations"])


if __name__ == "__main__":
    unittest.main()
