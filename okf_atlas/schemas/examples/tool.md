---
type: tool
title: Example Tracker
description: Third-party issue tracker that the example engineering and support teams run on their own servers.
tags:
  - example-tag-tracking
status: stable
lifecycle: active
owner: example-platform-team
category: example-category-tracking
origin: third-party
hosting_model: self-hosted
url: "https://tracker.example.com"
vendor: example-vendor-tracker
auth: "example-sso (OIDC); local accounts disabled"
access_request: "Request a seat through the example service desk"
audience:
  - engineering
  - support
stack:
  - java
  - postgresql
docs_url: "https://docs.example.net/tracker"
verified:
  - by: "human:tool-owner"
    at: 2026-11-13T11:00:00+01:00
sources:
  - id: vendor-doc
    resource: "doc:https://docs.example.net/tracker"
    title: Example Tracker administrator guide
  - id: owner
    resource: "user:2026-11-13"
    title: Statement by the tool owner
stale_after: 2027-11-13T11:00:00+01:00
---

# Layout

- Installed and upgraded by us; the vendor supplies the software only.[^vendor-doc]
- Users sign in through [Example SSO](/tool/example-sso.md).[^owner]
- Configuration is kept in [example-tracker-config](/repo/example-group/infra/example-tracker-config.md).[^owner]
- Projects are created per team; the atlas does not list them.[^owner]

# Known limits

- Plugins are not covered by the vendor support contract.[^vendor-doc]

[^vendor-doc]: Example Tracker administrator guide.
[^owner]: Statement by the tool owner.
