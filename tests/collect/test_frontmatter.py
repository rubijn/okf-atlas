"""collect/lib/frontmatter.py: deterministic rendering and in-place edits that
the CI reader (ci/lib/frontmatter.py) reads back."""
import unittest

from okf_atlas.ci.lib import frontmatter as reader
from okf_atlas.collect.lib import frontmatter as fm
from okf_atlas.collect.lib import schema
from tests.collect.helpers import REPO_TEXT

ORDER = schema.type_info("repo").order


def body_of(text):
    lines = text.split("\n")
    return "\n".join(lines[lines.index("---", 1):])


class ScalarTests(unittest.TestCase):
    def roundtrip(self, value, key="k"):
        line = f"{key}: {fm.render_scalar(value, key)}"
        self.assertEqual(reader.loads(line), {key: value}, line)
        return fm.render_scalar(value, key)

    def test_plain_when_safe(self):
        self.assertEqual(self.roundtrip("main"), "main")
        self.assertEqual(self.roundtrip("it's"), "it's")
        self.assertEqual(self.roundtrip("TypeScript"), "TypeScript")
        self.assertEqual(self.roundtrip("product/fleetboard-suite"), "product/fleetboard-suite")

    def test_timestamps_and_dates_unquoted(self):
        self.assertEqual(self.roundtrip("2026-11-12T08:42:10+01:00"), "2026-11-12T08:42:10+01:00")
        self.assertEqual(self.roundtrip("2026-11-12"), "2026-11-12")

    def test_quoted_when_another_type_or_special(self):
        for v in ("true", "yes", "no", "null", "42", "0042", "1.5", "000000000000",
                  "a: b", "- x", "[x]", "{x}", "&x", "*x", "!x", "x:", " lead", "trail ",
                  '"lead quote', "'lead", "tab\there", "line\nbreak", ""):
            out = self.roundtrip(v)
            self.assertTrue(out.startswith('"'), (v, out))
        # Plain scalars may hold these in the middle: no quoting needed.
        for v in ('say "hi"', "back\\slash"):
            self.assertFalse(self.roundtrip(v).startswith('"'), v)

    def test_forced_quotes(self):
        self.assertEqual(self.roundtrip("process:collect-gitlab", "by"), '"process:collect-gitlab"')
        self.assertEqual(self.roundtrip("gl:example-group/x", "resource"), '"gl:example-group/x"')
        self.assertEqual(self.roundtrip("https://example.com/x", "url"), '"https://example.com/x"')
        self.assertEqual(self.roundtrip("a#b"), '"a#b"')

    def test_bool_int(self):
        self.assertEqual(self.roundtrip(True), "true")
        self.assertEqual(self.roundtrip(False), "false")
        self.assertEqual(self.roundtrip(4242), "4242")
        self.assertEqual(self.roundtrip(-1), "-1")

    def test_unicode_and_controls(self):
        for v in ("café", " sep", "bell\x07", "nbsp x"):
            self.roundtrip(v)

    def test_unsupported(self):
        with self.assertRaises(fm.WriteError):
            fm.render_scalar(1.5)
        with self.assertRaises(fm.WriteError):
            fm.render_field("tags", [])


class RenderDocumentTests(unittest.TestCase):
    def test_order_and_readback(self):
        data = {
            "generated": {"at": "2026-11-13T10:00:00+00:00", "by": "process:collect-gitlab"},
            "forge": "gitlab", "forge_id": 7, "type": "repo", "title": "X", "description": "An example.",
            "status": "stable", "lifecycle": "unknown", "owner": "unknown",
            "resource": "https://gitlab.example.com/a/b", "kind": "unknown",
            "default_branch": "main",
            "unconfirmed": ["owner"],
            "verified": [{"at": "2026-11-13T10:00:00+00:00", "by": "process:collect-gitlab"}],
            "sources": [{"title": "T", "resource": "gl:a/b", "id": "gl-project"}],
            "stale_after": "2027-05-12T10:00:00+00:00",
        }
        text = fm.render_document(data, ORDER, "# Layout\n\n- x.\n")
        keys = [l.split(":")[0] for l in text.split("\n")[1:] if l and l[0].isalpha()]
        self.assertEqual(keys, ["type", "title", "description", "resource", "status", "lifecycle",
                                "owner", "forge", "forge_id", "kind", "default_branch", "unconfirmed",
                                "verified", "sources", "stale_after", "generated"])
        self.assertIn('  - by: "process:collect-gitlab"\n    at: 2026-11-13T10:00:00+00:00', text)
        self.assertIn('  - id: gl-project\n    resource: "gl:a/b"\n    title: T', text)
        self.assertTrue(text.endswith("---\n\n# Layout\n\n- x.\n"))
        self.assertEqual(reader.read_text(text).data, data)

    def test_deterministic(self):
        data = {"type": "repo", "title": "X", "tags": ["b", "a"]}
        self.assertEqual(fm.render_document(data, ORDER), fm.render_document(dict(data), ORDER))


class EditorTests(unittest.TestCase):
    def test_no_edit_is_identity(self):
        ed = fm.Editor(REPO_TEXT, ORDER)
        self.assertEqual(ed.text(), REPO_TEXT)
        self.assertFalse(ed.changed())

    def test_setting_equal_value_keeps_comment_and_quoting(self):
        ed = fm.Editor(REPO_TEXT, ORDER)
        self.assertFalse(ed.set("kind", "app"))
        self.assertFalse(ed.set("prod_ref", "tag release/2026.11 on main"))
        self.assertEqual(ed.text(), REPO_TEXT)

    def test_replace_only_touches_that_block(self):
        ed = fm.Editor(REPO_TEXT, ORDER)
        ed.set("default_branch", "main")
        out = ed.text()
        self.assertEqual(out, REPO_TEXT.replace("default_branch: master", "default_branch: main"))
        self.assertEqual(body_of(out), body_of(REPO_TEXT))

    def test_insert_in_canonical_place(self):
        ed = fm.Editor(REPO_TEXT, ORDER)
        ed.set("last_activity", "2026-11-12T08:42:10+01:00")
        ed.set("archived", False)
        ed.set("generated", {"by": "process:collect-gitlab", "at": "2026-11-13T10:00:00+00:00"})
        out = ed.text()
        self.assertIn('prod_ref: "tag release/2026.11 on main"\n'
                      "last_activity: 2026-11-12T08:42:10+01:00\narchived: false\nunconfirmed:", out)
        self.assertIn("stale_after: 2027-05-09T09:00:00+01:00\ngenerated:\n"
                      '  by: "process:collect-gitlab"\n  at: 2026-11-13T10:00:00+00:00\n---\n', out)
        # Everything else is still there, byte for byte.
        self.assertEqual(out.replace("last_activity: 2026-11-12T08:42:10+01:00\narchived: false\n", "")
                         .replace('generated:\n  by: "process:collect-gitlab"\n'
                                  "  at: 2026-11-13T10:00:00+00:00\n", ""), REPO_TEXT)

    def test_insert_before_comment_of_next_key(self):
        text = "---\ntype: repo\n# about owner\nowner: x\n---\n"
        ed = fm.Editor(text, ORDER)
        ed.set("lifecycle", "active")
        self.assertEqual(ed.text(), "---\ntype: repo\nlifecycle: active\n# about owner\nowner: x\n---\n")

    def test_remove_and_empty(self):
        ed = fm.Editor(REPO_TEXT, ORDER)
        ed.set("unconfirmed", [])
        ed.remove("language")
        out = ed.text()
        self.assertNotIn("unconfirmed", out)
        self.assertNotIn("language", out)
        data = reader.read_text(out).data
        self.assertEqual(data["stack"], ["react", "node"])

    def test_list_with_blank_line_is_one_block(self):
        ed = fm.Editor(REPO_TEXT, ORDER)
        ed.set("stack", ["react", "node", "postgresql"])
        out = ed.text()
        self.assertIn("stack:\n  - react\n  - node\n  - postgresql\nprod_ref:", out)

    def test_expected_matches_readback(self):
        ed = fm.Editor(REPO_TEXT, ORDER)
        ed.set("default_branch", "trunk")
        self.assertEqual(reader.read_text(ed.text()).data, ed.expected)

    def test_rejects_unreadable_file(self):
        with self.assertRaises(reader.FrontmatterError):
            fm.Editor("---\nkind: yes\n---\n", ORDER)


if __name__ == "__main__":
    unittest.main()
