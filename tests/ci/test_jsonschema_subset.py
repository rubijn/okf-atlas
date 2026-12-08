"""Tests for ci/lib/jsonschema_subset.py (the JSON Schema 2020-12 subset of the atlas)."""
import json
import sys
import unittest
from pathlib import Path

from okf_atlas.ci.lib.schema_home import BASE_DIR as BASE  # noqa: E402  the engine's base schemas
CI = Path(__file__).resolve().parent.parent
REPO = Path(__file__).resolve().parents[1] / "fixtures" / "example-atlas"   # the fictional test atlas
from okf_atlas.ci.lib import jsonschema_subset as js  # noqa: E402

EXT = {"publishable": {js.PROPERTY}, "x-rules": {js.ROOT}}


def keywords(issues):
    return sorted((i.path, i.keyword) for i in issues)


class CheckSchemaTests(unittest.TestCase):
    def test_real_schemas_are_in_the_subset(self):
        ext = {"publishable": {js.PROPERTY}, "x-vocab": {js.PROPERTY},
               "x-relation": {js.PROPERTY}, "x-rules": {js.ROOT}, "x-public-derived": {js.ROOT}}
        for path in sorted(BASE.glob("*.schema.json")):
            with self.subTest(path.name):
                schema = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(js.check_schema(schema, ext), [])

    def test_unsupported_keyword_is_reported(self):
        for kw, value in (("format", "date-time"), ("oneOf", [{}]), ("anyOf", [{}]),
                          ("if", {}), ("additionalProperties", False), ("$defs", {})):
            with self.subTest(kw):
                problems = js.check_schema({"properties": {"a": {kw: value}}}, EXT)
                self.assertEqual(len(problems), 1)
                self.assertIn("unsupported keyword", problems[0].message)
                self.assertEqual(problems[0].where, f"/properties/a/{kw}")

    def test_extension_outside_its_place_is_reported(self):
        problems = js.check_schema({"properties": {"a": {"x-rules": []}}}, EXT)
        self.assertEqual(len(problems), 1)
        problems = js.check_schema({"properties": {"a": {"items": {"publishable": True}}}}, EXT)
        self.assertEqual(len(problems), 1)
        self.assertEqual(js.check_schema({"x-rules": [], "properties": {
            "a": {"publishable": True}}}, EXT), [])

    def test_malformed_values_are_reported(self):
        bad = [
            {"type": "number"}, {"type": []}, {"enum": []}, {"pattern": "("},
            {"required": "a"}, {"items": [{}]}, {"minItems": -1}, {"maxItems": True},
            {"unevaluatedProperties": True}, {"unevaluatedProperties": {}},
            {"$ref": "common.schema.json#/x"}, {"minItems": 3, "maxItems": 1}, True,
            {"uniqueItems": False}, {"uniqueItems": 1},
        ]
        for schema in bad:
            with self.subTest(schema=schema):
                self.assertTrue(js.check_schema(schema, EXT))


class EvaluateTests(unittest.TestCase):
    def ev(self, schema, instance, refs=None):
        refs = refs or {}

        def resolve(ref):
            return refs[ref]
        return js.evaluate(schema, instance, resolve)

    def test_type(self):
        self.assertEqual(self.ev({"type": "integer"}, 3), [])
        self.assertEqual(keywords(self.ev({"type": "integer"}, True)), [("", "type")])
        self.assertEqual(keywords(self.ev({"type": "boolean"}, 1)), [("", "type")])
        self.assertEqual(self.ev({"type": ["string", "array"]}, ["a"]), [])
        self.assertEqual(keywords(self.ev({"type": ["string", "array"]}, {})), [("", "type")])

    def test_type_failure_hides_other_keywords(self):
        issues = self.ev({"type": "string", "enum": ["a"], "pattern": "^a$"}, 5)
        self.assertEqual(keywords(issues), [("", "type")])

    def test_enum_and_const_are_type_strict(self):
        self.assertEqual(keywords(self.ev({"enum": [1, "a"]}, True)), [("", "enum")])
        self.assertEqual(self.ev({"enum": [1, "a"]}, 1), [])
        self.assertEqual(keywords(self.ev({"const": "tool"}, "service")), [("", "const")])
        self.assertEqual(self.ev({"const": "tool"}, "tool"), [])

    def test_pattern_uses_search(self):
        self.assertEqual(self.ev({"pattern": "b"}, "abc"), [])
        self.assertEqual(keywords(self.ev({"pattern": "^b"}, "abc")), [("", "pattern")])

    def test_messages_never_contain_the_value(self):
        value = "value-that-must-not-leak"
        schema = {"type": "object", "properties": {
            "a": {"enum": ["x"]}, "b": {"pattern": "^x$"}, "c": {"const": "x"}},
            "unevaluatedProperties": False}
        issues = self.ev(schema, {"a": value, "b": value, "c": value, value: 1})
        self.assertEqual(len(issues), 4)
        for i in issues:
            self.assertNotIn(value, i.message)

    def test_required_items_and_bounds(self):
        schema = {"type": "array", "minItems": 1, "maxItems": 2,
                  "items": {"type": "object", "required": ["by"],
                            "properties": {"by": {"type": "string"}},
                            "unevaluatedProperties": False}}
        self.assertEqual(keywords(self.ev(schema, [])), [("", "minItems")])
        self.assertEqual(keywords(self.ev(schema, [{"by": "a"}] * 3)), [("", "maxItems")])
        self.assertEqual(keywords(self.ev(schema, [{"by": "a"}, {"x": 1}])),
                         [("[1].by", "required"), ("[1].x", "unevaluatedProperties")])

    def test_unique_items(self):
        schema = {"type": "array", "uniqueItems": True, "items": {"type": "string"}}
        self.assertEqual(self.ev(schema, ["a", "b"]), [])
        self.assertEqual(keywords(self.ev(schema, ["a", "b", "a", "a"])),
                         [("[2]", "uniqueItems"), ("[3]", "uniqueItems")])
        # Type-strict, like enum: true is not 1.
        self.assertEqual(self.ev({"uniqueItems": True}, [1, True]), [])
        self.assertEqual(keywords(self.ev({"uniqueItems": True}, [{"a": 1}, {"a": 1}])),
                         [("[1]", "uniqueItems")])

    def test_scalar_where_a_list_is_required_says_to_write_a_list(self):
        (issue,) = self.ev({"type": "array"}, "service/x")
        self.assertEqual(issue.keyword, "type")
        self.assertIn("expected array, got string", issue.message)
        self.assertIn("write a list", issue.message)
        (issue,) = self.ev({"type": ["string", "array"]}, 3)
        self.assertNotIn("write a list", issue.message)

    def test_unevaluated_properties_sees_through_ref(self):
        common = {"type": "object", "properties": {"type": {"enum": ["tool"]},
                                                   "title": {"type": "string"}}}
        tool = {"$ref": "common.schema.json", "type": "object",
                "properties": {"type": {"const": "tool"}, "url": {"type": "string"}},
                "unevaluatedProperties": False}
        refs = {"common.schema.json": common}
        self.assertEqual(self.ev(tool, {"type": "tool", "title": "T", "url": "u"}, refs), [])
        issues = self.ev(tool, {"type": "tool", "colour": "blue"}, refs)
        self.assertEqual(keywords(issues), [("colour", "unevaluatedProperties")])
        # Both definitions of `type` apply.
        issues = self.ev(tool, {"type": "service"}, refs)
        self.assertEqual(keywords(issues), [("type", "const"), ("type", "enum")])

    def test_nested_unevaluated_properties_is_local(self):
        schema = {"type": "object", "properties": {
            "gen": {"type": "object", "properties": {"by": {}}, "unevaluatedProperties": False}}}
        self.assertEqual(keywords(self.ev(schema, {"gen": {"by": 1, "at": 2}, "free": 1})),
                         [("gen.at", "unevaluatedProperties")])

    def test_unresolvable_ref_is_an_issue(self):
        self.assertEqual(keywords(self.ev({"$ref": "missing.json"}, {})), [("", "$ref")])


if __name__ == "__main__":
    unittest.main()
