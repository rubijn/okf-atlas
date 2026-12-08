# Fictional entity examples

Four complete entity files, written as they would be under `atlas/`, for ADR 0003. All values are invented (`example-group`, FleetBoard, `example.com`, documentation IP ranges). They are never copied into `atlas/`: they live here because every `.md` inside the bundle is read as a real entity. Real entities take vocabulary codes (`vendor`, `category`, `tags`, actor roles) from `schemas/vocab/`; the `example-*` codes below exist nowhere.

| file | would-be ID | demonstrates |
|---|---|---|
| `service-network-link.md` | `service/example-dx-link-eu` | `network-link` service; `connects` mixing a site and two accounts; verified by `human:on-call`; `stable` |
| `service-vendor-appliance.md` | `service/example-dpi-appliance` | `vendor-appliance` service; written by a migration script, hence `status: draft` and `generated`; `owner: unknown` + `unconfirmed` + `# Open questions` |
| `repo.md` | `repo/example-group/tools/fleetboard` | every `repo` field; verified by a collector (`process:collect-gitlab`) with `generated`; `# Build and run` |
| `tool.md` | `tool/example-tracker` | third-party, self-hosted `tool` (contrast with the internal `tool/example-dashboard` of the writing guide); verified by `human:tool-owner` |

Entities these files link to but that are not in this folder (assumed to exist): `product/fleetboard-suite`, `hosting-site/example-partner-site`, `cloud-account/example-ground-prod`, `cloud-account/example-ground-dr`, `service/example-edge-gateway`, `repo/example-group/infra/example-appliance-config`, `repo/example-group/infra/example-tracker-config`, `tool/example-sso`.

## `network-link` services

- **What it is for.** A circuit or tunnel (Direct Connect, VPN, IPsec) with no entity type of its own: it is a `service` of kind `network-link` (ADR 0003 §7; ADR 0011 maps Direct Connect, VPN and tunnel rows to it).
- **Use it rather than** a `hosting-site` (a place where things run, §6), a `deployment` (a service running somewhere, §3) or a `tool` (software people use). A link runs nothing; it joins places.
- **`connects`** lists the bare IDs of the `hosting-site` and `cloud-account` entities it joins (§7, §3).
- **`vendor`** is the carrier or provider, as a vocabulary code (§3, amendment 2).
- **`depends_on`** names services it relies on (for example a gateway). The repository of the infrastructure code that defines it is not listed here: that `repo` entity says `part_of` the link (relations are stored on the child side, ADR 0003 §5).
- **`product`** and `kind: network-link` are required like for any service (§3).
- **Body.** `# Layout` says what it joins and how; low-level resources (circuit reference, virtual interfaces, endpoints) go in `# Resources` (ADR 0011 §2). Link state and throughput are volatile (§8) and stay out.

## `vendor-appliance` services

- **What it is for.** A box or cluster supplied and patched by a vendor that we place and operate around, such as the vendor clusters of the on-call inventory (ADR 0003 §4; ADR 0011 context lists them with failover functions, alarms and certificates).
- **Use it rather than** a `tool` (software for people to use; `hosting_model: saas` or `self-hosted` is about tools), a `hosting-site` (not a place), or a plain `service` kind such as `api` (software we build).
- **`vendor`** is the supplier code; **`owner`** is the team that operates it, which may be `unknown` (§2).
- **`depends_on`** records what carries its traffic (here a network link). The repository of the configuration code we keep points to the service with its own `part_of`; the service does not list it (ADR 0003 §5).
- **Alarms and failover functions** are `alert` entities (ADR 0011 §2) that point to it with `watches`; they are never listed in its body (§5).
- **Body.** `# Layout` for placement, `# Resources` for management consoles and similar, `# Known limits` for what the vendor controls. No version numbers (§8).
