"""Tests for ci/lib/overlay.py (schemas/overlay.json, ADR 0001, decision 8)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

CI = Path(__file__).resolve().parents[1]

from okf_atlas.ci.lib import overlay as O  # noqa: E402
from okf_atlas.ci.lib import schemas as schema_lib  # noqa: E402

BASE = {
    "common": {"properties": {"lifecycle": {"enum": ["active", "unknown"]}}},
    "tool": {"properties": {"origin": {"enum": ["internal", "unknown"]},
                            "url": {"type": "string"}}},
    "service": {"properties": {"kind": {"enum": ["api", "worker"]}}},
}


def write(d: Path, data) -> Path:
    (d / O.FILE).write_text(json.dumps(data), encoding="utf-8")
    return d


class LoadTests(unittest.TestCase):
    def test_no_file(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(O.load(d), {})

    def test_good(self):
        with tempfile.TemporaryDirectory() as d:
            write(Path(d), {"overlay": 1, "enum": {"tool.origin": ["example"]}})
            self.assertEqual(O.load(d), {("tool", "origin"): ("example",)})

    def test_bad(self):
        for data in ({"overlay": 2, "enum": {}}, {"overlay": 1}, {"overlay": 1, "enum": [],},
                     {"overlay": 1, "enum": {"origin": ["x"]}},
                     {"overlay": 1, "enum": {"tool.origin": []}},
                     {"overlay": 1, "enum": {"tool.origin": ["x", "x"]}},
                     {"overlay": 1, "enum": {"tool.a.b": ["x"]}}):
            with tempfile.TemporaryDirectory() as d:
                write(Path(d), data)
                with self.assertRaises(O.OverlayError, msg=data):
                    O.load(d)


class ApplyTests(unittest.TestCase):
    def test_inserted_before_unknown_and_base_untouched(self):
        out = O.apply(BASE, {("tool", "origin"): ("example",), ("service", "kind"): ("x",)})
        self.assertEqual(out["tool"]["properties"]["origin"]["enum"],
                         ["internal", "example", "unknown"])
        self.assertEqual(out["service"]["properties"]["kind"]["enum"], ["api", "worker", "x"])
        self.assertEqual(BASE["tool"]["properties"]["origin"]["enum"], ["internal", "unknown"])
        self.assertIs(out["common"], BASE["common"])

    def test_common(self):
        out = O.apply(BASE, {("common", "lifecycle"): ("frozen",)})
        self.assertEqual(out["common"]["properties"]["lifecycle"]["enum"],
                         ["active", "frozen", "unknown"])

    def test_refused(self):
        for added in ({("nope", "origin"): ("x",)}, {("tool", "nope"): ("x",)},
                      {("tool", "url"): ("x",)}, {("tool", "origin"): ("internal",)}):
            with self.assertRaises(O.OverlayError, msg=added):
                O.apply(BASE, added)


class RepositoryTests(unittest.TestCase):
    """The overlay of the test atlas fits the engine's base schemas."""

    def test_overlay_of_this_atlas(self):
        from tests import FIXTURE_ATLAS
        from okf_atlas.ci.lib.schema_home import BASE_DIR
        added = O.load(FIXTURE_ATLAS / "schemas")
        self.assertTrue(added)
        docs = {p.name[: -len(".schema.json")]: json.loads(p.read_text(encoding="utf-8"))
                for p in BASE_DIR.glob("*.schema.json")}
        O.apply(docs, added)

    def test_digest_covers_the_overlay(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "tool.schema.json").write_text("{}", encoding="utf-8")
            before = schema_lib.schemas_digest(d)
            write(Path(d), {"overlay": 1, "enum": {"tool.origin": ["example"]}})
            self.assertNotEqual(schema_lib.schemas_digest(d), before)


if __name__ == "__main__":
    unittest.main()
