"""The AWS collector run and its command line (ADR 0007).

    python3 -m collect.aws --profile <profile> --dry-run    # writes nothing
    python3 -m collect.aws --profile <profile>              # writes atlas/cloud-account/
    python3 -m collect.aws --what alarms --place <profile>:<region> [--place ...] --dry-run
    python3 -m collect.aws --what alarms --place <profile>:<region> [--place ...]
    python3 -m collect.aws --what deployments --place <profile>:<region> [--place ...] --dry-run
    python3 -m collect.aws --what deployments --place <profile>:<region> [--place ...]

Accounts: the profile is one of the management account, with a read-only
permission set (see README.md). Alarms: one place per account and region to
read; they refresh the existing `alert` entities (`alarms.py`). Deployments:
the same places; they refresh the existing `deployment` entities of the
runtimes lambda, step-functions, ec2 and ecs-fargate and propose a
`resource_name` for those without one (`deployments.py`). A profile name
is never written anywhere.

Fetching (`api.fetch`, `api.fetch_alarms`, `api.fetch_deployments`) is
separate from the runs (`collect_accounts`, `alarms.collect_alarms`,
`deployments.collect_deployments`), which take the fetched data and
are tested without AWS.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

from okf_atlas.collect.lib import entities, ids, paths
from okf_atlas.collect.lib.redact import RedactionError
from okf_atlas.collect.lib.run import ObservationError, Run

from . import alarms, api, deployments

NEUTRAL_NAMES = "neutral-names.json"   # in the atlas's collect/aws/ (paths.tables_dir)
LIST_ACCOUNTS = "organizations:ListAccounts"
LIST_PERMISSION_SETS = "sso-admin:ListPermissionSetsProvisionedToAccount"
ACTIVE = "ACTIVE"


class ConfigError(ValueError):
    pass


def load_neutral_names(path: Path = None) -> dict:
    """{entity ID: neutral account_name}."""
    if path is None:
        path = paths.tables_dir("aws") / NEUTRAL_NAMES
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ConfigError(f"{Path(path).name} is missing or is not JSON") from None
    if not isinstance(raw, dict):
        raise ConfigError(f"{Path(path).name} must be an object")
    out = {}
    for key, value in raw.items():
        if key.startswith("$"):
            continue
        if not key.startswith("cloud-account/") or not isinstance(value, str) or not value.strip():
            raise ConfigError(f"{Path(path).name}: each entry maps a cloud-account ID to a name")
        out[key] = value
    return out


class Outcome:
    """What a run did, beyond the library report. Counts only."""

    def __init__(self):
        self.listed = 0
        self.not_active = 0             # listed accounts whose status is not ACTIVE
        self.not_created = 0            # not ACTIVE and without an entity: left out
        self.neutral = 0                # account_name written from neutral-names.json
        self.permission_sets = False    # collected in this run
        self.permission_sets_error = None
        self.invalid = 0


def collect_accounts(data: dict, *, atlas_dir, run_at=None, dry_run: bool = False,
                     schemas_dir=None, write_log: bool = True, neutral_names: dict = None,
                     sso_region: str = None):
    """Map and write. `data` is what `api.fetch` returns. Returns
    (report, outcome, log entry text)."""
    if neutral_names is None:
        neutral_names = load_neutral_names()
    accounts = sorted(data["accounts"], key=lambda a: str(a.get("Id")))
    psets = data.get("permission_sets")
    out = Outcome()
    out.listed = len(accounts)
    out.permission_sets = psets is not None
    out.permission_sets_error = data.get("permission_sets_error")

    management = next((a for a in accounts if a.get("Id") == data.get("management_id")), None)
    if management is None:
        raise api.AwsError("the profile is not one of the management account of the "
                           "organisation: its account is not in the account list")
    sources = [ids.aws_source(management["Name"], None, LIST_ACCOUNTS)]
    if psets is not None:
        if not sso_region:
            raise api.AwsError("permission sets were read but their region is not given")
        sources.append(ids.aws_source(management["Name"], sso_region, LIST_PERMISSION_SETS))

    existing = {entities.key_part(e.data.get("account_id")): e.id
                for e in entities.load_type(atlas_dir, "cloud-account")}
    run = Run("aws", atlas_dir=atlas_dir, schemas_dir=schemas_dir, run_at=run_at,
              scope={"cloud-account": None})
    skipped, not_active_ids = [], []
    for acc in accounts:
        account_id, name, status = str(acc.get("Id")), acc.get("Name") or "", acc.get("Status")
        entity_id = existing.get(account_id)
        if status != ACTIVE:
            out.not_active += 1
            if entity_id is None:
                # A closed account nobody described: nothing to seed a lifecycle from.
                out.not_created += 1
                continue
            not_active_ids.append(entity_id)
        if entity_id in neutral_names:
            name = neutral_names[entity_id]
            out.neutral += 1
        fields = {"provider": "aws", "account_id": account_id, "account_name": name,
                  # Initial: used only if the entity is created.
                  "title": name, "description": "AWS account of the organisation.",
                  "lifecycle": "active"}
        if psets is not None:
            fields["permission_sets"] = list(psets.get(account_id) or []) or None
        label = entity_id or "new account"
        try:
            run.observe("cloud-account", fields, sources,
                        new_id=entity_id or ids.cloud_account_id(name))
        except RedactionError as e:
            skipped.append((label, f"redaction: field {e.field}, rule {e.rule}"))
        except ObservationError as e:       # schema problems; the message holds no value
            skipped.append((label, f"invalid: {e}"))
        except ValueError as e:             # IdError may echo a value: class only
            skipped.append((label, f"invalid: {type(e).__name__}"))
    out.invalid = len(skipped)

    report = run.apply(dry_run=dry_run)
    tr = report.t("cloud-account")
    tr.skipped.extend(skipped)
    for entity_id in not_active_ids:
        tr.warnings.append(f"{entity_id}: the account is not active in the organisation; "
                           "an admin sets lifecycle: decommissioned (ADR 0007 decision 5)")
    if out.permission_sets_error:
        tr.warnings.append("permission sets not collected, the field is left as it is: "
                           + out.permission_sets_error)

    note = f"{out.listed} accounts listed"
    if out.not_active:
        note += f", {out.not_active} not active"
    if out.not_created:
        note += f" ({out.not_created} without an entity, not created)"
    note += ("; permission set names collected" if out.permission_sets
             else "; permission sets not collected")
    summary = "Refreshed the AWS accounts of the organisation."
    entry = (run.write_log(report, summary, scope="cloud-account", note=note) if write_log
             else report.log_entry(summary, "cloud-account", None, note))
    return report, out, entry


def describe(out: Outcome, requests: int = None, seconds: float = None) -> str:
    """Collector lines printed after the library summary. No name, no value."""
    lines = [f"aws: {out.listed} accounts listed ({out.not_active} not active)"
             + (f", {requests} CLI calls" if requests is not None else "")
             + (f", {seconds:.0f} s" if seconds is not None else "")]
    lines.append(f"  not active and without an entity (not created): {out.not_created}")
    lines.append(f"  account names written from neutral-names.json: {out.neutral}")
    lines.append("  permission sets: " + ("collected" if out.permission_sets else "not collected"))
    lines.append(f"  skipped (errors): {out.invalid} (listed above as skipped)")
    return "\n".join(lines)


def _run_at(text):
    if text is None:
        return None
    try:
        at = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise argparse.ArgumentTypeError("--run-at needs an ISO 8601 timestamp") from None
    if at.tzinfo is None:
        raise argparse.ArgumentTypeError("--run-at needs an explicit UTC offset")
    return at


def _place(text):
    """`<profile>:<region>` -> (profile, region)."""
    profile, sep, region = text.partition(":")
    try:
        if not sep:
            raise api.AwsError("missing region")
        api.Aws(profile, region)        # checks both, calls nothing
    except api.AwsError:
        # The value is not repeated: a profile name stays out of every output.
        raise argparse.ArgumentTypeError("--place needs <profile>:<region>, "
                                         "for example <profile>:eu-west-3") from None
    return profile, region


def _main_alarms(args, atlas_dir: Path) -> int:
    start = time.monotonic()
    try:
        data = api.fetch_alarms(args.place)
        report, out, entry = alarms.collect_alarms(data, atlas_dir=atlas_dir, run_at=args.run_at,
                                                   dry_run=args.dry_run)
    except api.AwsError as e:
        print(f"error: {e}; nothing written", file=sys.stderr)
        return 2
    del data  # raw API responses never leave memory
    print(report.summary())
    print(alarms.describe(out, time.monotonic() - start))
    print("log entry" + (" (not written, dry run)" if args.dry_run else "") + ":")
    print(entry)
    return 1 if report.has_errors() or out.overlaps else 0


def _main_deployments(args, atlas_dir: Path) -> int:
    start = time.monotonic()
    try:
        data = api.fetch_deployments(args.place)
        report, out, entry = deployments.collect_deployments(
            data, atlas_dir=atlas_dir, run_at=args.run_at, dry_run=args.dry_run)
    except api.AwsError as e:
        print(f"error: {e}; nothing written", file=sys.stderr)
        return 2
    del data  # raw API responses never leave memory
    print(report.summary())
    print(deployments.describe(out, time.monotonic() - start))
    print("log entry" + (" (not written, dry run)" if args.dry_run else "") + ":")
    print(entry)
    return 1 if report.has_errors() or out.overlaps else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="python3 -m collect.aws",
        description="Collect from AWS, read-only (ADR 0007): cloud-account entities from "
                    "Organizations and Identity Center (--what accounts, the default), or "
                    "the refresh of the existing alert entities from the CloudWatch alarms "
                    "(--what alarms), or the refresh of the existing deployment entities "
                    "from the Lambda functions, state machines, EC2 instances and groups "
                    "and ECS services (--what deployments). Needs the aws CLI and an open SSO session.")
    ap.add_argument("--what", choices=("accounts", "alarms", "deployments"), default="accounts",
                    help="what to collect (default: accounts)")
    ap.add_argument("--profile",
                    help="accounts: AWS CLI profile of the management account "
                         "(read-only permission set)")
    ap.add_argument("--place", action="append", type=_place, metavar="PROFILE:REGION",
                    help="alarms, deployments: an account and a region to read, as the profile that opens "
                         "the account and the region; repeat it for each place. The profile "
                         "name is never written")
    ap.add_argument("--sso-region",
                    help="accounts: region of IAM Identity Center (default: the region of the profile)")
    ap.add_argument("--no-permission-sets", action="store_true",
                    help="accounts: do not read Identity Center; permission_sets is left as it is")
    ap.add_argument("--dry-run", action="store_true",
                    help="compute and report everything, write nothing")
    ap.add_argument("--root", default=None,
                    help="atlas root (default: the working directory or the first parent "
                         "that holds atlas.json)")
    ap.add_argument("--atlas", default=None,
                    help="bundle to write (default: atlas/ of the atlas root)")
    ap.add_argument("--run-at", type=_run_at,
                    help="run instant, ISO 8601 with offset (default: now); "
                         "the same instant and data give no diff")
    args = ap.parse_args(argv)
    if args.what == "accounts" and (not args.profile or args.place):
        ap.error("--what accounts needs --profile and takes no --place")
    if args.what in ("alarms", "deployments") and (not args.place or args.profile
                                                   or args.sso_region or args.no_permission_sets):
        ap.error(f"--what {args.what} needs at least one --place <profile>:<region> and takes "
                 "no --profile, --sso-region or --no-permission-sets")

    try:
        paths.set_root(args.root)
    except (paths.RootError, paths.ConfigError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    atlas_dir = Path(args.atlas) if args.atlas else paths.atlas_dir()
    if not (atlas_dir / "index.md").is_file():
        print(f"error: {atlas_dir} is not an atlas bundle (no index.md)", file=sys.stderr)
        return 2
    if args.what == "alarms":
        return _main_alarms(args, atlas_dir)
    if args.what == "deployments":
        return _main_deployments(args, atlas_dir)
    start = time.monotonic()
    try:
        neutral = load_neutral_names()
        aws = api.Aws(args.profile, args.sso_region)
        # The region Identity Center is read in, for the source of permission_sets.
        sso_region = None if args.no_permission_sets else aws.effective_region()
        data = api.fetch(aws, permission_sets=not args.no_permission_sets)
        report, out, entry = collect_accounts(data, atlas_dir=atlas_dir, run_at=args.run_at,
                                              dry_run=args.dry_run, neutral_names=neutral,
                                              sso_region=sso_region)
    except ConfigError as e:
        print(f"error: collect/aws/{e}; nothing read, nothing written", file=sys.stderr)
        return 2
    except api.AwsError as e:
        print(f"error: {e}; nothing written", file=sys.stderr)
        return 2
    del data  # raw API responses never leave memory
    print(report.summary())
    print(describe(out, aws.requests, time.monotonic() - start))
    print("log entry" + (" (not written, dry run)" if args.dry_run else "") + ":")
    print(entry)
    return 1 if report.has_errors() else 0
