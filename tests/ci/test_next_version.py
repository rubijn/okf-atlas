"""Tests for ci/next_version.py."""
import contextlib
import datetime
import io
import sys
import unittest
from pathlib import Path
from okf_atlas.ci import next_version as V  # noqa: E402

D = datetime.date


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = V.main(list(argv))
    return code, out.getvalue().strip(), err.getvalue()


class NextVersionTests(unittest.TestCase):
    def test_no_previous(self):
        self.assertEqual(V.next_version(D(2026, 11, 13), None), "2026.11.13.1")
        self.assertEqual(V.next_version(D(2026, 11, 13), ""), "2026.11.13.1")

    def test_same_day_increments(self):
        self.assertEqual(V.next_version(D(2026, 11, 13), "2026.11.13.1"), "2026.11.13.2")
        self.assertEqual(V.next_version(D(2026, 11, 13), "2026.11.13.9"), "2026.11.13.10")

    def test_older_day_restarts(self):
        self.assertEqual(V.next_version(D(2026, 11, 13), "2026.11.12.7"), "2026.11.13.1")
        self.assertEqual(V.next_version(D(2027, 1, 1), "2026.12.31.3"), "2027.01.01.1")

    def test_future_previous_never_goes_backwards(self):
        self.assertEqual(V.next_version(D(2026, 11, 13), "2026.11.14.2"), "2026.11.14.3")

    def test_malformed_previous(self):
        for bad in ["x", "2026.11.13", "2026.11.13.0", "2026.11.13.01", "2026.1.13.1",
                    "2026.11.13.1\n", " 2026.11.13.1", "2026.13.01.1", "2026.02.30.1",
                    "2026.11.13.-1", "v2026.11.13.1", "2026.11.13.1.1"]:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    V.next_version(D(2026, 11, 13), bad)

    def test_counter(self):
        self.assertEqual(V.counter_version(D(2026, 11, 13), 42), "2026.11.13.42")
        for bad in [0, -1, "3", True]:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    V.counter_version(D(2026, 11, 13), bad)

    def test_roundtrip_parse(self):
        v = V.next_version(D(2026, 11, 13), "2026.11.13.4")
        self.assertEqual(V.parse_version(v), (D(2026, 11, 13), 5))


class CliTests(unittest.TestCase):
    def test_previous(self):
        self.assertEqual(run("--today", "2026-11-13", "--previous", "2026.11.13.1"),
                         (0, "2026.11.13.2", ""))

    def test_empty_previous_and_default(self):
        self.assertEqual(run("--today", "2026-11-13", "--previous", "")[:2], (0, "2026.11.13.1"))
        self.assertEqual(run("--today", "2026-11-13")[:2], (0, "2026.11.13.1"))

    def test_counter(self):
        self.assertEqual(run("--today", "2026-11-13", "--counter", "17")[:2], (0, "2026.11.13.17"))

    def test_errors_exit_2_with_empty_stdout(self):
        for args in [("--previous", "junk"), ("--counter", "0"), ("--counter", "abc"),
                     ("--counter", "-3"), ("--today", "2026-13-01")]:
            with self.subTest(args=args):
                code, out, err = run("--today", "2026-11-13", *args) if args[0] != "--today" \
                    else run(*args)
                self.assertEqual(code, 2)
                self.assertEqual(out, "")
                self.assertIn("next_version.py", err)

    def test_default_today_is_utc_date(self):
        code, out, _ = run()
        self.assertEqual(code, 0)
        today = datetime.datetime.now(datetime.timezone.utc).date()
        self.assertTrue(out.startswith(f"{today:%Y.%m.%d}."))


if __name__ == "__main__":
    unittest.main()
