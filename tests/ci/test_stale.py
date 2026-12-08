"""Tests for ci/lib/stale.py. Fictional values only."""
import json
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1] / "fixtures" / "example-atlas"   # the fictional test atlas
from okf_atlas.ci.lib import stale  # noqa: E402

SCHEMAS = REPO / "schemas"
UTC = timezone.utc


class LoadThresholdsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        for p in SCHEMAS.glob("*.schema.json"):
            shutil.copy(p, self.tmp / p.name)
        self.good = json.loads((SCHEMAS / "stale-thresholds.json").read_text(encoding="utf-8"))

    def write(self, data):
        text = data if isinstance(data, str) else json.dumps(data)
        (self.tmp / "stale-thresholds.json").write_text(text, encoding="utf-8")

    def fails(self, data, fragment):
        self.write(data)
        with self.assertRaises(stale.StaleError) as cm:
            stale.load_thresholds(self.tmp)
        self.assertIn(fragment, str(cm.exception))

    def test_shipped_file(self):
        t = stale.load_thresholds(SCHEMAS)
        self.assertEqual(t, {"alert": 90, "cloud-account": 180, "deployment": 90,
                             "hosting-site": 180, "product": 365, "repo": 180,
                             "service": 180, "tool": 365})

    def test_comment_is_optional(self):
        self.write({"thresholds": self.good["thresholds"]})
        self.assertEqual(stale.load_thresholds(self.tmp), self.good["thresholds"])

    def test_missing_file(self):
        with self.assertRaises(stale.StaleError):
            stale.load_thresholds(self.tmp)

    def test_not_json(self):
        self.fails("{", "not valid JSON")

    def test_not_an_object(self):
        self.fails("[]", "JSON object")

    def test_unknown_top_level_key(self):
        self.fails({**self.good, "extra": 1}, "unknown key")

    def test_flat_table_rejected(self):
        self.fails(self.good["thresholds"], "unknown key")

    def test_thresholds_not_an_object(self):
        self.fails({"thresholds": [1]}, "'thresholds' must be an object")

    def test_unknown_type(self):
        t = dict(self.good["thresholds"], gadget=30)
        self.fails({"thresholds": t}, "unknown entity type")

    def test_missing_type(self):
        t = dict(self.good["thresholds"])
        del t["tool"]
        self.fails({"thresholds": t}, "no threshold for type")

    def test_bad_values(self):
        for bad in ("90", 90.0, 0, -1, True, None, {"days": 90}):
            with self.subTest(bad=bad):
                t = dict(self.good["thresholds"], tool=bad)
                self.fails({"thresholds": t}, "positive integer")


class IsStaleTests(unittest.TestCase):
    NOW = datetime(2026, 11, 13, 10, 0, 0, tzinfo=UTC)

    def test_boundary_is_stale(self):
        self.assertTrue(stale.is_stale("2026-11-13T10:00:00+00:00", None, self.NOW))
        self.assertFalse(stale.is_stale("2026-11-13T10:00:01+00:00", None, self.NOW))

    def test_offsets_and_z(self):
        self.assertTrue(stale.is_stale("2026-11-13T11:00:00+01:00", "active", self.NOW))
        self.assertFalse(stale.is_stale("2026-11-13T10:00:01Z", "active", self.NOW))
        self.assertTrue(stale.is_stale("2026-11-13T10:00:00Z", "active", self.NOW))

    def test_decommissioned_exempt(self):
        self.assertFalse(stale.is_stale("2020-01-01T00:00:00Z", "decommissioned", self.NOW))

    def test_now_in_other_zone(self):
        now = datetime(2026, 11, 13, 11, 0, 0, tzinfo=timezone(timedelta(hours=1)))
        self.assertTrue(stale.is_stale("2026-11-13T10:00:00Z", None, now))

    def test_unparsable(self):
        for bad in ("2026-11-13", "2026-11-13T10:00:00", "soon", "", None, 5,
                    "2026-13-13T10:00:00Z"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                stale.is_stale(bad, None, self.NOW)

    def test_naive_now(self):
        with self.assertRaises(ValueError):
            stale.is_stale("2026-11-13T10:00:00Z", None, datetime(2026, 11, 13))


if __name__ == "__main__":
    unittest.main()
