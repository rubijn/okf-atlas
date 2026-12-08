"""Tests for ci/lib/frontmatter.py, the strict reader of the entity YAML subset.

When PyYAML is importable, every fixture, every schema example and every
accepted case is also parsed with yaml.safe_load and compared (dates and
timestamps normalised with isoformat()). Without PyYAML that comparison is
skipped; the rest runs on the standard library alone."""
import sys
import unittest
from datetime import date, datetime
from pathlib import Path

from okf_atlas.ci.lib.schema_home import BASE_DIR as BASE  # noqa: E402  the engine's base schemas
CI = Path(__file__).resolve().parent.parent
REPO = Path(__file__).resolve().parents[1] / "fixtures" / "example-atlas"   # the fictional test atlas
from okf_atlas.ci.lib import frontmatter as fm  # noqa: E402

try:
    import yaml  # type: ignore
except ImportError:  # pragma: no cover - depends on the machine
    yaml = None

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "bundle"


def doc(yaml_text, body="\n# Body\n"):
    return "---\n" + yaml_text + "---\n" + body


GUIDE_STYLE = """\
type: tool
title: Example Dashboard
description: Internal home page that gathers links to company tools.
status: stable
lifecycle: active
owner: unknown
aliases:
  - ExampleDash
category: portals
url: "https://dash.example.com"
auth: keycloak-sso
on_call: true
forge_id: 4242
decommissioned_on: 2026-06-30
unconfirmed:
  - owner
verified:
  - by: "human:atlas-admin"
    at: 2026-11-13T10:00:00+01:00
  - by: "process:collect-gitlab"
    at: 2026-10-01T08:00:00Z
sources:
  - id: sheet
    resource: "gl:example-group/example-docs:docs/en/example-dashboard/index.html"
    title: Legacy sheet for Example Dashboard (English)
stale_after: 2027-11-13T10:00:00+01:00
generated:
  by: "process:collect-gitlab"
  at: 2026-11-12T10:00:00+01:00
"""


def _norm_yaml(v):
    """PyYAML result -> the reader's conventions (dates as isoformat strings)."""
    if isinstance(v, dict):
        return {k: _norm_yaml(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_norm_yaml(x) for x in v]
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return v


def _norm_ours(v):
    """Reader result -> timestamps rewritten the way isoformat() writes them
    (`Z` -> `+00:00`), so both sides can be compared."""
    if isinstance(v, dict):
        return {k: _norm_ours(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_norm_ours(x) for x in v]
    if isinstance(v, str) and len(v) >= 20 and v[10:11] == "T" and v.endswith("Z"):
        return v[:-1] + "+00:00"
    return v


class AcceptTests(unittest.TestCase):
    def test_guide_style_document(self):
        d = fm.read_text(doc(GUIDE_STYLE), "x.md")
        self.assertEqual(d.data["aliases"], ["ExampleDash"])
        self.assertIs(d.data["on_call"], True)
        self.assertEqual(d.data["forge_id"], 4242)
        self.assertEqual(d.data["decommissioned_on"], "2026-06-30")
        self.assertEqual(d.data["verified"][0],
                         {"by": "human:atlas-admin", "at": "2026-11-13T10:00:00+01:00"})
        self.assertEqual(d.data["verified"][1]["at"], "2026-10-01T08:00:00Z")
        self.assertEqual(d.data["generated"]["by"], "process:collect-gitlab")
        self.assertEqual(list(d.data)[:3], ["type", "title", "description"])
        self.assertEqual(d.body, "\n# Body\n")
        self.assertEqual(d.body_line, GUIDE_STYLE.count("\n") + 3)

    def test_scalars(self):
        d = fm.loads(
            'a: "x: y # not a comment"\n'
            "b: 'it''s'\n"
            'c: "tab\\there \\u00e9 \\"q\\" \\\\ \\/"\n'
            "d: plain text with C# and a-b  # trailing comment\n"
            "e: -12\n"
            "f: 0\n"
            "g: false\n"
            'h: "123456789012"\n'
            "i: 08\n"
            "j: 1.2.3\n"
            "k: https://example.com/a?b=c\n"
            "l: 2026-11-13T10:00:00.5+01:00\n")
        self.assertEqual(d["a"], "x: y # not a comment")
        self.assertEqual(d["b"], "it's")
        self.assertEqual(d["c"], 'tab\there \u00e9 "q" \\ /')
        self.assertEqual(d["d"], "plain text with C# and a-b")
        self.assertEqual((d["e"], d["f"], d["g"]), (-12, 0, False))
        self.assertEqual(d["h"], "123456789012")
        self.assertEqual((d["i"], d["j"]), ("08", "1.2.3"))
        self.assertEqual(d["k"], "https://example.com/a?b=c")
        self.assertEqual(d["l"], "2026-11-13T10:00:00.5+01:00")

    def test_comments_and_blank_lines(self):
        d = fm.loads("# leading comment\n\na: 1\n  # indented comment\nb:  # comment\n"
                     "  - one  # item comment\n\n  - two\n")
        self.assertEqual(d, {"a": 1, "b": ["one", "two"]})

    def test_nested_list_in_list_item_mapping(self):
        d = fm.loads("s:\n  - id: a\n    tags:\n      - t1\n      - t2\n  - id: b\n")
        self.assertEqual(d, {"s": [{"id": "a", "tags": ["t1", "t2"]}, {"id": "b"}]})

    def test_body_kept_exactly(self):
        d = fm.read_text("---\na: 1\n---\n\n\tcode\n---\nnot frontmatter: x\n")
        self.assertEqual(d.data, {"a": 1})
        self.assertEqual(d.body, "\n\tcode\n---\nnot frontmatter: x\n")
        self.assertEqual(fm.read_text("---\na: 1\n---").body, "")

    def test_read_file_on_fixtures(self):
        files = sorted(FIXTURES.rglob("*.md"))
        self.assertGreater(len(files), 5)
        for f in files:
            if f.name == "log.md" or f.parent.name == "index":
                continue
            with self.subTest(f=f.name):
                self.assertIsInstance(fm.read_file(f).data, dict)


REJECT = [
    # (name, yaml text, line of the error relative to the frontmatter, fragment)
    ("tab", "a: 1\n\tb: 2\n", 2, "tab"),
    ("tab in value", "a: x\ty\n", 1, "tab"),
    ("flow list", "a: [x, y]\n", 1, "flow list"),
    ("flow mapping", "a: {x: 1}\n", 1, "flow mapping"),
    ("anchor", "a: &x 1\n", 1, "anchor"),
    ("alias", "a: *x\n", 1, "alias"),
    ("tag", "a: !!str 1\n", 1, "tag"),
    ("block scalar", "a: |\n  text\n", 1, "block scalar"),
    ("folded scalar", "a: >\n  text\n", 1, "block scalar"),
    ("multi-line plain", "a: first\n  second\n", 2, "multi-line"),
    ("multi-line quoted", 'a: "first\n  second"\n', 1, "same line"),
    ("duplicate key", "a: 1\nb: 2\na: 3\n", 3, "duplicate"),
    ("duplicate nested key", "g:\n  by: x\n  by: y\n", 3, "duplicate"),
    ("empty value", "a:\nb: 1\n", 1, "no value"),
    ("tilde null", "a: ~\n", 1, "null"),
    ("null", "a: null\n", 1, "null"),
    ("yes", "a: yes\n", 1, "boolean"),
    ("True", "a: True\n", 1, "boolean"),
    ("off", "a: off\n", 1, "boolean"),
    ("y (YAML 1.1 boolean in some parsers)", "a: y\n", 1, "boolean"),
    ("float", "a: 3.11\n", 1, "number"),
    ("octal", "a: 0755\n", 1, "number"),
    ("hex", "a: 0x1F\n", 1, "number"),
    ("underscore int", "a: 1_000\n", 1, "number"),
    ("plus int", "a: +1\n", 1, "number"),
    ("sexagesimal", "a: 1:30\n", 1, "number"),
    ("inf", "a: .inf\n", 1, "number"),
    ("unreal date", "a: 2026-02-30\n", 1, "real"),
    ("space timestamp", "a: 2026-11-13 10:00:00\n", 1, "timestamps"),
    ("short offset", "a: 2026-11-13T10:00:00+01\n", 1, "timestamps"),
    ("unreal hour", "a: 2026-11-13T24:00:00Z\n", 1, "real"),
    ("list at key indent", "a:\n- x\n", 1, "no value"),
    ("bare dash", "a:\n  -\n", 2, "empty list item"),
    ("list of lists", "a:\n  - - x\n", 2, "lists of lists"),
    ("two spaces after dash", "a:\n  -  x\n", 2, "one space"),
    ("mixed list and key", "a:\n  - x\n  b: 1\n", 3, "list item"),
    ("bad indentation", "a: 1\n  b: 2\n", 2, "multi-line"),
    ("deeper sibling", "a:\n  b: 1\n   c: 2\n", 3, "multi-line"),
    ("top-level list", "- a\n", 1, "mapping"),
    ("indented first key", "  a: 1\n", 1, "indented"),
    ("quoted key", '"a": 1\n', 1, "quoted keys"),
    ("complex key", "? a\n", 1, "complex"),
    ("no space after colon", "a:1\n", 1, "expected 'key: value'"),
    ("colon in plain", "a: b: c\n", 1, "': '"),
    ("trailing colon", "a: b:\n", 1, "': '"),
    ("text after quote", 'a: "x" y\n', 1, "after the closing quote"),
    ("unknown escape", 'a: "\\q"\n', 1, "unknown escape"),
    ("document end", "a: 1\n...\n", 2, "document marker"),
    ("directive", "%YAML 1.2\na: 1\n", 1, "directive"),
    ("merge key", "a: <<\n", 1, "special"),
    ("boolean key", "on: 1\n", 1, "boolean or null"),
    ("dash value", "a: - x\n", 1, "followed by a space"),
    ("empty frontmatter", "# only a comment\n", 1, "empty"),
]


class RejectTests(unittest.TestCase):
    def test_reject_cases(self):
        for name, text, line, fragment in REJECT:
            with self.subTest(name=name):
                with self.assertRaises(fm.FrontmatterError) as cm:
                    fm.read_text(doc(text), "atlas/tool/x.md")
                e = cm.exception
                self.assertEqual(e.line, line + 1, str(e))  # +1: the opening '---'
                self.assertIn(fragment, e.message)
                self.assertTrue(str(e).startswith(f"atlas/tool/x.md:{line + 1}: "), str(e))

    def test_file_level_errors(self):
        cases = [
            ("no opening", "a: 1\n---\n", 1, "start with"),
            ("not closed", "---\na: 1\n", 1, "not closed"),
            ("bom", "\ufeff---\na: 1\n---\n", 1, "byte order mark"),
            ("crlf", "---\r\na: 1\r\n---\r\n", 1, "CR"),
            ("cr later", "---\na: 1\nb: 2\r\n---\n", 3, "CR"),
        ]
        for name, text, line, fragment in cases:
            with self.subTest(name=name):
                with self.assertRaises(fm.FrontmatterError) as cm:
                    fm.read_text(text, "f.md")
                self.assertEqual(cm.exception.line, line)
                self.assertIn(fragment, cm.exception.message)

    def test_invalid_utf8(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.md"
            p.write_bytes(b"---\na: \xff\n---\n")
            with self.assertRaises(fm.FrontmatterError) as cm:
                fm.read_file(p)
            self.assertIn("UTF-8", str(cm.exception))


@unittest.skipIf(yaml is None, "PyYAML not installed: comparison with yaml.safe_load skipped")
class PyYAMLComparisonTests(unittest.TestCase):
    def files(self):
        out = sorted(FIXTURES.rglob("*.md")) + sorted((BASE / "examples").glob("*.md"))
        out.append(REPO / "atlas" / "index.md")
        return [f for f in out if f.read_text(encoding="utf-8").startswith("---\n")]

    def test_same_result_as_pyyaml_on_files(self):
        files = self.files()
        self.assertGreaterEqual(len(files), 10)
        for f in files:
            with self.subTest(f=f.name):
                yaml_text, _, _, _ = fm.split(f.read_text(encoding="utf-8"))
                self.assertEqual(_norm_ours(fm.read_file(f).data),
                                 _norm_yaml(yaml.safe_load(yaml_text)))

    def test_same_result_as_pyyaml_on_accepted_strings(self):
        texts = [GUIDE_STYLE,
                 "a: 'it''s'\nb: \"\\u00e9\\t\"\nc: x # c\nd: 08\ne: 1.2.3\nf: -3\n",
                 "s:\n  - id: a\n    tags:\n      - t1\n  - id: b\n"]
        for t in texts:
            with self.subTest(t=t[:20]):
                self.assertEqual(_norm_ours(fm.loads(t)), _norm_yaml(yaml.safe_load(t)))


if __name__ == "__main__":
    unittest.main()
