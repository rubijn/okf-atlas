"""Shared fixtures for the collect/ tests. Every value is fictional."""
from __future__ import annotations

import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

RUN_AT = datetime(2026, 11, 13, 10, 0, 0, tzinfo=timezone.utc)
LATER = RUN_AT + timedelta(days=7)

# A hand-curated repo entity, as a migration would leave it: draft, comments,
# a hand-written source cited by the body, collected fields partly missing.
REPO_TEXT = """\
---
type: repo
title: FleetBoard
description: Web application that shows the example fleet status to operations staff.
resource: "https://gitlab.example.com/example-group/tools/fleetboard"
tags:
  - example-tag-fleet
status: draft
lifecycle: active
# owner confirmed by the platform team
owner: example-platform-team
on_call: true
forge: gitlab
forge_id: 4242
kind: app  # set by hand
default_branch: master
part_of:
  - product/fleetboard-suite
language: TypeScript
stack:
  - react

  - node
prod_ref: "tag release/2026.11 on main"
unconfirmed:
  - default_branch
  - prod_ref
verified:
  - by: "process:migrate-example-notes"
    at: 2026-11-10T09:00:00+01:00
  - by: "human:atlas-admin"
    at: 2026-10-01T09:00:00+02:00
sources:
  - id: note
    resource: "user:2026-11-10"
  - id: gl-ci
    resource: "gl:example-group/tools/fleetboard:.gitlab-ci.yml"
    title: CI configuration of the project
  - resource: "gl:example-group/tools/old-name"
stale_after: 2027-05-09T09:00:00+01:00
---

# Layout

- Single-page front end and a small API.[^note]
- Pipeline described in [^gl-ci].

[^note]: Stated by an admin.
[^gl-ci]: CI configuration of the project.
"""


def repo_fields(**over):
    f = {
        "forge": "gitlab",
        "forge_id": 4242,
        "resource": "https://gitlab.example.com/example-group/tools/fleetboard",
        "default_branch": "main",
        "last_activity": "2026-11-12T08:42:10+01:00",
        "archived": False,
        "title": "FleetBoard from the API",
        "description": "Example project.",
    }
    f.update(over)
    return f


class TempAtlas:
    """A throwaway atlas/ folder (with log.md) outside the repository."""

    def __init__(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "atlas"
        self.root.mkdir()
        (self.root / "log.md").write_text("# Atlas Update Log\n", encoding="utf-8")

    def write(self, entity_id: str, text: str) -> Path:
        p = self.root / (entity_id + ".md")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def read(self, entity_id: str) -> str:
        return (self.root / (entity_id + ".md")).read_text(encoding="utf-8")

    def exists(self, entity_id: str) -> bool:
        return (self.root / (entity_id + ".md")).exists()

    def files(self) -> dict:
        return {p.relative_to(self.root).as_posix(): p.read_text(encoding="utf-8")
                for p in sorted(self.root.rglob("*")) if p.is_file()}

    def cleanup(self):
        self._tmp.cleanup()


def j(*parts):
    """Join fragments, so that no secret-shaped literal sits in a test file."""
    return "".join(parts)
