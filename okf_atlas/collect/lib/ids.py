"""Entity IDs and source locators.

IDs (ADR 0002 §4 and its 2026-11-13 amendment): the path under `atlas/`
without `.md`, lowercase letters, digits and hyphens. The grammar is the one of
`ci/lib/bundle.py` (`ID_RE`). IDs are publishable (they travel in the public
export), so an ID carrying a 12-digit number or an IP address is refused, using
`ci/value_guard.py`. Host names cannot be detected reliably: a collector must
never build a slug from a host name (ADR 0005).

Source locators (ADR 0004 §3 and amendments): `gl:`, `gh:`, `aws:`, `ovh:`.
"""
from __future__ import annotations

import re

from okf_atlas.ci.lib.bundle import ID_RE
from okf_atlas.ci.value_guard import check_values

from . import paths

TYPES = ("product", "service", "repo", "tool", "cloud-account", "hosting-site",
         "deployment", "alert")

_GITLAB_SEGMENT = re.compile(r"^[A-Za-z0-9_.-]+$")
_ACCOUNT_SOURCE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_REGION = re.compile(r"^[a-z0-9-]+$")


class IdError(ValueError):
    pass


def check_id(entity_id: str, entity_type: str = None) -> str:
    """Return `entity_id` if it is a valid atlas ID (of `entity_type` if given)."""
    if not isinstance(entity_id, str) or not ID_RE.match(entity_id):
        raise IdError(f"invalid entity ID {entity_id!r} (ADR 0002 §4)")
    if entity_type is not None and entity_id.split("/", 1)[0] != entity_type:
        raise IdError(f"entity ID {entity_id!r} is not in the {entity_type}/ folder")
    if check_values(entity_id):
        # The ID is publishable: no account number or IP address. Not echoed.
        raise IdError(f"an ID of type {entity_type or entity_id.split('/', 1)[0]} contains a "
                      "12-digit number or an IP address (ADR 0005)")
    return entity_id


def slugify(name: str) -> str:
    """Generic slug: lowercase; every run of characters outside [a-z0-9]
    becomes one hyphen; no leading or trailing hyphen.
    Not used for repo IDs, which follow the GitLab rule of `repo_id`."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    if not slug:
        raise IdError("name gives an empty slug")
    return slug


def gitlab_segment(segment: str) -> str:
    """ADR 0002 amendment: lowercase, then every `_` and `.` becomes `-`."""
    if not _GITLAB_SEGMENT.match(segment):
        raise IdError(f"not a GitLab path segment: {segment!r}")
    return segment.lower().replace("_", "-").replace(".", "-")


def repo_id(gitlab_path: str) -> str:
    """`Group/Sub_Group/my.project` -> `repo/group/sub-group/my-project`."""
    segments = gitlab_path.strip("/").split("/")
    return check_id("repo/" + "/".join(gitlab_segment(s) for s in segments), "repo")


def entity_id(entity_type: str, name: str) -> str:
    """`<type>/<slugify(name)>` for the types with a single-segment slug."""
    if entity_type not in TYPES or entity_type == "repo":
        raise IdError(f"entity_id() does not build {entity_type!r} IDs")
    return check_id(f"{entity_type}/{slugify(name)}", entity_type)


def cloud_account_id(account_name: str) -> str:
    """`cloud-account/<account-name>` (ADR 0002 §4)."""
    return entity_id("cloud-account", account_name)


def deployment_id(of: str, environment: str, place: str = None) -> str:
    """`deployment/<service-or-tool>-<environment>[-<qualifier>]` (ADR 0002 §4 and
    its amendment of 2026-11-14). `of` is the bare ID of the service or tool, or
    its slug. `place` is the qualifier, given explicitly by the caller and never
    derived here: the first of region, site, short account suffix or namespace
    that tells the deployments apart; None when the environment is enough."""
    slug = of.split("/", 1)[1] if "/" in of else of
    parts = [slug, environment] + ([place] if place else [])
    return entity_id("deployment", "-".join(parts))


# -- source locators ------------------------------------------------------------

def gl_source(project_path: str, file: str = None) -> str:
    """`gl:<project-path>[:<file>]`, the exact GitLab path."""
    for s in project_path.strip("/").split("/"):
        if not _GITLAB_SEGMENT.match(s):
            raise IdError(f"not a GitLab project path: {project_path!r}")
    return "gl:" + project_path.strip("/") + (f":{file}" if file else "")


def gh_source(full_name: str, file: str = None) -> str:
    """`gh:<owner>/<repo>[:<file>]`, the exact GitHub `full_name`."""
    full_name = full_name.strip("/")
    if not full_name or full_name.count("/") != 1 or any(c.isspace() for c in full_name):
        raise IdError("not a GitHub owner/repository name")
    return "gh:" + full_name + (f":{file}" if file else "")


def aws_source(account_name: str, region: str = None, api_call: str = None) -> str:
    """`aws:<account-name>/<region>:<api-call>`. Account name in lowercase,
    never a 12-digit ID nor a profile name (ADR 0004 §3). Collectors always
    give the call. No region: `defaults.aws_region` of atlas.json (ADR 0004
    amendment of 2026-11-13, item 3; ADR 0001, decision 7)."""
    name = account_name.lower()
    name = re.sub(r"[^a-z0-9_-]+", "-", name).strip("-")
    if not _ACCOUNT_SOURCE.match(name) or re.search(r"\d{12}", name):
        raise IdError("an aws: source needs an account name, not an account number")
    region = region or paths.config().default_aws_region
    if not _REGION.match(region):
        raise IdError(f"invalid AWS region {region!r}")
    if not api_call:
        raise IdError("a collector always writes the API call in an aws: source (ADR 0004)")
    return f"aws:{name}/{region}:{api_call}"


def ovh_source(api_call: str) -> str:
    """`ovh:<api-call>`, for example `ovh:dedicated/server`."""
    if not api_call or any(c.isspace() for c in api_call):
        raise IdError("invalid ovh: API call")
    return "ovh:" + api_call.strip("/")
