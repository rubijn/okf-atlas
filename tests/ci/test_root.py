"""Tests for ci/lib/root.py and the --root option of the ci/ tools."""
import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

CI = Path(__file__).resolve().parents[1]

from okf_atlas.ci.lib import root as R  # noqa: E402
from okf_atlas.ci import scan_secrets as S  # noqa: E402
from okf_atlas.ci import validate as V  # noqa: E402

REPO = Path(__file__).resolve().parents[1] / "fixtures" / "example-atlas"   # the fictional test atlas


def make_atlas(base: Path) -> Path:
    (base / "atlas").mkdir(parents=True)
    (base / "atlas" / "index.md").write_text("---\nokf_version: \"0.2\"\n---\n", encoding="utf-8")
    (base / "atlas.json").write_text((REPO / "atlas.json").read_text(encoding="utf-8"),
                                     encoding="utf-8")
    return base


@contextlib.contextmanager
def cwd(path: Path):
    """Run in `path`, without $OKF_ATLAS_ROOT, so the root is found from there."""
    old, env = Path.cwd(), os.environ.pop("OKF_ATLAS_ROOT", None)
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(old)
        if env is not None:
            os.environ["OKF_ATLAS_ROOT"] = env


class FindRootTests(unittest.TestCase):
    def test_explicit_root(self):
        with tempfile.TemporaryDirectory() as d:
            make_atlas(Path(d))
            self.assertEqual(R.find_root(Path(d)), Path(d).resolve())

    def test_explicit_root_without_bundle_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(R.RootError):
                R.find_root(Path(d))

    def test_found_from_a_subfolder(self):
        with tempfile.TemporaryDirectory() as d:
            make_atlas(Path(d))
            sub = Path(d) / "atlas" / "repo" / "deep"
            sub.mkdir(parents=True)
            self.assertEqual(R.find_root(start=sub), Path(d).resolve())

    def test_found_from_the_working_directory(self):
        with tempfile.TemporaryDirectory() as d:
            make_atlas(Path(d))
            with cwd(Path(d) / "atlas"):
                self.assertEqual(R.find_root(), Path(d).resolve())

    def test_none_found(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(R.RootError):
                R.find_root(start=Path(d))


class ToolsTests(unittest.TestCase):
    def run_quiet(self, fn, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = fn(argv)
        return code, out.getvalue(), err.getvalue()

    def test_validate_outside_an_atlas_needs_root(self):
        with tempfile.TemporaryDirectory() as d, cwd(Path(d)):
            code, _, err = self.run_quiet(V.main, ["--examples"])
            self.assertEqual(code, 2)
            self.assertIn("no atlas root", err)
            code, _, _ = self.run_quiet(V.main, ["--examples", "--root", str(REPO),
                                                 "--now", "2026-11-14T00:00:00Z"])
            self.assertEqual(code, 0)

    def test_scan_default_scope_needs_a_root(self):
        with tempfile.TemporaryDirectory() as d, cwd(Path(d)):
            code, _, err = self.run_quiet(S.main, [])
            self.assertEqual(code, 2)
            self.assertIn("no atlas root", err)

    def test_scan_explicit_paths_outside_an_atlas(self):
        with tempfile.TemporaryDirectory() as d, cwd(Path(d)):
            (Path(d) / "clean.md").write_text("nothing here\n", encoding="utf-8")
            code, _, _ = self.run_quiet(S.main, ["clean.md"])
            self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
