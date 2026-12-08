---
type: tool
title: Example Tracker
description: Third-party issue tracker that the example engineering and support teams run on their own servers.
tags:
  - example-tag-tracking
status: draft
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
docs_url: "https://docs.example.net/tracker"  # trailing comment, ignored by the reader
unconfirmed:
  - category
  - docs_url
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

# Open questions

- `category`: the vocabulary has no tracking category yet.[^owner]
- `docs_url`: the administrator guide may move with the next major version.[^vendor-doc]

[^vendor-doc]: Example Tracker administrator guide.
[^owner]: Statement by the tool owner.
