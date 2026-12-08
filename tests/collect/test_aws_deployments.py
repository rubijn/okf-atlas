"""Tests of the AWS deployment collection (deployment entities). Every value is fictional."""
from __future__ import annotations

import contextlib
import io
import json
import unittest
from unittest import mock

from okf_atlas.ci.lib import frontmatter as reader
from okf_atlas.collect.aws import api, deployments
from okf_atlas.collect.aws.collector import main
from okf_atlas.collect.aws.deployments import collect_deployments, propose, slug_base

from .helpers import RUN_AT, TempAtlas, j
from .test_aws_alarms import account

PROD = j("2222", "2222", "2222")
DEV = j("3333", "3333", "3333")


def deployment(runtime="lambda", resource_name=None, region="eu-west-1", cluster=None,
               acct="cloud-account/example-prod", body="", sources=None):
    extra = ""
    if resource_name is not None:
        extra += f'resource_name: "{resource_name}"\n'
    if cluster is not None:
        extra += f"cluster: {cluster}\n"
    if region is not None:
        extra += f"region: {region}\n"
    if sources is None:
        sources = f'  - resource: "aws:example-prod/{region or "eu-west-1"}"\n'
    return f"""\
---
type: deployment
title: Example deployment
description: Example deployment, described by hand.
status: draft
lifecycle: active
# owner confirmed by the platform team
owner: example-platform-team
of: service/example-api
environment: prod  # set by hand
runtime: {runtime}
account: {acct}
{extra}deployed_by: "example-group/example-iac"
verified:
  - by: "process:migrate-example-inventory"
    at: 2026-11-12T00:00:00+01:00
sources:
  - id: inventory
    resource: "gl:example-group/example-inventory:deployments.md"
    title: Example inventory, deployments table
{sources}stale_after: 2027-05-11T00:00:00+01:00
---

# Resources

{body or "- Described by hand."}[^inventory]

[^inventory]: Example inventory, deployments table.
"""


def runtimes(lambdas=(), machines=(), groups=(), instances=(), services=(), errors=None):
    out = {"lambda": {"names": sorted(lambdas)},
           "step-functions": {"names": sorted(machines)},
           "ec2": {"groups": sorted(groups),
                   "instances": [{"name": n, "group": g} for n, g in instances]},
           "ecs-fargate": {"services": [{"cluster": c, "name": n} for c, n in services]}}
    for runtime, error in (errors or {}).items():
        out[runtime] = {"error": error}
    return out


def place(rt=None, account_id=PROD, region="eu-west-1", n=1, error=None):
    return {"n": n, "region": region, "account_id": account_id,
            "runtimes": None if error else (rt or runtimes()), "error": error}


def data(*places):
    return {"places": list(places), "requests": 7 * len(places)}


class HelperTests(unittest.TestCase):
    def test_slug_base(self):
        self.assertEqual(slug_base("deployment/fleet-logs-prod-site-b"), "fleet-logs")
        self.assertEqual(slug_base("deployment/mpe-healthcheck-prod-eu-central-1"), "mpe-healthcheck")
        self.assertEqual(slug_base("deployment/example-load-testing-lab"), "example-load-testing")
        self.assertEqual(slug_base("deployment/grafana"), "grafana")

    def test_weak_ec2_names(self):
        weak = []
        found = deployments.resources_of("ec2", runtimes(
            groups=["example-asg"],
            instances=[("example-asg-node", "example-asg"), (None, None), ("dup", None),
                       ("dup", None), ("example-asg", None), ("example-box", None)])["ec2"], weak)
        self.assertEqual([(r.name, r.call) for r in found],
                         [("example-asg", api.DESCRIBE_GROUPS),
                          ("example-box", api.DESCRIBE_INSTANCES)])
        self.assertEqual(sorted(weak, key=str), sorted([
            (None, "an instance without a Name tag and without an Auto Scaling group"),
            ("dup", "Name tag shared by several instances"),
            ("example-asg", "Name tag equal to the name of an Auto Scaling group")], key=str))


class CollectDeploymentsTests(unittest.TestCase):
    def setUp(self):
        self.atlas = TempAtlas()
        self.addCleanup(self.atlas.cleanup)
        self.atlas.write("cloud-account/example-prod", account(PROD, "Example-Prod"))
        self.atlas.write("cloud-account/example-dev", account(DEV, "example-dev"))
        self.atlas.write("deployment/example-api-prod",
                         deployment(resource_name="example-api-*"))

    def collect(self, d, **kw):
        kw.setdefault("run_at", RUN_AT)
        return collect_deployments(d, atlas_dir=self.atlas.root, **kw)

    def fm(self, entity_id):
        return reader.read_text(self.atlas.read(entity_id)).data

    def resources(self, entity_id):
        return [s["resource"] for s in self.fm(entity_id)["sources"]]

    def test_single_match_refreshes_the_entity(self):
        report, out, entry = self.collect(data(place(runtimes(
            lambdas=["example-api-ingest", "example-api-export"]))))
        self.assertFalse(report.has_errors())
        self.assertEqual((out.resources, out.matched, out.unmatched, out.overlaps), (2, 2, [], []))
        fm = self.fm("deployment/example-api-prod")
        self.assertEqual(fm["verified"][0]["by"], "process:collect-aws")
        self.assertEqual(fm["resource_name"], "example-api-*")
        self.assertEqual(self.resources("deployment/example-api-prod"),
                         ["gl:example-group/example-inventory:deployments.md",
                          "aws:example-prod/eu-west-1:lambda:ListFunctions"])
        self.assertIn("Refreshed the deployment entities", self.atlas.read("log"))
        self.assertIn("1 of 1 places read; 2 resources listed, 2 matched, 0 unmatched", entry)

    def test_hand_written_fields_and_body_are_kept(self):
        before = self.atlas.read("deployment/example-api-prod")
        self.collect(data(place(runtimes(lambdas=["example-api-ingest"]))))
        after = self.atlas.read("deployment/example-api-prod")
        for line in ("# owner confirmed by the platform team", "environment: prod  # set by hand",
                     "of: service/example-api", "# Resources", "- Described by hand.[^inventory]"):
            self.assertIn(line, after)
        self.assertEqual(before.split("---\n", 2)[2], after.split("---\n", 2)[2])

    def test_the_runtime_must_be_the_same(self):
        _, out, _ = self.collect(data(place(runtimes(machines=["example-api-flow"]))))
        self.assertEqual(out.matched, 0)
        self.assertEqual(out.unmatched, [("example-api-flow", "step-functions",
                                          "example-prod/eu-west-1")])
        self.assertEqual(self.fm("deployment/example-api-prod")["verified"][0]["by"],
                         "process:migrate-example-inventory")

    def test_the_region_must_be_the_same(self):
        report, out, _ = self.collect(data(place(runtimes(lambdas=["example-api-x"]),
                                                 region="eu-central-1")))
        self.assertEqual(out.matched, 0)
        self.assertEqual(report.t("deployment").not_seen, [])  # its place was not read

    def test_unmatched_resource_is_reported_and_nothing_is_created(self):
        before = self.atlas.files()
        _, out, _ = self.collect(data(place(runtimes(lambdas=["other-fn"]))), dry_run=True)
        self.assertEqual(out.unmatched, [("other-fn", "lambda", "example-prod/eu-west-1")])
        self.assertEqual(self.atlas.files(), before)

    def test_pattern_not_seen_is_reported_and_not_touched(self):
        before = self.atlas.read("deployment/example-api-prod")
        report, out, _ = self.collect(data(place(runtimes())))
        self.assertEqual(report.t("deployment").not_seen, ["deployment/example-api-prod"])
        self.assertEqual(self.atlas.read("deployment/example-api-prod"), before)

    def test_runtime_not_read_is_not_reported_as_not_seen(self):
        report, out, _ = self.collect(data(place(runtimes(errors={"lambda": "lambda refused"}))))
        self.assertEqual(report.t("deployment").not_seen, [])
        self.assertIn(("place 1 (eu-west-1) lambda", "lambda refused"), out.failed)

    def test_overlap_is_an_error_and_nothing_is_written_for_both(self):
        self.atlas.write("deployment/example-wide-prod", deployment(resource_name="example-*"))
        before = self.atlas.files()
        report, out, _ = self.collect(data(place(runtimes(lambdas=["example-api-x"]))))
        self.assertEqual(out.overlaps, [("example-api-x", ["deployment/example-api-prod",
                                                           "deployment/example-wide-prod"])])
        after = self.atlas.files()
        del after["log.md"], before["log.md"]
        self.assertEqual(after, before)
        self.assertEqual(report.t("deployment").not_seen, [])

    def test_ecs_matches_on_the_cluster_too(self):
        self.atlas.write("deployment/example-web-prod",
                         deployment("ecs-fargate", "example-web", cluster="example-cluster"))
        _, out, _ = self.collect(data(place(runtimes(services=[
            ("example-cluster", "example-web"), ("other-cluster", "example-web")]))))
        self.assertEqual(out.matched, 1)
        self.assertEqual(out.unmatched, [("other-cluster/example-web", "ecs-fargate",
                                          "example-prod/eu-west-1")])
        fm = self.fm("deployment/example-web-prod")
        self.assertEqual(fm["cluster"], "example-cluster")
        self.assertIn("aws:example-prod/eu-west-1:ecs:ListServices", self.resources(
            "deployment/example-web-prod"))

    def test_ec2_group_and_instance_give_their_own_source(self):
        self.atlas.write("deployment/example-box-prod", deployment("ec2", "example-box*"))
        self.collect(data(place(runtimes(groups=["example-box-asg"],
                                         instances=[("example-box-1", None)]))))
        self.assertEqual(self.resources("deployment/example-box-prod")[1:],
                         ["aws:example-prod/eu-west-1:autoscaling:DescribeAutoScalingGroups",
                          "aws:example-prod/eu-west-1:ec2:DescribeInstances"])

    def test_weak_ec2_name_matches_nothing(self):
        self.atlas.write("deployment/example-box-prod", deployment("ec2", "example-box"))
        _, out, _ = self.collect(data(place(runtimes(instances=[("example-box", None),
                                                                ("example-box", None)]))))
        self.assertEqual(out.matched, 0)
        self.assertEqual(out.weak, [("example-box", "Name tag shared by several instances",
                                     "example-prod/eu-west-1")])

    def test_source_of_another_place_is_kept(self):
        self.atlas.write("deployment/example-api-prod", deployment(
            resource_name="example-api-*",
            sources='  - resource: "aws:example-prod/eu-west-1"\n'
                    '  - resource: "aws:example-prod/eu-central-1:lambda:ListFunctions"\n'))
        self.collect(data(place(runtimes(lambdas=["example-api-x"]))))
        self.assertEqual(sorted(self.resources("deployment/example-api-prod")[1:]),
                         ["aws:example-prod/eu-central-1:lambda:ListFunctions",
                          "aws:example-prod/eu-west-1:lambda:ListFunctions"])

    def test_account_number_is_never_written(self):
        self.collect(data(place(runtimes(lambdas=["example-api-x"]))))
        for path, text in self.atlas.files().items():
            if not path.startswith("cloud-account/"):
                self.assertNotIn(PROD, text)

    def test_account_without_an_entity_is_reported_and_skipped(self):
        _, out, _ = self.collect(data(place(account_id=j("4444", "4444", "4444"))))
        self.assertEqual(out.places_read, 0)
        self.assertIn("no cloud-account entity", out.failed[0][1])

    def test_place_that_cannot_be_read_does_not_stop_the_others(self):
        _, out, _ = self.collect(data(place(error="AccessDenied", n=1),
                                      place(runtimes(lambdas=["example-api-x"]), n=2)))
        self.assertEqual((out.places_read, out.matched), (1, 1))

    def test_other_runtimes_are_left_alone(self):
        self.atlas.write("deployment/example-helm-prod", deployment("eks", cluster="example-eks"))
        report, out, _ = self.collect(data(place(runtimes())))
        tr = report.t("deployment")
        self.assertNotIn("deployment/example-helm-prod", tr.unkeyed + tr.not_seen)
        self.assertEqual([p[0] for p in out.proposals], [])

    # -- proposals ------------------------------------------------------------------

    def test_proposal_from_the_slug(self):
        self.atlas.write("deployment/example-logs-prod", deployment())
        before = self.atlas.read("deployment/example-logs-prod")
        report, out, _ = self.collect(data(place(runtimes(
            lambdas=["example-logs-ingest", "example-logs-export", "other"]))))
        self.assertEqual(out.proposals, [("deployment/example-logs-prod", "example-prod/eu-west-1",
                                          {"candidates": ["example-logs-export",
                                                          "example-logs-ingest"],
                                           "pattern": "example-logs-*", "cluster": None,
                                           "also": []})])
        self.assertEqual(self.atlas.read("deployment/example-logs-prod"), before)
        self.assertNotIn("deployment/example-logs-prod", report.t("deployment").unkeyed)

    def test_proposal_from_the_body_and_never_a_taken_name(self):
        self.atlas.write("deployment/example-sync-prod", deployment(
            body="- Lambda `nightly_copy` and `example-api-x`."))
        _, out, _ = self.collect(data(place(runtimes(lambdas=["nightly_copy", "example-api-x"]))))
        self.assertEqual(out.proposals[0][2]["pattern"], "nightly_copy")

    def test_proposal_too_wide_names_what_else_it_matches(self):
        ent = reader.read_text(deployment()).data
        res = [deployments.Resource(n, None, api.LIST_FUNCTIONS)
               for n in ("example-logs-a", "example-logs-b", "example-logs-other-team")]

        class E:
            id = "deployment/example-x-prod"
            text = "Lambdas example-logs-a and example-logs-b."
            data = ent
        p = propose(E, res, set())
        self.assertEqual((p["pattern"], p["also"]), ("example-logs-*", ["example-logs-other-team"]))

    def test_ecs_proposal_gives_the_cluster(self):
        self.atlas.write("deployment/example-web-prod", deployment("ecs-fargate"))
        _, out, _ = self.collect(data(place(runtimes(services=[("example-cluster",
                                                                "example-web-service")]))))
        p = out.proposals[0][2]
        self.assertEqual((p["pattern"], p["cluster"]), ("example-web-service", "example-cluster"))

    # -- writing ----------------------------------------------------------------------

    def test_dry_run_writes_nothing(self):
        before = self.atlas.files()
        self.collect(data(place(runtimes(lambdas=["example-api-x"]))), dry_run=True)
        self.assertEqual(self.atlas.files(), before)

    def test_idempotent(self):
        d = data(place(runtimes(lambdas=["example-api-x"])))
        self.collect(d)
        first = self.atlas.files()
        report, _, _ = self.collect(d)
        second = self.atlas.files()
        del first["log.md"], second["log.md"]
        self.assertEqual(first, second)
        self.assertEqual(report.t("deployment").unchanged, ["deployment/example-api-prod"])


class FakeCli:
    """Stands for `subprocess.run`: answers the aws CLI commands of the collector."""

    def __init__(self, answers, account=PROD):
        self.answers = answers      # {(service, operation): answer}
        self.account = account
        self.commands = []

    def __call__(self, cmd, **kw):
        self.commands.append(cmd)
        if cmd[1:3] == ["sts", "get-caller-identity"]:
            return mock.Mock(stdout=json.dumps(self.account), returncode=0, stderr="")
        answer = self.answers[tuple(cmd[1:3])]
        if isinstance(answer, Exception):
            return mock.Mock(stdout="", returncode=254,
                             stderr=f"An error occurred (AccessDenied): arn:aws:iam::{PROD}:x")
        if callable(answer):
            answer = answer(cmd)
        return mock.Mock(stdout=json.dumps(answer), returncode=0, stderr="")


def cluster_arn(name):
    return f"arn:aws:ecs:eu-west-1:{PROD}:cluster/{name}"


def answers(over=None):
    out = {
        ("lambda", "list-functions"): {"Names": ["example-api-x"], "Next": None},
        ("stepfunctions", "list-state-machines"): {"Names": [], "Next": None},
        ("autoscaling", "describe-auto-scaling-groups"): {"Names": ["example-asg"], "Next": None},
        ("ec2", "describe-instances"): {"Instances": [
            {"Name": "example-box", "Group": None, "State": "running"},
            {"Name": "example-old", "Group": None, "State": "terminated"},
            {"Name": "example-asg-node", "Group": "example-asg", "State": "running"}],
            "Next": None},
        ("ecs", "list-clusters"): {"Arns": [cluster_arn("example-cluster")], "Next": None},
        ("ecs", "list-services"): {"Arns": [
            f"arn:aws:ecs:eu-west-1:{PROD}:service/example-cluster/example-web"], "Next": None},
    }
    out.update(over or {})
    return out


class ApiDeploymentTests(unittest.TestCase):
    def test_queries_ask_for_names_only(self):
        cli = FakeCli(answers())
        with mock.patch("subprocess.run", cli):
            found = api.list_deployment_resources(api.Aws("example-profile", "eu-west-1"))
        self.assertEqual(found, {
            "lambda": {"names": ["example-api-x"]},
            "step-functions": {"names": []},
            "ec2": {"groups": ["example-asg"],
                    "instances": [{"name": "example-box", "group": None},
                                  {"name": "example-asg-node", "group": "example-asg"}]},
            "ecs-fargate": {"services": [{"cluster": "example-cluster", "name": "example-web"}]}})
        self.assertNotIn(PROD, json.dumps(found))
        queries = " ".join(c[c.index("--query") + 1] for c in cli.commands)
        for word in ("Address", "Ip", "Image", "Environment", "Role", "Arn\"", "Definition"):
            self.assertNotIn(word, queries)
        listed = [c for c in cli.commands if c[1:3] == ["ecs", "list-services"]][0]
        self.assertEqual(listed[listed.index("--cluster") + 1], cluster_arn("example-cluster"))

    def test_truncated_answer_is_an_error_of_that_runtime_only(self):
        cli = FakeCli(answers({("lambda", "list-functions"): {"Names": ["a"], "Next": "t"}}))
        with mock.patch("subprocess.run", cli):
            found = api.list_deployment_resources(api.Aws("example-profile", "eu-west-1"))
        self.assertIn("truncated", found["lambda"]["error"])
        self.assertEqual(found["step-functions"], {"names": []})

    def test_refused_call_keeps_no_account_number(self):
        cli = FakeCli(answers({("ecs", "list-clusters"): RuntimeError()}))
        with mock.patch("subprocess.run", cli):
            d = api.fetch_deployments([("example-profile", "eu-west-1")])
        err = d["places"][0]["runtimes"]["ecs-fargate"]["error"]
        self.assertIn("AccessDenied", err)
        self.assertNotIn(PROD, err)
        self.assertNotIn("example-profile", json.dumps(d))

    def test_unexpected_arn_is_an_error(self):
        cli = FakeCli(answers({("ecs", "list-services"): {"Arns": ["not-an-arn"], "Next": None}}))
        with mock.patch("subprocess.run", cli):
            found = api.list_deployment_resources(api.Aws("example-profile", "eu-west-1"))
        self.assertIn("error", found["ecs-fargate"])


class CommandLineTests(unittest.TestCase):
    def setUp(self):
        self.atlas = TempAtlas()
        self.addCleanup(self.atlas.cleanup)
        (self.atlas.root / "index.md").write_text("---\nokf_version: \"0.2\"\n---\n",
                                                   encoding="utf-8")
        self.atlas.write("cloud-account/example-prod", account(PROD, "example-prod"))
        self.atlas.write("deployment/example-api-prod", deployment(resource_name="example-api-*"))
        self.atlas.write("deployment/example-web-prod", deployment("ecs-fargate"))

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = main(list(argv))
            except SystemExit as e:
                code = e.code
        return code, out.getvalue() + err.getvalue()

    def test_dry_run_from_the_command_line(self):
        before = self.atlas.files()
        with mock.patch("subprocess.run", FakeCli(answers())):
            code, text = self.run_main("--what", "deployments", "--place",
                                       "example-profile:eu-west-1", "--dry-run",
                                       "--atlas", str(self.atlas.root))
        self.assertEqual(code, 0, text)
        self.assertEqual(self.atlas.files(), before)
        self.assertIn("matched one pattern: 1", text)
        self.assertIn("proposal: deployment/example-web-prod [example-prod/eu-west-1]: "
                      "resource_name: 'example-web', cluster: 'example-cluster'", text)
        self.assertIn("unmatched: example-box (ec2) [example-prod/eu-west-1]", text)
        self.assertNotIn("example-old", text)
        self.assertNotIn("example-profile", text)
        self.assertNotIn(PROD, text)

    def test_options(self):
        with mock.patch("subprocess.run") as run:
            for argv in (("--what", "deployments"),
                         ("--what", "deployments", "--profile", "example-profile")):
                code, text = self.run_main(*argv)
                self.assertEqual(code, 2, argv)
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
