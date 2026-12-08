---
type: service
title: Example DPI Appliance
description: Third-party traffic-inspection cluster run as a vendor-managed appliance in front of the ground platform.
tags:
  - example-tag-appliance
status: draft
lifecycle: active
owner: unknown
aliases:
  - EXV-004
  - EXV-005
regulatory: false
product: product/fleetboard-suite
kind: vendor-appliance
depends_on:
  - service/example-dx-link-eu
vendor: example-vendor-dpi
unconfirmed:
  - owner
  - lifecycle
verified:
  - by: "process:migrate-example-inventory"
    at: 2026-11-13T14:00:00+01:00
sources:
  - id: inventory-rows
    resource: "user:2026-11-13"
    title: Rows EXV-004 and EXV-005 of the legacy inventory, as stated by the atlas administrator
stale_after: 2027-05-12T14:00:00+01:00
generated:
  by: "process:migrate-example-inventory"
  at: 2026-11-13T14:00:00+01:00
---

# Layout

- Two-node cluster supplied and patched by the vendor; we operate only its network placement and failover functions.[^inventory-rows]
- Traffic reaches it through [Example Ground Link EU](/service/example-dx-link-eu.md).[^inventory-rows]
- Configuration is kept in [example-appliance-config](/repo/example-group/infra/example-appliance-config.md).[^inventory-rows]

# Resources

- Management console at `appliance-mgmt.example.net`, reachable from the ground network only.[^inventory-rows]
- A failover function and its alarms are described in the legacy rows; they are not migrated as entities yet.[^inventory-rows]

# Known limits

- Software upgrades are done by the vendor on request; the atlas does not record versions.[^inventory-rows]

# Open questions

- `owner`: the legacy rows name no owning team.[^inventory-rows]
- `lifecycle`: the rows say `running` for one node and `standby` for the other; whether the service as a whole is `active` is assumed.[^inventory-rows]

[^inventory-rows]: Rows EXV-004 and EXV-005 of the legacy inventory, as stated by the atlas administrator.
