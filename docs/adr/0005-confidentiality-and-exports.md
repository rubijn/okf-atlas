# ADR 0005: Confidentiality and exports

- Status: Accepted
- Date: 2026-11-12

## Context

An atlas has two audiences with different needs:

- agents and on-call operators need account IDs, host names, regions and internal IP addresses to act during an incident;
- a catalogue for product people needs what a tool is, how to reach it and where it runs, in general terms.

The notes and inventories that an atlas replaces usually mix both kinds of facts. They hold account numbers, private IP addresses, links to the secrets store, and sometimes a credential, next to general descriptions. Rules that forbid such values in one document are not applied consistently in the others.

## Decision

1. **Two exports.**
   - **Private** (agents, on-call operators): the full bundle: frontmatter, body and indexes. Account IDs, host names, regions and internal IP addresses are allowed.
   - **Public** (a catalogue site or another consumer of the public export): the publishable fields only.
2. **Publishable fields are an allow-list per schema.** Each field in each schema carries `publishable: true` or `false`. The public export takes only fields marked `true`; an unmarked field is not publishable, and the validator refuses a schema field without a marker.
3. **Public rule.** The public consumer is internal to the organisation, so the public export may carry tool URLs, cloud regions and account names. It never carries:
   - the 12-digit AWS account ID;
   - IP addresses;
   - infrastructure host names (`endpoints`, `hosts`, `status_url`, `dashboards`, cluster names, log locations).
4. **Publishable by type** (as amended on 2026-11-13):

   | type | publishable fields |
   |---|---|
   | common | `type`, `title`, `description`, `lifecycle`, `owner`, `tags`, `aliases`, `unconfirmed`, `stale_after`, `status`, date of the latest `verified` entry (exported as `verified_at`) |
   | `product` | — |
   | `service` | `product`, `kind`, `vendor` |
   | `repo` | `kind`, `part_of`, `language`, `stack`, `archived`, `resource`, `forge` |
   | `tool` | `url`, `category`, `origin`, `vendor`, `hosting_model`, `auth`, `access_request`, `audience`, `stack` |
   | `cloud-account` | `provider`, `account_name`, `environment`, `regions` |
   | `hosting-site` | `provider`, `operator` |
   | `deployment` | `of`, `environment`, `account`, `site`, `region`, `runtime`, `url` |
   | `alert` | `watches`, `severity` |

   `repo.forge` comes from ADR 0011; `repo.forge_id` is private. The `publishable` markers of the schemas are the reference; this table summarises them.
5. **The Markdown body is never exported publicly.**
6. **Value guard.** The public build fails if any exported value matches a 12-digit number or an IP address (IPv4 or IPv6), whatever the field.
7. **Secrets are forbidden everywhere**, in both exports and in the source: tokens, passwords, keys, HashiCorp Vault links, share keys in URLs. A secret is referenced by name only (`secret_refs`).
8. **Local filesystem paths are forbidden everywhere** (ADR 0010).
9. **No personal data**: no personal e-mail, phone number or individual name; owners and actors are teams, vendors or roles. AWS root e-mails are not collected.

## Rejected options

- **A strict public rule (no host name, no region, no tool URL).** It removes the link to the tool, which is the first thing a catalogue reader looks for.
- **A deny-list of private fields.** A new field would be public by default; the allow-list fails closed.
- **A free-text summary field for the public consumer.** Not needed once region and account name are publishable, and free text is where identifiers leak.
- **Exporting a filtered body.** Free prose cannot be filtered reliably. The narrative for human readers belongs to the consumer repository.
- **A single export with access control at the consumer.** The public consumer would then hold private data it must never publish.

## Consequences

- Region and account name leave the private perimeter: anyone with access to the public consumer sees them.
- The private export contains what an attacker would want. Its storage and its readers are restricted (ADR 0006).
- The atlas repository itself holds private data: access to it is limited to the maintainers and the agents acting for them.
- Every schema change states `publishable` for the new field, or the validation fails.
- `scan_secrets` runs on the source and on both exports (rules 7 to 9); `value_guard` runs on the public export (rule 6). Infrastructure host names are kept out by the allow-list (rule 2), not by the value guard.

## Amendments

### 2026-11-13 — Uncertainty and freshness are publishable

Rule 4 first left `unconfirmed` and `stale_after` out of the public export. A public consumer would then lose its "to be confirmed" markers, and could not show that a fact is stale (ADR 0008 §5).

The common publishable fields gain `unconfirmed`, `stale_after` and `status` (the OKF field added by the ADR 0003 amendment of the same date). In the public export, `unconfirmed` lists only the names of fields that are themselves publishable.

### 2026-11-13 — `repos` removed

`service.repos` and `tool.repos` no longer exist (ADR 0003, amendment of the same date), so they leave the publishable lists of §4. `repo.part_of` keeps its own marker.

### 2026-11-14 — Vault paths as secret names

`secret_refs` holds names of secrets and is never published. A HashiCorp Vault path may be written there as the name of a secret. A Vault link or URL, the host name of the secrets store and any secret value stay forbidden everywhere, and the rule "never open, read or copy a Vault link" is unchanged.

### 2026-11-15 — Where a secret lives is recorded, on repositories too

Knowing where a secret is kept is good practice: the secrets store and the secret itself are both protected. A pointer found in a source is therefore kept, not dropped: its Vault path goes to `secret_refs`. `repo` gets the field (it existed on `deployment` only), private like the other one. The form does not change: the path only (`<mount>/<path>`), never the link, the URL or the host name of the store, and never a value.

### 2026-12-08 — Personal namespaces and private repositories

1. **Personal namespaces by explicit choice.** A forge entry of `atlas.json` may set `personal_namespaces: "collect"`. The repositories of a user account are then collected, and the login of that account appears in their IDs, `resource` and sources, all publishable. This is for an atlas of one person's own projects, whose owner accepts it; an organisation's atlas keeps `skip`, the rule of decision 9.
2. **Private repositories only when asked.** An ID and a `resource` are publishable, so a private repository would show by name in the public export. A forge collector skips private repositories unless the forge entry sets `include_private: true` (ADR 0001, amendment of 2026-12-08). An atlas that sets it either publishes no public export or accepts that those names are public.

### 2026-12-10 — `deployment.url` is publishable

`deployment.url` (ADR 0003, amendment of the same date) is the address of a tool in one environment. Rule 3 already lets the public export carry tool URLs; this URL is one of them, so it is publishable. The value guard still refuses an IP address in it, and the secret scan still refuses a Vault link. `endpoints`, `status_url` and `dashboards` stay private.
