"""Read-only access to AWS through the `aws` CLI.

Every call is one of the operations listed in `_ALLOWED`, all of them reads;
anything else is refused before the CLI runs. Each call carries a `--query`
that keeps only the fields the collector needs, so that what must never be
collected (the root e-mail of an account, ADR 0004) never reaches this
process. Credentials stay in the CLI: this module only passes a profile name,
never reads the CLI configuration and never prints a response. Responses are
kept in memory only.
"""
from __future__ import annotations

import json
import re
import subprocess

TIMEOUT_S = 180

# (service, operation) -> JMESPath query applied by the CLI.
_ALLOWED = {
    ("sts", "get-caller-identity"): "Account",
    ("organizations", "list-accounts"): "Accounts[].{Id:Id,Name:Name,Status:Status}",
    ("sso-admin", "list-instances"): "Instances[].InstanceArn",
    ("sso-admin", "list-permission-sets-provisioned-to-account"): "PermissionSets",
    ("sso-admin", "describe-permission-set"): "PermissionSet.Name",
    # Never the state of an alarm (StateValue, StateReason, StateUpdatedTimestamp...):
    # volatile facts are not recorded (ADR 0003 §8). Never the metric, the threshold
    # or the dimensions either: `condition` stays hand-written.
    ("cloudwatch", "describe-alarms"): (
        "{MetricAlarms:MetricAlarms[].{AlarmName:AlarmName,ActionsEnabled:ActionsEnabled,"
        "AlarmActions:AlarmActions},"
        "CompositeAlarms:CompositeAlarms[].{AlarmName:AlarmName,ActionsEnabled:ActionsEnabled,"
        "AlarmActions:AlarmActions},NextToken:NextToken}"),
    # Deployments (ADR 0007, amendment of 2026-11-19): names only. Never an
    # address, an image, an environment variable or a configuration.
    ("lambda", "list-functions"): "{Names:Functions[].FunctionName,Next:NextMarker}",
    ("stepfunctions", "list-state-machines"): "{Names:stateMachines[].name,Next:nextToken}",
    ("autoscaling", "describe-auto-scaling-groups"): (
        "{Names:AutoScalingGroups[].AutoScalingGroupName,Next:NextToken}"),
    ("ec2", "describe-instances"): (
        "{Instances:Reservations[].Instances[].{Name:Tags[?Key=='Name'].Value|[0],"
        "Group:Tags[?Key=='aws:autoscaling:groupName'].Value|[0],State:State.Name},"
        "Next:NextToken}"),
    ("ecs", "list-clusters"): "{Arns:clusterArns,Next:nextToken}",
    ("ecs", "list-services"): "{Arns:serviceArns,Next:nextToken}",
}
# Arguments always added to an operation. Without --alarm-types the API returns
# the metric alarms only.
_FIXED = {
    ("cloudwatch", "describe-alarms"): ["--alarm-types", "MetricAlarm", "CompositeAlarm"],
}
_OPTIONS = {"--account-id", "--instance-arn", "--permission-set-arn", "--starting-token",
            "--cluster"}
MAX_PAGES = 200
_PROFILE = re.compile(r"^[A-Za-z0-9_.@+-]+$")
_REGION = re.compile(r"^[a-z]{2}(-[a-z]+)+-\d$")


class AwsError(RuntimeError):
    pass


class Aws:
    """Read-only client. `requests` counts the CLI calls made."""

    def __init__(self, profile: str, region: str = None, aws: str = "aws"):
        if not profile or not _PROFILE.match(profile):
            raise AwsError("invalid AWS profile name")
        if region is not None and not _REGION.match(region):
            raise AwsError("invalid AWS region")
        self.profile = profile
        self.region = region
        self.aws = aws
        self.requests = 0

    def effective_region(self) -> str:
        """The region the calls go to: the one given, else the region of the
        profile in the CLI configuration. Written in `sources`."""
        if self.region:
            return self.region
        try:
            r = subprocess.run([self.aws, "configure", "get", "region", "--profile", self.profile],
                               capture_output=True, text=True, timeout=TIMEOUT_S,
                               stdin=subprocess.DEVNULL)
        except (FileNotFoundError, subprocess.TimeoutExpired):
            raise AwsError("cannot read the region of the profile") from None
        region = (r.stdout or "").strip()
        if r.returncode != 0 or not _REGION.match(region):
            raise AwsError("the profile has no region: give --sso-region")
        return region

    def call(self, service: str, operation: str, **options):
        """One read; the decoded, already filtered JSON. `options` are CLI
        options without their dashes (`account_id="..."`)."""
        query = _ALLOWED.get((service, operation))
        if query is None:
            raise AwsError(f"call not allowed by the collector: {service} {operation}")
        cmd = [self.aws, service, operation, "--profile", self.profile, "--output", "json",
               "--no-cli-pager", "--query", query]
        if self.region:
            cmd += ["--region", self.region]
        cmd += _FIXED.get((service, operation), [])
        for name, value in sorted(options.items()):
            opt = "--" + name.replace("_", "-")
            if opt not in _OPTIONS or not isinstance(value, str) or not value or value.startswith("-"):
                raise AwsError(f"option not allowed by the collector: {opt}")
            cmd += [opt, value]
        self.requests += 1
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT_S,
                               stdin=subprocess.DEVNULL)
        except FileNotFoundError:
            raise AwsError("the aws CLI is not installed") from None
        except subprocess.TimeoutExpired:
            raise AwsError(f"{service} {operation}: timeout") from None
        if r.returncode != 0:
            # The CLI names the error class between parentheses; the rest of the
            # message can hold an ARN or an account number and is not repeated.
            m = re.search(r"\(([A-Za-z]+)\)", r.stderr or "")
            raise AwsError(f"{service} {operation} failed"
                           + (f" ({m.group(1)})" if m else "")
                           + "; is the SSO session of the profile open?")
        try:
            return json.loads(r.stdout or "null")
        except ValueError:
            raise AwsError(f"{service} {operation}: the CLI did not return JSON") from None


def fetch(aws: Aws, permission_sets: bool = True) -> dict:
    """What the account collection needs, read from the management account:

    {"management_id": str, "accounts": [{"Id", "Name", "Status"}],
     "permission_sets": {account id: [names]} or None, "permission_sets_error": str or None}

    `permission_sets` is None when it was not asked for or could not be read;
    the collector then leaves the field of every entity as it is.
    """
    management_id = aws.call("sts", "get-caller-identity")
    accounts = aws.call("organizations", "list-accounts") or []
    data = {"management_id": management_id, "accounts": accounts,
            "permission_sets": None, "permission_sets_error": None}
    if not permission_sets:
        return data
    try:
        instances = aws.call("sso-admin", "list-instances") or []
        if len(instances) != 1:
            raise AwsError(f"sso-admin list-instances: {len(instances)} Identity Center "
                           "instances in this region, expected 1 (see --sso-region)")
        names, per_account = {}, {}
        for acc in accounts:
            arns = aws.call("sso-admin", "list-permission-sets-provisioned-to-account",
                            instance_arn=instances[0], account_id=acc["Id"]) or []
            for arn in arns:
                if arn not in names:
                    names[arn] = aws.call("sso-admin", "describe-permission-set",
                                          instance_arn=instances[0], permission_set_arn=arn)
            per_account[acc["Id"]] = sorted({names[a] for a in arns if names[a]})
        data["permission_sets"] = per_account
    except AwsError as e:
        data["permission_sets_error"] = str(e)
    return data


# -- alarms ---------------------------------------------------------------------

_SNS_ARN = re.compile(r"^arn:[a-z0-9-]+:sns:[a-z0-9-]*:\d*:([A-Za-z0-9_.-]+)$")
_ARN_SERVICE = re.compile(r"^arn:[a-z0-9-]+:([a-z0-9-]+):")


def _alarm(raw: dict, composite: bool) -> dict:
    """What the collector keeps of one alarm. The action ARNs (they hold an
    account number) stop here: only SNS topic names and, for the other
    actions, the name of their AWS service go further."""
    topics, others = set(), set()
    actions = [a for a in (raw.get("AlarmActions") or []) if isinstance(a, str) and a]
    for arn in actions:
        m = _SNS_ARN.match(arn)
        if m:
            topics.add(m.group(1))
        else:
            s = _ARN_SERVICE.match(arn)
            others.add(s.group(1) if s else "other")
    return {"name": raw.get("AlarmName"), "composite": composite,
            "actions_enabled": raw.get("ActionsEnabled") is True,
            "action_count": len(actions),
            "sns_topics": sorted(topics), "other_actions": sorted(others)}


def list_alarms(aws: Aws) -> list:
    """Every metric and composite alarm of the account and region of `aws`.

    The CLI paginates by itself: without --max-items or --no-paginate it reads
    every page and, with JSON output, applies --query to the merged result, so
    one call normally returns everything and `NextToken` is null. The query
    keeps `NextToken` all the same: if the CLI ever returns a truncated result,
    the next pages are read with --starting-token, and a token that cannot be
    followed is an error, never a silently shorter list."""
    alarms, token, seen = [], None, set()
    for _ in range(MAX_PAGES):
        options = {"starting_token": token} if token else {}
        page = aws.call("cloudwatch", "describe-alarms", **options)
        if not isinstance(page, dict):
            raise AwsError("cloudwatch describe-alarms: unexpected answer")
        for key, composite in (("MetricAlarms", False), ("CompositeAlarms", True)):
            for raw in page.get(key) or []:
                if not isinstance(raw, dict) or not isinstance(raw.get("AlarmName"), str):
                    raise AwsError("cloudwatch describe-alarms: an alarm has no name")
                alarms.append(_alarm(raw, composite))
        token = page.get("NextToken")
        if not token:
            return alarms
        if not isinstance(token, str) or token in seen:
            raise AwsError("cloudwatch describe-alarms: the pagination does not advance")
        seen.add(token)
    raise AwsError("cloudwatch describe-alarms: too many pages")


def fetch_alarms(places, make=Aws) -> dict:
    """Read the alarms of each place, a (profile, region) pair.

    {"places": [{"n": 1-based position on the command line, "region": str,
                 "account_id": str or None, "alarms": [...] or None,
                 "error": str or None}], "requests": int}

    The profile name is not part of the result. A place that cannot be read
    keeps its error and the others are still read."""
    out, requests = [], 0
    for n, (profile, region) in enumerate(places, 1):
        place = {"n": n, "region": region, "account_id": None, "alarms": None, "error": None}
        try:
            aws = make(profile, region)
        except AwsError as e:
            place["error"] = str(e)
            out.append(place)
            continue
        try:
            account = aws.call("sts", "get-caller-identity")
            if not isinstance(account, str) or not re.fullmatch(r"\d{12}", account):
                raise AwsError("sts get-caller-identity: unexpected answer")
            place["account_id"] = account
            place["alarms"] = list_alarms(aws)
        except AwsError as e:
            place["error"] = str(e)
        requests += aws.requests
        out.append(place)
    return {"places": out, "requests": requests}


# -- deployments ----------------------------------------------------------------

LIST_FUNCTIONS = "lambda:ListFunctions"
LIST_STATE_MACHINES = "states:ListStateMachines"
DESCRIBE_GROUPS = "autoscaling:DescribeAutoScalingGroups"
DESCRIBE_INSTANCES = "ec2:DescribeInstances"
LIST_SERVICES = "ecs:ListServices"
GONE = {"shutting-down", "terminated"}
_ARN_NAME = re.compile(r"^arn:[a-z0-9-]+:ecs:[a-z0-9-]*:\d*:(cluster|service)/(?:[^/]+/)?([^/]+)$")


def _whole(aws: Aws, service: str, operation: str, key: str, **options) -> list:
    """The `key` list of one answer. The CLI reads every page and applies
    --query to the merged result; a truncated answer (a next token) is an
    error, never a silently shorter list."""
    page = aws.call(service, operation, **options)
    if not isinstance(page, dict) or not isinstance(page.get(key) or [], list):
        raise AwsError(f"{service} {operation}: unexpected answer")
    if page.get("Next"):
        raise AwsError(f"{service} {operation}: the answer is truncated")
    return page.get(key) or []


def _names(items, what: str) -> list:
    if not all(isinstance(n, str) and n for n in items):
        raise AwsError(f"{what}: a resource has no name")
    return sorted(set(items))


def _arn_name(arn, kind: str) -> str:
    """The name at the end of an ECS ARN; the ARN (it holds an account
    number) stops here."""
    m = _ARN_NAME.match(arn) if isinstance(arn, str) else None
    if not m or m.group(1) != kind:
        raise AwsError(f"ecs: unexpected {kind} ARN")
    return m.group(2)


def list_deployment_resources(aws: Aws) -> dict:
    """The names of the resources deployments run as, in the account and
    region of `aws`, per runtime. A runtime that cannot be read keeps its
    error and the others are still read:

    {"lambda": {"names": [...]} | {"error": str},
     "step-functions": {"names": [...]} | {"error": str},
     "ec2": {"groups": [...], "instances": [{"name": str|None, "group": str|None}]} | {"error": str},
     "ecs-fargate": {"services": [{"cluster": str, "name": str}]} | {"error": str}}
    """
    out = {}

    def read(runtime, fn):
        try:
            out[runtime] = fn()
        except AwsError as e:
            out[runtime] = {"error": str(e)}

    read("lambda", lambda: {"names": _names(
        _whole(aws, "lambda", "list-functions", "Names"), "lambda list-functions")})
    read("step-functions", lambda: {"names": _names(
        _whole(aws, "stepfunctions", "list-state-machines", "Names"),
        "stepfunctions list-state-machines")})

    def ec2():
        groups = _names(_whole(aws, "autoscaling", "describe-auto-scaling-groups", "Names"),
                        "autoscaling describe-auto-scaling-groups")
        instances = []
        for i in _whole(aws, "ec2", "describe-instances", "Instances"):
            if not isinstance(i, dict):
                raise AwsError("ec2 describe-instances: unexpected answer")
            if i.get("State") in GONE:
                continue
            name, group = i.get("Name"), i.get("Group")
            instances.append({"name": name if isinstance(name, str) and name else None,
                              "group": group if isinstance(group, str) and group else None})
        return {"groups": groups, "instances": instances}

    read("ec2", ec2)

    def ecs():
        services = []
        for arn in _whole(aws, "ecs", "list-clusters", "Arns"):
            cluster = _arn_name(arn, "cluster")
            for s in _whole(aws, "ecs", "list-services", "Arns", cluster=arn):
                services.append({"cluster": cluster, "name": _arn_name(s, "service")})
        return {"services": sorted(services, key=lambda s: (s["cluster"], s["name"]))}

    read("ecs-fargate", ecs)
    return out


def fetch_deployments(places, make=Aws) -> dict:
    """Read the deployment resources of each place, a (profile, region) pair.

    {"places": [{"n", "region", "account_id", "error", "runtimes": {...} or None}],
     "requests": int}

    The profile name is not part of the result. A place that cannot be read
    keeps its error and the others are still read."""
    out, requests = [], 0
    for n, (profile, region) in enumerate(places, 1):
        place = {"n": n, "region": region, "account_id": None, "runtimes": None, "error": None}
        try:
            aws = make(profile, region)
        except AwsError as e:
            place["error"] = str(e)
            out.append(place)
            continue
        try:
            account = aws.call("sts", "get-caller-identity")
            if not isinstance(account, str) or not re.fullmatch(r"\d{12}", account):
                raise AwsError("sts get-caller-identity: unexpected answer")
            place["account_id"] = account
            place["runtimes"] = list_deployment_resources(aws)
        except AwsError as e:
            place["error"] = str(e)
        requests += aws.requests
        out.append(place)
    return {"places": out, "requests": requests}
