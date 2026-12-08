"""Tests of the AWS alarm collection (alert entities). Every value is fictional."""
from __future__ import annotations

import contextlib
import io
import json
import unittest
from unittest import mock

from okf_atlas.ci.lib import frontmatter as reader
from okf_atlas.collect.aws import alarms, api
from okf_atlas.collect.aws.alarms import collect_alarms, compile_pattern, matches
from okf_atlas.collect.aws.collector import main

from .helpers import LATER, RUN_AT, TempAtlas, j

PROD = j("2222", "2222", "2222")
DEV = j("3333", "3333", "3333")
STRANGER = j("9999", "9999", "9999")


from okf_atlas.ci.lib.schema_home import BASE_DIR as BASE  # noqa: E402  the engine's base schemas
def account(account_id, name):
    return f"""\
---
type: cloud-account
title: {name}
description: Example account, described by hand.
status: draft
lifecycle: active
owner: example-platform-team
provider: aws
account_id: "{account_id}"
account_name: {name}
environment: prod
verified:
  - by: "process:migrate-example-inventory"
    at: 2026-11-12T00:00:00+01:00
sources:
  - id: inventory
    resource: "gl:example-group/example-inventory:accounts.md"
    title: Example inventory, accounts table
stale_after: 2027-05-11T00:00:00+01:00
---
"""


def alert(pattern, has_action="true", extra="", sources='  - resource: "aws:example-prod/eu-west-1"\n',
          source="cloudwatch"):
    return f"""\
---
type: alert
title: Example alert
description: Example alarms, described by hand.
tags:
  - example-tag-fleet
status: draft
lifecycle: active
# owner confirmed by the platform team
owner: example-platform-team
aliases:
  - EXA-042
on_call: true
watches: deployment/example-api-prod
alert_source: {source}
name_pattern: "{pattern}"
severity: major  # set by hand
has_action: {has_action}
{extra}deployed_by: "example-group/example-iac"
verified:
  - by: "process:migrate-example-inventory"
    at: 2026-11-12T00:00:00+01:00
sources:
  - id: inventory
    resource: "gl:example-group/example-inventory:alerts.md"
    title: Example inventory, alerts table
{sources}stale_after: 2027-02-10T00:00:00+01:00
---

# Layout

- One alarm per example channel.[^inventory]

[^inventory]: Example inventory, alerts table.
"""


def sns(topic, account_id=PROD, region="eu-west-1"):
    return f"arn:aws:sns:{region}:{account_id}:{topic}"


def alarm(name, topics=("example-alerts",), enabled=True, composite=False, other=()):
    raw = {"AlarmName": name, "ActionsEnabled": enabled,
           "AlarmActions": [sns(t) for t in topics] + list(other)}
    return api._alarm(raw, composite)


METRIC = {"Namespace": "Example/Api", "MetricName": "Errors", "Statistic": "Sum",
          "ComparisonOperator": "GreaterThanOrEqualToThreshold", "Threshold": 5.0,
          "Period": 300, "EvaluationPeriods": 3, "DatapointsToAlarm": 2}


def place(alarms_, account_id=PROD, region="eu-west-1", n=1, error=None):
    return {"n": n, "region": region, "account_id": account_id,
            "alarms": None if error else list(alarms_), "error": error}


def data(*places):
    return {"places": list(places), "requests": 2 * len(places)}


class PatternTests(unittest.TestCase):
    def test_without_star_is_the_exact_name(self):
        self.assertTrue(matches("example-api-errors", "example-api-errors"))
        self.assertFalse(matches("example-api-errors", "example-api-errors-2"))
        self.assertFalse(matches("example-api-errors", "x-example-api-errors"))

    def test_star_in_the_middle_and_at_both_ends(self):
        self.assertTrue(matches("example-*-input-loss", "example-one-input-loss"))
        self.assertTrue(matches("example-*-input-loss", "example--input-loss"))  # empty run
        self.assertFalse(matches("example-*-input-loss", "example-one-input-loss-2"))
        self.assertTrue(matches("example-api-*", "example-api-"))
        self.assertTrue(matches("example-api-*", "example-api-5xx"))
        self.assertFalse(matches("example-api-*", "example-api"))
        self.assertTrue(matches("*-alarm", "one-alarm"))
        self.assertTrue(matches("*api*", "example-api-5xx"))
        self.assertTrue(matches("a*b*c", "a-b-b-c"))
        self.assertFalse(matches("a*b*c", "a-c-b"))
        self.assertTrue(matches("*", ""))
        self.assertTrue(matches("a**b", "ab"))

    def test_every_other_character_is_literal(self):
        name = "[Example Endpoint Monitor] ALERT / RECOVERED"
        self.assertTrue(matches(name, name))
        self.assertFalse(matches("[ab]", "a"))            # not a character class
        self.assertTrue(matches("[ab]", "[ab]"))
        self.assertFalse(matches("example-?", "example-1"))    # not "one character"
        self.assertTrue(matches("example-?", "example-?"))
        self.assertFalse(matches("example.api", "example-api"))  # not "any character"
        self.assertTrue(matches("example.api", "example.api"))
        self.assertTrue(matches("Example Alarm * eu-west-1", "Example Alarm disk space eu-west-1"))
        self.assertFalse(matches("Example Alarm * eu-west-1", "Example Alarm disk space eu-west-2"))
        self.assertTrue(matches("a+b(c)|d\\e^$", "a+b(c)|d\\e^$"))
        self.assertTrue(matches("line*end", "line\nbreak end"))

    def test_case_sensitive(self):
        self.assertFalse(matches("Example-*", "example-one"))
        self.assertFalse(matches("example-api", "Example-Api"))

    def test_compiled_once(self):
        self.assertTrue(compile_pattern("a*").fullmatch("abc"))


class CollectAlarmsTests(unittest.TestCase):
    def setUp(self):
        self.atlas = TempAtlas()
        self.addCleanup(self.atlas.cleanup)
        self.atlas.write("cloud-account/example-prod", account(PROD, "Example-Prod"))
        self.atlas.write("cloud-account/example-dev", account(DEV, "example-dev"))
        self.atlas.write("alert/example-api", alert("example-api-*"))

    def collect(self, d, **kw):
        kw.setdefault("run_at", RUN_AT)
        return collect_alarms(d, atlas_dir=self.atlas.root, **kw)

    def fm(self, entity_id):
        return reader.read_text(self.atlas.read(entity_id)).data

    def resources(self, entity_id):
        return [s["resource"] for s in self.fm(entity_id)["sources"]]

    # -- matching -------------------------------------------------------------------

    def test_single_match_refreshes_the_entity(self):
        report, out, entry = self.collect(data(place([alarm("example-api-5xx"),
                                                      alarm("example-api-latency")])))
        self.assertFalse(report.has_errors())
        self.assertEqual((out.alarms, out.matched, out.unmatched, out.overlaps), (2, 2, [], []))
        fm = self.fm("alert/example-api")
        self.assertEqual(fm["verified"][0]["by"], "process:collect-aws")
        self.assertEqual(fm["verified"][1]["by"], "process:migrate-example-inventory")
        self.assertEqual(fm["stale_after"][:10], "2027-02-11")   # run + 90 days
        self.assertEqual(self.resources("alert/example-api"),
                         ["gl:example-group/example-inventory:alerts.md",
                          "aws:example-prod/eu-west-1:cloudwatch:DescribeAlarms"])
        self.assertEqual(fm["name_pattern"], "example-api-*")
        self.assertIn("Refreshed the alert entities", self.atlas.read("log"))
        self.assertIn("1 of 1 places read; 2 alarms listed, 2 matched, 0 unmatched; "
                      "0 patterns not seen; 0 alarm names matching several patterns", entry)

    def test_the_number_of_alarms_is_not_written(self):
        before = self.atlas.read("alert/example-api")
        self.collect(data(place([alarm("example-api-%d" % i) for i in range(7)])))
        added = set(self.atlas.read("alert/example-api").split("\n")) - set(before.split("\n"))
        self.assertFalse(any("7" in line for line in added if "at:" not in line
                             and "stale_after" not in line), added)

    def test_hand_written_fields_and_body_are_kept_byte_for_byte(self):
        before = self.atlas.read("alert/example-api")
        self.collect(data(place([alarm("example-api-5xx")])))
        after = self.atlas.read("alert/example-api")
        self.assertEqual(before.split("---\n", 2)[2], after.split("---\n", 2)[2])   # the body
        kept = [line for line in before.split("\n")
                if not line.startswith(("status:", "verified", "  - by", "    at", "stale_after",
                                        '  - resource: "aws:'))]   # status: lib rule
        position = 0
        lines = after.split("\n")
        for line in kept:       # every other line, unchanged and in the same order
            position = lines.index(line, position) + 1
        for line in ("# owner confirmed by the platform team", "severity: major  # set by hand",
                     "watches: deployment/example-api-prod", "  - EXA-042",
                     'deployed_by: "example-group/example-iac"', "has_action: true"):
            self.assertIn(line, lines)

    def test_unmatched_autoscaling_alarm_is_counted_not_reported(self):
        policy = "arn:aws:autoscaling:eu-west-1:%s:scalingPolicy:x" % PROD
        tracking = alarm("TargetTracking-service/example/example-AlarmHigh-1", topics=(),
                         other=[policy])
        notifying = alarm("TargetTracking-service/example/example-AlarmLow-2")   # has a topic
        _, out, entry = self.collect(data(place([alarm("example-api-5xx"), tracking, notifying])))
        self.assertEqual(out.autoscaling, 1)
        self.assertEqual([n for n, _ in out.unmatched],
                         ["TargetTracking-service/example/example-AlarmLow-2"])
        self.assertIn("autoscaling alarms ignored: 1", alarms.describe(out))
        self.assertIn("1 autoscaling alarms ignored", entry)

    def test_autoscaling_alarm_named_by_a_pattern_still_matches(self):
        policy = "arn:aws:autoscaling:eu-west-1:%s:scalingPolicy:x" % PROD
        self.atlas.write("alert/example-api", alert("TargetTracking-*"))
        _, out, _ = self.collect(data(place([alarm("TargetTracking-a", topics=(), other=[policy])])))
        self.assertEqual((out.matched, out.autoscaling), (1, 0))

    def test_unmatched_alarm_is_reported_and_nothing_is_created(self):
        files = set(self.atlas.files())
        report, out, entry = self.collect(data(place([alarm("example-api-5xx"),
                                                      alarm("other-service-errors")])))
        self.assertEqual(out.unmatched, [("other-service-errors", "example-prod/eu-west-1")])
        self.assertEqual(set(self.atlas.files()), files)
        self.assertEqual(report.t("alert").created, [])
        self.assertIn("unmatched: other-service-errors [example-prod/eu-west-1]",
                      alarms.describe(out))
        self.assertIn("1 unmatched", entry)
        self.assertNotIn("other-service-errors", self.atlas.read("log"))   # counts only
        self.assertFalse(report.has_errors())

    def test_pattern_not_seen_is_reported_and_not_touched(self):
        self.atlas.write("alert/example-gone", alert("example-gone-*"))
        before = self.atlas.read("alert/example-gone")
        report, out, entry = self.collect(data(place([alarm("example-api-5xx")])))
        self.assertEqual(report.t("alert").not_seen, ["alert/example-gone"])
        self.assertEqual(out.not_seen, 1)
        self.assertEqual(self.atlas.read("alert/example-gone"), before)
        self.assertEqual(self.fm("alert/example-gone")["lifecycle"], "active")
        self.assertIn("1 patterns not seen", entry)
        self.assertFalse(report.has_errors())

    def test_not_seen_is_not_said_of_a_place_that_was_not_read(self):
        self.atlas.write("alert/example-dev-only",
                         alert("example-dev-*", sources='  - resource: "aws:example-dev/eu-west-1"\n'))
        report, _, _ = self.collect(data(place([alarm("example-api-5xx")])))
        self.assertEqual(report.t("alert").not_seen, [])

    def test_other_alert_sources_are_ignored(self):
        self.atlas.write("alert/example-script", alert("example-api-*", source="script"))
        before = self.atlas.read("alert/example-script")
        report, out, _ = self.collect(data(place([alarm("example-api-5xx")])))
        self.assertEqual(out.overlaps, [])
        self.assertEqual(self.atlas.read("alert/example-script"), before)
        self.assertEqual(report.t("alert").not_seen, [])

    def test_overlap_is_an_error_and_nothing_is_written_for_both(self):
        self.atlas.write("alert/example-api-5xx", alert("example-*-5xx"))
        self.atlas.write("alert/example-other", alert("example-other-*"))
        before = self.atlas.files()
        report, out, entry = self.collect(data(place([
            alarm("example-api-5xx"),        # both patterns
            alarm("example-api-latency"),    # the first one only: still not written
            alarm("example-other-errors"),
        ])), write_log=False)
        self.assertEqual(out.overlaps,
                         [("example-api-5xx", ["alert/example-api", "alert/example-api-5xx"])])
        self.assertTrue(report.has_errors())
        text = report.summary()
        self.assertIn("example-api-5xx", text)
        self.assertIn("alert/example-api, alert/example-api-5xx", text)
        after = self.atlas.files()
        for entity_id in ("alert/example-api", "alert/example-api-5xx"):
            self.assertEqual(after[entity_id + ".md"], before[entity_id + ".md"])
            self.assertNotIn(entity_id, report.t("alert").not_seen)
        self.assertNotEqual(after["alert/example-other.md"], before["alert/example-other.md"])
        self.assertIn("1 alarm names matching several patterns", entry)

    # -- places ---------------------------------------------------------------------

    def test_same_family_in_two_places_is_one_entity_with_two_sources(self):
        d = data(place([alarm("example-api-5xx")]),
                 place([alarm("example-api-5xx")], account_id=DEV, region="eu-central-1", n=2),
                 place([alarm("example-api-latency")], region="us-east-1", n=3))
        report, out, _ = self.collect(d)
        self.assertEqual(report.t("alert").updated, ["alert/example-api"])
        self.assertEqual(self.resources("alert/example-api")[1:],
                         ["aws:example-dev/eu-central-1:cloudwatch:DescribeAlarms",
                          "aws:example-prod/eu-west-1:cloudwatch:DescribeAlarms",
                          "aws:example-prod/us-east-1:cloudwatch:DescribeAlarms"])
        self.assertEqual((out.places_read, out.matched), (3, 3))

    def test_source_of_a_place_not_read_is_kept(self):
        self.atlas.write("alert/example-api", alert(
            "example-api-*", sources='  - resource: "aws:example-prod/eu-west-1"\n'
                                     '  - resource: "aws:example-dev/eu-central-1"\n'))
        self.collect(data(place([alarm("example-api-5xx")])))
        self.assertEqual(self.resources("alert/example-api")[1:],
                         ["aws:example-dev/eu-central-1",
                          "aws:example-prod/eu-west-1:cloudwatch:DescribeAlarms"])

    def test_source_of_a_place_read_without_the_family_is_dropped_with_a_warning(self):
        self.atlas.write("alert/example-api", alert(
            "example-api-*", sources='  - resource: "aws:example-prod/eu-west-1"\n'
                                     '  - resource: "aws:example-dev/eu-central-1"\n'))
        report, _, _ = self.collect(data(
            place([alarm("example-api-5xx")]),
            place([], account_id=DEV, region="eu-central-1", n=2)))
        self.assertEqual(self.resources("alert/example-api")[1:],
                         ["aws:example-prod/eu-west-1:cloudwatch:DescribeAlarms"])
        self.assertTrue(any("example-dev/eu-central-1" in w for w in report.t("alert").warnings))

    def test_account_number_is_never_written(self):
        d = data(place([alarm("example-api-5xx"), alarm("unmatched-one")]),
                 place([alarm("example-api-5xx", topics=("example-dev-alerts",))],
                       account_id=DEV, n=2))
        report, out, entry = self.collect(d)
        written = "\n".join(text for path, text in self.atlas.files().items()
                            if not path.startswith("cloud-account/"))
        for text in (written, entry, report.summary(), alarms.describe(out)):
            for number in (PROD, DEV):
                self.assertNotIn(number, text)
            self.assertNotIn("arn:", text)

    def test_account_without_an_entity_is_reported_and_skipped(self):
        before = self.atlas.files()
        report, out, entry = self.collect(
            data(place([alarm("example-api-5xx")], account_id=STRANGER)), write_log=False)
        self.assertEqual(self.atlas.files(), before)
        self.assertEqual((out.places_read, out.alarms), (0, 0))
        self.assertEqual(report.t("alert").not_seen, [])
        self.assertTrue(report.has_errors())
        self.assertIn("no cloud-account entity", report.summary())
        self.assertNotIn(STRANGER, report.summary() + entry)

    def test_place_that_cannot_be_read_does_not_stop_the_others(self):
        d = data(place((), error="cloudwatch describe-alarms failed (AccessDenied)", n=1),
                 place([alarm("example-api-5xx")], account_id=DEV, n=2))
        report, out, entry = self.collect(d)
        self.assertEqual(self.resources("alert/example-api")[1:],
                         ["aws:example-prod/eu-west-1",        # not read: kept
                          "aws:example-dev/eu-west-1:cloudwatch:DescribeAlarms"])
        self.assertTrue(report.has_errors())
        self.assertIn("place 1 (eu-west-1)", report.summary())
        self.assertIn("1 of 2 places read", entry)

    def test_same_place_given_twice_is_read_once(self):
        d = data(place([alarm("example-api-5xx")]), place([alarm("example-api-5xx")], n=2))
        report, out, _ = self.collect(d)
        self.assertEqual((out.places_read, out.alarms), (1, 1))
        self.assertTrue(any("already read" in w for w in report.t("alert").warnings))

    # -- has_action, channels, condition ------------------------------------------------

    def test_has_action_true_is_never_lowered_only_reported(self):
        # An alarm without action may reach Slack through an EventBridge rule on its
        # state changes, which DescribeAlarms does not show (decision of 2026-11-18).
        for lacking in (alarm("example-api-latency", topics=()),
                        alarm("example-api-latency", enabled=False)):
            self.atlas.write("alert/example-api", alert("example-api-*"))
            report, out, _ = self.collect(data(place([alarm("example-api-5xx"), lacking])),
                                          write_log=False)
            self.assertIs(self.fm("alert/example-api")["has_action"], True)
            self.assertEqual(out.check_action, ["alert/example-api"])
            self.assertTrue(any("has_action is true; left as written" in w
                                for w in report.t("alert").warnings))

    def test_has_action_is_not_a_collected_field(self):
        from pathlib import Path
        decl = json.loads((BASE.parent / "collect" / "aws" / "fields.json").read_text())
        self.assertNotIn("has_action", decl["types"]["alert"]["collected"])

    def test_has_action_true_is_kept_when_every_alarm_has_an_action(self):
        _, out, _ = self.collect(data(place([alarm("example-api-5xx"),
                                             alarm("example-api-latency", topics=(),
                                                   other=["arn:aws:lambda:eu-west-1:%s:function:x" % PROD])])))
        self.assertIs(self.fm("alert/example-api")["has_action"], True)
        self.assertEqual(out.check_action, [])

    def test_has_action_false_is_never_raised(self):
        # A topic may have no subscriber: DescribeAlarms cannot tell (alert schema).
        self.atlas.write("alert/example-api", alert("example-api-*", has_action="false"))
        report, _, _ = self.collect(data(place([alarm("example-api-5xx")])))
        self.assertIs(self.fm("alert/example-api")["has_action"], False)
        self.assertTrue(any("has_action is false" in w for w in report.t("alert").warnings))

    def test_channels_are_topic_names_added_in_order(self):
        self.collect(data(
            place([alarm("example-api-5xx", topics=("example-b", "example-a")),
                   alarm("example-api-latency", topics=("example-a",),
                         other=["arn:aws:lambda:eu-west-1:%s:function:example-fn" % PROD])]),
            place([alarm("example-api-5xx", topics=("example-c",))], account_id=DEV, n=2)))
        self.assertEqual(self.fm("alert/example-api")["channels"],
                         ["SNS topic example-a", "SNS topic example-b", "SNS topic example-c"])
        text = self.atlas.read("alert/example-api")
        self.assertNotIn("arn:", text)
        self.assertNotIn("example-fn", text)

    def test_existing_channel_entries_are_kept(self):
        extra = ('channels:\n  - "SNS topic example-a (e-mail, SMS)"\n'
                 '  - "Lambda example-handler (Slack)"\n')
        self.atlas.write("alert/example-api", alert("example-api-*", extra=extra))
        self.collect(data(place([alarm("example-api-5xx", topics=("example-a", "example-b"))])))
        self.assertEqual(self.fm("alert/example-api")["channels"],
                         ["SNS topic example-a (e-mail, SMS)", "Lambda example-handler (Slack)",
                          "SNS topic example-b"])

    def test_channels_untouched_when_nothing_is_to_add(self):
        extra = 'channels: "SNS topic example-a (no subscription)"\n'
        self.atlas.write("alert/example-api", alert("example-api-*", extra=extra))
        self.collect(data(place([alarm("example-api-5xx", topics=("example-a",))])))
        self.assertIn(extra, self.atlas.read("alert/example-api"))
        self.atlas.write("alert/example-api", alert("example-api-*"))
        self.collect(data(place([alarm("example-api-5xx", topics=(),
                                       other=["arn:aws:lambda:eu-west-1:%s:function:x" % PROD])])),
                     write_log=False)
        self.assertNotIn("channels", self.fm("alert/example-api"))

    def test_topic_name_inside_another_name_is_not_a_mention(self):
        self.assertEqual(alarms.merged_channels(["SNS topic example-a-long"], {"example-a"}),
                         ["SNS topic example-a-long", "SNS topic example-a"])
        self.assertIsNone(alarms.merged_channels("SNS topic example-a.", {"example-a"}))

    def test_condition_is_never_written(self):
        extra = 'condition: "written by hand"\n'
        self.atlas.write("alert/example-exact", alert("example-exact-alarm", extra=extra))
        self.atlas.write("alert/example-bare", alert("example-bare-alarm"))
        self.atlas.write("alert/example-api", alert("example-api-*", extra=extra))
        self.collect(data(place([alarm("example-exact-alarm"), alarm("example-bare-alarm"),
                                 alarm("example-api-5xx")])))
        self.assertIn(extra, self.atlas.read("alert/example-exact"))
        self.assertIn(extra, self.atlas.read("alert/example-api"))
        self.assertNotIn("condition", self.fm("alert/example-bare"))

    def test_metric_of_an_alarm_is_not_kept(self):
        kept = api._alarm(dict(METRIC, AlarmName="a", ActionsEnabled=True, AlarmActions=[]), False)
        self.assertEqual(sorted(kept), ["action_count", "actions_enabled", "composite", "name",
                                        "other_actions", "sns_topics"])

    # -- state, runs --------------------------------------------------------------------

    def test_alarm_state_is_never_kept_or_written(self):
        raw = {"AlarmName": "example-api-5xx", "ActionsEnabled": True,
               "AlarmActions": [sns("example-alerts")], "StateValue": "ALARM",
               "StateReason": "Threshold Crossed", "StateUpdatedTimestamp": "2026-11-13"}
        kept = api._alarm(raw, False)
        self.assertNotIn("ALARM", json.dumps(kept))
        self.assertNotIn("Crossed", json.dumps(kept))
        self.collect(data(place([kept])))
        text = self.atlas.read("alert/example-api") + self.atlas.read("log")
        for word in ("StateValue", "ALARM", "INSUFFICIENT_DATA", "Threshold Crossed"):
            self.assertNotIn(word, text)

    def test_dry_run_writes_nothing(self):
        before = self.atlas.files()
        report, out, entry = self.collect(data(place([alarm("example-api-5xx", topics=()),
                                                      alarm("unmatched-one")])), dry_run=True)
        self.assertEqual(self.atlas.files(), before)
        self.assertEqual(report.t("alert").updated, ["alert/example-api"])
        self.assertEqual(out.check_action, ["alert/example-api"])
        self.assertTrue(entry)

    def test_idempotent(self):
        d = data(place([alarm("example-api-5xx", topics=("example-a",))]))
        self.collect(d)
        first = self.atlas.files()
        report, _, _ = self.collect(d, write_log=False)
        self.assertEqual(self.atlas.files(), first)
        self.assertEqual(report.t("alert").unchanged, ["alert/example-api"])
        self.collect(d, run_at=LATER, write_log=False)
        self.assertNotEqual(self.atlas.files(), first)

    def test_written_entity_is_valid_for_the_schema(self):
        from okf_atlas.collect.lib import schema
        self.collect(data(place([alarm("example-api-5xx", topics=("example-a",))])))
        info = schema.type_info("alert")
        fm = self.fm("alert/example-api")
        self.assertEqual([p for f, v in fm.items() for p in info.check(f, v)], [])


class FakeCli:
    """Stands for `subprocess.run`: answers the aws CLI commands of the collector."""

    def __init__(self, pages, account=PROD):
        self.pages = pages          # {starting token or None: describe-alarms answer}
        self.account = account
        self.commands = []

    def __call__(self, cmd, **kw):
        self.commands.append(cmd)
        if cmd[1:3] == ["sts", "get-caller-identity"]:
            return mock.Mock(stdout=json.dumps(self.account), returncode=0, stderr="")
        assert cmd[1:3] == ["cloudwatch", "describe-alarms"], cmd
        token = cmd[cmd.index("--starting-token") + 1] if "--starting-token" in cmd else None
        return mock.Mock(stdout=json.dumps(self.pages[token]), returncode=0, stderr="")


def raw(name):
    return {"AlarmName": name, "ActionsEnabled": True, "AlarmActions": [sns("example-alerts")]}


class ApiAlarmTests(unittest.TestCase):
    def test_query_never_asks_for_the_state(self):
        cli = FakeCli({None: {"MetricAlarms": [], "CompositeAlarms": [], "NextToken": None}})
        with mock.patch("subprocess.run", cli):
            self.assertEqual(api.list_alarms(api.Aws("example-profile", "eu-west-1")), [])
        cmd = cli.commands[0]
        query = cmd[cmd.index("--query") + 1]
        for word in ("State", "Dimensions", "AlarmArn", "AlarmDescription", "OKActions",
                     "Namespace", "MetricName", "Statistic", "Threshold", "Period",
                     "ComparisonOperator"):
            self.assertNotIn(word, query)
        for word in ("AlarmName", "ActionsEnabled", "AlarmActions", "NextToken",
                     "MetricAlarms", "CompositeAlarms"):
            self.assertIn(word, query)
        # Without --alarm-types the API leaves the composite alarms out.
        at = cmd.index("--alarm-types")
        self.assertEqual(cmd[at + 1:at + 3], ["MetricAlarm", "CompositeAlarm"])
        self.assertEqual(cmd[cmd.index("--region") + 1], "eu-west-1")
        self.assertNotIn("--no-paginate", cmd)
        self.assertNotIn("--max-items", cmd)

    def test_one_merged_answer_is_one_call(self):
        cli = FakeCli({None: {"MetricAlarms": [raw("a"), raw("b")],
                              "CompositeAlarms": [raw("c")], "NextToken": None}})
        with mock.patch("subprocess.run", cli):
            found = api.list_alarms(api.Aws("example-profile", "eu-west-1"))
        self.assertEqual([(a["name"], a["composite"]) for a in found],
                         [("a", False), ("b", False), ("c", True)])
        self.assertEqual(len(cli.commands), 1)

    def test_truncated_answer_is_followed_page_by_page(self):
        cli = FakeCli({
            None: {"MetricAlarms": [raw("a"), raw("b")], "CompositeAlarms": None,
                   "NextToken": "token-1"},
            "token-1": {"MetricAlarms": [raw("c")], "CompositeAlarms": [raw("d")],
                        "NextToken": "token-2"},
            "token-2": {"MetricAlarms": None, "CompositeAlarms": [raw("e")]},
        })
        with mock.patch("subprocess.run", cli):
            found = api.list_alarms(api.Aws("example-profile", "eu-west-1"))
        self.assertEqual([a["name"] for a in found], ["a", "b", "c", "d", "e"])
        self.assertEqual(len(cli.commands), 3)

    def test_pagination_that_does_not_advance_is_an_error(self):
        cli = FakeCli({None: {"MetricAlarms": [raw("a")], "NextToken": "token-1"},
                       "token-1": {"MetricAlarms": [raw("b")], "NextToken": "token-1"}})
        with mock.patch("subprocess.run", cli):
            with self.assertRaises(api.AwsError):
                api.list_alarms(api.Aws("example-profile", "eu-west-1"))

    def test_action_arns_stop_at_the_api_layer(self):
        kept = api._alarm({"AlarmName": "a", "ActionsEnabled": True, "AlarmActions": [
            sns("example-alerts"), sns("example-alerts"),
            f"arn:aws:lambda:eu-west-1:{PROD}:function:example-fn",
            f"arn:aws:autoscaling:eu-west-1:{PROD}:scalingPolicy:x:autoScalingGroupName/y:policyName/z",
        ]}, False)
        self.assertEqual(kept["sns_topics"], ["example-alerts"])
        self.assertEqual(kept["other_actions"], ["autoscaling", "lambda"])
        self.assertEqual(kept["action_count"], 4)
        self.assertNotIn(PROD, json.dumps(kept))

    def test_fetch_alarms_reads_each_place_and_keeps_no_profile_name(self):
        cli = FakeCli({None: {"MetricAlarms": [raw("a")], "CompositeAlarms": [], "NextToken": None}})
        with mock.patch("subprocess.run", cli):
            d = api.fetch_alarms([("example-profile-one", "eu-west-1"),
                                  ("example-profile-two", "eu-central-1")])
        self.assertEqual([(p["n"], p["region"], p["account_id"], len(p["alarms"]), p["error"])
                          for p in d["places"]],
                         [(1, "eu-west-1", PROD, 1, None), (2, "eu-central-1", PROD, 1, None)])
        self.assertEqual(d["requests"], 4)
        self.assertNotIn("example-profile", json.dumps(d))

    def test_fetch_alarms_keeps_the_error_of_a_place(self):
        def run(cmd, **kw):
            if "eu-central-1" in cmd:
                return mock.Mock(stdout="", returncode=254,
                                 stderr=f"An error occurred (AccessDenied): arn:aws:iam::{PROD}:role/x")
            return FakeCli({None: {"MetricAlarms": [], "NextToken": None}})(cmd)

        with mock.patch("subprocess.run", run):
            d = api.fetch_alarms([("example-profile", "eu-central-1"),
                                  ("example-profile", "eu-west-1")])
        self.assertIn("AccessDenied", d["places"][0]["error"])
        self.assertNotIn(PROD, d["places"][0]["error"])
        self.assertIsNone(d["places"][0]["alarms"])
        self.assertEqual(d["places"][1]["alarms"], [])


class CommandLineTests(unittest.TestCase):
    def setUp(self):
        self.atlas = TempAtlas()
        self.addCleanup(self.atlas.cleanup)
        (self.atlas.root / "index.md").write_text("---\nokf_version: \"0.2\"\n---\n",
                                                   encoding="utf-8")
        self.atlas.write("cloud-account/example-prod", account(PROD, "example-prod"))
        self.atlas.write("alert/example-api", alert("example-api-*"))
        self.atlas.write("alert/example-wide", alert("example-*"))

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = main(list(argv))
            except SystemExit as e:
                code = e.code
        return code, out.getvalue() + err.getvalue()

    def test_alarms_dry_run_from_the_command_line(self):
        cli = FakeCli({None: {"MetricAlarms": [raw("example-zone-errors"), raw("other")],
                              "CompositeAlarms": [], "NextToken": None}})
        before = self.atlas.files()
        with mock.patch("subprocess.run", cli):
            code, text = self.run_main("--what", "alarms", "--place", "example-profile:eu-west-1",
                                       "--dry-run", "--atlas", str(self.atlas.root))
        self.assertEqual(code, 0, text)
        self.assertEqual(self.atlas.files(), before)
        self.assertIn("unmatched: other [example-prod/eu-west-1]", text)
        self.assertIn("not seen: alert/example-api", text)
        self.assertNotIn("example-profile", text)
        self.assertNotIn(PROD, text)

    def test_overlap_ends_non_zero(self):
        cli = FakeCli({None: {"MetricAlarms": [raw("example-api-5xx")], "NextToken": None}})
        before = self.atlas.files()
        with mock.patch("subprocess.run", cli):
            code, text = self.run_main("--what", "alarms", "--place", "example-profile:eu-west-1",
                                       "--atlas", str(self.atlas.root))
        self.assertEqual(code, 1)
        self.assertIn("alert/example-api, alert/example-wide", text)
        after = self.atlas.files()
        del after["log.md"], before["log.md"]
        self.assertEqual(after, before)

    def test_options_of_the_two_collections_do_not_mix(self):
        with mock.patch("subprocess.run") as run:
            for argv in (("--what", "alarms"),
                         ("--what", "alarms", "--profile", "example-profile"),
                         ("--what", "alarms", "--place", "example-profile"),
                         ("--what", "alarms", "--place", "example-profile:paris"),
                         ("--place", "example-profile:eu-west-1"),
                         ("--profile", "example-profile", "--place", "example-profile:eu-west-1"),
                         ()):
                code, text = self.run_main(*argv)
                self.assertEqual(code, 2, argv)
                self.assertNotIn("example-profile", text.split("error:")[-1])
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
