---
type: service
title: Example Lab Link
description: Fictional private link joining the example lab site to the example production account.
tags:
  - network
status: draft
lifecycle: active
owner: example-network-team
aliases:
  - EXL-001
product: product/example-suite
kind: network-link
vendor: aws
connects:
  - hosting-site/example-lab
  - cloud-account/example-prod
verified:
  - by: "claude-code/example-model"
    at: 2026-11-13T10:00:00+01:00
sources:
  - id: aws-dx
    resource: "aws:example-prod/eu-west-3:directconnect:DescribeConnections"
stale_after: 2027-05-12T10:00:00+01:00
generated:
  by: "claude-code/example-model"
  at: 2026-11-13T10:00:00+01:00
---

# Layout

- Joins [the example lab](/hosting-site/example-lab.md) and [the example production account](/cloud-account/example-prod.md).[^aws-dx]

[^aws-dx]: Direct Connect connections of the example production account.
