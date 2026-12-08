"""The three fields.json declarations, checked against schemas/*.schema.json
directly (not through the library under test), and the declaration checks."""
import json
import unittest
from pathlib import Path

from okf_atlas.collect.lib import fields, schema

from okf_atlas.ci.lib.schema_home import BASE_DIR as BASE  # noqa: E402  the engine's base schemas
REPO = Path(__file__).resolve().parents[1] / "fixtures" / "example-atlas"   # the fictional test atlas
SCHEMAS = REPO / "schemas"
COLLECTORS = ("gitlab", "aws", "ovh")


def schema_props(entity_type):
    common = json.loads((BASE / "common.schema.json").read_text(encoding="utf-8"))
    own = json.loads((BASE / f"{entity_type}.schema.json").read_text(encoding="utf-8"))
    return set(common["properties"]) | set(own["properties"]), own.get("required", []), own


def raw(collector):
    return json.loads((BASE.parent / "collect" / collector / "fields.json").read_text(encoding="utf-8"))


class DeclaredFieldsTests(unittest.TestCase):
    def test_every_declared_field_exists_in_its_schema(self):
        for c in COLLECTORS:
            for t, decl in raw(c)["types"].items():
                self.assertTrue((BASE / f"{t}.schema.json").is_file(), f"{c}: {t}")
                props, _, _ = schema_props(t)
                for k in ("natural_key", "collected", "initial"):
                    for f in decl.get(k, []):
                        self.assertIn(f, props, f"{c}/fields.json {t}.{k}: {f}")

    def test_natural_key_is_collected(self):
        for c in COLLECTORS:
            for t, decl in raw(c)["types"].items():
                self.assertTrue(set(decl["natural_key"]) <= set(decl["collected"]), f"{c} {t}")

    def test_natural_keys_of_adr_0007(self):
        self.assertEqual(raw("gitlab")["types"]["repo"]["natural_key"], ["forge", "forge_id"])
        self.assertEqual(raw("aws")["types"]["cloud-account"]["natural_key"], ["account_id"])
        self.assertEqual(raw("aws")["types"]["deployment"]["natural_key"],
                         ["account", "region", "cluster", "namespace", "release"])

    def test_judgement_fields_are_never_collected(self):
        hand = {"owner", "criticality", "part_of", "summary", "lifecycle", "description",
                "title", "of", "watches", "severity", "environment", "kind", "operator"}
        for c in COLLECTORS:
            for t, decl in raw(c)["types"].items():
                self.assertFalse(hand & set(decl["collected"]), f"{c} {t}")

    def test_load_all(self):
        for c in COLLECTORS:
            d = fields.load(c)
            self.assertEqual(d.actor, f"process:collect-{c}")
            self.assertEqual(fields.problems(raw(c), folder=c), [])

    def test_create_possible_or_documented(self):
        # Every required field without an unknown value is either collected or
        # an initial field, so a collector can create the entity.
        for c in COLLECTORS:
            for t, decl in raw(c)["types"].items():
                props, required, own = schema_props(t)
                common = json.loads((BASE / "common.schema.json").read_text(encoding="utf-8"))
                lib = fields.LIB_OWNED
                for r in list(common["required"]) + list(required):
                    if r in lib:
                        continue
                    p = own["properties"].get(r) or common["properties"][r]
                    if r == "owner" or "unknown" in p.get("enum", []):
                        continue
                    self.assertIn(r, set(decl["collected"]) | set(decl.get("initial", [])),
                                  f"{c} {t}: required {r}")


class ProblemsTests(unittest.TestCase):
    def base(self, **type_over):
        decl = {"natural_key": ["forge_id"], "collected": ["forge_id"], "initial": []}
        decl.update(type_over)
        return {"collector": "gitlab", "actor": "process:collect-gitlab", "source_prefix": "gl:",
                "types": {"repo": decl}}

    def test_valid(self):
        self.assertEqual(fields.problems(self.base()), [])

    def test_unknown_field(self):
        self.assertTrue(any("not_a_field" in p for p in
                            fields.problems(self.base(collected=["forge_id", "not_a_field"]))))

    def test_field_of_another_type(self):
        self.assertTrue(fields.problems(self.base(collected=["forge_id", "account_id"])))

    def test_lib_owned(self):
        self.assertTrue(fields.problems(self.base(collected=["forge_id", "verified"])))

    def test_key_not_collected(self):
        self.assertTrue(fields.problems(self.base(collected=["resource"])))

    def test_both_lists(self):
        self.assertTrue(fields.problems(self.base(initial=["forge_id"])))

    def test_bad_actor_prefix_folder(self):
        r = self.base()
        r["actor"] = "human:atlas-admin"
        r["source_prefix"] = "doc:"
        self.assertEqual(len(fields.problems(r)), 2)
        self.assertTrue(fields.problems(self.base(), folder="aws"))


class SchemaValueCheckTests(unittest.TestCase):
    """collect/lib/schema.py value check, on repo.part_of (a list since the ADR 0003
    amendment of 2026-11-14: one or more targets, no duplicates)."""

    def test_part_of_list(self):
        info = schema.type_info("repo")
        self.assertEqual(info.check("part_of", ["service/a", "tool/b"]), [])
        self.assertEqual(info.check("part_of", "service/a"), ["part_of: expected array"])
        self.assertEqual(info.check("part_of", []), ["part_of: fewer than 1 items"])
        self.assertEqual(info.check("part_of", ["service/a", "service/a"]),
                         ["part_of[1]: repeats an earlier item"])


if __name__ == "__main__":
    unittest.main()
