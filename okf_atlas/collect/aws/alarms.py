"""CloudWatch alarms -> existing `alert` entities (ADR 0007, amendment of 2026-11-15).

One `alert` entity stands for a family of alarms, named by its `name_pattern`.
The run compares every alarm name read with every pattern of the entities
whose `alert_source` is `cloudwatch`:

* one match: the alarm joins the family of that entity, which is refreshed;
* no match: reported, nothing written (an admin adds an entity or widens a
  pattern); no entity is ever created;
* a pattern that matches no alarm: reported as not seen, the entity is not
  touched (only an admin sets `decommissioned`);
* two matches: an error of the run. Nothing is written for the entities
  involved and the run ends non-zero.

`collect_alarms` takes what `api.fetch_alarms` returns and is tested without
AWS. Neither the state of an alarm (ADR 0003 §8), nor the number of alarms of
a family, nor a profile name, nor an account number is written.
`condition` is hand-written on every entity: the run never writes it and the
metric of an alarm is not read.
"""
from __future__ import annotations

import re

from okf_atlas.collect.lib import entities, ids
from okf_atlas.collect.lib.redact import RedactionError
from okf_atlas.collect.lib.run import ObservationError, Run

DESCRIBE_ALARMS = "cloudwatch:DescribeAlarms"
SOURCE = "cloudwatch"
CHANNEL_PREFIX = "SNS topic "

_AWS_SOURCE = re.compile(r"^aws:([^/:]+)/([^/:]+)(?::.*)?$")


# -- the pattern ------------------------------------------------------------------

def compile_pattern(pattern: str):
    """`*` is any run of characters (also none); every other character is
    itself, `?`, `[` and `.` included; case-sensitive; the whole name must match."""
    return re.compile(".*".join(re.escape(part) for part in pattern.split("*")), re.DOTALL)


def matches(pattern: str, name: str) -> bool:
    return compile_pattern(pattern).fullmatch(name) is not None


# -- what is derived from the alarms of a family ------------------------------------

def _mentions(entry: str, topic: str) -> bool:
    return re.search(r"(?<![A-Za-z0-9_.-])" + re.escape(topic) + r"(?![A-Za-z0-9_-])",
                     entry) is not None


def merged_channels(existing, topics):
    """The `channels` to write, or None to leave the field as it is.

    Entries already written are kept, in place: they carry what DescribeAlarms
    cannot give (who is subscribed, what a Lambda does next). A topic that no
    entry names is added as `SNS topic <name>`, in name order."""
    current = [existing] if isinstance(existing, str) else list(existing or [])
    missing = [t for t in sorted(topics)
               if not any(isinstance(c, str) and _mentions(c, t) for c in current)]
    if not missing:
        return None
    return current + [CHANNEL_PREFIX + t for t in missing]


def _source_place(resource):
    m = _AWS_SOURCE.match(resource) if isinstance(resource, str) else None
    return (m.group(1), m.group(2)) if m else None


def _aws_places(ent) -> set:
    out = set()
    for s in ent.data.get("sources") or []:
        place = _source_place(s.get("resource")) if isinstance(s, dict) else None
        if place:
            out.add(place)
    return out


# -- the run ----------------------------------------------------------------------

class Outcome:
    """What an alarm run did, beyond the library report."""

    def __init__(self):
        self.places = 0             # places given
        self.places_read = 0
        self.failed = []            # [(place label, reason)]: not read
        self.alarms = 0             # alarms listed in the places read
        self.matched = 0            # alarms that match exactly one pattern
        self.unmatched = []         # [(alarm name, "<account>/<region>")]
        self.autoscaling = 0        # unmatched target-tracking alarms of AWS autoscaling, not reported
        self.overlaps = []          # [(alarm name, [entity IDs])]
        self.blocked = []           # entity IDs not written because of an overlap
        self.not_seen = 0           # patterns that matched no alarm
        self.check_action = []      # entity IDs with has_action: true and an alarm without action
        self.requests = None


AUTOSCALING_SERVICES = {"autoscaling", "application-autoscaling"}


def is_autoscaling(alarm: dict) -> bool:
    """A target-tracking alarm that AWS creates for a scaling policy: its name
    starts with TargetTracking- and its only actions are scaling policies. It
    scales a resource and notifies nobody, so an unmatched one is counted, not
    listed (decision of 2026-11-19). A pattern that names it still matches it."""
    return (alarm["name"].startswith("TargetTracking-") and not alarm["sns_topics"]
            and bool(alarm["other_actions"])
            and set(alarm["other_actions"]) <= AUTOSCALING_SERVICES)


def collect_alarms(data: dict, *, atlas_dir, run_at=None, dry_run: bool = False,
                   schemas_dir=None, write_log: bool = True):
    """Match and write. `data` is what `api.fetch_alarms` returns. Returns
    (report, outcome, log entry text)."""
    out = Outcome()
    out.requests = data.get("requests")
    out.places = len(data["places"])
    accounts = {entities.key_part(e.data.get("account_id")): e
                for e in entities.load_type(atlas_dir, "cloud-account")}
    alerts = [e for e in entities.load_type(atlas_dir, "alert")
              if e.data.get("alert_source") == SOURCE and isinstance(e.data.get("name_pattern"), str)]
    patterns = [(e, compile_pattern(e.data["name_pattern"])) for e in alerts]

    # Places: from (account ID, region) to the account name of the atlas.
    read = {}       # (account slug, region) -> (source, alarms)
    warnings = []
    for place in data["places"]:
        label = f"place {place['n']} ({place['region']})"
        if place.get("error") or place.get("alarms") is None:
            out.failed.append((label, place.get("error") or "not read"))
            continue
        account = accounts.get(place.get("account_id"))
        name = account.data.get("account_name") if account else None
        if not isinstance(name, str) or not name:
            out.failed.append((label, "its account has no cloud-account entity with an "
                                      "account_name; run the account collection first"))
            continue
        try:
            source = ids.aws_source(name, place["region"], DESCRIBE_ALARMS)
        except ids.IdError:
            out.failed.append((label, f"the account name of {account.id} cannot be written "
                                      "in a source"))
            continue
        key = _source_place(source)
        if key in read:
            warnings.append(f"{label}: {key[0]}/{key[1]} was already read in this run; ignored")
            continue
        read[key] = (source, place["alarms"])
    out.places_read = len(read)

    families = {}   # entity ID -> [(place key, alarm)]
    overlaps = {}   # alarm name -> set of entity IDs
    for key in sorted(read):
        for alarm in read[key][1]:
            out.alarms += 1
            hits = [e for e, rx in patterns if rx.fullmatch(alarm["name"])]
            if not hits and is_autoscaling(alarm):
                out.autoscaling += 1
            elif not hits:
                out.unmatched.append((alarm["name"], f"{key[0]}/{key[1]}"))
            elif len(hits) > 1:
                overlaps.setdefault(alarm["name"], set()).update(e.id for e in hits)
            else:
                out.matched += 1
                families.setdefault(hits[0].id, []).append((key, alarm))
    out.unmatched.sort()
    out.overlaps = [(name, sorted(found)) for name, found in sorted(overlaps.items())]
    blocked = {i for _, found in out.overlaps for i in found}
    out.blocked = sorted(blocked)

    def in_scope(ent) -> bool:
        """Not seen is said only of a pattern the run could have seen: an
        entity whose `aws:` sources all name places not read is left out."""
        if ent.data.get("alert_source") != SOURCE or ent.id in blocked:
            return False
        known = _aws_places(ent)
        return not known or bool(known & set(read))

    run = Run("aws", atlas_dir=atlas_dir, schemas_dir=schemas_dir, run_at=run_at,
              scope={"alert": in_scope})
    skipped = []
    for ent in alerts:
        seen = families.get(ent.id)
        if not seen or ent.id in blocked:
            continue
        pattern = ent.data["name_pattern"]
        fields = {"alert_source": SOURCE, "name_pattern": pattern}
        alarms = [a for _, a in seen]

        # has_action is hand-written (decision of 2026-11-18, ADR 0007): an alarm
        # without action may still reach someone through an EventBridge rule on its
        # state changes, and an action may point to a topic with no subscriber.
        # DescribeAlarms proves neither, so the run only warns, in both directions.
        if any(not a["actions_enabled"] or not a["action_count"] for a in alarms):
            if ent.data.get("has_action") is True:
                out.check_action.append(ent.id)
        elif ent.data.get("has_action") is False:
            warnings.append(f"{ent.id}: every alarm has an action but has_action is false; "
                            "left as written (subscribers are not read): check it by hand")

        topics = {t for a in alarms for t in a["sns_topics"]}
        channels = merged_channels(ent.data.get("channels"), topics)
        if channels is not None:
            fields["channels"] = channels

        places = sorted({key for key, _ in seen})
        sources = [read[key][0] for key in places]
        # A place not read in this run keeps its source (a run may cover a
        # subset of the accounts and regions).
        for s in ent.data.get("sources") or []:
            if not isinstance(s, dict) or "id" in s:
                continue
            place = _source_place(s.get("resource"))
            if place and place not in read:
                sources.append(dict(s))
        for key in sorted(_aws_places(ent) & set(read) - set(places)):
            warnings.append(f"{ent.id}: no alarm of the family in {key[0]}/{key[1]} any more; "
                            "that source is dropped")
        try:
            run.observe("alert", fields, sources)
        except RedactionError as e:
            skipped.append((ent.id, f"redaction: field {e.field}, rule {e.rule}"))
        except ObservationError as e:
            skipped.append((ent.id, f"invalid: {e}"))
        except ValueError as e:
            skipped.append((ent.id, f"invalid: {type(e).__name__}"))

    report = run.apply(dry_run=dry_run)
    tr = report.t("alert")
    tr.skipped.extend(skipped)
    for label, reason in out.failed:
        tr.skipped.append((label, f"not read: {reason}"))
    for name, found in out.overlaps:
        tr.skipped.append((f"alarm {name!r}", "matches several patterns (" + ", ".join(found)
                           + "); nothing written for these entities (ADR 0007, 2026-11-15)"))
    tr.warnings.extend(warnings)
    for entity_id in out.check_action:
        tr.warnings.append(f"{entity_id}: an alarm of the family has its actions disabled or no "
                           "alarm action but has_action is true; left as written (EventBridge "
                           "rules are not read): check it by hand")
    out.not_seen = len(tr.not_seen)

    note = (f"{out.places_read} of {out.places} places read; {out.alarms} alarms listed, "
            f"{out.matched} matched, {len(out.unmatched)} unmatched; "
            f"{out.not_seen} patterns not seen; {len(out.overlaps)} alarm names matching "
            "several patterns")
    if out.autoscaling:
        note += f"; {out.autoscaling} autoscaling alarms ignored"
    summary = "Refreshed the alert entities from the CloudWatch alarms."
    entry = (run.write_log(report, summary, scope="alert", note=note) if write_log
             else report.log_entry(summary, "alert", None, note))
    return report, out, entry


def describe(out: Outcome, seconds: float = None) -> str:
    """Collector lines printed after the library summary. Alarm names appear
    here, for the terminal and the merge request only; never a profile name."""
    lines = [f"aws alarms: {out.places_read} of {out.places} places read, "
             f"{out.alarms} alarms listed"
             + (f", {out.requests} CLI calls" if out.requests is not None else "")
             + (f", {seconds:.0f} s" if seconds is not None else "")]
    lines.append(f"  matched one pattern: {out.matched}")
    lines.append(f"  patterns not seen: {out.not_seen} (listed above as not seen)")
    lines.append(f"  has_action to check: {len(out.check_action)} true with an alarm without "
                 "action (listed above as warnings)")
    lines.append(f"  alarm names matching several patterns: {len(out.overlaps)}"
                 + (f" (ERROR; {len(out.blocked)} entities not written, listed above as skipped)"
                    if out.overlaps else ""))
    lines.append(f"  places not read: {len(out.failed)}"
                 + (" (listed above as skipped; not seen is incomplete)" if out.failed else ""))
    lines.append(f"  autoscaling alarms ignored: {out.autoscaling} (TargetTracking-*, "
                 "scaling actions only)")
    lines.append(f"  unmatched alarms: {len(out.unmatched)}"
                 + (" (add an entity or widen a pattern by hand)" if out.unmatched else ""))
    for name, where in out.unmatched:
        lines.append(f"    unmatched: {name} [{where}]")
    return "\n".join(lines)
