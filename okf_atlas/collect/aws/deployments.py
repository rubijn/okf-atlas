"""AWS resources -> existing `deployment` entities (ADR 0007, amendment of 2026-11-19).

The runtimes read here are `lambda`, `step-functions`, `ec2` and
`ecs-fargate`. A deployment names its resources with `resource_name`, a glob
with the rules of `alert.name_pattern` (`*` is any run of characters, every
other character is literal, case-sensitive, the whole name must match). Each
resource read in a place (an account and a region) is compared with the
patterns of the deployments of the same account, region and runtime, and
for ECS of the same `cluster`:

* one match: the resource belongs to that deployment, which is refreshed;
* no match: reported, nothing written; no entity is ever created;
* a pattern that matches nothing: reported as not seen, the entity is not
  touched (only an admin sets `decommissioned`);
* two matches: an error of the run. Nothing is written for the entities
  involved and the run ends non-zero.

The resource names: Lambda function names, state machine names, ECS service
names (with their cluster), and for EC2 the Auto Scaling group names, then
the `Name` tag of the instances that belong to no group. An instance without
a `Name` tag, or a `Name` shared by several instances or by a group, is a
weak key (item 5 of the amendment): it is counted or listed and matches
nothing.

A deployment of these runtimes without `resource_name` cannot be matched.
For it, the run proposes a pattern from the names it read in the account and
region of the deployment (the proposal mode of item 6): the names written in
the entity, or that contain the base of its slug. The proposals are printed,
never written: an admin writes `resource_name` in a reviewed merge request.

The library matches by one natural key per type, and the key declared in
`fields.json` for `deployment` is the one of the Helm releases. This run
uses `account` + `region` + `runtime` + `resource_name` instead: the glob
and the ECS cluster are compared here, and the matched entity is then
observed with its own values, written back unchanged.

`collect_deployments` takes what `api.fetch_deployments` returns and is
tested without AWS. No account number, no profile name, no address, no image
and no count of resources is written.
"""
from __future__ import annotations

import os
import re

from okf_atlas.collect.lib import entities, fields as fields_mod, ids
from okf_atlas.collect.lib.redact import RedactionError
from okf_atlas.collect.lib.run import ObservationError, Run

from . import api
from .alarms import _aws_places, _source_place, compile_pattern

RUNTIMES = ("lambda", "step-functions", "ec2", "ecs-fargate")
KEY = ("account", "region", "runtime", "resource_name")
ENVIRONMENT_WORDS = ("dev", "prod", "lab", "staging", "preprod", "test", "sandbox")
MIN_PREFIX = 4

_REGION_SUFFIX = re.compile(r"-[a-z]{2}(?:-[a-z]+)+-\d$")


class Resource:
    """One resource read: its name, its ECS cluster, the call that listed it."""

    __slots__ = ("name", "cluster", "call")

    def __init__(self, name, cluster, call):
        self.name, self.cluster, self.call = name, cluster, call

    def label(self) -> str:
        return f"{self.cluster}/{self.name}" if self.cluster else self.name


def resources_of(runtime: str, raw: dict, weak: list) -> list:
    """The resources of one runtime in one place, from what the API returned.
    Weak EC2 names go to `weak` as (name or None, reason)."""
    if runtime == "lambda":
        return [Resource(n, None, api.LIST_FUNCTIONS) for n in raw["names"]]
    if runtime == "step-functions":
        return [Resource(n, None, api.LIST_STATE_MACHINES) for n in raw["names"]]
    if runtime == "ecs-fargate":
        return [Resource(s["name"], s["cluster"], api.LIST_SERVICES) for s in raw["services"]]
    groups = list(raw["groups"])
    counts = {}
    for i in raw["instances"]:
        if i["group"]:
            continue
        if not i["name"]:
            weak.append((None, "an instance without a Name tag and without an Auto Scaling group"))
            continue
        counts[i["name"]] = counts.get(i["name"], 0) + 1
    out = [Resource(g, None, api.DESCRIBE_GROUPS) for g in groups]
    for name in sorted(counts):
        if counts[name] > 1:
            weak.append((name, "Name tag shared by several instances"))
        elif name in groups:
            weak.append((name, "Name tag equal to the name of an Auto Scaling group"))
        else:
            out.append(Resource(name, None, api.DESCRIBE_INSTANCES))
    return out


def slug_base(entity_id: str) -> str:
    """`deployment/fleet-logs-prod-site-b` -> `fleet-logs`: the slug cut
    before its environment word, without a final region."""
    slug = _REGION_SUFFIX.sub("", entity_id.split("/", 1)[-1])
    parts = slug.split("-")
    for i, part in enumerate(parts):
        if i and part in ENVIRONMENT_WORDS:
            return "-".join(parts[:i])
    return slug


def _norm(text: str) -> str:
    return text.lower().replace("_", "-")


def propose(ent, resources: list, taken: set) -> dict:
    """A proposed `resource_name` (and `cluster` for ECS) for an entity
    without one, from the resources of its runtime in its place. Names
    already matched by another deployment are left out."""
    text = _norm(ent.text)
    base = _norm(slug_base(ent.id))
    found = []
    for r in resources:
        if r.label() in taken:
            continue
        name = _norm(r.name)
        if (len(name) >= MIN_PREFIX and name in text) or (len(base) >= MIN_PREFIX and base in name):
            found.append(r)
    out = {"candidates": sorted(r.label() for r in found), "pattern": None, "cluster": None,
           "also": []}
    if not found:
        return out
    clusters = sorted({r.cluster for r in found if r.cluster})
    if len(clusters) == 1:
        out["cluster"] = clusters[0]
    names = sorted({r.name for r in found})
    if len(names) == 1:
        out["pattern"] = names[0]
    else:
        prefix = os.path.commonprefix(names)
        if len(prefix) >= MIN_PREFIX:
            out["pattern"] = prefix + "*"
    if out["pattern"]:
        rx = compile_pattern(out["pattern"])
        out["also"] = sorted(r.label() for r in resources if r not in found
                             and rx.fullmatch(r.name)
                             and (out["cluster"] is None or r.cluster == out["cluster"]))
    return out


# -- the run ----------------------------------------------------------------------

class Outcome:
    """What a deployment run did, beyond the library report."""

    def __init__(self):
        self.places = 0             # places given
        self.places_read = 0
        self.failed = []            # [(label, reason)]: place or runtime not read
        self.resources = 0          # resources listed in what was read
        self.matched = 0
        self.unmatched = []         # [(resource label, runtime, "<account>/<region>")]
        self.weak = []              # [(name or None, reason, "<account>/<region>")]
        self.overlaps = []          # [(resource label, [entity IDs])]
        self.blocked = []
        self.not_seen = 0
        self.proposals = []         # [(entity ID, "<account>/<region>", proposal dict)]
        self.requests = None


def _declaration(schemas_dir=None):
    decl = fields_mod.load("aws", None, schemas_dir)
    td = decl.type("deployment")
    return decl._replace(types={**decl.types, "deployment": td._replace(natural_key=KEY)})


def collect_deployments(data: dict, *, atlas_dir, run_at=None, dry_run: bool = False,
                        schemas_dir=None, write_log: bool = True):
    """Match and write. `data` is what `api.fetch_deployments` returns.
    Returns (report, outcome, log entry text)."""
    out = Outcome()
    out.requests = data.get("requests")
    out.places = len(data["places"])
    accounts = {entities.key_part(e.data.get("account_id")): e
                for e in entities.load_type(atlas_dir, "cloud-account")}
    deployments = [e for e in entities.load_type(atlas_dir, "deployment")
                   if e.data.get("runtime") in RUNTIMES]

    # Places: (cloud-account ID, region) -> {runtime: [Resource]}, plus the
    # source place of the account name.
    read, where, warnings = {}, {}, []
    for place in data["places"]:
        label = f"place {place['n']} ({place['region']})"
        if place.get("error") or place.get("runtimes") is None:
            out.failed.append((label, place.get("error") or "not read"))
            continue
        account = accounts.get(place.get("account_id"))
        name = account.data.get("account_name") if account else None
        if not isinstance(name, str) or not name:
            out.failed.append((label, "its account has no cloud-account entity with an "
                                      "account_name; run the account collection first"))
            continue
        try:
            src = _source_place(ids.aws_source(name, place["region"], api.LIST_FUNCTIONS))
        except ids.IdError:
            out.failed.append((label, f"the account name of {account.id} cannot be written "
                                      "in a source"))
            continue
        key = (account.id, place["region"])
        if key in read:
            warnings.append(f"{label}: {src[0]}/{src[1]} was already read in this run; ignored")
            continue
        per_runtime = {}
        for runtime in RUNTIMES:
            raw = place["runtimes"].get(runtime) or {"error": "not read"}
            if raw.get("error"):
                out.failed.append((f"{label} {runtime}", raw["error"]))
                continue
            weak = []
            per_runtime[runtime] = resources_of(runtime, raw, weak)
            out.weak += [(n, why, f"{src[0]}/{src[1]}") for n, why in weak]
            out.resources += len(per_runtime[runtime])
        read[key] = per_runtime
        where[key] = src
    out.places_read = len(read)

    def place_of(ent):
        return (ent.data.get("account"), ent.data.get("region"))

    def covered(ent) -> bool:
        runtimes = read.get(place_of(ent))
        return runtimes is not None and ent.data.get("runtime") in runtimes

    patterned = [(e, compile_pattern(e.data["resource_name"])) for e in deployments
                 if isinstance(e.data.get("resource_name"), str) and e.data["resource_name"]]

    families, overlaps = {}, {}
    for key in sorted(read):
        for runtime, resources in sorted(read[key].items()):
            for r in resources:
                hits = [e for e, rx in patterned
                        if place_of(e) == key and e.data.get("runtime") == runtime
                        and (runtime != "ecs-fargate" or e.data.get("cluster") == r.cluster)
                        and rx.fullmatch(r.name)]
                if not hits:
                    out.unmatched.append((r.label(), runtime, "{}/{}".format(*where[key])))
                elif len(hits) > 1:
                    overlaps.setdefault(r.label(), set()).update(e.id for e in hits)
                else:
                    out.matched += 1
                    families.setdefault(hits[0].id, []).append((key, r))
    out.unmatched.sort()
    out.overlaps = [(name, sorted(found)) for name, found in sorted(overlaps.items())]
    blocked = {i for _, found in out.overlaps for i in found}
    out.blocked = sorted(blocked)

    # Proposals for the covered deployments without resource_name.
    taken = {r.label() for seen in families.values() for _, r in seen}
    for ent in deployments:
        if ent.data.get("resource_name") or not covered(ent):
            continue
        key = place_of(ent)
        out.proposals.append((ent.id, "{}/{}".format(*where[key]),
                              propose(ent, read[key][ent.data["runtime"]], taken)))

    def in_scope(ent) -> bool:
        return (ent.data.get("runtime") in RUNTIMES and covered(ent)
                and ent.id not in blocked)

    run = Run("aws", atlas_dir=atlas_dir, schemas_dir=schemas_dir, run_at=run_at,
              scope={"deployment": in_scope}, declaration=_declaration(schemas_dir))
    skipped = []
    for ent in deployments:
        seen = families.get(ent.id)
        if not seen or ent.id in blocked:
            continue
        fields = {f: ent.data[f] for f in KEY}
        if ent.data["runtime"] == "ecs-fargate":
            fields["cluster"] = ent.data["cluster"]
        key = place_of(ent)
        sources = sorted({ids.aws_source(where[key][0], key[1], r.call) for _, r in seen})
        # A source of another place is kept (a run may cover a subset of the
        # accounts and regions); the source of this place is replaced.
        for s in ent.data.get("sources") or []:
            if not isinstance(s, dict) or "id" in s:
                continue
            p = _source_place(s.get("resource"))
            if p and p != where[key]:
                sources.append(dict(s))
        try:
            run.observe("deployment", fields, sources)
        except RedactionError as e:
            skipped.append((ent.id, f"redaction: field {e.field}, rule {e.rule}"))
        except ObservationError as e:
            skipped.append((ent.id, f"invalid: {e}"))
        except ValueError as e:
            skipped.append((ent.id, f"invalid: {type(e).__name__}"))

    report = run.apply(dry_run=dry_run)
    tr = report.t("deployment")
    # Unkeyed: only the deployments this run could have matched; the others
    # (Helm releases, hand-written runtimes, places not read) are not its
    # business. Those without resource_name are listed with their proposal.
    proposed = {i for i, _, _ in out.proposals}
    tr.unkeyed[:] = [i for i in tr.unkeyed if i not in proposed
                     and any(e.id == i and e.data.get("runtime") in RUNTIMES
                             and e.data.get("account") in {k[0] for k in read}
                             for e in deployments)]
    tr.skipped.extend(skipped)
    for label, reason in out.failed:
        tr.skipped.append((label, f"not read: {reason}"))
    for name, found in out.overlaps:
        tr.skipped.append((f"resource {name!r}", "matches several patterns (" + ", ".join(found)
                           + "); nothing written for these entities (ADR 0007, 2026-11-19)"))
    tr.warnings.extend(warnings)
    out.not_seen = len(tr.not_seen)

    note = (f"{out.places_read} of {out.places} places read; {out.resources} resources listed, "
            f"{out.matched} matched, {len(out.unmatched)} unmatched; "
            f"{out.not_seen} patterns not seen; {len(out.overlaps)} resource names matching "
            f"several patterns; {len(out.proposals)} deployments without resource_name")
    summary = "Refreshed the deployment entities from the AWS resources they run as."
    entry = (run.write_log(report, summary, scope="deployment", note=note) if write_log
             else report.log_entry(summary, "deployment", None, note))
    return report, out, entry


def describe(out: Outcome, seconds: float = None) -> str:
    """Collector lines printed after the library summary. Resource names
    appear here, for the terminal and the merge request only; never a
    profile name or an account number."""
    lines = [f"aws deployments: {out.places_read} of {out.places} places read, "
             f"{out.resources} resources listed"
             + (f", {out.requests} CLI calls" if out.requests is not None else "")
             + (f", {seconds:.0f} s" if seconds is not None else "")]
    lines.append(f"  matched one pattern: {out.matched}")
    lines.append(f"  patterns not seen: {out.not_seen} (listed above as not seen)")
    lines.append(f"  resource names matching several patterns: {len(out.overlaps)}"
                 + (f" (ERROR; {len(out.blocked)} entities not written, listed above as skipped)"
                    if out.overlaps else ""))
    lines.append(f"  places or runtimes not read: {len(out.failed)}"
                 + (" (listed above as skipped; not seen is incomplete)" if out.failed else ""))
    unnamed = sum(1 for n, _, _ in out.weak if n is None)
    lines.append(f"  weak EC2 keys: {unnamed} instances without a Name tag, "
                 f"{len(out.weak) - unnamed} names listed below (they match nothing)")
    for name, why, place in sorted((w for w in out.weak if w[0]), key=lambda w: (w[2], w[0])):
        lines.append(f"    weak: {name} [{place}]: {why}")
    lines.append(f"  deployments without resource_name: {len(out.proposals)}"
                 + (" (proposals below; write them by hand in a reviewed merge request)"
                    if out.proposals else ""))
    for entity_id, place, p in out.proposals:
        if p["pattern"]:
            text = f"resource_name: {p['pattern']!r}"
            if p["cluster"]:
                text += f", cluster: {p['cluster']!r}"
            if p["also"]:
                text += f" (also matches {', '.join(p['also'])}: narrow it)"
        elif p["candidates"]:
            text = "no common pattern, pick by hand"
        else:
            text = "no candidate name"
        lines.append(f"    proposal: {entity_id} [{place}]: {text}")
        if p["candidates"] and (len(p["candidates"]) > 1 or not p["pattern"]):
            lines.append(f"      from: {', '.join(p['candidates'])}")
    lines.append(f"  unmatched resources: {len(out.unmatched)}"
                 + (" (write or widen a resource_name by hand)" if out.unmatched else ""))
    for label, runtime, place in out.unmatched:
        lines.append(f"    unmatched: {label} ({runtime}) [{place}]")
    return "\n".join(lines)
