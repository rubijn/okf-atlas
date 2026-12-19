"""Location, sources and installed versions of the atlas home (ADR 0012).

Every function takes the home folder and the current time as arguments, so the tests run on
a temporary home and a fixed clock. Nothing here reads a credential: an `s3://` source goes
through the AWS CLI and a named profile, an `https://` source is read without any.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Optional

from okf_atlas import __version__ as ENGINE_VERSION
from okf_atlas.ci.lib import zones

ENV = "OKF_ATLAS_HOME"
DEFAULT = Path("~/.config/okf-atlas")
FORMAT = "okf-atlas-export"
FORMAT_MAJOR = 2
CHANNELS = ("private", "public")
KEEP_VERSIONS = 3
STALE_AFTER = timedelta(days=7)
INSTALLED = "installed.json"
LOCAL_REPOS = "local-repos.json"
POINTER_KEY = "$moved_to"      # the one-line pointer left at an atlas root (ADR 0012 §5)
RESERVED = {"okf", "versions", "current", "links"}
LINKS = "links"                # <home>/links/<name>/: installed link layers

_KEY = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")          # the `name` rule of atlas.json
_VERSION = re.compile(r"^([0-9]{4})\.([0-9]{2})\.([0-9]{2})\.([1-9][0-9]*)$")
# Path parts that mark a folder a sync client owns (ADR 0012 §1).
_SYNCED = ("mobile documents", "icloud drive", "cloudstorage", "dropbox", "onedrive",
           "google drive", "googledrive", "box sync")


class HomeError(Exception):
    """A refusal or a failed check; the message says why. Nothing was changed."""


class NotFound(HomeError):
    """The source has no such file."""


# --- location -----------------------------------------------------------------------------


def home_dir() -> Path:
    """`$OKF_ATLAS_HOME`, else `~/.config/okf-atlas`, absolute."""
    raw = os.environ.get(ENV) or str(DEFAULT)
    return Path(raw).expanduser().absolute()


def display(path: Path) -> str:
    """`path` with the user's home folder written `~`, as the agent files quote it."""
    try:
        return "~/" + Path(path).relative_to(Path.home()).as_posix()
    except ValueError:
        return Path(path).as_posix()


def _git_tree(path: Path) -> Optional[Path]:
    for d in (path, *path.parents):
        if (d / ".git").exists():
            return d
    return None


def check_location(home: Path) -> None:
    """Refuse a home inside a Git working tree or a folder a sync client owns."""
    resolved = home.resolve()
    tree = _git_tree(resolved)
    if tree is not None:
        raise HomeError(f"{home} is inside the Git working tree {tree}: the home holds private "
                        f"exports and must never be committed. Set ${ENV} to another folder.")
    lowered = [p.casefold() for p in resolved.parts]
    for part in lowered:
        if any(part == m or part.startswith(m) for m in _SYNCED):
            raise HomeError(f"{home} is inside a synced folder ({part}): the home holds private "
                            f"exports and must stay on this machine. Set ${ENV} to another folder.")


def ensure_home(home: Path) -> None:
    check_location(home)
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(home, 0o700)


def check_key(key: object) -> str:
    if not isinstance(key, str) or not _KEY.match(key) or key in RESERVED:
        raise HomeError(f"atlas key {key!r}: expected lowercase letters, digits and hyphens")
    return key


def version_key(version: str) -> tuple:
    m = _VERSION.match(version or "")
    if not m:
        raise HomeError(f"version {version!r}: expected YYYY.MM.DD.N")
    return tuple(int(g) for g in m.groups())


def now_utc() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def stamp(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_stamp(text: str) -> Optional[datetime]:
    try:
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


# --- small file helpers -------------------------------------------------------------------


def write_atomic(path: Path, data: bytes, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def json_bytes(obj) -> bytes:
    return (json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def make_writable(tree: Path) -> None:
    if not tree.exists() or tree.is_symlink():
        return
    os.chmod(tree, 0o700)
    for dirpath, dirnames, filenames in os.walk(tree):
        for d in dirnames:
            os.chmod(os.path.join(dirpath, d), 0o700)
        for f in filenames:
            p = os.path.join(dirpath, f)
            if not os.path.islink(p):
                os.chmod(p, 0o600)


def make_readonly(tree: Path) -> None:
    for dirpath, dirnames, filenames in os.walk(tree, topdown=False):
        for f in filenames:
            os.chmod(os.path.join(dirpath, f), 0o444)
        for d in dirnames:
            os.chmod(os.path.join(dirpath, d), 0o555)
    os.chmod(tree, 0o555)


def remove_tree(tree: Path) -> None:
    if tree.is_symlink() or tree.is_file():
        tree.unlink()
    elif tree.exists():
        make_writable(tree)
        shutil.rmtree(tree)


# --- sources ------------------------------------------------------------------------------


@dataclass
class Source:
    """Where the exports of one channel of an atlas are read from (ADR 0012 §3).

    `base` is the channel folder (the one holding `latest.json` and `<version>/`), as
    `file:///…/exports/private`, `s3://bucket/prefix/private` or `https://host/…/private`.
    """
    scheme: str
    base: str
    channel: str
    profile: Optional[str] = None

    @property
    def url(self) -> str:
        return self.base

    def read(self, rel: str) -> bytes:
        rel = rel.lstrip("/")
        if self.scheme == "file":
            path = Path(urllib.parse.unquote(urllib.parse.urlparse(self.base).path)) / rel
            if not path.is_file():
                raise NotFound(f"{path}: not found")
            return path.read_bytes()
        if self.scheme == "s3":
            return _read_s3(f"{self.base}/{rel}", self.profile)
        return _read_https(f"{self.base}/{rel}")


def _read_s3(url: str, profile: Optional[str]) -> bytes:
    # The AWS CLI reads its own credentials (a named profile or the environment); the engine
    # stays on the standard library and never sees them.
    cmd = ["aws", "s3", "cp", url, "-", "--only-show-errors"]
    if profile:
        cmd += ["--profile", profile]
    try:
        r = subprocess.run(cmd, capture_output=True)
    except OSError as e:
        raise HomeError(f"the AWS CLI is needed for an s3:// source ({e.strerror})") from None
    if r.returncode != 0:
        err = r.stderr.decode("utf-8", "replace").strip().splitlines()
        msg = err[-1] if err else f"exit {r.returncode}"
        if "404" in msg or "Not Found" in msg or "does not exist" in msg:
            raise NotFound(f"{url}: not found")
        raise HomeError(f"{url}: {msg}")
    return r.stdout


def _read_https(url: str) -> bytes:
    try:
        with urllib.request.urlopen(url, timeout=60) as resp:   # noqa: S310 (https only)
            return resp.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise NotFound(f"{url}: not found") from None
        raise HomeError(f"{url}: HTTP {e.code}") from None
    except urllib.error.URLError as e:
        raise HomeError(f"{url}: {e.reason}") from None


def parse_source(text: str, channel: Optional[str] = None, profile: Optional[str] = None) -> Source:
    """A source from the command line or from `installed.json`.

    A source names the folder `atlas exports` wrote (it holds `private/` and `public/`), or one
    channel folder of it. `--channel` picks the channel in the first case (default `private`)
    and must agree with the folder in the second.
    """
    if channel is not None and channel not in CHANNELS:
        raise HomeError(f"--channel {channel!r}: one of {', '.join(CHANNELS)}")
    scheme, base = parse_location(text, profile, must_be_dir=True)
    last = base.rstrip("/").rsplit("/", 1)[-1]
    if last in CHANNELS:
        if channel and channel != last:
            raise HomeError(f"--channel {channel} but the source is the {last} folder")
        return Source(scheme, base.rstrip("/"), last, profile)
    channel = channel or "private"
    return Source(scheme, f"{base.rstrip('/')}/{channel}", channel, profile)


def parse_location(text: str, profile: Optional[str] = None, must_be_dir: bool = False) -> tuple:
    """(scheme, normalised URL) of a path, `file://`, `s3://` or `https://` location."""
    parsed = urllib.parse.urlparse(text)
    scheme = parsed.scheme.lower()
    if scheme in ("", "file") or (len(scheme) == 1 and os.name == "nt"):
        raw = urllib.parse.unquote(parsed.path) if scheme == "file" else text
        if scheme == "file" and parsed.netloc not in ("", "localhost"):
            raise HomeError(f"{text}: a file:// source names a local folder (file:///path)")
        path = Path(raw).expanduser().absolute()
        if must_be_dir and not path.is_dir():
            raise HomeError(f"{path}: not a folder (run `atlas exports` in the atlas first)")
        if not must_be_dir and not path.exists():
            raise HomeError(f"{path}: not found")
        scheme, base = "file", path.as_uri()
    elif scheme == "s3":
        if not parsed.netloc:
            raise HomeError(f"{text}: expected s3://<bucket>[/<prefix>]")
        base = f"s3://{parsed.netloc}{parsed.path}".rstrip("/")
    elif scheme == "https":
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise HomeError("an https:// source carries no credential, query or fragment")
        base = f"https://{parsed.netloc}{parsed.path}".rstrip("/")
    else:
        raise HomeError(f"{text}: unsupported source; use file://, s3:// or https://")
    if profile and scheme != "s3":
        raise HomeError("--profile applies to an s3:// source only")
    return scheme, base


# --- verification and extraction ----------------------------------------------------------


def _major(fv: object) -> Optional[int]:
    if isinstance(fv, str) and re.match(r"^[0-9]+\.[0-9]+$", fv):
        return int(fv.split(".")[0])
    return None


def check_descriptor(desc: object, channel: str, version: Optional[str]) -> dict:
    """The checks of export-format.md §1 on a descriptor (`export.json` or `latest.json`)."""
    if not isinstance(desc, dict):
        raise HomeError("descriptor: not a JSON object")
    if desc.get("format") != FORMAT:
        raise HomeError(f"descriptor: format {desc.get('format')!r}, expected {FORMAT!r}")
    if _major(desc.get("format_version")) != FORMAT_MAJOR:
        raise HomeError(f"descriptor: format_version {desc.get('format_version')!r}; this engine "
                        f"reads MAJOR {FORMAT_MAJOR} only")
    if desc.get("export") != channel:
        raise HomeError(f"descriptor: export {desc.get('export')!r}, expected {channel!r}")
    check_key(desc.get("atlas"))
    version_key(desc.get("version", ""))
    if version and desc["version"] != version:
        raise HomeError(f"descriptor: version {desc['version']!r}, expected {version!r}")
    archive = desc.get("archive")
    if (not isinstance(archive, str) or archive.startswith("/") or ".." in archive.split("/")
            or not archive.startswith(desc["version"] + "/")):
        raise HomeError(f"descriptor: archive {archive!r} is not inside its version")
    if not isinstance(desc.get("archive_sha256"), str) or not re.match(r"^[0-9a-f]{64}$",
                                                                       desc["archive_sha256"]):
        raise HomeError("descriptor: archive_sha256 is not 64 hex digits")
    if "zone" in desc:
        try:
            zones.parse("descriptor: zone", desc["zone"])
        except zones.ZoneError as e:
            raise HomeError(str(e)) from None
    return desc


def fetch_descriptor(source: Source, version: Optional[str]) -> dict:
    rel = f"{version}/export.json" if version else "latest.json"
    if version:
        version_key(version)
    try:
        raw = source.read(rel)
    except NotFound:
        raise HomeError(f"{source.url}/{rel}: not found"
                        + (" (version not available)" if version else
                           " (run `atlas exports` in the atlas, or check the source)")) from None
    try:
        desc = json.loads(raw)
    except ValueError:
        raise HomeError(f"{source.url}/{rel}: not JSON") from None
    return check_descriptor(desc, source.channel, version)


def fetch_archive(source: Source, desc: dict) -> bytes:
    try:
        data = source.read(desc["archive"])
    except NotFound:
        raise HomeError(f"{source.url}/{desc['archive']}: not found (version not available)") from None
    digest = hashlib.sha256(data).hexdigest()
    if digest != desc["archive_sha256"]:
        raise HomeError(f"{desc['archive']}: sha256 {digest} differs from the descriptor's "
                        f"{desc['archive_sha256']}; nothing installed")
    if isinstance(desc.get("archive_size"), int) and desc["archive_size"] != len(data):
        raise HomeError(f"{desc['archive']}: {len(data)} bytes, the descriptor says "
                        f"{desc['archive_size']}")
    return data


def extract(archive: bytes, dest: Path) -> None:
    """Extract members into `dest`, refusing absolute paths, `..`, links and non-regular files."""
    dest.mkdir(parents=True, mode=0o700)
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        for m in tar.getmembers():
            name = m.name
            parts = Path(name).parts
            if name.startswith("/") or ".." in parts or not parts:
                raise HomeError(f"archive member {name!r}: unsafe path")
            if m.isdir():
                continue
            if not m.isreg():
                raise HomeError(f"archive member {name!r}: not a regular file")
            target = dest.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            fh = tar.extractfile(m)
            target.write_bytes(fh.read() if fh else b"")


def check_manifest(tree: Path, desc: dict) -> dict:
    try:
        man = json.loads((tree / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise HomeError("archive: no readable manifest.json") from None
    if man.get("format") != FORMAT or _major(man.get("format_version")) != FORMAT_MAJOR:
        raise HomeError(f"manifest: format {man.get('format')!r} {man.get('format_version')!r}")
    for key in ("atlas", "export", "version", "zone"):
        if man.get(key) != desc.get(key):
            raise HomeError(f"manifest: {key} {man.get(key)!r}, descriptor says {desc[key]!r}")
    return man


# --- installed atlases --------------------------------------------------------------------


@dataclass
class Installed:
    key: str
    folder: Path
    info: dict

    @property
    def current(self) -> Path:
        return self.folder / "current"

    @property
    def channel(self) -> str:
        return self.info.get("channel", "private")

    @property
    def version(self) -> str:
        return self.info.get("version", "")

    @property
    def local_repos(self) -> Path:
        return self.folder / LOCAL_REPOS

    @property
    def zone(self) -> Optional[zones.Zone]:
        """The zone the export declared, recorded at install; None when it declared none."""
        try:
            return zones.parse("zone", self.info["zone"]) if self.info.get("zone") else None
        except zones.ZoneError:
            return None

    def checked_at(self) -> Optional[datetime]:
        return parse_stamp(self.info.get("checked_at") or self.info.get("installed_at", ""))

    def is_stale(self, now: datetime) -> bool:
        t = self.checked_at()
        return t is None or now - t > STALE_AFTER

    def age_days(self, now: datetime) -> Optional[int]:
        t = self.checked_at()
        return None if t is None else max(0, (now - t).days)


UNDECLARED = zones.Zone("undeclared", 10 ** 9, "undeclared")   # flows nowhere else


def effective_zone(inst: "Installed", insts: list) -> tuple:
    """(zone, declared). An atlas that declares no zone is treated as the most restricted zone
    declared by the installed atlases, or, when none declares one, as a zone nothing leaves."""
    if inst.zone is not None:
        return inst.zone, True
    return zones.most_restricted(i.zone for i in insts) or UNDECLARED, False


def installed(home: Path) -> list:
    """The atlases installed in `home`, sorted by key (folders holding `installed.json`)."""
    out = []
    if not home.is_dir():
        return out
    for d in sorted(home.iterdir()):
        f = d / INSTALLED
        if d.name == LINKS:
            continue
        if d.is_dir() and not d.is_symlink() and f.is_file():
            try:
                info = json.loads(f.read_text(encoding="utf-8"))
            except ValueError:
                continue
            if isinstance(info, dict):
                out.append(Installed(d.name, d, info))
    return out


def find_installed(home: Path, key: str) -> Installed:
    for inst in installed(home):
        if inst.key == key:
            return inst
    keys = ", ".join(i.key for i in installed(home)) or "none"
    raise HomeError(f"atlas {key!r} is not installed in {home} (installed: {keys})")


def _sorted_versions(versions_dir: Path) -> list:
    out = []
    for d in versions_dir.iterdir() if versions_dir.is_dir() else []:
        try:
            out.append((version_key(d.name), d))
        except HomeError:
            continue
    return [d for _, d in sorted(out)]


def prune_versions(folder: Path, keep: int = KEEP_VERSIONS) -> list:
    """Remove all but the newest `keep` versions, never the current one. Returns their names."""
    try:
        current = (folder / "current").resolve().name
    except OSError:
        current = None
    versions = _sorted_versions(folder / "versions")
    removed = []
    for d in versions[:-keep] if len(versions) > keep else []:
        if d.name != current:
            remove_tree(d)
            removed.append(d.name)
    for leftover in (folder / "versions").glob(".incoming-*"):
        remove_tree(leftover)
    return removed


def install_version(home: Path, source: Source, version: Optional[str], now: datetime,
                    log: Callable[[str], None] = print) -> Installed:
    """Fetch, verify and install one export version; switch `current` to it atomically."""
    ensure_home(home)
    desc = fetch_descriptor(source, version)
    key = desc["atlas"]
    folder = home / key
    versions = folder / "versions"
    versions.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(folder, 0o700)
    target = versions / desc["version"]
    marker = target / ".export.json"
    reuse = False
    if target.is_dir() and marker.is_file():
        try:
            reuse = json.loads(marker.read_text(encoding="utf-8")).get("archive_sha256") \
                == desc["archive_sha256"]
        except ValueError:
            reuse = False
    if not reuse:
        archive = fetch_archive(source, desc)
        incoming = Path(tempfile.mkdtemp(dir=versions, prefix=".incoming-"))
        try:
            tree = incoming / "tree"
            extract(archive, tree)
            check_manifest(tree, desc)
            (tree / ".export.json").write_bytes(json_bytes(desc))
            if target.exists():
                aside = versions / f".old-{desc['version']}"
                remove_tree(aside)
                make_writable(target)
                os.replace(target, aside)
                os.replace(tree, target)
                remove_tree(aside)
            else:
                os.replace(tree, target)
            make_readonly(target)
        finally:
            remove_tree(incoming)
        log(f"{key}: {source.channel} export {desc['version']} verified (sha256 "
            f"{desc['archive_sha256'][:12]}…) and extracted")
    else:
        log(f"{key}: {source.channel} export {desc['version']} already extracted")
    link = folder / ".current.tmp"
    if link.is_symlink() or link.exists():
        link.unlink()
    os.symlink(f"versions/{desc['version']}", link)
    os.replace(link, folder / "current")
    previous = {}
    if (folder / INSTALLED).is_file():
        try:
            previous = json.loads((folder / INSTALLED).read_text(encoding="utf-8"))
        except ValueError:
            previous = {}
    info = {
        "archive_sha256": desc["archive_sha256"],
        "atlas": key,
        "channel": source.channel,
        "checked_at": stamp(now),
        "engine_version": ENGINE_VERSION,
        "format_version": desc["format_version"],
        "installed_at": stamp(now),
        "source": source.url,
        "version": desc["version"],
    }
    if source.profile:
        info["profile"] = source.profile
    if desc.get("zone"):
        info["zone"] = desc["zone"]
    if previous.get("migrated_from"):
        info["migrated_from"] = previous["migrated_from"]
    write_atomic(folder / INSTALLED, json_bytes(info))
    removed = prune_versions(folder)
    if removed:
        log(f"{key}: removed old versions {', '.join(removed)} (keeps {KEEP_VERSIONS})")
    return Installed(key, folder, info)


def touch_checked(inst: Installed, now: datetime) -> None:
    info = dict(inst.info, checked_at=stamp(now))
    write_atomic(inst.folder / INSTALLED, json_bytes(info))
    inst.info = info


def source_of(inst: Installed) -> Source:
    src = inst.info.get("source")
    if not isinstance(src, str):
        raise HomeError(f"{inst.folder / INSTALLED}: no source recorded; install it again")
    return parse_source(src, inst.channel, inst.info.get("profile"))


# --- local-repos.json ---------------------------------------------------------------------


def read_local_repos(path: Path) -> dict:
    """`{id: [paths]}`; a missing file is empty. Refuses a file that is not the ADR 0010 map."""
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        raise HomeError(f"{path}: not valid JSON; fix it by hand first") from None
    if not isinstance(data, dict):
        raise HomeError(f"{path}: must hold a JSON object")
    out = {}
    for k, v in data.items():
        if k == POINTER_KEY:
            continue
        if isinstance(v, str):
            out[k] = [v]
        elif isinstance(v, list) and all(isinstance(p, str) for p in v):
            out[k] = list(v)
        else:
            raise HomeError(f"{path}: `{k}` must be a path or a list of paths")
    return out


def render_local_repos(data: dict) -> bytes:
    clean = {k: (v[0] if len(v) == 1 else v) for k, v in sorted(data.items()) if v}
    return json_bytes(clean)


def pointer_target(root_file: Path) -> Optional[str]:
    """The home path a root `local-repos.json` points to, when it is the migration pointer."""
    try:
        data = json.loads(root_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if isinstance(data, dict) and set(data) == {POINTER_KEY} and isinstance(data[POINTER_KEY], str):
        return data[POINTER_KEY]
    return None


def pointer_bytes(target: Path) -> bytes:
    return (json.dumps({POINTER_KEY: str(target)}, ensure_ascii=False) + "\n").encode("utf-8")
