"""Tests of plugins/atlas/hooks/atlas_home_status.py, the opt-in stale-install hook (ADR 0012).

    python3 -m unittest tests.plugin.test_atlas_home_hook -v
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / "plugins" / "atlas" / "hooks" / "atlas_home_status.py"


class Hook(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name)
        now = datetime.now(timezone.utc)
        for key, days in (("example-atlas", 9), ("second-atlas", 1)):
            (self.home / key).mkdir()
            stamp = (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
            (self.home / key / "installed.json").write_text(json.dumps({"checked_at": stamp}))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def run_hook(self, opt_in: bool) -> subprocess.CompletedProcess:
        env = {**os.environ, "OKF_ATLAS_HOME": str(self.home)}
        env.pop("OKF_ATLAS_HOME_HOOK", None)
        if opt_in:
            env["OKF_ATLAS_HOME_HOOK"] = "1"
        return subprocess.run([sys.executable, str(HOOK)], env=env, capture_output=True, text=True)

    def test_silent_unless_opted_in(self) -> None:
        r = self.run_hook(False)
        self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_names_only_stale_installs(self) -> None:
        r = self.run_hook(True)
        self.assertEqual(r.returncode, 0)
        self.assertIn("example-atlas atlas install was checked 9 day(s) ago", r.stdout)
        self.assertNotIn("second-atlas", r.stdout)

    def test_registered_in_hooks_json(self) -> None:
        hooks = json.loads((HOOK.parent / "hooks.json").read_text())
        cmd = hooks["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        self.assertIn("hooks/atlas_home_status.py", cmd)


if __name__ == "__main__":
    unittest.main()
