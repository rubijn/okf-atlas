#!/usr/bin/env python3
"""Read and edit `local-repos.json`, the per-machine map of an atlas's repo entities to clones.

`local-repos.json` maps a `repo` entity ID to the path of its clone on this machine: one path,
or a list when several checkouts exist (the first is the canonical one). okf-atlas ADR 0010.
When the atlas is installed in the atlas home of this machine (`atlas home install`, ADR 0012),
the file is `<home>/<atlas>/local-repos.json` and the catalogue is the installed export, so every
mode works outside an atlas clone. Otherwise it is `local-repos.json` at the root of the atlas
clone (the folder holding `atlas.json`), git-ignored.

    atlas_repos.py [--atlas DIR] resolve <id|name|path>
    atlas_repos.py [--atlas DIR] add <id|name> <path> [--canonical] [--write]
    atlas_repos.py [--atlas DIR] remove <id|name> [<path>] [--write]
    atlas_repos.py [--atlas DIR] scan <dir> [--max-depth N] [--only ID]... [--skip ID]... [--write]
    atlas_repos.py [--atlas DIR] check

`--atlas` takes an atlas clone or the key of an installed atlas. Mutating commands print the
change and write nothing unless `--write` is given. The only file ever written is that
`local-repos.json`: in the home, or at an atlas root only when Git ignores it there.

Standard library only, Python 3.10+. Exit 0 ok, 1 refused or nothing matched, 2 could not run.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path

LOCAL_FILE = "local-repos.json"
MARKER = "atlas.json"       # an atlas is any folder holding this file (ADR 0001)
ENV_ROOT = "OKF_ATLAS_ROOT"  # the atlas root, as the engine reads it
ENV_HOME = "OKF_ATLAS_HOME"  # the atlas home, as the engine reads it (ADR 0012)
POINTER_KEY = "$moved_to"    # what `atlas home install` leaves at the root when it moves the file
PLACEHOLDER = re.compile(r"^\$\{(\w+)\}$")

# Directories never descended into by `scan`: build output, dependencies, vendored code,
# scratch. `tmp` also covers an atlas's own `tmp/` of throw-away shallow clones.
SKIP_DIRS = {
    ".git", "node_modules", "tmp", "vendor", "vendors", "third_party", "third-party",
    ".venv", "venv", "__pycache__", ".tox", ".cache", ".terraform", ".terragrunt-cache",
    "dist", "build", "target", "Pods", "bower_components", ".idea", ".vscode",
}
DEFAULT_DEPTH = 4


class Refused(Exception):
    """A precondition failed; the message says why. Exit 1."""


# --- normalisation ----------------------------------------------------------------------


_SCP = re.compile(r"^(?:[^@/]+@)?([^:/]+):(?!//)(.+)$")
_URL = re.compile(r"^[a-z][a-z0-9+.-]*://(?:[^@/]*@)?([^/:]+)(?::\d*)?(/.*)?$", re.I)


GITHUB_HOSTS = frozenset({"github.com"})


def normalise_remote(url: str | None, github_hosts: frozenset[str] | set[str] = GITHUB_HOSTS) -> str | None:
    """`host/group/sub/project`, lowercase, for any forge remote or project URL form.

    Works for GitLab and GitHub alike. Accepts scp-like SSH (`git@host:group/p.git`),
    `ssh://`, `https://`, `http://`, `git://`; drops the user, any credentials and the port,
    the `.git` suffix, a trailing `/`, and a GitLab `/-/...` page suffix. On a GitHub host
    (`github_hosts`) the path is cut to `owner/project`, which drops a `/tree/...` or
    `/blob/...` page suffix. Returns None for a local path or `file://` remote, which can
    never match an entity. Never echo the raw remote: it may hold a token.
    """
    if not url:
        return None
    url = url.strip()
    if url.lower().startswith("file:") or url.startswith(("/", ".", "~")):
        return None
    m = _URL.match(url)
    if m:
        host, path = m.group(1), m.group(2) or ""
    else:
        m = _SCP.match(url)
        if not m:
            return None
        host, path = m.group(1), m.group(2)
    path = path.split("/-/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    path = path.strip("/")
    if path.lower().endswith(".git"):
        path = path[:-4]
    path = path.strip("/")
    if not host or not path:
        return None
    host = host.lower()
    if host in github_hosts:
        path = "/".join(path.split("/")[:2])
        if path.lower().endswith(".git"):
            path = path[:-4]
    return f"{host}/{path}".lower()


_NAME_SEP = re.compile(r"(?:[^\w/]|_)+")


def normalise_name(name: str) -> str:
    """Lookup key of the atlas's `index/names.json` (same as `normalise_name` of `atlas index`)."""
    s = unicodedata.normalize("NFKC", name).casefold()
    s = _NAME_SEP.sub("-", s)
    s = re.sub(r"-*/-*", "/", s)
    return s.strip("-")


def slug_id(normalised: str) -> str:
    """The `repo/...` ID that ADR 0002 gives a forge path (`host/Group/My.Proj` -> `repo/group/my-proj`)."""
    path = normalised.split("/", 1)[1] if "/" in normalised else normalised
    return "repo/" + normalise_name(path)


# --- locating the atlas ----------------------------------------------------------------


def is_atlas(path: Path) -> bool:
    return (path / MARKER).is_file()


def load_env(path: Path) -> dict[str, str]:
    """KEY=VALUE lines of a dotenv file, as a `context.json` reader resolves `${VAR}`."""
    env: dict[str, str] = {}
    if not path.is_file():
        return env
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        env[key.strip().removeprefix("export ").strip()] = value.strip().strip('"').strip("'")
    return env


def _linked_path(directory: Path, local: str) -> tuple[Path | None, str | None]:
    """(path, None), or (None, the unset variable), for the `local` of a linked repository."""
    m = PLACEHOLDER.match(local)
    if m:
        var = m.group(1)
        local = load_env(directory / ".env").get(var) or os.environ.get(var, "")
        if not local:
            return None, var
    if not local:
        return None, None
    return (directory / Path(local).expanduser()).resolve(), None


def find_atlas(explicit: str | None, cwd: Path) -> tuple[Path, str]:
    """(atlas root, how it was found). Order: --atlas, $OKF_ATLAS_ROOT, the working directory
    or a parent holding atlas.json, the linked repository of the nearest context.json that
    holds atlas.json."""
    given = (explicit, "--atlas") if explicit else (os.environ.get(ENV_ROOT), f"${ENV_ROOT}")
    if given[0]:
        path = Path(given[0]).expanduser().resolve()
        if not is_atlas(path):
            raise Refused(f"{path} (from {given[1]}) is not an atlas root: no {MARKER}.")
        return path, given[1]
    for directory in (cwd, *cwd.parents):
        if is_atlas(directory):
            return directory, "current directory"
    for directory in (cwd, *cwd.parents):
        context = directory / "context.json"
        if not context.is_file():
            continue
        try:
            deps = json.loads(context.read_text(encoding="utf-8")).get("dependencies", {})
        except (json.JSONDecodeError, AttributeError) as exc:
            raise Refused(f"{context} is not valid JSON ({exc}).") from exc
        found: list[tuple[str, Path]] = []
        unset: list[str] = []
        for key, entry in (deps.items() if isinstance(deps, dict) else []):
            if not isinstance(entry, dict) or not isinstance(entry.get("local", ""), str):
                continue
            path, var = _linked_path(directory, entry.get("local", ""))
            if var:
                unset.append(f"`{key}` ({var})")
            elif path and is_atlas(path):
                found.append((key, path))
        if len(found) > 1:
            raise Refused(f"{context} links several atlases: "
                          + ", ".join(f"`{k}` at {p}" for k, p in found)
                          + ". Pass --atlas <path> to pick one.")
        if found:
            key, path = found[0]
            return path, f"linked repo `{key}` in {context}"
        note = (f" Linked repositories whose variable is not set in {directory / '.env'}: "
                + ", ".join(unset) + ".") if unset else ""
        raise Refused(f"No atlas found: not inside one, ${ENV_ROOT} is not set, and no linked "
                      f"repository of {context} holds {MARKER}.{note} Pass --atlas <path>.")
    raise Refused(f"No atlas found: not inside one, ${ENV_ROOT} is not set, and no context.json "
                  "upwards. Pass --atlas <path>.")


def home_dir() -> Path:
    return Path(os.environ.get(ENV_HOME) or "~/.config/okf-atlas").expanduser().absolute()


def installed_keys(home: Path) -> list[str]:
    """Keys of the atlases installed in the home: folders holding `installed.json` and `current`."""
    if not home.is_dir():
        return []
    return sorted(d.name for d in home.iterdir()
                  if d.is_dir() and (d / "installed.json").is_file() and (d / "current").exists())


def atlas_name(root: Path) -> str | None:
    try:
        name = json.loads((root / MARKER).read_text(encoding="utf-8")).get("name")
    except (OSError, json.JSONDecodeError, AttributeError):
        return None
    return name if isinstance(name, str) else None


def locate(explicit: str | None, cwd: Path) -> tuple[Path | None, Path | None, str]:
    """(atlas clone or None, home folder of the atlas or None, how it was found).

    The home copy comes first: an installed key given with --atlas, else the clone found as
    `find_atlas` does when its `name` is installed, else the only installed atlas."""
    home = home_dir()
    keys = installed_keys(home)
    if explicit and explicit in keys and "/" not in explicit:
        return None, home / explicit, f"--atlas {explicit}, installed in {home}"
    try:
        root, how = find_atlas(explicit, cwd)
    except Refused:
        if explicit or not keys:
            raise
        if len(keys) > 1:
            raise Refused(f"Not inside an atlas, and several atlases are installed in {home}: "
                          f"{', '.join(keys)}. Pass --atlas <key>.") from None
        return None, home / keys[0], f"the only atlas installed in {home}"
    name = atlas_name(root)
    if name in keys:
        return root, home / name, f"{how}; installed in {home}"
    return root, None, how


# --- git --------------------------------------------------------------------------------


def git(path: Path, *args: str) -> str | None:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    try:
        r = subprocess.run(["git", "-C", str(path), *args], capture_output=True, text=True, env=env)
    except OSError:
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def git_toplevel(path: Path) -> Path | None:
    if not path.is_dir():
        return None
    top = git(path, "rev-parse", "--show-toplevel")
    return Path(top).resolve() if top else None


def git_remotes(path: Path) -> list[tuple[str, str | None]]:
    """[(remote name, normalised URL)], `origin` first."""
    out = git(path, "config", "--get-regexp", r"^remote\..*\.url$") or ""
    remotes = []
    for line in out.splitlines():
        key, _, url = line.partition(" ")
        remotes.append((key[len("remote."):-len(".url")], normalise_remote(url)))
    remotes.sort(key=lambda r: (r[0] != "origin", r[0]))
    return remotes


# --- the atlas side ---------------------------------------------------------------------


class Atlas:
    """The repo entities of one atlas and its `local-repos.json`.

    `home` (the atlas's folder in the atlas home) wins over `root` (an atlas clone): the
    catalogue is then the installed export and the file is `<home>/local-repos.json`."""

    def __init__(self, root: Path | None, home: Path | None = None) -> None:
        self.root = root
        self.home = home
        self.legacy_file = root / LOCAL_FILE if root else None
        if home is not None:
            self.file = home / LOCAL_FILE
        else:
            target = pointer_target(self.legacy_file)
            self.file = Path(target) if target else self.legacy_file
        self.in_home = home is not None or self.file != self.legacy_file
        forges = self._forges(root / MARKER) if root else []
        self.github_hosts = set(GITHUB_HOSTS) | {
            str(f.get("host", "")).lower() for f in forges if f.get("type") == "github" and f.get("host")}
        self.repos: dict[str, dict] = {}  # repo entity ID -> frontmatter fields
        self.all_ids: set[str] = set()
        self.names: dict[str, list[str]] = {}
        if home is not None:
            self._load_installed(home / "current")
        else:
            self._load_index(root / "index", f"Run `atlas index` in {root}.")
        self.by_resource: dict[str, list[str]] = {}
        for eid, fields in self.repos.items():
            key = normalise_remote(fields.get("resource"), self.github_hosts)
            if key:
                self.by_resource.setdefault(key, []).append(eid)
        # Hosts the atlas knows: those of its `resource` values and of its forges table.
        self.hosts = {k.split("/", 1)[0] for k in self.by_resource}
        self.hosts |= {str(f.get("host", "")).lower() for f in forges if f.get("host")}

    def _load_index(self, index: Path, remedy: str) -> None:
        catalog = index / "catalog.jsonl"
        if not catalog.is_file():
            raise Refused(f"{catalog} not found. {remedy}")
        for n, line in enumerate(catalog.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                entity = json.loads(line)
            except json.JSONDecodeError as exc:
                raise Refused(f"{catalog}:{n} is not valid JSON ({exc.msg}). {remedy}") from exc
            self.all_ids.add(entity["id"])
            if entity.get("type") == "repo":
                self.repos[entity["id"]] = entity.get("fields", {})
        names = index / "names.json"
        self.names = json.loads(names.read_text(encoding="utf-8")) if names.is_file() else {}

    def _load_installed(self, current: Path) -> None:
        """The installed export: `index/` when private, else `entities/` and `catalogue.json`."""
        remedy = f"Run `atlas home update` (installed export in {current})."
        if (current / "index" / "catalog.jsonl").is_file():
            self._load_index(current / "index", remedy)
            return
        try:
            cat = json.loads((current / "catalogue.json").read_text(encoding="utf-8"))
            repos = json.loads((current / "entities" / "repo.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise Refused(f"cannot read the installed export ({exc}). {remedy}") from exc
        for e in cat.get("entities", []):
            self.all_ids.add(e["id"])
            for name in [e["id"], e["id"].rsplit("/", 1)[-1], e.get("title") or "", *e.get("aliases", [])]:
                if name:
                    hits = self.names.setdefault(normalise_name(name), [])
                    if e["id"] not in hits:
                        hits.append(e["id"])
        for rec in repos.get("entities", []):
            self.repos[rec["id"]] = rec.get("fields", {})

    @staticmethod
    def _forges(config: Path) -> list[dict]:
        """The entries of the `forges` table of atlas.json (only `type` and `host` are read)."""
        try:
            forges = json.loads(config.read_text(encoding="utf-8")).get("forges", {})
        except (OSError, json.JSONDecodeError, AttributeError) as exc:
            raise Refused(f"{config} is not valid JSON ({exc}).") from exc
        return [f for f in (forges.values() if isinstance(forges, dict) else []) if isinstance(f, dict)]

    @property
    def empty(self) -> bool:
        return not self.repos

    def lookup(self, name: str) -> list[str]:
        """Repo IDs a name, ID or alias designates (exact ID first, then names.json)."""
        if name in self.repos:
            return [name]
        hits = self.names.get(normalise_name(name), [])
        return [h for h in hits if h in self.repos]

    def match_remote(self, remote: str | None) -> list[str]:
        return self.by_resource.get(remote, []) if remote else []

    def former_path_of(self, remote: str) -> list[str]:
        """Entities whose alias is the ID this remote would have: a transferred or renamed repo."""
        sid = slug_id(remote)
        return [h for h in self.names.get(sid, []) if h in self.repos and h != sid]

    def match_clone(self, top: Path) -> tuple[str | None, str | None, str]:
        """(entity ID, remote name, explanation) for a clone root."""
        remotes = git_remotes(top)
        if not remotes:
            return None, None, "no remote"
        for name, remote in remotes:
            ids = self.match_remote(remote)
            if len(ids) == 1:
                return ids[0], name, f"remote `{name}` = {remote}"
            if len(ids) > 1:
                return None, name, f"remote `{name}` = {remote} matches several entities: {', '.join(ids)}"
        origin = remotes[0][1]
        if not origin:
            return None, None, f"remote `{remotes[0][0]}` is a local path, not a forge project"
        former = self.former_path_of(origin)
        if former:
            return None, remotes[0][0], (f"remote {origin} is a former path of {', '.join(former)}; "
                                         f"point the remote at the new path, then add it")
        if self.empty:
            return None, remotes[0][0], f"remote {origin}: the atlas has no repo entity yet"
        host = origin.split("/", 1)[0]
        if host not in self.hosts:
            return None, remotes[0][0], f"remote {origin}: host not in the atlas"
        return None, remotes[0][0], (f"remote {origin}: no entity (not collected yet, or a personal "
                                     f"namespace; would be {slug_id(origin)})")


# --- local-repos.json -------------------------------------------------------------------


def as_list(value) -> list[str]:
    return [value] if isinstance(value, str) else list(value)


def pointer_target(path: Path | None) -> str | None:
    """The home path a root `local-repos.json` points to, once `atlas home install` moved it."""
    if path is None or not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if isinstance(data, dict) and set(data) == {POINTER_KEY} and isinstance(data[POINTER_KEY], str):
        return data[POINTER_KEY]
    return None


def read_local(atlas: Atlas) -> dict[str, list[str]]:
    if not atlas.file.is_file():
        return {}
    try:
        data = json.loads(atlas.file.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise Refused(f"{atlas.file} is not valid JSON ({exc}). Fix it by hand first.") from exc
    if not isinstance(data, dict):
        raise Refused(f"{atlas.file} must hold a JSON object.")
    out = {}
    for key, value in data.items():
        if not (isinstance(value, str) or (isinstance(value, list) and all(isinstance(v, str) for v in value))):
            raise Refused(f"{atlas.file}: `{key}` must be a path or a list of paths.")
        out[key] = as_list(value)
    return out


def render(data: dict[str, list[str]]) -> str:
    """Sorted keys, 2-space indent, one path as a string, several as a list; final newline."""
    clean = {k: (v[0] if len(v) == 1 else v) for k, v in data.items() if v}
    return json.dumps(clean, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def ensure_ignored(atlas: Atlas) -> None:
    """Refuse unless the file is in the home outside any Git working tree, or Git ignores
    local-repos.json at the atlas root and does not track it."""
    if atlas.in_home:
        parent = atlas.file.parent.resolve()
        for d in (parent, *parent.parents):
            if (d / ".git").exists():
                raise Refused(f"{atlas.file} is inside the Git working tree {d}; the atlas home must "
                              f"not be (ADR 0012). Nothing written.")
        return
    if git(atlas.root, "ls-files", "--error-unmatch", LOCAL_FILE) is not None:
        raise Refused(f"{atlas.file} is tracked by Git. It must never be committed; untrack it first.")
    r = subprocess.run(["git", "-C", str(atlas.root), "check-ignore", "-q", LOCAL_FILE],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise Refused(f"{LOCAL_FILE} is not git-ignored in {atlas.root}. Add it to that repo's .gitignore "
                      "first (ADR 0010); nothing written.")


def write_local(atlas: Atlas, data: dict[str, list[str]]) -> None:
    ensure_ignored(atlas)
    text = render(data)
    atlas.file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=atlas.file.parent, prefix=".local-repos.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, atlas.file)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def same_path(a: str, b: str | Path) -> bool:
    return Path(a).expanduser().resolve() == Path(b).expanduser().resolve()


def owner_of(data: dict[str, list[str]], path: Path) -> list[str]:
    return [k for k, paths in data.items() if any(same_path(p, path) for p in paths)]


# --- modes ------------------------------------------------------------------------------


def one_entity(atlas: Atlas, name: str) -> str:
    if atlas.empty:
        raise Refused("The atlas has no repo entity yet (index/catalog.jsonl holds none); nothing to map.")
    ids = atlas.lookup(name)
    if not ids:
        raise Refused(f"No repo entity named `{name}` in the atlas (looked up as `{normalise_name(name)}`).")
    if len(ids) > 1:
        raise Refused(f"`{name}` is ambiguous: {', '.join(ids)}. Pass the full ID.")
    return ids[0]


def looks_like_path(target: str) -> bool:
    """A path starts with `/`, `~` or `.`; anything else is a path only if it is not an ID and exists."""
    if target.startswith(("/", "~", ".")):
        return True
    return not target.startswith("repo/") and Path(target).is_dir()


def cmd_resolve(atlas: Atlas, data: dict[str, list[str]], target: str) -> int:
    path = Path(target).expanduser()
    if looks_like_path(target):
        if not path.exists():
            raise Refused(f"{path} does not exist.")
        top = git_toplevel(path)
        if not top:
            raise Refused(f"{path} is not inside a Git repository.")
        mapped = owner_of(data, top)
        eid, _, why = atlas.match_clone(top)
        print(f"clone   {top}")
        print(f"mapped  {', '.join(mapped) if mapped else '(no entry in local-repos.json)'}")
        print(f"remote  {eid or '(no entity)'} — {why}")
        if mapped and eid and eid not in mapped:
            print(f"warning: local-repos.json maps this clone to {', '.join(mapped)}, its remote says {eid}. Run check.")
        return 0 if (mapped or eid) else 1
    # An entity ID or name. Look in the file first, so a stale key still resolves.
    if target in data:
        eid = target
    else:
        if atlas.empty:
            raise Refused("The atlas has no repo entity yet, and local-repos.json has no key "
                          f"`{target}`; nothing to resolve.")
        eid = one_entity(atlas, target)
    paths = data.get(eid, [])
    if eid not in atlas.repos:
        print(f"warning: {eid} is not a repo entity in the catalog. Run check.")
    if not paths:
        print(f"{eid}: no local clone recorded. Add one with: add {eid} <path>")
        return 1
    for i, p in enumerate(paths):
        flag = "" if Path(p).is_dir() else "  (missing)"
        print(f"{eid}\t{p}{'  (canonical)' if i == 0 and len(paths) > 1 else ''}{flag}")
    return 0


def cmd_add(atlas: Atlas, data: dict[str, list[str]], name: str, target: str, canonical: bool, write: bool) -> int:
    eid = one_entity(atlas, name)
    path = Path(target).expanduser()
    top = git_toplevel(path)
    if not top:
        raise Refused(f"{path} is not a Git repository.")
    resource = normalise_remote(atlas.repos[eid].get("resource"), atlas.github_hosts)
    if not resource:
        raise Refused(f"{eid} has no usable `resource`; cannot verify the clone.")
    matched = [n for n, r in git_remotes(top) if r == resource]
    if not matched:
        _, _, why = atlas.match_clone(top)
        raise Refused(f"{top} is not a clone of {eid} ({resource}): {why}.")
    others = [k for k in owner_of(data, top) if k != eid]
    if others:
        raise Refused(f"{top} is already mapped to {', '.join(others)}. Remove that entry first.")
    paths = data.get(eid, [])
    if any(same_path(p, top) for p in paths):
        if canonical and not same_path(paths[0], top):
            paths = [str(top)] + [p for p in paths if not same_path(p, top)]
        else:
            print(f"{eid}: {top} already recorded; nothing to do.")
            return 0
    else:
        paths = [str(top), *paths] if canonical else [*paths, str(top)]
    data = {**data, eid: paths}
    print(f"{eid}  (remote `{matched[0]}` matches {resource})")
    print(f"  -> {json.dumps(paths[0] if len(paths) == 1 else paths)}")
    return finish(atlas, data, write)


def cmd_remove(atlas: Atlas, data: dict[str, list[str]], name: str, target: str | None, write: bool) -> int:
    if name in data:
        eid = name
    else:
        ids = [i for i in (atlas.lookup(name) if not atlas.empty else []) if i in data]
        if len(ids) != 1:
            raise Refused(f"No single entry in {LOCAL_FILE} for `{name}`"
                          + (f" (candidates: {', '.join(ids)})" if ids else "") + ".")
        eid = ids[0]
    paths = data[eid]
    if target is None:
        kept: list[str] = []
    else:
        kept = [p for p in paths if not same_path(p, target) and p != target]
        if len(kept) == len(paths):
            raise Refused(f"{target} is not recorded for {eid}: {', '.join(paths)}.")
    data = {k: v for k, v in data.items() if k != eid}
    if kept:
        data[eid] = kept
        print(f"{eid}\n  -> {json.dumps(kept[0] if len(kept) == 1 else kept)}")
    else:
        print(f"{eid}\n  -> entry removed")
    return finish(atlas, data, write)


def find_clones(root: Path, max_depth: int) -> list[Path]:
    """Clone roots under `root`, at most `max_depth` levels down; a clone is not descended into."""
    clones: list[Path] = []

    def walk(directory: Path, depth: int) -> None:
        if (directory / ".git").exists():
            clones.append(directory.resolve())
            return
        if depth >= max_depth:
            return
        try:
            children = sorted(directory.iterdir())
        except OSError:
            return
        for child in children:
            if child.name in SKIP_DIRS or child.is_symlink() or not child.is_dir():
                continue
            walk(child, depth + 1)

    walk(root, 0)
    return clones


def cmd_scan(atlas: Atlas, data: dict[str, list[str]], root: str, max_depth: int,
             only: list[str], skip: list[str], write: bool) -> int:
    base = Path(root).expanduser().resolve()
    if not base.is_dir():
        raise Refused(f"{base} is not a directory.")
    clones = find_clones(base, max_depth)
    print(f"Scanned {base} (depth {max_depth}): {len(clones)} clone(s).")
    if atlas.empty:
        print("The atlas has no repo entity yet (index/catalog.jsonl holds none): nothing can be matched.")
    new, extra, known, unmatched = [], [], 0, []
    proposed = {k: list(v) for k, v in data.items()}
    for top in clones:
        mapped = owner_of(data, top)
        eid, _, why = atlas.match_clone(top)
        if mapped:
            if eid and eid not in mapped:
                unmatched.append((top, f"mapped to {', '.join(mapped)} but {why}; run check"))
            else:
                known += 1
            continue
        if not eid:
            unmatched.append((top, why))
            continue
        if (only and eid not in only) or eid in skip:
            continue
        (extra if proposed.get(eid) else new).append((eid, top))
        proposed.setdefault(eid, []).append(str(top))
    print(f"Already recorded: {known}.")
    for title, rows in (("New entries", new), ("Extra checkouts of a recorded entity", extra)):
        if rows:
            print(f"\n{title} ({len(rows)}):")
            for eid, top in rows:
                print(f"  {eid}\t{top}")
    if unmatched:
        print(f"\nNot added ({len(unmatched)}):")
        for top, why in unmatched:
            print(f"  {top}\t{why}")
    if not (new or extra):
        print("\nNothing to propose.")
        return 0
    return finish(atlas, proposed, write)


def cmd_check(atlas: Atlas, data: dict[str, list[str]]) -> int:
    if not data:
        print(f"{atlas.file} is missing or empty: nothing to check.")
        return 0
    if atlas.empty:
        print("The atlas has no repo entity yet: entity and remote checks skipped, paths only.")
    problems = 0
    for eid in sorted(data):
        entity_ok = eid in atlas.repos
        issues: list[str] = []
        fixes: list[str] = []
        new_id = None
        if not atlas.empty and not entity_ok:
            hits = [h for h in atlas.names.get(normalise_name(eid), []) if h in atlas.repos and h != eid]
            if len(hits) == 1:
                new_id = hits[0]
                issues.append(f"entity gone; `{eid}` is now an alias of {new_id}")
            elif hits:
                issues.append(f"entity gone; alias of several: {', '.join(hits)}")
            elif eid in atlas.all_ids:
                issues.append("not a repo entity")
            else:
                issues.append("no such entity (and no alias leads anywhere)")
        resource = normalise_remote(atlas.repos.get(new_id or eid, {}).get("resource"), atlas.github_hosts)
        for p in data[eid]:
            path = Path(p).expanduser()
            if not path.exists():
                issues.append(f"{p}: path no longer exists")
                fixes.append(f"remove {eid} {p}")
                continue
            top = git_toplevel(path)
            if top is None or top != path.resolve():
                issues.append(f"{p}: no longer a Git repository root")
                fixes.append(f"remove {eid} {p}")
                continue
            if resource and not any(r == resource for _, r in git_remotes(top)):
                actual, _, why = atlas.match_clone(top)
                issues.append(f"{p}: remote no longer matches {resource} ({why})")
                fixes.append(f"remove {eid} {p}" + (f"; then add {actual} {p}" if actual else ""))
                continue
            if new_id:
                fixes.append(f"add {new_id} {p}")
        if new_id:
            fixes.append(f"remove {eid}")
        if issues:
            problems += 1
            print(f"{eid}")
            for i in issues:
                print(f"  - {i}")
            for f in fixes:
                print(f"  fix: {f}")
        else:
            print(f"{eid}  OK")
    print(f"\n{len(data)} entr{'y' if len(data) == 1 else 'ies'}, {problems} with problems.")
    return 1 if problems else 0


def finish(atlas: Atlas, data: dict[str, list[str]], write: bool) -> int:
    if not write:
        ensure_ignored(atlas)  # say now, not after the user has confirmed
        print(f"\nDry run: {atlas.file} not written. Re-run with --write to apply.")
        return 0
    write_local(atlas, data)
    print(f"\nWrote {atlas.file}.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--atlas", help="the key of an atlas installed in the atlas home, or an atlas root "
                        "(the folder holding atlas.json); default: $OKF_ATLAS_ROOT, the current directory or "
                        "a parent, a linked repo of the nearest context.json, then the only installed atlas")
    sub = parser.add_subparsers(dest="mode", required=True)
    p = sub.add_parser("resolve", help="entity ID/name -> path(s), or path -> entity ID")
    p.add_argument("target")
    p = sub.add_parser("add", help="record a clone of an entity")
    p.add_argument("entity")
    p.add_argument("path")
    p.add_argument("--canonical", action="store_true", help="put this checkout first")
    p.add_argument("--write", action="store_true")
    p = sub.add_parser("remove", help="drop an entry, or one path of it")
    p.add_argument("entity")
    p.add_argument("path", nargs="?")
    p.add_argument("--write", action="store_true")
    p = sub.add_parser("scan", help="find clones under a folder and propose entries")
    p.add_argument("dir")
    p.add_argument("--max-depth", type=int, default=DEFAULT_DEPTH)
    p.add_argument("--only", action="append", default=[], metavar="ID")
    p.add_argument("--skip", action="append", default=[], metavar="ID")
    p.add_argument("--write", action="store_true")
    sub.add_parser("check", help="report stale entries")
    args = parser.parse_args(argv)

    try:
        root, home, how = locate(args.atlas, Path.cwd().resolve())
        atlas = Atlas(root, home)
        print(f"atlas: {home or root} ({how}); {len(atlas.repos)} repo entit{'y' if len(atlas.repos) == 1 else 'ies'}")
        print(f"map:   {atlas.file}")
        if (atlas.in_home and atlas.legacy_file and atlas.legacy_file.is_file()
                and not pointer_target(atlas.legacy_file)):
            print(f"warning: {atlas.legacy_file} is still at the atlas root and is not read; "
                  "`atlas home install` offers to move it into the home.")
        data = read_local(atlas)
        if args.mode in ("resolve", "check") and atlas.file.exists():
            try:
                ensure_ignored(atlas)
            except Refused as exc:
                print(f"warning: {exc}")
        if args.mode == "resolve":
            return cmd_resolve(atlas, data, args.target)
        if args.mode == "add":
            return cmd_add(atlas, data, args.entity, args.path, args.canonical, args.write)
        if args.mode == "remove":
            return cmd_remove(atlas, data, args.entity, args.path, args.write)
        if args.mode == "scan":
            return cmd_scan(atlas, data, args.dir, args.max_depth, args.only, args.skip, args.write)
        return cmd_check(atlas, data)
    except Refused as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
