"""Tests for ci/value_guard.py. Fictional values only: account id 123456789012,
documentation ranges 192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24, 2001:db8::/32."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from okf_atlas.ci import value_guard as V  # noqa: E402


def rules(text):
    return [f.rule for f in V.check_values(text)]


class TwelveDigitTests(unittest.TestCase):
    def test_matches(self):
        for t in ["123456789012", "account: 123456789012.", "arn:aws:iam::123456789012:role/x",
                  "acct-123456789012-logs", "1234-5678-9012", '"id": 123456789012']:
            with self.subTest(t=t):
                self.assertIn("value-12-digit", rules(t))

    def test_no_match(self):
        for t in ["1234567890123", "12345678901", "1699999999999", "1699999999",
                  "2026-11-13", "2026-11-13T10:20:30Z", "1.2.3", "v10.20.30",
                  "0.123456789012", "123456789012.5", "1234-5678-9012-3456",
                  "a" * 8 + "123456789012" + "b" * 12 + "f" * 4 + "c" * 4]:
            with self.subTest(t=t):
                self.assertNotIn("value-12-digit", rules(t))

    def test_thirteen_digits_inside_words(self):
        self.assertEqual(rules("x1234567890123y"), [])


class IPv4Tests(unittest.TestCase):
    def test_matches(self):
        for t in ["192.0.2.10", "ip 198.51.100.7.", "203.0.113.0/24", "192.0.2.10:443",
                  "http://192.0.2.10/x", "https://203.0.113.5:8443/a?b=1", "(192.0.2.1)",
                  "0.0.0.0", "255.255.255.255", "10.001.002.003"]:
            with self.subTest(t=t):
                self.assertIn("value-ipv4", rules(t))

    def test_no_match(self):
        for t in ["1.2.3", "1.2.3.4.5", "256.1.1.1", "192.0.2", "1.2.3.456", "2026.11.13",
                  "12345.0.2.10", "version 3.11"]:
            with self.subTest(t=t):
                self.assertNotIn("value-ipv4", rules(t))


class IPv6Tests(unittest.TestCase):
    def test_matches(self):
        for t in ["2001:db8::1", "2001:db8::/32", "::1", "http://[2001:db8::1]:8080/x",
                  "2001:0db8:0000:0000:0000:0000:0000:0001", "::ffff:192.0.2.1", "fe80::1.",
                  "addr=2001:db8::dead:beef"]:
            with self.subTest(t=t):
                self.assertIn("value-ipv6", rules(t))

    def test_no_match(self):
        for t in ["aa:bb:cc:dd:ee:ff", "10:20:30", "Foo::Bar", "std::fmt", "::",
                  "arn:aws:iam::123456789012:role/x".replace("123456789012", "acct")]:
            with self.subTest(t=t):
                self.assertNotIn("value-ipv6", rules(t))

    def test_mapped_reported_once_as_v6(self):
        self.assertEqual(rules("::ffff:192.0.2.1"), ["value-ipv6"])


class StructureTests(unittest.TestCase):
    def test_walks_values_keys_and_ints(self):
        obj = {"a": {"b": ["ok", "host 192.0.2.10"]}, "n": 123456789012, "192.0.2.1": "x",
               "flag": True, "none": None, "ver": "1.2.3"}
        got = {(f.location, f.rule) for f in V.check_values(obj)}
        self.assertEqual(got, {("$.a.b[1]", "value-ipv4"), ("$.n", "value-12-digit"),
                               ("$.192.0.2.1(key)", "value-ipv4")})

    def test_clean_returns_empty(self):
        self.assertEqual(V.check_values({"a": ["x", 1, 2.5, "eu-west-1"]}), [])
        self.assertEqual(V.check_values(""), [])

    def test_text_has_line_numbers_and_redaction(self):
        f = V.check_values("ok\nip 192.0.2.10\n")[0]
        self.assertEqual((f.location, f.rule, f.redacted), ("line 2", "value-ipv4", "192.…"))
        self.assertEqual(V.check_values("123456789012")[0].redacted, "1234…")


class CliTests(unittest.TestCase):
    def run_cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = V.main(list(args))
        return code, out.getvalue()

    def test_dir_json_jsonl_md(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "a.json").write_text(json.dumps({"x": "192.0.2.10"}))
            (d / "b.jsonl").write_text(json.dumps({"ok": 1}) + "\n" + json.dumps({"n": 123456789012}) + "\n")
            (d / "c.md").write_text("---\nx: 1\n---\nhost 2001:db8::1\n")
            (d / "d.txt").write_text("192.0.2.10")  # ignored in a directory scan
            code, out = self.run_cli(str(d))
            self.assertEqual(code, 1)
            self.assertIn("a.json:$.x: value-ipv4", out)
            self.assertIn("b.jsonl:line 2 $.n: value-12-digit", out)
            self.assertIn("c.md:line 4: value-ipv6", out)
            self.assertNotIn("d.txt", out)
            self.assertNotIn("192.0.2.10", out)

    def test_clean_and_errors(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "ok.md").write_text("version 1.2.3, date 2026-11-13\n")
            self.assertEqual(self.run_cli(d)[0], 0)
            self.assertEqual(self.run_cli(str(Path(d) / "missing"))[0], 2)
            self.assertEqual(self.run_cli()[0], 2)

    def test_invalid_json_falls_back_to_text(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "bad.json").write_text("{ not json 192.0.2.10")
            self.assertEqual(self.run_cli(d)[0], 1)


if __name__ == "__main__":
    unittest.main()
