"""Tests of the AWS collector (cloud-account). Every value is fictional."""
from __future__ import annotations

import unittest
from unittest import mock

from okf_atlas.ci.lib import frontmatter as reader
from okf_atlas.collect.aws import api
from okf_atlas.collect.aws.collector import ConfigError, collect_accounts, load_neutral_names

from .helpers import LATER, RUN_AT, TempAtlas, j

MGMT = j("1111", "1111", "1111")
PROD = j("2222", "2222", "2222")
PERSONAL = j("3333", "3333", "3333")
NEW = j("4444", "4444", "4444")
CLOSED = j("5555", "5555", "5555")


def entity(account_id, name, title=None, extra=""):
    return f"""\
---
type: cloud-account
title: {title or name}
description: Example account, described by hand.
status: draft
lifecycle: active
owner: example-platform-team
aliases:
  - ACC-901
provider: aws
account_id: "{account_id}"
account_name: {name}
environment: prod
{extra}unconfirmed:
  - environment
verified:
  - by: "process:migrate-example-inventory"
    at: 2026-11-12T00:00:00+01:00
sources:
  - id: inventory
    resource: "gl:example-group/example-inventory:accounts.md"
    title: Example inventory, accounts table
stale_after: 2027-05-11T00:00:00+01:00
---

# Layout

- Hosts the example zone.[^inventory]

[^inventory]: Example inventory, accounts table.
"""


def data(accounts=None, psets=None, error=None):
    if accounts is None:
        accounts = [
            {"Id": MGMT, "Name": "Example Core", "Status": "ACTIVE"},
            {"Id": PROD, "Name": "example-prod-renamed", "Status": "ACTIVE"},
        ]
    return {"management_id": MGMT, "accounts": accounts, "permission_sets": psets,
            "permission_sets_error": error}


class CollectAccountsTests(unittest.TestCase):
    def setUp(self):
        self.atlas = TempAtlas()
        self.addCleanup(self.atlas.cleanup)
        self.atlas.write("cloud-account/example-core", entity(MGMT, "Example Core"))
        self.atlas.write("cloud-account/example-prod", entity(PROD, "example-prod"))

    def collect(self, d, **kw):
        kw.setdefault("run_at", RUN_AT)
        kw.setdefault("neutral_names", {})
        kw.setdefault("sso_region", "eu-west-1")
        return collect_accounts(d, atlas_dir=self.atlas.root, **kw)

    def fm(self, entity_id):
        return reader.read_text(self.atlas.read(entity_id)).data

    def test_matched_entity_keeps_id_and_hand_written_fields(self):
        report, out, entry = self.collect(data())
        self.assertFalse(report.has_errors())
        fm = self.fm("cloud-account/example-prod")   # the slug never follows a rename
        self.assertEqual(fm["account_name"], "example-prod-renamed")
        self.assertEqual(fm["title"], "example-prod")
        self.assertEqual(fm["owner"], "example-platform-team")
        self.assertEqual(fm["environment"], "prod")
        self.assertEqual(fm["aliases"], ["ACC-901"])
        self.assertEqual(fm["verified"][0]["by"], "process:collect-aws")
        resources = [s["resource"] for s in fm["sources"]]
        self.assertIn("aws:example-core/eu-west-3:organizations:ListAccounts", resources)
        self.assertIn("gl:example-group/example-inventory:accounts.md", resources)
        self.assertIn("Hosts the example zone.", self.atlas.read("cloud-account/example-prod"))
        self.assertEqual(out.listed, 2)
        self.assertIn("2 accounts listed", entry)
        self.assertIn("Refreshed the AWS accounts", self.atlas.read("log"))

    def test_no_account_number_in_log_or_sources(self):
        self.collect(data())
        for text in (self.atlas.read("log"),):
            for number in (MGMT, PROD):
                self.assertNotIn(number, text)
        for s in self.fm("cloud-account/example-prod")["sources"]:
            self.assertNotIn(PROD, s["resource"])

    def test_neutral_name_is_not_overwritten(self):
        self.atlas.write("cloud-account/example-personal",
                         entity(PERSONAL, "Example sandbox"))
        d = data([{"Id": MGMT, "Name": "Example Core", "Status": "ACTIVE"},
                  {"Id": PERSONAL, "Name": "Firstname Lastname", "Status": "ACTIVE"}])
        report, out, _ = self.collect(
            d, neutral_names={"cloud-account/example-personal": "Example sandbox"})
        self.assertEqual(out.neutral, 1)
        text = self.atlas.read("cloud-account/example-personal")
        self.assertNotIn("Lastname", text)
        self.assertEqual(self.fm("cloud-account/example-personal")["account_name"],
                         "Example sandbox")

    def test_new_account_is_created_as_a_draft(self):
        d = data([{"Id": MGMT, "Name": "Example Core", "Status": "ACTIVE"},
                  {"Id": PROD, "Name": "example-prod", "Status": "ACTIVE"},
                  {"Id": NEW, "Name": "Example New_Account", "Status": "ACTIVE"}])
        report, _, _ = self.collect(d)
        self.assertEqual(report.t("cloud-account").created, ["cloud-account/example-new-account"])
        fm = self.fm("cloud-account/example-new-account")
        self.assertEqual(fm["account_id"], NEW)
        self.assertEqual(fm["status"], "draft")
        self.assertEqual(fm["owner"], "example-platform-team")                # default team
        self.assertNotIn("owner", fm["unconfirmed"])
        self.assertIn({"id": "owner", "resource": "user:2026-11-19",
                       "title": "Default owning team of the example atlas"},
                      fm["sources"])

    def test_closed_account_without_entity_is_not_created(self):
        d = data([{"Id": MGMT, "Name": "Example Core", "Status": "ACTIVE"},
                  {"Id": PROD, "Name": "example-prod", "Status": "ACTIVE"},
                  {"Id": CLOSED, "Name": "example-closed", "Status": "SUSPENDED"}])
        report, out, entry = self.collect(d)
        self.assertEqual(report.t("cloud-account").created, [])
        self.assertEqual((out.not_active, out.not_created), (1, 1))
        self.assertIn("1 not active", entry)

    def test_closed_account_with_entity_is_reported_not_decommissioned(self):
        d = data([{"Id": MGMT, "Name": "Example Core", "Status": "ACTIVE"},
                  {"Id": PROD, "Name": "example-prod", "Status": "SUSPENDED"}])
        report, _, _ = self.collect(d)
        self.assertEqual(self.fm("cloud-account/example-prod")["lifecycle"], "active")
        self.assertTrue(any("cloud-account/example-prod" in w and "decommissioned" in w
                            for w in report.t("cloud-account").warnings))

    def test_permission_sets_written_when_collected(self):
        d = data(psets={MGMT: ["ExampleAdmin"], PROD: ["ExampleAdmin", "ExampleReadOnly"]})
        _, out, entry = self.collect(d, sso_region="eu-west-1")
        fm = self.fm("cloud-account/example-prod")
        self.assertEqual(fm["permission_sets"], ["ExampleAdmin", "ExampleReadOnly"])
        self.assertIn("aws:example-core/eu-west-1:sso-admin:ListPermissionSetsProvisionedToAccount",
                      [s["resource"] for s in fm["sources"]])
        self.assertTrue(out.permission_sets)
        self.assertIn("permission set names collected", entry)

    def test_permission_sets_untouched_when_not_collected(self):
        self.atlas.write("cloud-account/example-prod",
                         entity(PROD, "example-prod",
                                extra="permission_sets:\n  - ExampleKept\n"))
        report, _, _ = self.collect(data(error="sso-admin list-instances failed (AccessDenied)"))
        self.assertEqual(self.fm("cloud-account/example-prod")["permission_sets"], ["ExampleKept"])
        self.assertTrue(any("permission sets not collected" in w
                            for w in report.t("cloud-account").warnings))

    def test_profile_outside_the_management_account_is_refused(self):
        d = data()
        d["management_id"] = NEW
        with self.assertRaises(api.AwsError):
            self.collect(d)

    def test_entity_absent_from_the_organisation_is_reported_only(self):
        self.atlas.write("cloud-account/example-gone", entity(CLOSED, "example-gone"))
        before = self.atlas.read("cloud-account/example-gone")
        report, _, _ = self.collect(data())
        self.assertEqual(self.atlas.read("cloud-account/example-gone"), before)
        self.assertIn("cloud-account/example-gone", report.summary())

    def test_idempotent(self):
        self.collect(data())
        first = self.atlas.files()
        self.collect(data(), write_log=False)
        self.assertEqual(self.atlas.files(), first)
        self.collect(data(), run_at=LATER, write_log=False)
        self.assertNotEqual(self.atlas.files(), first)

    def test_dry_run_writes_nothing(self):
        before = self.atlas.files()
        report, _, entry = self.collect(data(), dry_run=True)
        self.assertEqual(self.atlas.files(), before)
        self.assertTrue(entry)


class NeutralNamesTests(unittest.TestCase):
    def test_committed_file_loads(self):
        names = load_neutral_names()
        self.assertTrue(all(k.startswith("cloud-account/") for k in names))

    def test_bad_file(self):
        t = TempAtlas()
        self.addCleanup(t.cleanup)
        p = t.root / "neutral-names.json"
        p.write_text('{"repo/x": "y"}', encoding="utf-8")
        with self.assertRaises(ConfigError):
            load_neutral_names(p)


class ApiTests(unittest.TestCase):
    def run_result(self, stdout="null", returncode=0, stderr=""):
        return mock.Mock(stdout=stdout, returncode=returncode, stderr=stderr)

    def test_only_listed_reads_are_built(self):
        aws = api.Aws("example-profile")
        with mock.patch("subprocess.run") as run:
            for service, operation in (("organizations", "list-roots"),
                                       ("organizations", "close-account"),
                                       ("iam", "list-users")):
                with self.assertRaises(api.AwsError):
                    aws.call(service, operation)
            with self.assertRaises(api.AwsError):
                aws.call("organizations", "list-accounts", profile="other")
            run.assert_not_called()

    def test_account_list_is_filtered_by_the_cli(self):
        aws = api.Aws("example-profile", "eu-west-1")
        with mock.patch("subprocess.run", return_value=self.run_result("[]")) as run:
            self.assertEqual(aws.call("organizations", "list-accounts"), [])
        cmd = run.call_args[0][0]
        query = cmd[cmd.index("--query") + 1]
        self.assertNotIn("Email", query)
        self.assertEqual(query, "Accounts[].{Id:Id,Name:Name,Status:Status}")
        self.assertIn("example-profile", cmd)
        self.assertEqual(cmd[cmd.index("--region") + 1], "eu-west-1")

    def test_error_message_does_not_repeat_the_cli_output(self):
        aws = api.Aws("example-profile")
        stderr = f"An error occurred (AccessDeniedException) when calling X: arn:aws:iam::{PROD}:role/x"
        with mock.patch("subprocess.run", return_value=self.run_result("", 254, stderr)):
            with self.assertRaises(api.AwsError) as ctx:
                aws.call("sts", "get-caller-identity")
        self.assertIn("AccessDeniedException", str(ctx.exception))
        self.assertNotIn(PROD, str(ctx.exception))

    def test_region_of_the_profile_is_used_when_none_is_given(self):
        self.assertEqual(api.Aws("example-profile", "eu-west-1").effective_region(), "eu-west-1")
        with mock.patch("subprocess.run", return_value=self.run_result("eu-central-1\n")) as run:
            self.assertEqual(api.Aws("example-profile").effective_region(), "eu-central-1")
        self.assertEqual(run.call_args[0][0][1:4], ["configure", "get", "region"])
        with mock.patch("subprocess.run", return_value=self.run_result("", 1)):
            with self.assertRaises(api.AwsError):
                api.Aws("example-profile").effective_region()

    def test_permission_sets_need_their_region(self):
        t = TempAtlas()
        self.addCleanup(t.cleanup)
        t.write("cloud-account/example-core", entity(MGMT, "Example Core"))
        d = data([{"Id": MGMT, "Name": "Example Core", "Status": "ACTIVE"}],
                 psets={MGMT: ["ExampleAdmin"]})
        with self.assertRaises(api.AwsError):
            collect_accounts(d, atlas_dir=t.root, run_at=RUN_AT, neutral_names={}, sso_region=None)

    def test_invalid_profile_or_region(self):
        for bad in ("", "a b", "x;y"):
            with self.assertRaises(api.AwsError):
                api.Aws(bad)
        with self.assertRaises(api.AwsError):
            api.Aws("example-profile", "paris")

    def test_fetch_reads_permission_set_names_once_each(self):
        answers = {
            ("sts", "get-caller-identity"): MGMT,
            ("organizations", "list-accounts"): [{"Id": MGMT, "Name": "Example Core", "Status": "ACTIVE"},
                                                 {"Id": PROD, "Name": "example-prod", "Status": "ACTIVE"}],
            ("sso-admin", "list-instances"): ["instance-arn"],
            ("sso-admin", "list-permission-sets-provisioned-to-account"): ["ps-b", "ps-a"],
        }
        calls = []

        def call(service, operation, **options):
            calls.append((service, operation))
            if operation == "describe-permission-set":
                return {"ps-a": "ExampleAdmin", "ps-b": "ExampleReadOnly"}[options["permission_set_arn"]]
            return answers[(service, operation)]

        aws = mock.Mock(call=call)
        d = api.fetch(aws)
        self.assertEqual(d["permission_sets"], {MGMT: ["ExampleAdmin", "ExampleReadOnly"],
                                                PROD: ["ExampleAdmin", "ExampleReadOnly"]})
        self.assertEqual(calls.count(("sso-admin", "describe-permission-set")), 2)

    def test_fetch_survives_an_unreadable_identity_center(self):
        def call(service, operation, **options):
            if service == "sso-admin":
                raise api.AwsError("sso-admin list-instances failed (AccessDeniedException)")
            return MGMT if service == "sts" else []

        d = api.fetch(mock.Mock(call=call))
        self.assertIsNone(d["permission_sets"])
        self.assertIn("AccessDenied", d["permission_sets_error"])


if __name__ == "__main__":
    unittest.main()
