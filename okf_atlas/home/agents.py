"""The generated `AGENTS.md` and `okf/` of the home, and the managed block in the agent files
(ADR 0012 §4).

The managed block holds no fact: an import of the generated `AGENTS.md` for Claude Code, two
lines telling Codex and Gemini CLI to read it. Every fact stays in the home.
"""
from __future__ import annotations

import difflib
import os
import shutil
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import okf_atlas
from okf_atlas import __version__ as ENGINE_VERSION
from okf_atlas.ci.lib import zones as zones_lib
from okf_atlas.home import store

BEGIN = "<!-- okf-atlas:begin -->"
END = "<!-- okf-atlas:end -->"
PACKAGE = Path(okf_atlas.__file__).resolve().parent
OKF_DOCS = ("entity-writing-guide.md", "export-format.md", "consumer-contract.md", "log-format.md",
            "link-layer.md")


# --- the command form ---------------------------------------------------------------------


def command_form() -> str:
    """`atlas` when the `atlas` on PATH runs this engine, else `<python> -m okf_atlas`."""
    found = shutil.which("atlas")
    if found:
        try:
            head = Path(found).read_text(encoding="utf-8", errors="replace")[:400]
        except OSError:
            head = ""
        if "okf_atlas" in head or Path(found).resolve().parent == Path(sys.executable).resolve().parent:
            return "atlas"
    return f"{sys.executable} -m okf_atlas"


# --- okf/ ---------------------------------------------------------------------------------


def write_okf(home: Path) -> None:
    """Replace `<home>/okf/` with the engine documents of this engine version."""
    fresh = home / ".okf.incoming"
    store.remove_tree(fresh)
    (fresh / "adr").mkdir(parents=True, mode=0o700)
    for name in OKF_DOCS:
        src = PACKAGE / "schemas" / name
        if src.is_file():
            shutil.copyfile(src, fresh / name)
    adr = PACKAGE / "adr"
    for src in sorted(adr.glob("*.md")) if adr.is_dir() else []:
        shutil.copyfile(src, fresh / "adr" / src.name)
    (fresh / "README.md").write_text(
        f"# okf/\n\nThe documents of the okf-atlas engine {ENGINE_VERSION}, copied by "
        "`atlas home`. Generated: never edit.\n\n"
        "| File | What |\n| --- | --- |\n"
        "| `entity-writing-guide.md` | how an entity file is written (OKF rules of an atlas) |\n"
        "| `export-format.md` | the files of an installed export |\n"
        "| `consumer-contract.md` | citations `<atlas>:<id>` and what a consumer may copy |\n"
        "| `log-format.md` | the log of an atlas |\n"
        "| `link-layer.md` | the format of a link layer |\n"
        "| `adr/` | the engine decision records |\n", encoding="utf-8")
    old = home / ".okf.old"
    store.remove_tree(old)
    if (home / "okf").exists():
        os.replace(home / "okf", old)
    os.replace(fresh, home / "okf")
    store.remove_tree(old)


# --- AGENTS.md ----------------------------------------------------------------------------


def _zone_cell(z) -> str:
    if z == store.UNDECLARED:
        return "undeclared (nothing from it may be written elsewhere)"
    return f"{z.name} ({z.rank}{', ' + z.side if z.side else ''})"


def render_agents_md(home: Path, insts: list, now: datetime, cmd: str, layers: list = ()) -> str:
    h = store.display(home)
    rows, eff = [], {}
    for i in insts:
        zone, declared = store.effective_zone(i, insts)
        eff[i.key] = zone
        checked = (i.info.get("checked_at") or i.info.get("installed_at") or "?")[:10]
        zcell = _zone_cell(zone) + ("" if declared or zone == store.UNDECLARED
                                    else ", not declared: most restricted")
        rows.append(f"| `{i.key}` | `{i.key}:` | {zcell} | {i.version} | {i.channel} | {checked} |")
    table = "\n".join(rows) if rows else "| (none) | | | | | |"
    lrows = []
    for layer in layers:
        checked = (layer.info.get("checked_at") or layer.info.get("installed_at") or "?")[:10]
        ends = ", ".join(f"`{k}`" for k in sorted(layer.zones))
        lrows.append(f"| `{layer.name}` | {ends} | {_zone_cell(layer.zone)} | "
                     f"{len(layer.data['relations'])} | {checked} |")
    layer_table = ("\n\nLink layers, relations between atlases that may not cite each other "
                   f"(`{h}/links/<name>/links.json`):\n\n"
                   "| Link layer | Atlases | Zone | Relations | Checked on |\n"
                   "| --- | --- | --- | --- | --- |\n" + "\n".join(lrows)) if lrows else ""
    # Where the facts of each source may be written: the installed zones they may flow into.
    targets = sorted(set(eff.values()), key=lambda z: (z.rank, z.side or "", z.name))
    flow_rows = []
    sources = [(f"atlas `{k}`", [z]) for k, z in eff.items()]
    sources += [(f"link layer `{l.name}`", list(l.zones.values())) for l in layers]
    for label, src in sources:
        ok = [_zone_cell(t) for t in targets if zones_lib.all_flow(src, t)]
        flow_rows.append(f"| {label} | {', '.join(ok) or 'none of the installed zones'} |")
    flow_table = "\n".join(flow_rows) if flow_rows else "| (none) | |"
    any_public = any(i.channel == "public" for i in insts)
    public_note = (
        "\nA `public` install has no entity body and no private field: say so when a question "
        "needs them, and point to the atlas repository.\n") if any_public else ""
    return f"""# Atlas home

Generated by `atlas home` (okf-atlas {ENGINE_VERSION}). Never edit this file or anything in
`{h}/`: run `{cmd} home update` instead.

Technical atlases are Markdown knowledge bases of tools, repositories, services, products,
cloud accounts, hosting sites, deployments and alerts. The exports below are installed on this
machine, read-only, under `{h}/<atlas>/current/`. Each atlas has a zone: a name, a rank (higher
is more restricted) and an optional side.

| Atlas | Citation prefix | Zone (rank, side) | Version | Channel | Checked on |
| --- | --- | --- | --- | --- | --- |
{table}{layer_table}
{public_note}
## When the user names a tool, repository, service, product, account, site, deployment or alert

1. Run `{cmd} home lookup <name>` (add `--json` to parse it). If the command is not available,
   read `{h}/<atlas>/current/index/names.json` (private) or `catalogue.json`, and turn the
   name into an entity ID.
2. Read the entity: `{h}/<atlas>/current/atlas/<id>.md`. Cite it as `<atlas>:<id>`, for
   example `example-atlas:tool/example-tracker`, never a bare `atlas:`.
3. If the lookup lists a local clone, read that clone's `AGENTS.md` or `CLAUDE.md`, then its
   `docs/okf/`, then the code. Read-only, unless the user asks for a change in that clone.
   "Not cloned here" means no clone is recorded on this machine: say so, do not search the disk.
4. Follow the relations the lookup prints (`->` outgoing, `<-` incoming), across atlases too: a
   relation `[via links:<name>]` comes from a link layer, the others from the atlas itself.
   Look each related citation up the same way. "Atlas not installed here" means the
   relation is known but its target cannot be read on this machine: say so, never guess.
5. Before you state a fact, check `status` (draft means unverified), `unconfirmed` (say "to be
   confirmed" for those fields), `stale_after` (past means possibly out of date) and the
   `verified` dates. If the install was checked more than 7 days ago, or the lookup says STALE,
   say that the answer may be out of date and suggest `{cmd} home update`.

## Before you write in a repository: its zone

A fact may flow from zone A to zone B only if rank(A) <= rank(B), and A has no side or has the
side of B. Before you write anything in a repository (a file, a commit message, a branch name,
an issue, a merge or pull request, a comment):

1. Find the repository's zone: look its repo entity up (`{cmd} home lookup <name>`, or
   `/atlas:repos resolve <path>` in Claude Code). Its zone is the zone of the atlas that holds
   that entity; when several atlases hold it, take the least restricted of their zones. When
   no atlas holds it, ask the user for its zone before writing anything from an atlas.
2. Never write there a name, ID, citation, entity body or fact taken from an atlas or a link
   layer whose zone may not flow into the repository's zone. A link layer counts as all the
   zones of its atlases at once. Where the facts of each source may go:

| Source | May be written in a repository of zone |
| --- | --- |
{flow_table}

## Never

- Edit, move or delete anything under `{h}/`. `local-repos.json` changes only through
  `/atlas:repos` (Claude Code plugin `atlas`), after the user confirms.
- Write a local path from the home, or an export hash, into any repository.
- Guess an atlas for an unknown citation prefix: report it.

## The rules of an atlas

The OKF rules, the export format, the link-layer format, the citation rules and the engine
decision records are in `{h}/okf/`. Read `okf/entity-writing-guide.md` before you write or
review an entity in an atlas repository.

Status of this install: `{cmd} home status`. Generated {store.stamp(now)}.
"""


def write_agents_md(home: Path, now: datetime, cmd: str) -> Path:
    path = home / "AGENTS.md"
    from okf_atlas.home import links as links_mod
    text = render_agents_md(home, store.installed(home), now, cmd, links_mod.installed(home))
    store.write_atomic(path, text.encode("utf-8"), mode=0o600)
    return path


# --- managed blocks in the agent files ----------------------------------------------------


@dataclass
class AgentFile:
    agent: str
    path: Path
    kind: str           # "import" (an @ import) or "read" (two lines)


def agent_files() -> list:
    claude = Path(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude").expanduser()
    codex = Path(os.environ.get("CODEX_HOME") or "~/.codex").expanduser()
    return [AgentFile("Claude Code", claude / "CLAUDE.md", "import"),
            AgentFile("Codex", codex / "AGENTS.md", "read"),
            AgentFile("Gemini CLI", Path("~/.gemini/GEMINI.md").expanduser(), "read")]


def block(kind: str, agents_md: str) -> str:
    if kind == "import":
        body = f"@{agents_md}"
    else:
        body = (f"At the start of every session, read `{agents_md}` and follow it.\n"
                "It lists the technical atlases installed on this machine and how to look a name up in them.")
    return f"{BEGIN}\n{body}\n{END}\n"


def _span(text: str):
    """(start, end) of the managed block, end after its final newline; None if absent."""
    b = text.count(BEGIN)
    e = text.count(END)
    if b == 0 and e == 0:
        return None
    if b != 1 or e != 1 or text.index(BEGIN) > text.index(END):
        raise store.HomeError("malformed okf-atlas block (begin and end markers do not pair); "
                              "fix it by hand")
    start = text.index(BEGIN)
    end = text.index(END) + len(END)
    if text[end:end + 1] == "\n":
        end += 1
    return start, end


def with_block(text: str, new_block: str) -> str:
    span = _span(text)
    if span:
        return text[:span[0]] + new_block + text[span[1]:]
    if not text or text.endswith("\n\n"):
        return text + new_block
    return text + ("\n" if text.endswith("\n") else "\n\n") + new_block


def without_block(text: str) -> str:
    span = _span(text)
    if not span:
        return text
    start, end = span
    before = text[:start]
    if before.endswith("\n\n"):
        before = before[:-1]
    return before + text[end:]


def diff(path: Path, old: str, new: str) -> str:
    return "".join(difflib.unified_diff(old.splitlines(True), new.splitlines(True),
                                        fromfile=str(path), tofile=str(path)))


def planned_changes(home: Path, remove: bool = False) -> list:
    """[(AgentFile, old text, new text)] for the agent files that exist and would change."""
    agents_md = store.display(home / "AGENTS.md")
    out = []
    for af in agent_files():
        if not af.path.is_file():
            continue
        old = af.path.read_text(encoding="utf-8")
        new = without_block(old) if remove else with_block(old, block(af.kind, agents_md))
        if new != old:
            out.append((af, old, new))
    return out


def apply_changes(changes: list) -> None:
    for af, _, new in changes:
        real = af.path.resolve()          # a symlinked dotfile stays a symlink
        mode = real.stat().st_mode & 0o777
        store.write_atomic(real, new.encode("utf-8"), mode=mode)
