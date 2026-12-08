---
type: repo
title: FleetBoard
description: Web application that shows the example fleet status to operations staff.
resource: "https://gitlab.example.com/example-group/tools/fleetboard"
tags:
  - example-tag-fleet
status: stable
lifecycle: active
owner: example-platform-team
on_call: true
forge: gitlab
forge_id: 4242
kind: app
default_branch: main
part_of:
  - product/fleetboard-suite
language: TypeScript
stack:
  - react
  - node
  - postgresql
prod_ref: "tag release/2026.11 on main"
last_activity: 2026-11-12T08:42:10+01:00
archived: false
ci: ".gitlab-ci.yml: lint, test, image build, deploy to staging, manual deploy to production"
verified:
  - by: "process:collect-gitlab"
    at: 2026-11-12T10:00:00+01:00
sources:
  - id: gl-project
    resource: "gl:example-group/tools/fleetboard"
    title: GitLab project example-group/tools/fleetboard
  - id: gl-ci
    resource: "gl:example-group/tools/fleetboard:.gitlab-ci.yml"
    title: CI configuration of the project
stale_after: 2027-05-11T10:00:00+01:00
generated:
  by: "process:collect-gitlab"
  at: 2026-11-12T10:00:00+01:00
---

# Layout

- Single-page front end and a small API in one repository; part of [FleetBoard Suite](/product/fleetboard-suite.md).[^gl-project]
- Wiki and issues are enabled; issues are tracked in [Example Tracker](/tool/example-tracker.md).[^gl-project]

# Build and run

- Pipeline stages: `lint`, `test`, `build`, `deploy-staging`, `deploy-prod` (manual).[^gl-ci]
- Production is deployed from release tags, not from the branch head.[^gl-ci]

# Resources

- Container image repository `registry.example.com/example-group/tools/fleetboard`.[^gl-project]

# Known limits

- Fields collected from GitLab (`forge`, `forge_id`, `default_branch`, `last_activity`, `archived`) are overwritten at each run; do not edit them by hand.[^gl-project]

[^gl-project]: GitLab project example-group/tools/fleetboard.
[^gl-ci]: CI configuration of the project.
