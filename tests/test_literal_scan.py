"""Tests for tools/literal_scan.py. Every literal below is fictional."""
from __future__ import annotations

import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import literal_scan as ls  # noqa: E402

LIST = "# fictional company\nExample Corp\nexample-corp.test\n\nfleetboard\n"


class LiteralScan(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)

    def track(self, rel: str, text: str) -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        subprocess.run(["git", "add", rel], cwd=self.root, check=True)

    def run_scan(self, *argv, env=None):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = ls.main(["--root", str(self.root), *argv], env=env or {})
        return code, out.getvalue(), err.getvalue()

    def test_parse_skips_comments_and_blanks(self):
        self.assertEqual(ls.parse(LIST), ["Example Corp", "example-corp.test", "fleetboard"])

    def test_whole_token_case_insensitive(self):
        self.track("a.md", "Made at EXAMPLE CORP.\nfleetboards are fine\nsee example-corp.test/x\n")
        self.track("b.py", "x = 'fleetboard_v2'  # `_` joins a token\n")
        code, out, _ = self.run_scan(env={"COMPANY_LITERALS": LIST})
        self.assertEqual(code, 1)
        self.assertIn("a.md:1: company literal #1 of the list", out)
        self.assertIn("a.md:3: company literal #2 of the list", out)
        self.assertNotIn("a.md:2", out)
        self.assertNotIn("b.py", out)

    def test_never_prints_a_value(self):
        self.track("a.md", "Example Corp\n")
        code, out, err = self.run_scan(env={"COMPANY_LITERALS": LIST})
        self.assertEqual(code, 1)
        self.assertNotIn("Example Corp", out + err)

    def test_untracked_files_are_not_scanned(self):
        self.track("a.md", "clean\n")
        (self.root / "notes.local.md").write_text("Example Corp\n", encoding="utf-8")
        self.assertEqual(self.run_scan(env={"COMPANY_LITERALS": LIST})[0], 0)

    def test_list_from_a_file(self):
        self.track("a.md", "fleetboard\n")
        lst = self.root.parent / (self.root.name + "-list.txt")
        lst.write_text(LIST, encoding="utf-8")
        self.addCleanup(lst.unlink)
        self.assertEqual(self.run_scan("--file", str(lst))[0], 1)

    def test_commit_identity_is_checked(self):
        self.track("a.md", "clean\n")
        git = ["git", "-c", "user.name=someone", "-c", "user.email=dev@example-corp.test"]
        subprocess.run(git + ["commit", "-q", "-m", "x"], cwd=self.root, check=True)
        code, out, _ = self.run_scan(env={"COMPANY_LITERALS": LIST})
        self.assertEqual(code, 1)
        self.assertIn("company literal #2", out)
        self.assertNotIn("example-corp", out)

    def test_no_list_is_an_error(self):
        self.track("a.md", "clean\n")
        self.assertEqual(self.run_scan(env={})[0], 2)
        self.assertEqual(self.run_scan(env={"COMPANY_LITERALS": "# only a comment\n"})[0], 2)
        self.assertEqual(self.run_scan("--file", str(self.root / "missing.txt"))[0], 2)


if __name__ == "__main__":
    unittest.main()
