"""Tests of the `atlas` command itself (okf_atlas/cli.py)."""
import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path

import okf_atlas
from okf_atlas import cli


class EnginePathTests(unittest.TestCase):
    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_prints_the_engine_folder_outside_any_atlas(self):
        old = Path.cwd()
        with tempfile.TemporaryDirectory() as d:
            os.chdir(d)
            try:
                code, out, err = self.run_cli("engine-path")
            finally:
                os.chdir(old)
        self.assertEqual((code, err), (0, ""))
        folder = Path(out.strip())
        self.assertEqual(folder, Path(okf_atlas.__file__).resolve().parent)
        for name in ("schemas/entity-writing-guide.md", "schemas/repo.schema.json",
                     "schemas/log-format.md", "collect/gitlab/fields.json",
                     "collect/github/fields.json"):
            self.assertTrue((folder / name).is_file(), name)

    def test_takes_no_argument(self):
        code, out, _err = self.run_cli("engine-path", "extra")
        self.assertEqual((code, out), (2, ""))


if __name__ == "__main__":
    unittest.main()
