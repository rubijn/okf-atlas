"""Tests for ci/validate.py (ADR 0007 §9, ADR 0009 §5) and ci/lib/atlas_log.py.

`fixtures/validate/valid/atlas` is a fictional bundle with one entity or more
of each type that validates with no finding, even with --strict. Each test
copies it, makes one change, and checks that the expected rule fires (and,
for most, that nothing else does). Values are invented: example.com,
example-* names, the documentation account 123456789012."""
import contextlib
import io
import json
import re
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from okf_atlas.ci.lib.schema_home import BASE_DIR as BASE  # noqa: E402  the engine's base schemas
CI = Path(__file__).resolve().parent.parent
REPO = Path(__file__).resolve().parents[1] / "fixtures" / "example-atlas"   # the fictional test atlas
from okf_atlas.ci import validate as V  # noqa: E402
from okf_atlas.ci.lib import atlas_log, status as status_lib  # noqa: E402

VALID = Path(__file__).resolve().parent / "fixtures" / "validate" / "valid" / "atlas"
SCHEMAS = REPO / "schemas"
NOW = datetime(2026, 11, 14, tzinfo=timezone.utc)
E, W = V.ERROR, V.WARNING


def run_main(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = V.main(argv)
    return code, out.getvalue(), err.getvalue()


class Workspace(unittest.TestCase):
    """Each test gets a writable copy of the valid bundle (and of the schemas on demand)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.atlas = self.root / "atlas"
        shutil.copytree(VALID, self.atlas)
        self.schemas = SCHEMAS

    def tearDown(self):
        self._tmp.cleanup()

    # -- editing -----------------------------------------------------------
    def edit(self, rel, old, new, base=None):
        p = (base or self.atlas) / rel
        text = p.read_text(encoding="utf-8")
        self.assertIn(old, text, (rel, old))
        p.write_text(text.replace(old, new, 1), encoding="utf-8")

    def write(self, rel, text):
        p = self.atlas / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def copy(self, src, dst, *replacements):
        text = (self.atlas / src).read_text(encoding="utf-8")
        for old, new in replacements:
            self.assertIn(old, text)
            text = text.replace(old, new, 1)
        self.write(dst, text)

    def own_schemas(self):
        dst = self.root / "schemas"
        shutil.copytree(SCHEMAS, dst, ignore=shutil.ignore_patterns("examples"))
        for f in BASE.glob("*.schema.json"):     # an edited copy of the engine's base schemas
            shutil.copyfile(f, dst / f.name)
        self.schemas = dst
        return dst

    def edit_schema(self, name, fn):
        path = self.schemas / name
        data = json.loads(path.read_text(encoding="utf-8"))
        fn(data)
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    # -- running -----------------------------------------------------------
    def findings(self, now=NOW, examples=False, atlas=None):
        findings, _summary = V.validate(atlas or self.atlas, self.schemas, examples=examples,
                                        now=now)
        return findings

    def keys(self, **kw):
        return {(f.severity, f.subject, f.field, f.rule) for f in self.findings(**kw)}

    def assertOnly(self, *expected, **kw):
        self.assertEqual(self.keys(**kw), set(expected))

    def assertFires(self, rule, subject=None, field=None, severity=E, **kw):
        got = self.findings(**kw)
        match = [f for f in got if f.rule == rule and (subject is None or f.subject == subject)
                 and (field is None or f.field == field) and f.severity == severity]
        self.assertTrue(match, f"{rule} did not fire; got:\n"
                               + "\n".join(f.text() for f in got))
        return match


class ValidBundleTests(Workspace):
    def test_valid_bundle_has_no_finding(self):
        self.assertOnly()

    def test_valid_bundle_passes_strict_cli(self):
        code, out, _ = run_main(["--atlas", str(self.atlas), "--strict",
                                 "--now", "2026-11-14T00:00:00Z"])
        self.assertEqual(code, 0, out)
        self.assertIn("total: 11 entities, 0 errors, 0 warnings", out)

    def test_real_bundle_passes(self):
        code, out, err = run_main([])
        self.assertEqual(code, 0, out + err)
        self.assertRegex(out, r"total: \d+ entities, 0 errors")

    def test_real_bundle_does_not_read_examples(self):
        _findings, summary = V.validate(REPO / "atlas", SCHEMAS, now=NOW)
        examples = {p.name for p in (BASE / "examples").glob("*.md")}
        self.assertTrue(examples)
        for f in _findings:
            self.assertNotIn("examples", f.subject)


class ExamplesTests(Workspace):
    def test_examples_validate(self):
        """The fictional examples stay valid against the schemas (relaxed lookups)."""
        self.assertOnly(
            (W, "examples/service-vendor-appliance.md", "owner", "owner-unknown-reported"),
            (W, "examples/service-vendor-appliance.md", "unconfirmed",
             "unconfirmed-non-empty-reported"),
            examples=True, atlas=BASE / "examples")

    def test_examples_cli_default_folder(self):
        code, out, _ = run_main(["--examples", "--now", "2026-11-14T00:00:00Z"])
        self.assertEqual(code, 0, out)
        self.assertIn("total: 4 entities, 0 errors, 2 warnings", out)

    def test_examples_mode_still_checks_real_codes_and_schema(self):
        ex = self.root / "examples"
        shutil.copytree(BASE / "examples", ex)
        self.edit("tool.md", "origin: third-party", "origin: elsewhere", base=ex)
        self.edit("tool.md", "  - example-tag-tracking", "  - tracking", base=ex)
        self.edit("repo.md", "part_of:\n  - product/fleetboard-suite",
                  "part_of:\n  - deployment/fleetboard-prod", base=ex)
        got = self.keys(examples=True, atlas=ex)
        self.assertIn((E, "examples/tool.md", "origin", "schema-enum"), got)
        self.assertIn((E, "examples/tool.md", "tags[0]", "vocab-code-exists"), got)
        self.assertIn((E, "examples/repo.md", "part_of[0]", "schema-pattern"), got)


class StructureTests(Workspace):
    def test_okf_version_wrong(self):
        self.edit("index.md", 'okf_version: "0.2"', 'okf_version: "0.1"')
        self.assertOnly((E, "atlas/index.md", "okf_version", "okf-version"))

    def test_okf_version_missing_index(self):
        (self.atlas / "index.md").unlink()
        self.assertOnly((E, "atlas/index.md", "-", "okf-version"))

    def test_log_missing(self):
        (self.atlas / "log.md").unlink()
        self.assertOnly((E, "atlas/log.md", "-", "log-format"))

    def test_log_bad_entry(self):
        self.edit("log.md", "  * created: 3", "  * created: three")
        self.assertOnly((E, "atlas/log.md", "line 18", "log-format"))

    def test_entity_id_invalid_slug(self):
        self.copy("tool/example-tracker.md", "tool/Example_Tracker2.md")
        got = self.keys()
        self.assertIn((E, "tool/Example_Tracker2", "-", "entity-id"), got)

    def test_file_outside_a_type_folder(self):
        self.copy("tool/example-tracker.md", "widget/example.md")
        self.copy("tool/example-tracker.md", "stray.md")
        got = self.keys()
        self.assertIn((E, "widget/example", "-", "entity-type-folder"), got)
        self.assertIn((E, "stray", "-", "entity-type-folder"), got)

    def test_reserved_names_are_not_entities(self):
        self.write("tool/index.md", "# Tools\n\n* [Example Tracker](/tool/example-tracker.md)"
                                    " - tracker\n")
        self.assertOnly()

    def test_frontmatter_error(self):
        self.edit("tool/example-tracker.md", "audience:\n  - engineering\n  - support",
                  "audience: [engineering, support]")
        self.assertOnly((E, "tool/example-tracker", "frontmatter", "frontmatter"))

    def test_frontmatter_error_does_not_print_the_value(self):
        secret = "0x" + "deadbeef" * 4
        self.edit("repo/example-group/apps/example-api.md", "forge_id: 101",
                  f"forge_id: {secret}")
        (f,) = [f for f in self.findings() if f.rule == "frontmatter"]
        self.assertNotIn(secret[4:], f.message)
        self.assertIn("line", f.message)


class SchemaConformanceTests(Workspace):
    T = "tool/example-tracker"
    R = "repo/example-group/apps/example-api"

    def test_required(self):
        self.edit("tool/example-tracker.md", "origin: third-party\n", "")
        self.assertOnly((E, self.T, "origin", "schema-required"))

    def test_enum(self):
        self.edit("service/example-api.md", "kind: api", "kind: rest")
        self.assertOnly((E, "service/example-api", "kind", "schema-enum"))

    def test_pattern(self):
        self.edit(self.R + ".md", 'resource: "gl:example-group', 'resource: "git:example-group')
        self.assertOnly((E, self.R, "sources[0].resource", "schema-pattern"))

    def test_type(self):
        self.edit(self.R + ".md", "forge_id: 101", 'forge_id: "101"')
        self.assertOnly((E, self.R, "forge_id", "schema-type"))

    def test_unknown_field(self):
        self.edit("tool/example-tracker.md", "url:", "colour: blue\nurl:")
        self.assertOnly((E, self.T, "colour", "schema-unevaluatedProperties"))

    def test_unknown_nested_field(self):
        self.edit("tool/example-tracker.md", '    at: 2026-11-13T10:00:00+01:00',
                  '    at: 2026-11-13T10:00:00+01:00\n    note: checked')
        self.assertOnly((E, self.T, "verified[0].note", "schema-unevaluatedProperties"))

    def test_max_items(self):
        entry = '  - by: "human:tool-owner"\n    at: 2026-11-13T10:00:00+01:00\n'
        self.edit("tool/example-tracker.md", entry, entry * 4)
        self.assertOnly((E, self.T, "verified", "schema-maxItems"))

    def test_part_of_scalar_is_a_schema_error(self):
        """repo.part_of is a list (ADR 0003 amendment of 2026-11-14), even with one target."""
        self.edit(self.R + ".md", "part_of:\n  - service/example-api",
                  "part_of: service/example-api")
        (f,) = self.assertFires("schema-type", self.R, "part_of")
        self.assertIn("expected array, got string", f.message)
        self.assertIn("write a list", f.message)
        self.assertOnly((E, self.R, "part_of", "schema-type"))

    def test_part_of_duplicate_target(self):
        self.edit(self.R + ".md", "  - service/example-api\n",
                  "  - service/example-api\n  - service/example-api\n")
        self.assertOnly((E, self.R, "part_of[1]", "schema-uniqueItems"))

    def test_part_of_empty_list_cannot_be_written(self):
        # Block lists only, so an empty list is a frontmatter error; minItems: 1 in
        # the schema is there for other writers of the same data.
        self.edit(self.R + ".md", "part_of:\n  - service/example-api\n", "part_of: []\n")
        self.assertOnly((E, self.R, "frontmatter", "frontmatter"))

    def test_part_of_several_targets(self):
        self.edit(self.R + ".md", "  - service/example-api\n",
                  "  - service/example-api\n  - product/example-suite\n  - tool/example-tracker\n")
        self.assertOnly()

    def test_part_of_each_item_is_checked(self):
        self.edit(self.R + ".md", "  - service/example-api\n",
                  "  - service/example-api\n  - product/example-missing\n"
                  "  - deployment/example-api-prod\n")
        self.assertOnly((E, self.R, "part_of[1]", "relation-target-exists"),
                        (E, self.R, "part_of[2]", "schema-pattern"),
                        (E, self.R, "part_of[2]", "relation-target-type"))

    def test_enum_values_of_2026_11_14(self):
        """Values added before the inventory migration (ADR 0003 amendment of 2026-11-14)."""
        cases = [
            ("deployment/example-api-prod.md", "runtime: ecs-fargate", "runtime: {}",
             ("managed-service", "static-site", "step-functions", "ci-job")),
            ("hosting-site/example-lab.md", "provider: lab", "provider: {}", ("partner",)),
            ("alert/example-api-errors.md", "alert_source: cloudwatch", "alert_source: {}",
             ("grafana",)),
            ("repo/example-group/apps/example-api.md", "kind: app", "kind: {}", ("simulator",)),
        ]
        for rel, old, new, values in cases:
            for value in values:
                with self.subTest(value=value):
                    self.edit(rel, old, new.format(value))
                    self.assertOnly()
                    self.edit(rel, new.format(value), old)

    def test_const_and_type_matches_folder(self):
        self.edit("tool/example-tracker.md", "type: tool", "type: product")
        got = self.keys()
        self.assertIn((E, self.T, "type", "schema-const"), got)
        self.assertIn((E, self.T, "type", "type-matches-folder"), got)


class RuleTests(Workspace):
    """One test (or more) per x-rules entry, plus the validator's own rules."""
    T = "tool/example-tracker"
    WIKI = "tool/example-old-wiki"
    API = "service/example-api"
    LINK = "service/example-link"
    REPO_ID = "repo/example-group/apps/example-api"
    DEP = "deployment/example-api-prod"
    LAB = "deployment/example-tracker-lab"

    def test_status_deprecated_iff_decommissioned(self):
        self.edit("tool/example-old-wiki.md", "status: deprecated", "status: stable")
        self.assertOnly((E, self.WIKI, "status", "status-deprecated-iff-decommissioned"))

    def test_status_deprecated_on_a_live_entity(self):
        self.edit("tool/example-tracker.md", "status: stable", "status: deprecated")
        self.assertOnly((E, self.T, "status", "status-deprecated-iff-decommissioned"))

    def test_decommissioned_on_when_decommissioned(self):
        self.edit("tool/example-old-wiki.md", "decommissioned_on: 2026-06-30\n", "")
        self.assertOnly((E, self.WIKI, "decommissioned_on", "decommissioned-on-when-decommissioned"))

    def test_decommissioned_on_only_when_decommissioned(self):
        self.edit("tool/example-tracker.md", "lifecycle: active", "lifecycle: active\n"
                                                                  "decommissioned_on: 2026-06-30")
        self.assertOnly((W, self.T, "decommissioned_on",
                         "decommissioned-on-only-when-decommissioned"))

    def test_unknown_listed_in_unconfirmed(self):
        self.edit("tool/example-tracker.md", "origin: third-party", "origin: unknown")
        self.assertOnly((E, self.T, "origin", "unknown-listed-in-unconfirmed"))

    def test_unknown_listed_is_fine_but_reported(self):
        self.edit("tool/example-tracker.md", "origin: third-party",
                  "origin: unknown\nunconfirmed:\n  - origin")
        self.edit("tool/example-tracker.md", "status: stable", "status: draft")  # unconfirmed set
        self.assertOnly((W, self.T, "unconfirmed", "unconfirmed-non-empty-reported"))

    def test_unknown_on_required_free_text_fields(self):
        """hosting-site.operator and deployment.deployed_by accept unknown, listed in
        unconfirmed like an enum (ADR 0003 amendment of 2026-11-14 item 3)."""
        cases = [("hosting-site/example-lab.md", "hosting-site/example-lab",
                  "operator: example-lab-team", "operator"),
                 ("deployment/example-api-prod.md", self.DEP,
                  'deployed_by: "example-api pipeline"', "deployed_by")]
        for rel, eid, old, field in cases:
            with self.subTest(field=field):
                self.edit(rel, old, f"{field}: unknown")
                self.assertOnly((E, eid, field, "unknown-listed-in-unconfirmed"))
                self.edit(rel, "\nverified:", f"\nunconfirmed:\n  - {field}\nverified:")
                self.edit(rel, "status: stable", "status: draft")  # unconfirmed set
                self.assertOnly((W, eid, "unconfirmed", "unconfirmed-non-empty-reported"))
                self.edit(rel, f"{field}: unknown", old)
                self.edit(rel, f"\nunconfirmed:\n  - {field}\nverified:", "\nverified:")
                self.edit(rel, "status: draft", "status: stable")

    def test_unknown_inside_a_free_text_list(self):
        self.edit("deployment/example-api-prod.md", 'deployed_by: "example-api pipeline"',
                  "deployed_by:\n  - example-api pipeline\n  - unknown")
        self.assertOnly((E, self.DEP, "deployed_by", "unknown-listed-in-unconfirmed"))

    def test_unconfirmed_names_schema_field(self):
        self.edit("tool/example-tracker.md", "verified:", "unconfirmed:\n  - colour\nverified:")
        self.edit("tool/example-tracker.md", "status: stable", "status: draft")  # unconfirmed set
        self.assertOnly((E, self.T, "unconfirmed[0]", "unconfirmed-names-schema-field"),
                        (W, self.T, "unconfirmed", "unconfirmed-non-empty-reported"))

    def test_owner_unknown_reported(self):
        self.edit("tool/example-tracker.md", "owner: example-platform-team",
                  "owner: unknown\nunconfirmed:\n  - owner")
        self.edit("tool/example-tracker.md", "status: stable", "status: draft")  # unconfirmed set
        self.assertOnly((W, self.T, "owner", "owner-unknown-reported"),
                        (W, self.T, "unconfirmed", "unconfirmed-non-empty-reported"))

    def test_vocab_code_exists(self):
        self.edit("service/example-api.md", "  - fleet", "  - example-tag-missing")
        self.assertOnly((E, self.API, "tags[0]", "vocab-code-exists"))

    def test_vocab_unknown_accepted_for_required_field(self):
        self.edit("tool/example-tracker.md", "category: development-collaboration",
                  "category: unknown\nunconfirmed:\n  - category")
        self.edit("tool/example-tracker.md", "status: stable", "status: draft")  # unconfirmed set
        self.assertOnly((W, self.T, "unconfirmed", "unconfirmed-non-empty-reported"))

    def test_vocab_unknown_rejected_for_optional_field(self):
        self.edit("service/example-link.md", "vendor: aws", "vendor: unknown\nunconfirmed:\n"
                                                          "  - vendor")
        self.assertOnly((E, self.LINK, "vendor", "vocab-code-exists"),
                        (W, self.LINK, "unconfirmed", "unconfirmed-non-empty-reported"))

    def test_relation_target_exists(self):
        self.edit("service/example-api.md", "product: product/example-suite",
                  "product: product/example-missing")
        self.assertOnly((E, self.API, "product", "relation-target-exists"))

    def test_relation_to_an_alias(self):
        self.edit("service/example-api.md", "  - tool/example-tracker", "  - tool/example-wiki")
        (f,) = self.assertFires("relation-target-exists", self.API, "depends_on[0]")
        self.assertIn("alias", f.message)

    def test_relation_target_type(self):
        """The schema patterns already restrict the prefix, so the rule is tested with
        a schema whose pattern is relaxed."""
        self.own_schemas()
        self.edit_schema("service.schema.json",
                         lambda s: s["properties"]["depends_on"]["items"].pop("pattern"))
        self.edit("service/example-api.md", "  - tool/example-tracker", "  - product/example-suite")
        self.assertOnly((E, self.API, "depends_on[0]", "relation-target-type"))

    def test_relation_target_type_repeats_schema_pattern(self):
        """Defence in depth: with the real schemas a wrong target type is a
        schema-pattern error, and relation-target-type repeats it."""
        self.edit("deployment/example-tracker-lab.md", "of: tool/example-tracker",
                  "of: product/example-suite")
        got = self.keys()
        self.assertIn((E, self.LAB, "of", "schema-pattern"), got)
        self.assertIn((E, self.LAB, "of", "relation-target-type"), got)

    def test_repo_depends_on_a_tool(self):
        """repo.depends_on (ADR 0003, amendment of 2026-12-20) names tools and repositories."""
        self.edit("repo/example-group/apps/example-api.md", "language: Python",
                  "depends_on:\n  - tool/example-tracker\nlanguage: Python")
        self.assertOnly()

    def test_repo_depends_on_a_missing_repo(self):
        self.edit("repo/example-group/apps/example-api.md", "language: Python",
                  "depends_on:\n  - repo/example-group/libs/example-missing\nlanguage: Python")
        self.assertOnly((E, self.REPO_ID, "depends_on[0]", "relation-target-exists"))

    def test_repo_depends_on_a_product_is_refused(self):
        self.edit("repo/example-group/apps/example-api.md", "language: Python",
                  "depends_on:\n  - product/example-suite\nlanguage: Python")
        got = self.keys()
        self.assertIn((E, self.REPO_ID, "depends_on[0]", "schema-pattern"), got)
        self.assertIn((E, self.REPO_ID, "depends_on[0]", "relation-target-type"), got)

    def test_alias_equals_own_id(self):
        self.edit("service/example-link.md", "  - EXL-001", "  - service/example-link")
        (f,) = self.assertFires("alias-no-collision", self.LINK, "aliases[0]")
        self.assertIn("own ID", f.message)
        self.assertOnly((E, self.LINK, "aliases[0]", "alias-no-collision"))

    def test_alias_repeated_within_entity(self):
        self.edit("service/example-link.md", "  - EXL-001", "  - EXL-001\n  - EXL-001")
        self.assertOnly((E, self.LINK, "aliases[1]", "alias-no-collision"))

    def test_alias_equals_live_id(self):
        self.edit("service/example-link.md", "  - EXL-001", "  - tool/example-tracker")
        self.assertOnly((E, self.LINK, "aliases[0]", "alias-no-collision"))

    def test_alias_shared(self):
        self.edit("service/example-api.md", "on_call: true", "aliases:\n  - EXL-001\non_call: true")
        self.assertOnly((E, self.LINK, "aliases[0]", "alias-no-collision"),
                        (E, self.API, "aliases[0]", "alias-no-collision"))

    def test_draft_until_trusted_verification(self):
        # No trusted actor: draft. Trusted and nothing unconfirmed: stable.
        self.edit("service/example-link.md", "status: draft", "status: stable")
        self.edit("service/example-api.md", "status: stable", "status: draft")
        # Trusted actor but a field left unconfirmed: draft, not stable.
        self.edit("tool/example-tracker.md", "verified:", "unconfirmed:\n  - origin\nverified:")
        self.assertOnly((E, self.LINK, "status", "draft-until-trusted-verification"),
                        (E, self.API, "status", "draft-until-trusted-verification"),
                        (E, self.T, "status", "draft-until-trusted-verification"),
                        (W, self.T, "unconfirmed", "unconfirmed-non-empty-reported"))

    def test_draft_with_unconfirmed_and_trusted_actor_is_valid(self):
        self.edit("tool/example-tracker.md", "verified:", "unconfirmed:\n  - origin\nverified:")
        self.edit("tool/example-tracker.md", "status: stable", "status: draft")  # unconfirmed set
        self.assertOnly((W, self.T, "unconfirmed", "unconfirmed-non-empty-reported"))

    def test_status_rule_messages(self):
        self.edit("service/example-link.md", "status: draft", "status: stable")
        self.edit("tool/example-tracker.md", "verified:", "unconfirmed:\n  - origin\nverified:")
        msgs = {f.subject: f.message for f in self.findings()
                if f.rule == "draft-until-trusted-verification"}
        self.assertIn("holds no human: or process:collect- entry", msgs[self.LINK])
        self.assertIn("unconfirmed lists 1 field(s)", msgs[self.T])

    def test_timestamps_are_real_instants(self):
        self.edit("tool/example-tracker.md", "    at: 2026-11-13T10:00:00+01:00",
                  '    at: "2026-02-30T10:00:00+01:00"')
        self.edit("tool/example-tracker.md", 'resource: "user:2026-11-13"',
                  'resource: "user:2026-13-01"')
        self.edit("tool/example-tracker.md", "stale_after: 2027-11-13T10:00:00+01:00",
                  'stale_after: "2027-11-13T10:00:00+24:00"')
        self.assertOnly((E, self.T, "verified[0].at", "timestamps-are-real-instants"),
                        (E, self.T, "sources[0].resource", "timestamps-are-real-instants"),
                        (E, self.T, "stale_after", "timestamps-are-real-instants"))

    def test_real_dates_in_every_date_field(self):
        """Quoted, so the frontmatter reader keeps them as strings: the pattern
        passes and only the rule can tell the date is not real."""
        self.edit("tool/example-old-wiki.md", "decommissioned_on: 2026-06-30",
                  'decommissioned_on: "2026-02-30"')
        self.edit(self.REPO_ID + ".md", "last_activity: 2026-11-12",
                  'last_activity: "2026-02-30"')
        self.assertOnly((E, self.WIKI, "decommissioned_on", "timestamps-are-real-instants"),
                        (E, self.REPO_ID, "last_activity", "timestamps-are-real-instants"))

    def test_real_timestamp_in_last_activity(self):
        self.edit(self.REPO_ID + ".md", "last_activity: 2026-11-12",
                  'last_activity: "2026-11-12T24:00:00Z"')
        self.assertOnly((E, self.REPO_ID, "last_activity", "timestamps-are-real-instants"))

    def test_real_instant_in_generated_and_source(self):
        self.edit(self.REPO_ID + ".md", "  at: 2026-11-13T10:00:00+01:00\n---",
                  '  at: "2026-11-31T10:00:00+01:00"\n---')
        self.edit(self.REPO_ID + ".md", '    resource: "gl:example-group/apps/example-api"',
                  '    resource: "gl:example-group/apps/example-api"\n'
                  '    last_modified: "2026-11-12T10:61:00Z"')
        self.assertOnly((E, self.REPO_ID, "generated.at", "timestamps-are-real-instants"),
                        (E, self.REPO_ID, "sources[0].last_modified",
                         "timestamps-are-real-instants"))

    def test_date_fields_are_read_from_the_schemas(self):
        """The rule's field list follows the schema patterns; this pins today's set,
        so a pattern change that drops a field is seen in review."""
        s = V.Schemas(SCHEMAS)
        common = {("decommissioned_on",), ("generated", "at"), ("sources", "[]", "last_modified"),
                  ("stale_after",), ("verified", "[]", "at")}
        for t, paths in s.date_paths.items():
            with self.subTest(type=t):
                extra = {("last_activity",)} if t == "repo" else set()
                self.assertEqual(set(paths), common | extra)

    def test_verified_role_in_vocab(self):
        self.edit("service/example-api.md", "human:on-call", "human:example-boss")
        self.assertOnly((E, self.API, "verified[0].by", "verified-role-in-vocab"))

    def test_verified_newest_first(self):
        self.edit("service/example-api.md", "at: 2026-11-01T09:00:00+01:00",
                  "at: 2026-11-13T11:00:00+01:00")
        self.assertOnly((E, self.API, "verified[1].at", "verified-newest-first"))

    def test_stale_after_within_threshold(self):
        self.edit("deployment/example-api-prod.md", "stale_after: 2027-02-11T10:00:00+01:00",
                  "stale_after: 2027-02-11T10:00:01+01:00")
        self.assertOnly((E, self.DEP, "stale_after", "stale-after-within-threshold"))

    def test_stale_after_within_threshold_uses_offsets(self):
        # Same instant written in UTC: still within 90 days.
        self.edit("deployment/example-api-prod.md", "stale_after: 2027-02-11T10:00:00+01:00",
                  "stale_after: 2027-02-11T09:00:00Z")
        self.assertOnly()

    def test_stale_after_after_verification(self):
        self.edit("tool/example-tracker.md", "stale_after: 2027-11-13T10:00:00+01:00",
                  "stale_after: 2026-11-13T09:00:00Z")
        self.assertOnly((W, self.T, "stale_after", "stale-after-after-verification"),
                        (W, self.T, "stale_after", "stale-after-passed"))

    def test_stale_after_passed(self):
        got = self.keys(now=datetime(2027, 3, 1, tzinfo=timezone.utc))
        self.assertEqual(got, {(W, i, "stale_after", "stale-after-passed") for i in (
            self.DEP, self.LAB, "alert/example-api-errors")})

    def test_stale_after_passed_exempts_decommissioned(self):
        got = self.keys(now=datetime(2030, 1, 1, tzinfo=timezone.utc))
        self.assertEqual(len(got), 10)
        self.assertNotIn(self.WIKI, {s for _sev, s, _f, _r in got})

    def test_sources_resource_no_account_id(self):
        self.edit("deployment/example-api-prod.md", "aws:example-prod/", "aws:123456789012/")
        self.assertOnly((E, self.DEP, "sources[0].resource", "sources-resource-no-account-id"))
        msgs = [f.message for f in self.findings()]
        self.assertEqual(len(msgs), 2)   # the 12 digits, and not a cloud-account name

    def test_sources_resource_profile_name(self):
        self.edit("deployment/example-api-prod.md", "aws:example-prod/", "aws:admin-profile/")
        self.assertOnly((E, self.DEP, "sources[0].resource", "sources-resource-no-account-id"))

    def test_sources_resource_account_id_in_doc(self):
        self.edit("tool/example-tracker.md", 'resource: "user:2026-11-13"',
                  'resource: "doc:account 123456789012 runbook"')
        self.assertOnly((E, self.T, "sources[0].resource", "sources-resource-no-account-id"))

    def test_sources_id_unique(self):
        self.edit("service/example-api.md", "    title: GitLab project example-group/apps/example-api",
                  "    title: GitLab project\n  - id: gl-project\n    resource: \"user:2026-11-13\"")
        self.assertOnly((E, self.API, "sources[1].id", "sources-id-unique"))

    def test_footnote_labels_match_source_ids(self):
        self.edit("product/example-suite.md", "(/tool/example-tracker.md).[^admin]",
                  "(/tool/example-tracker.md).[^nobody]")
        self.assertOnly((W, "product/example-suite", "body line 24",
                         "footnote-labels-match-source-ids"))

    def test_generated_by_not_human(self):
        self.edit(self.REPO_ID + ".md", '  by: "process:collect-gitlab"\n  at',
                  '  by: "human:atlas-admin"\n  at')
        self.assertOnly((E, self.REPO_ID, "generated.by", "generated-by-not-human"))

    def test_deployment_account_or_site(self):
        self.edit("deployment/example-tracker-lab.md", "site: hosting-site/example-lab\n", "")
        self.assertOnly((E, self.LAB, "account", "deployment-account-or-site"))

    def test_deployment_not_both_account_and_site(self):
        self.edit("deployment/example-tracker-lab.md", "site: hosting-site/example-lab",
                  "account: cloud-account/example-prod\nsite: hosting-site/example-lab")
        self.assertOnly((E, self.LAB, "site", "deployment-not-both-account-and-site"),
                        (W, self.LAB, "environment", "environment-differs-from-account"))

    def test_environment_differs_from_account(self):
        self.edit("deployment/example-api-prod.md", "environment: prod", "environment: staging")
        self.assertOnly((W, self.DEP, "environment", "environment-differs-from-account"))

    def test_natural_key_repo(self):
        self.copy(self.REPO_ID + ".md", "repo/example-group/apps/example-api-copy.md",
                  ('resource: "https://gitlab.example.com/example-group/apps/example-api"',
                   'resource: "https://gitlab.example.com/example-group/apps/example-api-copy"'))
        self.assertOnly((E, self.REPO_ID, "forge+forge_id", "natural-key-unique"),
                        (E, self.REPO_ID + "-copy", "forge+forge_id", "natural-key-unique"))

    def test_natural_key_repo_other_forge(self):
        # The same project ID on another forge is another repository (ADR 0011 §2).
        self.copy(self.REPO_ID + ".md", "repo/example-group/apps/example-api-copy.md",
                  ('resource: "https://gitlab.example.com/example-group/apps/example-api"',
                   'resource: "https://gitlab.example.com/example-group/apps/example-api-copy"'),
                  ("forge: gitlab", "forge: github"))
        self.assertOnly()

    def test_natural_key_cloud_account(self):
        self.copy("cloud-account/example-prod.md", "cloud-account/example-prod-copy.md")
        got = self.keys()
        self.assertIn((E, "cloud-account/example-prod-copy", "account_id", "natural-key-unique"),
                      got)
        self.assertIn((E, "cloud-account/example-prod", "account_id", "natural-key-unique"), got)

    def test_natural_key_deployment(self):
        self.copy("deployment/example-api-prod.md", "deployment/example-api-prod-copy.md")
        key = "account+region+cluster+namespace+release"
        # The alert watches the original deployment only: the copy is unwatched.
        self.assertOnly((E, self.DEP, key, "natural-key-unique"),
                        (E, self.DEP + "-copy", key, "natural-key-unique"),
                        (W, self.DEP + "-copy", "-", "prod-deployment-unwatched"))

    def test_natural_key_deployment_needs_all_fields(self):
        self.copy("deployment/example-api-prod.md", "deployment/example-api-prod-copy.md",
                  ("release: example-api\n", ""))
        self.assertOnly((W, self.DEP + "-copy", "-", "prod-deployment-unwatched"))

    def test_status_mismatch_fails_without_strict(self):
        # Decided on 2026-11-13: a wrong status is an error, not a warning.
        self.edit("service/example-link.md", "status: draft", "status: stable")
        code, _out, _ = run_main(["--atlas", str(self.atlas), "--now", "2026-11-14T00:00:00Z"])
        self.assertEqual(code, 1)


class BodyLinkTests(Workspace):
    S = "product/example-suite"

    def add_line(self, line):
        self.edit("product/example-suite.md", "\n[^admin]:", f"\n{line}\n\n[^admin]:")

    def test_wikilink(self):
        self.add_line("- See [[example-tracker]].")
        self.assertOnly((E, self.S, "body line 26", "link-wikilink"))

    def test_relative_link(self):
        self.add_line("- See [tracker](../tool/example-tracker.md).")
        self.assertOnly((E, self.S, "body line 26", "link-relative"))

    def test_relative_reference_definition(self):
        self.add_line("[tracker]: tool/example-tracker.md")
        self.assertOnly((E, self.S, "body line 26", "link-relative"))

    def test_missing_target(self):
        self.add_line("- See [x](/tool/example-missing.md).")
        self.assertOnly((E, self.S, "body line 26", "link-target-missing"))

    def test_link_to_alias(self):
        self.add_line("- See [wiki](/tool/example-wiki.md).")
        self.assertOnly((W, self.S, "body line 26", "link-to-alias"))

    def test_atlas_citation(self):
        self.add_line("- See [x](atlas:tool/example-tracker).")
        self.assertOnly((E, self.S, "body line 26", "link-atlas-citation"))

    def test_prefixed_citation(self):
        # The citation prefix of this atlas (atlas.json, ADR 0011 §3).
        self.add_line("- See [x](example-atlas:tool/example-tracker).")
        self.assertOnly((E, self.S, "body line 26", "link-atlas-citation"))

    def test_not_an_entity_file(self):
        self.add_line("- See ![shot](/tool/example-tracker.png).")
        self.assertOnly((E, self.S, "body line 26", "link-not-entity"))

    def test_code_is_ignored(self):
        self.add_line("- Literal `[[x]]` and `[y](./y.md)`.\n\n~~~\n[[z]]\n~~~")
        self.assertOnly()

    def test_external_and_anchor_links_are_fine(self):
        self.add_line("- [doc](https://docs.example.com/x), [top](#layout), "
                      "[mail](mailto:team@example.com).")
        self.assertOnly()


class OrphanTests(Workspace):
    """orphan-no-parent and orphan-no-child (ADR 0009 §5); the table is in the
    type schemas' x-rules (inbound, exempt). The valid bundle has no orphan."""
    REPO_ID = "repo/example-group/apps/example-api"

    def test_repo_attached_to_nothing(self):
        self.edit(self.REPO_ID + ".md", "part_of:\n  - service/example-api\n", "")
        (f,) = self.assertFires("orphan-no-parent", self.REPO_ID, "part_of", W)
        self.assertEqual(f.message, "is not set: it is attached to nothing (orphan)")
        self.assertOnly((W, self.REPO_ID, "part_of", "orphan-no-parent"))

    def test_services_and_tools_do_not_list_repos(self):
        """Relations are stored on the child side only (ADR 0003 §5): repo.part_of."""
        for rel in ("service/example-api.md", "tool/example-tracker.md"):
            with self.subTest(rel=rel):
                self.edit(rel, "\nverified:", f"\nrepos:\n  - {self.REPO_ID}\nverified:")
                eid = rel[:-3]
                self.assertOnly((E, eid, "repos", "schema-unevaluatedProperties"))
                self.edit(rel, f"\nrepos:\n  - {self.REPO_ID}\nverified:", "\nverified:")

    def test_archived_repo_is_exempt(self):
        self.edit(self.REPO_ID + ".md", "part_of:\n  - service/example-api\n", "")
        self.edit(self.REPO_ID + ".md", "archived: false", "archived: true")
        self.assertOnly()

    def test_archived_repo_still_needs_part_of_when_not_archived(self):
        self.edit(self.REPO_ID + ".md", "part_of:\n  - service/example-api\n", "")
        self.edit(self.REPO_ID + ".md", "archived: false\n", "")
        self.assertOnly((W, self.REPO_ID, "part_of", "orphan-no-parent"))

    def test_product_with_nothing_under_it(self):
        self.copy("product/example-suite.md", "product/example-other.md")
        self.assertOnly((W, "product/example-other", "-", "orphan-no-child"))

    def test_product_with_only_a_repo_is_not_an_orphan(self):
        self.copy("product/example-suite.md", "product/example-other.md")
        self.edit(self.REPO_ID + ".md", "part_of:\n  - service/example-api",
                  "part_of:\n  - product/example-other")
        self.assertOnly()

    def test_product_reached_through_a_later_part_of_item(self):
        self.copy("product/example-suite.md", "product/example-other.md")
        self.edit(self.REPO_ID + ".md", "  - service/example-api\n",
                  "  - service/example-api\n  - product/example-other\n")
        self.assertOnly()

    def test_service_not_deployed(self):
        self.edit("deployment/example-api-prod.md", "of: service/example-api",
                  "of: tool/example-tracker")
        self.assertOnly((W, "service/example-api", "-", "orphan-no-child"))

    def test_network_link_service_is_exempt(self):
        # service/example-link has no deployment in the valid bundle.
        self.edit("service/example-link.md", "kind: network-link", "kind: api")
        self.assertOnly((W, "service/example-link", "-", "orphan-no-child"))

    def test_tool_not_deployed_unless_saas(self):
        (self.atlas / "deployment" / "example-tracker-lab.md").unlink()
        # The lab site stays pointed to by the network link's connects.
        self.assertOnly((W, "tool/example-tracker", "-", "orphan-no-child"))
        self.edit("tool/example-tracker.md", "hosting_model: self-hosted", "hosting_model: saas")
        self.assertOnly()

    def test_decommissioned_is_exempt(self):
        # tool/example-old-wiki: decommissioned, and also saas; make it self-hosted.
        self.edit("tool/example-old-wiki.md", "hosting_model: saas", "hosting_model: self-hosted")
        self.assertOnly()

    def test_cloud_account_and_site_with_nothing_in_them(self):
        self.copy("cloud-account/example-prod.md", "cloud-account/example-spare.md",
                  ('account_id: "123456789012"', 'account_id: "210987654321"'))
        self.copy("hosting-site/example-lab.md", "hosting-site/example-spare.md")
        self.assertOnly((W, "cloud-account/example-spare", "-", "orphan-no-child"),
                        (W, "hosting-site/example-spare", "-", "orphan-no-child"))

    def test_connects_counts_for_accounts_and_sites(self):
        self.edit("deployment/example-tracker-lab.md", "site: hosting-site/example-lab",
                  "account: cloud-account/example-prod")
        self.edit("deployment/example-tracker-lab.md", "environment: lab", "environment: prod")
        unwatched = (W, "deployment/example-tracker-lab", "-", "prod-deployment-unwatched")
        self.assertOnly(unwatched)      # the site is still joined by service/example-link
        self.edit("service/example-link.md", "  - hosting-site/example-lab\n", "")
        self.assertOnly(unwatched, (W, "hosting-site/example-lab", "-", "orphan-no-child"))

    def test_relation_through_an_alias_counts(self):
        self.edit("tool/example-tracker.md", "url:", "aliases:\n  - tool/example-tracker-old\nurl:")
        self.edit("deployment/example-tracker-lab.md", "of: tool/example-tracker",
                  "of: tool/example-tracker-old")
        self.assertOnly((E, "deployment/example-tracker-lab", "of", "relation-target-exists"))

    def test_strict_fails_on_an_orphan(self):
        self.copy("product/example-suite.md", "product/example-other.md")
        args = ["--atlas", str(self.atlas), "--now", "2026-11-14T00:00:00Z"]
        self.assertEqual(run_main(args)[0], 0)
        self.assertEqual(run_main(args + ["--strict"])[0], 1)


class UnwatchedTests(Workspace):
    """prod-deployment-unwatched: a production deployment no alert covers. In the
    valid bundle alert/example-api-errors watches deployment/example-api-prod
    directly; deployment/example-tracker-lab is lab, so not checked."""
    DEP = "deployment/example-api-prod"
    ALERT = "alert/example-api-errors.md"
    UNWATCHED = (W, DEP, "-", "prod-deployment-unwatched")

    def test_alert_on_another_target_leaves_it_unwatched(self):
        self.edit(self.ALERT, "watches: deployment/example-api-prod",
                  "watches: tool/example-tracker")
        (f,) = self.assertFires("prod-deployment-unwatched", self.DEP, "-", W)
        self.assertIn("no alert watches", f.message)
        self.assertOnly(self.UNWATCHED)

    def test_no_alert_at_all(self):
        (self.atlas / self.ALERT).unlink()
        self.assertOnly(self.UNWATCHED)

    def test_alert_on_the_service_covers_its_deployments(self):
        self.edit(self.ALERT, "watches: deployment/example-api-prod",
                  "watches: service/example-api")
        self.assertOnly()

    def test_alert_on_the_tool_covers_its_deployments(self):
        self.edit("deployment/example-tracker-lab.md", "environment: lab", "environment: prod")
        self.assertOnly((W, "deployment/example-tracker-lab", "-", "prod-deployment-unwatched"))
        self.copy("alert/example-api-errors.md", "alert/example-tracker-down.md",
                  ("watches: deployment/example-api-prod", "watches: tool/example-tracker"))
        self.assertOnly()

    def test_alert_on_another_service_does_not_count(self):
        self.edit(self.ALERT, "watches: deployment/example-api-prod",
                  "watches: service/example-link")
        self.assertOnly(self.UNWATCHED)

    def test_only_prod_is_checked(self):
        (self.atlas / self.ALERT).unlink()
        self.edit("deployment/example-api-prod.md", "environment: prod", "environment: unknown")
        self.edit("deployment/example-api-prod.md", "\nverified:",
                  "\nunconfirmed:\n  - environment\nverified:")
        self.edit("deployment/example-api-prod.md", "status: stable", "status: draft")
        self.assertNotIn("prod-deployment-unwatched", {k[3] for k in self.keys()})

    def test_decommissioned_deployment_is_exempt(self):
        (self.atlas / self.ALERT).unlink()
        self.edit("deployment/example-api-prod.md",
                  "status: stable\nlifecycle: active\n",
                  "status: deprecated\nlifecycle: decommissioned\ndecommissioned_on: 2026-11-01\n")
        self.assertOnly()

    def test_decommissioned_alert_does_not_count(self):
        self.edit(self.ALERT, "status: stable\nlifecycle: active\n",
                  "status: deprecated\nlifecycle: decommissioned\ndecommissioned_on: 2026-11-01\n")
        self.assertOnly(self.UNWATCHED)

    def test_alert_through_an_alias_counts(self):
        self.edit("deployment/example-api-prod.md", "on_call: true",
                  "aliases:\n  - deployment/example-api-live\non_call: true")
        self.edit(self.ALERT, "watches: deployment/example-api-prod",
                  "watches: deployment/example-api-live")
        self.assertOnly((E, "alert/example-api-errors", "watches", "relation-target-exists"))

    def test_strict_fails_and_examples_skip(self):
        self.edit(self.ALERT, "watches: deployment/example-api-prod",
                  "watches: tool/example-tracker")
        args = ["--atlas", str(self.atlas), "--now", "2026-11-14T00:00:00Z"]
        self.assertEqual(run_main(args)[0], 0)
        self.assertEqual(run_main(args + ["--strict"])[0], 1)
        loose = self.root / "loose"
        loose.mkdir()
        shutil.copy(self.atlas / "deployment" / "example-api-prod.md", loose / "dep.md")
        self.assertNotIn("prod-deployment-unwatched",
                         {k[3] for k in self.keys(examples=True, atlas=loose)})

    def test_warnings_are_capped(self):
        (self.atlas / self.ALERT).unlink()
        for i in range(3):
            self.copy("deployment/example-api-prod.md", f"deployment/example-api-prod-{i}.md",
                      ("release: example-api", f"release: example-api-{i}"))
        code, out, _ = run_main(["--atlas", str(self.atlas), "--max-per-rule", "2",
                                 "--now", "2026-11-14T00:00:00Z"])
        self.assertEqual(code, 0, out)
        lines = out.splitlines()
        self.assertEqual(len([x for x in lines if x.startswith("warning ")
                              and "[prod-deployment-unwatched]" in x]), 2)
        self.assertIn("summary rule prod-deployment-unwatched: 0 errors, 4 warnings", lines)


class IndexFileTests(Workspace):
    """Indexes generated by ci/build_index.py (ADR 0009 §1), at any depth."""
    S = "product/example-suite"

    def add_line(self, line):
        self.edit("product/example-suite.md", "\n[^admin]:", f"\n{line}\n\n[^admin]:")

    def test_nested_index_is_not_an_entity_and_its_links_are_not_checked(self):
        for rel in ("repo/index.md", "repo/example-group/index.md",
                    "repo/example-group/apps/index.md"):
            self.write(rel, "---\ntitle: generated\n---\n# Index\n\n"
                            "* [[example-api]] and [gone](/repo/example-group/apps/gone.md)"
                            " and [rel](../tool/x.md)\n")
        self.assertOnly()

    def test_link_to_a_type_index_is_valid_before_it_is_generated(self):
        self.add_line("- See [repos](/repo/index.md), [all](/index.md) and [log](/log.md).")
        self.assertOnly()

    def test_link_to_a_deeper_index_needs_the_file(self):
        self.add_line("- See [group](/repo/example-group/index.md#list).")
        self.assertOnly((E, self.S, "body line 26", "link-target-missing"))
        self.write("repo/example-group/index.md", "# Group\n")
        self.assertOnly()

    def test_link_to_an_index_of_no_folder(self):
        self.add_line("- See [x](/widget/index.md).")
        self.assertOnly((E, self.S, "body line 26", "link-target-missing"))

    def test_link_to_a_missing_log(self):
        self.add_line("- See [x](/tool/log.md).")
        self.assertOnly((E, self.S, "body line 26", "link-target-missing"))

    def test_link_to_an_index_outside_the_bundle(self):
        self.add_line("- See [y](/../index.md).")
        self.assertOnly((E, self.S, "body line 26", "link-target-missing"))


class OutputCapTests(Workspace):
    """Warnings are capped per rule in text output; errors never; json lists all."""
    ARGS = ["--now", "2026-11-14T00:00:00Z"]

    def setUp(self):
        super().setUp()
        for slug in ("one", "two", "three"):
            self.copy("product/example-suite.md", f"product/example-{slug}.md")

    def test_text_output_caps_warnings(self):
        self.edit("service/example-api.md", "kind: api", "kind: rest")
        code, out, _ = run_main(["--atlas", str(self.atlas), "--max-per-rule", "1", *self.ARGS])
        self.assertEqual(code, 1)
        lines = out.splitlines()
        orphans = [x for x in lines if x.startswith("warning ") and "[orphan-no-child]" in x]
        self.assertEqual(len(orphans), 1)
        self.assertIn("… and 2 more warning(s) [orphan-no-child] (all of them: --format json "
                      "or --max-per-rule 0)", lines)
        self.assertIn("summary rule orphan-no-child: 0 errors, 3 warnings", lines)
        self.assertIn("summary rule schema-enum: 1 errors, 0 warnings", lines)
        self.assertEqual(lines[-1], "total: 14 entities, 1 errors, 3 warnings")

    def test_errors_are_never_capped(self):
        for slug in ("one", "two", "three"):
            self.edit(f"product/example-{slug}.md", "criticality: medium", "criticality: huge")
        _code, out, _ = run_main(["--atlas", str(self.atlas), "--max-per-rule", "1", *self.ARGS])
        self.assertEqual(len([x for x in out.splitlines() if x.startswith("error ")]), 3)

    def test_no_cap_and_json(self):
        _code, out, _ = run_main(["--atlas", str(self.atlas), "--max-per-rule", "0", *self.ARGS])
        self.assertEqual(len([x for x in out.splitlines() if x.startswith("warning ")]), 3)
        self.assertNotIn("more warning(s)", out)
        _code, out, _ = run_main(["--atlas", str(self.atlas), "--max-per-rule", "1",
                                  "--format", "json", *self.ARGS])
        data = json.loads(out)
        self.assertEqual(len(data["findings"]), 3)
        self.assertEqual(data["summary"]["rules"], {"orphan-no-child": {"errors": 0,
                                                                        "warnings": 3}})

    def test_default_cap(self):
        lines = V.text_lines([V.Finding(W, f"product/p{i:02}", "-", "orphan-no-child", "m",
                                        "product") for i in range(25)], V.DEFAULT_MAX_PER_RULE)
        self.assertEqual(len(lines), V.DEFAULT_MAX_PER_RULE + 1)
        self.assertTrue(lines[-1].startswith(f"… and {25 - V.DEFAULT_MAX_PER_RULE} more"))

    def test_negative_cap_is_a_usage_error(self):
        self.assertEqual(run_main(["--atlas", str(self.atlas), "--max-per-rule", "-1"])[0], 2)


class SchemaFileTests(Workspace):
    def setUp(self):
        super().setUp()
        self.own_schemas()

    def test_unsupported_keyword(self):
        self.edit_schema("tool.schema.json",
                         lambda s: s["properties"]["url"].update({"format": "uri"}))
        self.assertOnly((E, "schemas/tool.schema.json", "/properties/url/format",
                         "schema-keyword"))

    def test_unknown_rule_id(self):
        self.edit_schema("tool.schema.json", lambda s: s["x-rules"].append({
            "id": "tool-has-url", "severity": "error", "fields": ["url"], "source": "test",
            "description": "test"}))
        self.assertOnly((E, "schemas/tool.schema.json", "/x-rules/1", "schema-rule"))

    def test_rule_field_unknown(self):
        self.edit_schema("repo.schema.json",
                         lambda s: s["x-rules"][0].update({"fields": ["colour"]}))
        self.assertOnly((E, "schemas/repo.schema.json", "/x-rules/0", "schema-rule"))

    def test_natural_key_on_unsupported_type(self):
        self.edit_schema("tool.schema.json", lambda s: s["x-rules"].append({
            "id": "natural-key-unique", "severity": "error", "fields": ["url"],
            "source": "test", "description": "test"}))
        self.assertOnly((E, "schemas/tool.schema.json", "/x-rules/1", "schema-rule"))

    def orphan_rule(self, name, fn):
        def edit(s):
            (rule,) = [r for r in s["x-rules"] if r["id"].startswith("orphan-")]
            fn(rule)
        self.edit_schema(name, edit)

    def test_orphan_table_is_checked(self):
        where = {"tool.schema.json": "/x-rules/0", "repo.schema.json": "/x-rules/1"}
        cases = [
            ("tool.schema.json", lambda r: r.update({"inbound": ["deployment.environment"]})),
            ("tool.schema.json", lambda r: r.update({"inbound": ["deployment.account"]})),
            ("tool.schema.json", lambda r: r.update({"inbound": ["widget.of"]})),
            ("tool.schema.json", lambda r: r.update({"inbound": []})),
            ("tool.schema.json", lambda r: r["exempt"].update({"origin": ["example-origin"]})),
            ("tool.schema.json", lambda r: r["exempt"].update({"hosting_model": ["vendor"]})),
            ("tool.schema.json", lambda r: r.update({"exempt": {"lifecycle": []}})),
            ("repo.schema.json", lambda r: r.update({"fields": ["lifecycle"]})),
            ("repo.schema.json", lambda r: r.update({"colour": "blue"})),
        ]
        for name, fn in cases:
            with self.subTest(name=name, case=cases.index((name, fn))):
                shutil.rmtree(self.schemas)
                self.own_schemas()
                self.orphan_rule(name, fn)
                self.assertOnly((E, f"schemas/{name}", where[name], "schema-rule"))

    def test_extra_keys_only_on_orphan_rules(self):
        self.edit_schema("repo.schema.json",
                         lambda s: s["x-rules"][0].update({"inbound": ["deployment.of"]}))
        self.assertOnly((E, "schemas/repo.schema.json", "/x-rules/0", "schema-rule"))
        shutil.rmtree(self.schemas)
        self.own_schemas()
        self.edit_schema("deployment.schema.json",
                         lambda s: s["x-rules"][-1].update({"exempt": {"lifecycle": ["dev"]}}))
        self.assertOnly((E, "schemas/deployment.schema.json", "/x-rules/4", "schema-rule"))

    def test_removed_repos_relation_cannot_be_inbound(self):
        """service.repos and tool.repos no longer exist (ADR 0003 §5, child side only)."""
        self.orphan_rule("repo.schema.json", lambda r: r.update({"inbound": ["service.repos"]}))
        self.assertOnly((E, "schemas/repo.schema.json", "/x-rules/1", "schema-rule"))

    def test_orphan_exempt_value_can_be_added_declaratively(self):
        """Example of a table change: exempting poc repos needs no code."""
        self.edit_schema("repo.schema.json", lambda s: s["x-rules"][1].update({
            "fields": ["part_of", "lifecycle", "archived", "kind"],
            "exempt": {"lifecycle": ["decommissioned"], "archived": [True], "kind": ["poc"]}}))
        rid = OrphanTests.REPO_ID
        self.edit(rid + ".md", "part_of:\n  - service/example-api\n", "")
        self.assertOnly((W, rid, "part_of", "orphan-no-parent"))
        self.edit(rid + ".md", "kind: app", "kind: poc")
        self.assertOnly()

    def test_unwatched_rule_is_checked(self):
        cases = [
            ("tool.schema.json", "/x-rules/1",
             lambda s: s["x-rules"].append({
                 "id": "prod-deployment-unwatched", "severity": "warning",
                 "fields": ["lifecycle"], "source": "test", "description": "test"})),
            ("deployment.schema.json", "/x-rules/4",
             lambda s: s["properties"]["environment"]["enum"].remove("prod")),
        ]
        for name, where, fn in cases:
            with self.subTest(name=name):
                shutil.rmtree(self.schemas)
                self.own_schemas()
                self.edit_schema(name, fn)
                got = self.keys()
                self.assertIn((E, f"schemas/{name}", where, "schema-rule"), got)
                self.assertNotIn("prod-deployment-unwatched", {k[3] for k in got})

    def test_unwatched_rule_needs_alert_watches_on_deployments(self):
        self.edit_schema("alert.schema.json", lambda s: s["properties"]["watches"].update(
            {"x-relation": ["service", "tool"], "pattern": "^(?:service|tool)/[a-z0-9-]+$"}))
        got = self.keys()
        self.assertIn((E, "schemas/deployment.schema.json", "/x-rules/4", "schema-rule"), got)

    def test_publishable_marked(self):
        self.edit_schema("tool.schema.json", lambda s: s["properties"]["url"].pop("publishable"))
        self.assertOnly((E, "schemas/tool.schema.json", "/properties/url", "publishable-marked"))

    def test_x_vocab_without_file(self):
        self.edit_schema("tool.schema.json",
                         lambda s: s["properties"]["vendor"].update({"x-vocab": "suppliers"}))
        self.assertOnly((E, "schemas/tool.schema.json", "/properties/vendor/x-vocab",
                         "schema-keyword"))

    def test_vocab_file_format(self):
        path = self.schemas / "vocab" / "tags.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["values"].reverse()
        path.write_text(json.dumps(data), encoding="utf-8")
        self.assertOnly((E, "schemas/vocab/tags.json", "values", "vocab-file"))

    def test_thresholds_file(self):
        (self.schemas / "stale-thresholds.json").write_text(json.dumps(
            {"thresholds": {t: 30 for t in json.loads(
                (SCHEMAS / "stale-thresholds.json").read_text())["thresholds"]}}),
            encoding="utf-8")
        got = self.keys()
        self.assertTrue(got)
        self.assertEqual({r for *_x, r in got}, {"stale-after-within-threshold"})

    def test_thresholds_file_malformed_is_exit_2(self):
        (self.schemas / "stale-thresholds.json").write_text('{"deployment": "90d"}',
                                                            encoding="utf-8")
        code, _out, err = run_main(["--atlas", str(self.atlas), "--schemas", str(self.schemas)])
        self.assertEqual(code, 2)
        self.assertIn("stale-thresholds.json", err)

    def test_thresholds_file_missing_is_exit_2(self):
        (self.schemas / "stale-thresholds.json").unlink()
        code, _out, err = run_main(["--atlas", str(self.atlas), "--schemas", str(self.schemas)])
        self.assertEqual(code, 2)
        self.assertIn("stale-thresholds.json", err)

    def test_invalid_json_is_exit_2(self):
        (self.schemas / "tool.schema.json").write_text("{", encoding="utf-8")
        code, _out, err = run_main(["--atlas", str(self.atlas), "--schemas", str(self.schemas)])
        self.assertEqual(code, 2)
        self.assertIn("cannot read schema", err)

    def test_every_declared_rule_is_implemented(self):
        for path in sorted(SCHEMAS.glob("*.schema.json")):
            for r in json.loads(path.read_text(encoding="utf-8")).get("x-rules", []):
                with self.subTest(path=path.name, rule=r["id"]):
                    self.assertIn(r["id"], V.RULES)


class CliTests(Workspace):
    ARGS = ["--now", "2026-11-14T00:00:00Z"]

    def test_exit_codes(self):
        self.edit("tool/example-tracker.md", "owner: example-platform-team",
                  "owner: unknown\nunconfirmed:\n  - owner")
        self.edit("tool/example-tracker.md", "status: stable", "status: draft")  # unconfirmed set
        code, out, _ = run_main(["--atlas", str(self.atlas), *self.ARGS])
        self.assertEqual(code, 0, out)
        code, out, _ = run_main(["--atlas", str(self.atlas), "--strict", *self.ARGS])
        self.assertEqual(code, 1, out)
        self.assertIn("(--strict: warnings fail)", out)
        self.edit("tool/example-tracker.md", "origin: third-party\n", "")
        code, out, _ = run_main(["--atlas", str(self.atlas), *self.ARGS])
        self.assertEqual(code, 1, out)

    def test_usage_errors(self):
        self.assertEqual(run_main(["--atlas", str(self.root / "nowhere")])[0], 2)
        self.assertEqual(run_main(["--atlas", str(self.atlas), "--now", "yesterday"])[0], 2)
        self.assertEqual(run_main(["--bogus"])[0], 2)
        self.assertEqual(run_main(["--format", "xml"])[0], 2)

    def test_text_format(self):
        self.edit("service/example-api.md", "kind: api", "kind: rest")
        self.edit("tool/example-tracker.md", "owner: example-platform-team",
                  "owner: unknown\nunconfirmed:\n  - owner")
        self.edit("tool/example-tracker.md", "status: stable", "status: draft")  # unconfirmed set
        _code, out, _ = run_main(["--atlas", str(self.atlas), *self.ARGS])
        lines = out.splitlines()
        findings = [x for x in lines if x.startswith(("error ", "warning "))]
        self.assertEqual(findings, sorted(findings))
        self.assertEqual(len(findings), 3)
        for line in findings:
            self.assertRegex(line, r"^(error|warning) [^ :]+: [^:]+: .+ \[[a-z-]+\]$")
        self.assertIn("summary service: 2 entities, 1 errors, 0 warnings", lines)
        self.assertIn("summary tool: 2 entities, 0 errors, 2 warnings", lines)
        self.assertEqual(lines[-1], "total: 11 entities, 1 errors, 2 warnings")

    def test_json_format(self):
        self.edit("service/example-api.md", "kind: api", "kind: rest")
        code, out, _ = run_main(["--atlas", str(self.atlas), "--format", "json", *self.ARGS])
        data = json.loads(out)
        self.assertEqual(code, 1)
        self.assertEqual(data["exit"], 1)
        self.assertEqual(data["findings"], [{
            "severity": "error", "subject": "service/example-api", "field": "kind",
            "rule": "schema-enum", "message": data["findings"][0]["message"]}])
        self.assertEqual(data["summary"]["types"]["service"]["errors"], 1)

    def test_values_are_never_printed(self):
        secret = "sk" + "-Q7f2" + "Lx9pV3mN8rT1"
        self.edit("service/example-api.md", "kind: api", f"kind: {secret}")
        self.edit("service/example-api.md", "  - fleet", f"  - {secret.lower()}")
        self.edit("service/example-api.md", "on_call: true", f"on_call: true\ncolour: {secret}")
        self.edit("service/example-api.md", 'resource: "gl:', f'resource: "{secret}:')
        self.edit("product/example-suite.md", "(/tool/example-tracker.md)",
                  f"(/tool/{secret.lower()}.md)")
        for fmt in ("text", "json"):
            _code, out, err = run_main(["--atlas", str(self.atlas), "--format", fmt, *self.ARGS])
            self.assertNotIn(secret, out + err)
            self.assertNotIn(secret.lower(), out + err)
            self.assertNotIn(secret[3:], out + err)


class LogFormatTests(unittest.TestCase):
    TYPES = sorted(json.loads((SCHEMAS / "stale-thresholds.json").read_text(encoding="utf-8"))["thresholds"])
    ACTOR = json.loads((BASE / "common.schema.json").read_text(encoding="utf-8"))[
        "properties"]["verified"]["items"]["properties"]["by"]["pattern"]
    ROLES = {"atlas-admin", "on-call", "tool-owner"}
    GOOD = ("# Atlas Update Log\n\n## 2026-12-01\n"
            "* **Collection**: Refreshed GitLab repositories for the example-group group.\n"
            "  * actor: process:collect-gitlab\n  * collector: gitlab\n  * scope: repo/example-group/\n"
            "  * created: 3\n  * updated: 120\n  * decommissioned: 1\n"
            "  * by_type: repo 3/120/1\n  * note: 1 project transferred; alias added.\n\n"
            "## 2026-11-28\n* **Migration**: Migrated the accounts table.\n"
            "  * actor: process:migrate-example-inventory\n"
            "  * source: example-inventory\n  * scope: cloud-account\n"
            "  * created: 40\n  * updated: 0\n  * decommissioned: 0\n")

    def check(self, text):
        return atlas_log.check(text, types=self.TYPES, actor_pattern=self.ACTOR, roles=self.ROLES,
                               collectors=("gitlab", "aws", "ovh"),
                               sources=("example-inventory", "example-notes", "example-sheets",
                                        "contract-2"))

    def test_valid(self):
        for text in ("", "# Atlas Update Log\n", self.GOOD,
                     (REPO / "atlas" / "log.md").read_text(encoding="utf-8"),
                     (BASE / "log-format.md").read_text(encoding="utf-8")
                     .split("```markdown\n")[2].split("```")[0]):
            with self.subTest(text=text[:40]):
                self.assertEqual(self.check(text), [])

    def test_invalid(self):
        cases = {
            "days not newest first": ("## 2026-12-01", "## 2026-10-01"),
            "unreal date": ("## 2026-12-01", "## 2026-02-30"),
            "repeated day": ("## 2026-11-28", "## 2026-12-01"),
            "bad kind": ("**Collection**", "**Harvest**"),
            "empty summary": ("**Migration**: Migrated the accounts table.", "**Migration**: "),
            "missing actor": ("  * actor: process:collect-gitlab\n", ""),
            "missing collector": ("  * collector: gitlab\n", ""),
            "collector on migration": ("  * source: example-inventory\n",
                                       "  * source: example-inventory\n"
                                       "  * collector: gitlab\n"),
            "bad collector": ("collector: gitlab", "collector: jira"),
            "bad source": ("source: example-inventory", "source: wiki"),
            "bad actor": ("actor: process:collect-gitlab", "actor: Jane Doe"),
            "bad role": ("actor: process:collect-gitlab", "actor: human:boss"),
            "bad scope": ("scope: repo/example-group/", "scope: repo/example-group"),
            "bad count": ("created: 40", "created: -1"),
            "by_type sum": ("by_type: repo 3/120/1", "by_type: repo 2/120/1"),
            "by_type type": ("by_type: repo 3/120/1", "by_type: repos 3/120/1"),
            "unknown field": ("  * note: 1", "  * comment: 1"),
            "order": ("  * collector: gitlab\n  * scope: repo/example-group/\n",
                      "  * scope: repo/example-group/\n  * collector: gitlab\n"),
            "repeated field": ("  * created: 40\n", "  * created: 40\n  * created: 40\n"),
            "stray line": ("## 2026-11-28\n", "## 2026-11-28\nSome prose.\n"),
            "dash bullet": ("* **Migration**", "- **Migration**"),
            "empty day": ("## 2026-11-28\n", "## 2026-11-30\n\n## 2026-11-28\n"),
            "second title": ("## 2026-11-28\n", "# Again\n\n## 2026-11-28\n"),
            "run before day": ("# Atlas Update Log\n\n", "# Atlas Update Log\n\n"
                               "* **Collection**: x\n"),
        }
        for name, (old, new) in cases.items():
            with self.subTest(name):
                self.assertIn(old, self.GOOD)
                problems = self.check(self.GOOD.replace(old, new, 1))
                self.assertTrue(problems, name)

    def test_edit(self):
        good = ("## 2026-12-02\n* **Edit**: Filled two repositories.\n"
                "  * actor: claude-code/example-model\n  * scope: repo\n"
                "  * created: 0\n  * updated: 2\n  * decommissioned: 0\n")
        self.assertEqual(self.check(good), [])
        self.assertEqual(self.check(good.replace("claude-code/example-model",
                                                 "human:atlas-admin")), [])
        for name, (old, new) in {
            "process actor": ("claude-code/example-model", "process:collect-gitlab"),
            "collector": ("  * scope", "  * collector: gitlab\n  * scope"),
            "source": ("  * scope", "  * source: example-inventory\n  * scope"),
            "missing actor": ("  * actor: claude-code/example-model\n", ""),
        }.items():
            with self.subTest(name):
                self.assertEqual(len(self.check(good.replace(old, new, 1))), 1)

    def test_messages_do_not_repeat_values(self):
        problems = self.check(self.GOOD.replace("actor: process:collect-gitlab",
                                                "actor: secret-value-xyz"))
        self.assertTrue(problems)
        for _line, msg in problems:
            self.assertNotIn("secret-value-xyz", msg)


class StatusLibTests(unittest.TestCase):
    """ci/lib/status.py: the rule shared with collect/lib (ADR 0003 amendment of 2026-11-13)."""
    H = [{"by": "human:atlas-admin", "at": "2026-11-13T10:00:00+01:00"}]
    C = [{"by": "process:collect-gitlab", "at": "2026-11-13T10:00:00+01:00"}]
    M = [{"by": "process:migrate-example-notes", "at": "2026-11-13T10:00:00+01:00"},
         {"by": "claude-code/example-model", "at": "2026-11-12T10:00:00+01:00"}]

    def test_rule(self):
        x = status_lib.expected_status
        self.assertEqual(x("active", self.H, None), "stable")
        self.assertEqual(x("active", self.C, []), "stable")
        self.assertEqual(x("active", self.C, ["owner"]), "draft")
        self.assertEqual(x("unknown", self.H + self.M, ["lifecycle"]), "draft")
        self.assertEqual(x("active", self.M, None), "draft")
        self.assertEqual(x("active", None, None), "draft")
        self.assertEqual(x("decommissioned", self.M, ["owner"]), "deprecated")
        self.assertEqual(x("decommissioned", self.H, None), "deprecated")


if __name__ == "__main__":
    unittest.main()
