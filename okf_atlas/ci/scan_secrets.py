#!/usr/bin/env python3
"""Scan files for secrets, Vault links, local paths and personal e-mails.

ADR 0005 rules 7, 8 and 9 (and ADR 0010 for local paths). These things are
forbidden everywhere: in the source, in the private export and in the public
export. 12-digit numbers and IP addresses are NOT checked here: they are
allowed in the private source and are policed on the public export only, by
`ci/value_guard.py`.

Usage:
    atlas scan [PATH ...]
    atlas scan --list-rules

Without PATH, scans the committed source that matters: atlas/, schemas/,
index/, collect/, ci/, .ai/ and the root *.md files. In that default scope,
files that git ignores (local work files, `*.local.*` outputs) are left out:
they are never committed. Export directories (exports/) are scanned only when
passed explicitly. A PATH given on the command line is scanned in full,
git-ignored files included.

Output: one line per finding, `path:line: rule-id: message [1234…]`. The
matched value is always redacted (first 4 characters at most): the scanner
never prints a secret. Exit status: 0 clean, 1 findings, 2 usage/config error.

False positives:
  * inline marker on the same line:  scan:allow <rule-id>[, <rule-id>]
  * ci/scan-allowlist.txt: `path-glob:rule-id  # mandatory reason`

Python standard library only (ADR 0009).
"""
from __future__ import annotations

import argparse
import fnmatch
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Callable, Iterable, Iterator, NamedTuple, Optional
from okf_atlas.ci.lib import root as atlas_root  # noqa: E402

# The atlas root, found by main() (ADR 0001, decision 6). Paths are reported
# relative to it; None when the scanned paths are outside any atlas.
ROOT: Optional[Path] = None
ALLOWLIST = Path("ci") / "scan-allowlist.txt"  # relative to the atlas root
DEFAULT_DIRS = ["atlas", "schemas", "index", "collect", "ci", ".ai"]

# Directories skipped when discovered during a walk. A directory passed
# explicitly on the command line is always scanned.
SKIP_DIRS = {".git", "tmp", "exports", "node_modules", "__pycache__", ".venv"}

# File names that must never be committed. Reported by name, never read.
FORBIDDEN_NAMES = [
    ".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "*.jks", "*.keystore",
    "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519",
]
FORBIDDEN_OK = {".env.example", ".env.sample", ".env.template"}  # ADR 0010 precedent


class Rule(NamedTuple):
    id: str
    description: str


class Hit(NamedTuple):
    rule: str
    value: str  # raw matched value; only ever printed redacted


def redact(value: str) -> str:
    """At most the first 4 characters, then an ellipsis."""
    return value[:4] + "…"


# ---------------------------------------------------------------------------
# Value heuristics

_PLACEHOLDER = re.compile(
    r"^(?:<.*>?|\$.*|\{\{.*|%.*|\*+|x{3,}.*|\.\.\.|\[?redacted.*|change-?me.*|"
    r"example.*|placeholder.*|your[-_].*|none|null|true|false|todo|tbd|"
    r"secret|password|token|string|dummy.*|fake.*|sample.*|test.*)$",
    re.IGNORECASE,
)


def is_placeholder(value: str) -> bool:
    v = value.strip("'\"` ")
    if _PLACEHOLDER.match(v):
        return True
    return bool(re.search(r"x{4,}|\*{4,}|<[^>]*>|\.\.\.", v, re.IGNORECASE))


def looks_secret(value: str, min_len: int = 8) -> bool:
    """Non-placeholder value that is plausibly a real secret.

    Needs a letter and a digit, or (for long values) mixed case. A plain word
    such as a secret *name* does not qualify."""
    v = value.strip("'\"` ")
    if len(v) < min_len or is_placeholder(v):
        return False
    has_l = any(c.isalpha() for c in v)
    has_d = any(c.isdigit() for c in v)
    if has_l and has_d:
        return True
    return len(v) >= 16 and any(c.islower() for c in v) and any(c.isupper() for c in v)


# ---------------------------------------------------------------------------
# Rules. Each detector takes a line and yields Hits.

_RULES: list[tuple[Rule, Callable[[str], Iterator[Hit]]]] = []


def rule(rid: str, description: str):
    def deco(fn):
        _RULES.append((Rule(rid, description), fn))
        return fn
    return deco


# Fragments keep this source free of literal secret-shaped text.
_PK = r"-{5}BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-{5}"


@rule("private-key", "private key block (PEM, OpenSSH, PGP)")
def _private_key(line):
    for m in re.finditer(_PK, line):
        yield Hit("private-key", m.group(0))


_TOKEN_SHAPES = [
    ("aws-access-key", "AWS access key id",
     r"\b(?:AKIA|ASIA|AGPA|AIDA|AROA|ANPA|ANVA|AIPA)[A-Z0-9]{16}\b"),
    ("gitlab-token", "GitLab personal/project/runner/deploy/CI token",
     r"\bgl(?:pat|ptt|rt|dt|oas|imt|agent|cbt|ft|soat|wt)-[A-Za-z0-9_-]{20,}"),
    ("github-token", "GitHub token",
     r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,})"),
    ("slack-token", "Slack token or incoming-webhook URL",
     r"\bxox[abposr]-[A-Za-z0-9-]{10,}|hooks\.slack\.com/services/[A-Z0-9]+/[A-Z0-9]+/[A-Za-z0-9]+"),
    ("jwt", "JSON Web Token",
     r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
]


def _make_token_rule(rid, desc, pattern):
    rx = re.compile(pattern)

    @rule(rid, desc)
    def _detect(line):
        for m in rx.finditer(line):
            if m.group(0).endswith("EXAMPLE"):  # documentation values
                continue
            yield Hit(rid, m.group(0))
    return _detect


for _rid, _desc, _pat in _TOKEN_SHAPES:
    _make_token_rule(_rid, _desc, _pat)

_ASSIGN = re.compile(
    r"(?P<key>[\w.-]*(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|"
    r"private[_-]?key)[\w.-]*)[\"']?\s*(?::=|:|=)\s*[\"']?(?P<val>[^\s\"',;)}\]]+)",
    re.IGNORECASE,
)
# Keys that hold names, references or locations rather than values.
_REF_KEY = re.compile(
    r"(?:^|[_.-])(?:refs?|names?|ids?|paths?|arns?|urls?|files?|types?|fields?|env|vars?|"
    r"manager|service|store)$",
    re.IGNORECASE,
)


@rule("secret-assignment", "password/secret/token/api key assigned a non-placeholder value")
def _assignment(line):
    for m in _ASSIGN.finditer(line):
        if m.start() > 0 and line[m.start() - 1] in "?&":
            continue  # query parameter: handled by share-key-url
        if _REF_KEY.search(m.group("key")):
            continue
        val = m.group("val")
        if val[:1] in "[{<$%(@" or "(" in val or "://" in val:
            continue
        if looks_secret(val):
            yield Hit("secret-assignment", val)


# A Vault link is a URL (scheme://) to a Vault server, or a vault CLI command
# or address. A bare path with no scheme and no host (`secret/example/app/db`)
# is the name of a secret: ADR 0005 (amendment of 2026-11-14) allows it in
# `secret_refs`, so no pattern below matches it.
_VAULT_HOST = re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s/\"')>]*vault[^\s/\"')>]*", re.IGNORECASE)
_VAULT_PATH = re.compile(
    r"\b[a-z][a-z0-9+.-]*://[^\s\"')>]*?(?:/ui/vault/|/v1/(?:secret|kv)/)",
    re.IGNORECASE,
)
_VAULT_HCP = re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s/\"')>]*\.hashicorp\.cloud", re.IGNORECASE)
_VAULT_PUBLIC = ("vaultproject.io", "hashicorp.com")
_VAULT_CLI = re.compile(r"\bvault\s+kv\s+(?:get|put|patch|list|delete|metadata|read|write)\b|"
                        r"\bVAULT_ADDR\s*=\s*\S+|\bvault://\S+")


@rule("vault-link", "HashiCorp Vault link (URL to the host, UI or API path of a Vault server, "
                    "vault kv command, VAULT_ADDR); a bare path used as a secret name is not one")
def _vault(line):
    seen = set()
    for rx in (_VAULT_HOST, _VAULT_PATH, _VAULT_HCP, _VAULT_CLI):
        for m in rx.finditer(line):
            host = re.sub(r"^[a-z][a-z0-9+.-]*://", "", m.group(0)).split("/")[0].split(":")[0].lower()
            if rx is _VAULT_HOST and host.endswith(_VAULT_PUBLIC):
                continue  # the vendor's public sites, not a Vault server
            if m.start() not in seen:
                seen.add(m.start())
                yield Hit("vault-link", m.group(0))


_URL = re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s<>\"'`)\]]+", re.IGNORECASE)
# Query parameters that carry an access grant. A parameter named like these
# with a non-placeholder value of 8+ characters is a share key.
_SHARE_PARAMS = {
    "key", "token", "access_token", "auth_token", "id_token", "refresh_token",
    "private_token", "api_key", "apikey", "sig", "signature", "sharekey",
    "share_key", "sharing_key", "authkey", "rtoken", "secret", "sas_token",
    "x-amz-signature", "x-amz-security-token", "x-amz-credential",
    "awsaccesskeyid",
}
_SHARE_PATH = re.compile(
    r"/(?:share|shared|sharing)/([A-Za-z0-9_-]{16,})|"
    r"(?:box\.com/s/|dropbox\.com/(?:s|scl/fi)/)([A-Za-z0-9_-]{10,})",
    re.IGNORECASE,
)
_QUERY_PARAM = re.compile(r"[?&;]([^=&#\s]+)=([^&#\s]*)")


@rule("share-key-url", "URL that grants access: ?key=/?token=/?sig=/X-Amz-Signature, usp=sharing, /share/<opaque id>")
def _share(line):
    for um in _URL.finditer(line):
        url = um.group(0)
        for pm in _QUERY_PARAM.finditer(url):
            name, val = pm.group(1).lower(), pm.group(2)
            if name in _SHARE_PARAMS and looks_secret(val):
                yield Hit("share-key-url", val)
            elif name == "usp" and val.lower() == "sharing":
                yield Hit("share-key-url", url)  # Google "anyone with the link"
        for sm in _SHARE_PATH.finditer(url):
            ident = sm.group(1) or sm.group(2)
            if looks_secret(ident, 10):
                yield Hit("share-key-url", ident)


_URL_CRED = re.compile(r"\b[a-z][a-z0-9+.-]*://[^/\s:@<>\"']+:(?P<pw>[^/\s@<>\"']+)@", re.IGNORECASE)


@rule("url-credentials", "user:password embedded in a URL")
def _url_cred(line):
    for m in _URL_CRED.finditer(line):
        pw = m.group("pw")
        if pw[:1] not in "$<{%" and not is_placeholder(pw):
            yield Hit("url-credentials", pw)


# Names that make a path a documentation placeholder rather than a real home.
_PLACEHOLDER_USERS = {
    "user", "username", "name", "you", "me", "example", "someone", "yourname",
    "youruser", "ubuntu", "ec2-user", "runner", "shared", "nobody", "app", "node",
    "foo", "bar", "jdoe", "alice", "bob",
}
_TOKEN_END = r"[^\s\"'`),;\]]*"
_MAC = re.compile(r"(?<![\w./<>{}$~-])(/Users/([A-Za-z0-9._][A-Za-z0-9._-]*)" + _TOKEN_END + ")")
_LINUX = re.compile(r"(?<![\w./<>{}$~-])(/home/([A-Za-z0-9._][A-Za-z0-9._-]*)/" + _TOKEN_END + ")")
_WIN = re.compile(r"\b([A-Za-z]:\\{1,2}Users\\{1,2}([^\\\s<>{}$*\"']+)" + _TOKEN_END + ")")
_TILDE = re.compile(r"(?<![\w~/.$-])(~/([A-Za-z_][\w.-]*)" + _TOKEN_END + ")")
_TILDE_PLACEHOLDER_DIRS = {"path", "dir", "directory", "folder", "file", "repo", "clone"}


def _placeholder_path(token: str) -> bool:
    return bool(re.search(r"[<{$*]|\.\.\.|\[\w+\]", token))


@rule("local-path", "absolute path into a user home (macOS, Linux, Windows profile, or ~/<dir>)")
def _local_path(line):
    for rx in (_MAC, _LINUX, _WIN, _TILDE):
        for m in rx.finditer(line):
            token, name = m.group(1), m.group(2)
            if _placeholder_path(token):
                continue
            low = name.lower()
            if rx is _TILDE:
                if low in _TILDE_PLACEHOLDER_DIRS:
                    continue
            elif low in _PLACEHOLDER_USERS:
                continue
            yield Hit("local-path", token)


_EMAIL = re.compile(r"(?<![\w.%+-])([A-Za-z0-9][A-Za-z0-9._%+-]*)@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.([A-Za-z]{2,}))\b")
_NON_PERSONAL_LOCAL = {"noreply", "no-reply", "donotreply", "do-not-reply", "git"}  # `git@host:` is ssh syntax
_DOC_DOMAINS = ("example.com", "example.org", "example.net")
_DOC_TLDS = {"example", "invalid", "test", "localhost"}
_FILE_EXT = {"png", "jpg", "jpeg", "gif", "svg", "webp", "ico", "css", "js", "ts", "json", "md", "txt", "py"}


@rule("personal-email", "e-mail address (except noreply@, no-reply@, example.com/org/net)")
def _email(line):
    for m in _EMAIL.finditer(line):
        local, domain, tld = m.group(1).lower(), m.group(2).lower(), m.group(3).lower()
        if local in _NON_PERSONAL_LOCAL or tld in _DOC_TLDS or tld in _FILE_EXT:
            continue  # icon@2x.png and the like are file names
        if domain in _DOC_DOMAINS or domain.endswith(tuple("." + d for d in _DOC_DOMAINS)):
            continue
        yield Hit("personal-email", m.group(0))


RULES: list[Rule] = [r for r, _ in _RULES] + [
    Rule("forbidden-file", "file name that must not be committed: .env, *.pem, *.key, id_rsa... (never read)")
]
RULE_IDS = {r.id for r in RULES}

_MARKER = re.compile(r"scan:allow\s+([a-z0-9-]+(?:\s*,\s*[a-z0-9-]+)*)")


def scan_line(line: str) -> list[Hit]:
    """All hits on one line, minus those allowed by an inline marker."""
    allowed: set[str] = set()
    for m in _MARKER.finditer(line):
        allowed.update(x.strip() for x in m.group(1).split(","))
    hits: list[Hit] = []
    seen: set[tuple[str, str]] = set()
    for r, fn in _RULES:
        if r.id in allowed:
            continue
        for h in fn(line):
            if (h.rule, h.value) not in seen:
                seen.add((h.rule, h.value))
                hits.append(h)
    return hits


def scan_text(text: str) -> list[tuple[int, Hit]]:
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        for h in scan_line(line):
            out.append((n, h))
    return out


# ---------------------------------------------------------------------------
# Allowlist

class AllowlistError(Exception):
    pass


def load_allowlist(path: Path) -> list[tuple[str, str]]:
    """Entries `path-glob:rule-id  # reason`. The reason is mandatory."""
    entries = []
    if not path.exists():
        return entries
    for n, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        spec, sep, comment = line.partition("#")
        if not sep or not comment.strip():
            raise AllowlistError(f"{path}:{n}: entry needs a '# reason' comment")
        glob, colon, rid = spec.strip().rpartition(":")
        if not colon or not glob or rid not in RULE_IDS:
            raise AllowlistError(f"{path}:{n}: expected 'path-glob:rule-id' with a known rule id")
        entries.append((glob, rid))
    return entries


def allowlist_for(start: Path) -> list[tuple[str, str]]:
    """The allowlist of the atlas that holds `start` (a bundle or a folder in
    it); empty, so stricter, when `start` is in no atlas."""
    try:
        root = atlas_root.find_root(start=start)
    except atlas_root.RootError:
        return []
    return load_allowlist(root / ALLOWLIST)


def rel(path: Path) -> str:
    if ROOT is None:
        return path.as_posix()
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def is_allowed(path: Path, rid: str, allowlist) -> bool:
    p = rel(path)
    return any(rid == r and fnmatch.fnmatch(p, g) for g, r in allowlist)


# ---------------------------------------------------------------------------
# File walking

def is_forbidden_name(name: str) -> bool:
    if name in FORBIDDEN_OK:
        return False
    return any(fnmatch.fnmatch(name, pat) for pat in FORBIDDEN_NAMES)


def iter_files(roots: Iterable[Path]) -> Iterator[Path]:
    for root in roots:
        if root.is_file():
            yield root
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
            for f in sorted(filenames):
                yield Path(dirpath) / f


def git_ignored(files: list[Path], cwd: Path) -> set[Path]:
    """The files of `files` that git ignores in the work tree at `cwd`.

    Empty when `cwd` is not in a git work tree or git is not installed: the
    scan then covers every file, as before."""
    if not files:
        return set()
    try:
        r = subprocess.run(["git", "-C", str(cwd), "check-ignore", "-z", "--stdin"],
                           input="\0".join(str(f) for f in files) + "\0",
                           capture_output=True, text=True)
    except OSError:
        return set()
    if r.returncode not in (0, 1):   # 128: not a git work tree
        return set()
    return {Path(s) for s in r.stdout.split("\0") if s}


def read_text(path: Path) -> str | None:
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if b"\0" in data[:8192]:
        return None  # binary
    return data.decode("utf-8", errors="replace")


def scan_paths(roots: list[Path], allowlist) -> list[tuple[Path, int, Hit]]:
    findings = []
    for path in iter_files(roots):
        # Forbidden names are checked first and the file is never opened.
        if is_forbidden_name(path.name):
            if not is_allowed(path, "forbidden-file", allowlist):
                findings.append((path, 0, Hit("forbidden-file", path.name)))
            continue
        text = read_text(path)
        if text is None:
            continue
        for n, h in scan_text(text):
            if not is_allowed(path, h.rule, allowlist):
                findings.append((path, n, h))
    return findings


def default_roots() -> list[Path]:
    assert ROOT is not None
    roots = [ROOT / d for d in DEFAULT_DIRS if (ROOT / d).exists()]
    roots += sorted(p for p in ROOT.glob("*.md") if p.is_file())
    return roots


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("paths", nargs="*", help="files or directories (default: the committed source)")
    ap.add_argument("--list-rules", action="store_true", help="print the rules and exit")
    ap.add_argument("--allowlist", type=Path, default=None,
                    help="allowlist file (default: ci/scan-allowlist.txt of the atlas root)")
    ap.add_argument("--root", type=Path, default=None,
                    help="atlas root (default: the working directory or the first parent "
                         "that holds atlas.json)")
    args = ap.parse_args(argv)

    if args.list_rules:
        for r in RULES:
            print(f"{r.id:18} {r.description}")
        return 0

    global ROOT
    try:
        ROOT = atlas_root.find_root(args.root)
    except atlas_root.RootError as e:
        # Explicit paths can be scanned outside an atlas; the default scope cannot.
        if args.root is not None or not args.paths:
            print(f"error: {e}", file=sys.stderr)
            return 2
        ROOT = None
    allowlist_path = args.allowlist or (ROOT / ALLOWLIST if ROOT else None)
    try:
        allowlist = load_allowlist(allowlist_path) if allowlist_path else []
    except AllowlistError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    if args.paths:
        roots = [Path(p) for p in args.paths]
        missing = [p for p in roots if not p.exists()]
        if missing:
            print(f"error: no such path: {missing[0]}", file=sys.stderr)
            return 2
    else:
        files = list(iter_files(default_roots()))
        ignored = git_ignored(files, ROOT)
        roots = [f for f in files if f not in ignored]

    findings = scan_paths(roots, allowlist)
    desc = {r.id: r.description.split(" (")[0] for r in RULES}
    for path, n, h in findings:
        print(f"{rel(path)}:{n}: {h.rule}: {desc[h.rule]} [{redact(h.value)}]")
    if findings:
        print(f"{len(findings)} finding(s)", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
