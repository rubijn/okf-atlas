---
type: service
title: Example Ground Link EU
description: Dedicated private circuit joining the example partner site to the example ground production account in Europe.
tags:
  - example-tag-network
status: stable
lifecycle: active
owner: example-network-team
aliases:
  - EXN-001
on_call: true
product: product/fleetboard-suite
kind: network-link
depends_on:
  - service/example-edge-gateway
vendor: example-vendor-carrier
connects:
  - hosting-site/example-partner-site
  - cloud-account/example-ground-prod
  - cloud-account/example-ground-dr
verified:
  - by: "human:on-call"
    at: 2026-11-13T09:30:00+01:00
sources:
  - id: carrier-sheet
    resource: "doc:Example Carrier circuit sheet EXC-0001"
    title: Example Carrier circuit sheet
  - id: aws-dx
    resource: "aws:example-ground-prod/eu-west-1:directconnect:DescribeConnections"
    title: Direct Connect connections of the example ground production account
  - id: admin
    resource: "user:2026-11-13"
    title: Statement by the atlas administrator
stale_after: 2027-05-12T09:30:00+01:00
---

# Layout

- Private layer-2 circuit of 1 Gbit/s between the [example partner site](/hosting-site/example-partner-site.md) and the [example ground production account](/cloud-account/example-ground-prod.md); a second virtual interface reaches the [example ground disaster-recovery account](/cloud-account/example-ground-dr.md).[^carrier-sheet]
- Terminates on the [example edge gateway](/service/example-edge-gateway.md) on the site side.[^admin]
- A backup IPsec tunnel over the Internet exists; it is not an entity of its own.[^admin]

# Resources

- Carrier circuit reference `EXC-0001`.[^carrier-sheet]
- Direct Connect connection named `example-ground-eu-1` and two private virtual interfaces.[^aws-dx]
- Tunnel endpoints on the site side: `203.0.113.10` (primary) and `203.0.113.11` (backup).[^admin]

# Known limits

- Failover to the IPsec backup is manual.[^admin]

# Observations

- 2026-11-13: both virtual interfaces reported as available by the Direct Connect API.[^aws-dx]

[^carrier-sheet]: Example Carrier circuit sheet.
[^aws-dx]: Direct Connect connections of the example ground production account.
[^admin]: Statement by the atlas administrator.
