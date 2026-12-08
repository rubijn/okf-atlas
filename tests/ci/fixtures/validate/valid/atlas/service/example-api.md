---
type: service
title: Example API
description: Fictional API that serves the example fleet status.
tags:
  - fleet
status: stable
lifecycle: active
owner: example-platform-team
on_call: true
product: product/example-suite
kind: api
depends_on:
  - tool/example-tracker
verified:
  - by: "human:on-call"
    at: 2026-11-13T10:00:00+01:00
  - by: "claude-code/example-model"
    at: 2026-11-01T09:00:00+01:00
sources:
  - id: gl-project
    resource: "gl:example-group/apps/example-api"
    title: GitLab project example-group/apps/example-api
stale_after: 2027-05-12T10:00:00+01:00
---

# Layout

- Code in [example-api](/repo/example-group/apps/example-api.md); runs as [its production deployment](/deployment/example-api-prod.md#layout).[^gl-project]
- Vendor documentation: [example docs](https://docs.example.com/api) and `[[not-a-wikilink-in-code]]`.[^gl-project]

```text
[[also ignored]] and [relative](./ignored.md) inside a fence
```

[^gl-project]: GitLab project example-group/apps/example-api.
