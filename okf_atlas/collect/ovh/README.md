# collect/ovh

OVH collector (ADR 0007). It refreshes the `hosting-site` entities from the dedicated servers of two APIs: OVH (`provider: ovh`) and SoYouStart (`provider: soyoustart`). One entity per server.

Written on 2026-11-15 and tested with fakes only: **it has never been run against either API**. See [Not verified](#not-verified) before the first dry run.

Read [`collect/README.md`](../README.md) first: branch, merge request and review are the same for every collector.

## Prerequisites

One read-only API token per provider. A token is three values: an application key, an application secret and a consumer key.

- **Principle.** Each API has a token creation page (`/createToken/` on the API host) where you log in with the customer account, list the calls the token may make and choose its validity. Allow exactly `GET /dedicated/server` and `GET /dedicated/server/*`, nothing else, and no `POST`, `PUT` or `DELETE`. Choose a short validity: a run takes a few seconds. `GET /auth/time` needs no right. The exact console steps, and whether SoYouStart offers the same page, are to be verified by the admin who creates the first token.
- **Where the values go.** In environment variables of your shell session, and nowhere else. The collector reads no configuration file (not the `ovh.conf` of the OVH client libraries either), and never prints, logs or writes a credential or a request signature.

| Provider | Variables |
|---|---|
| OVH | `OVH_APPLICATION_KEY`, `OVH_APPLICATION_SECRET`, `OVH_CONSUMER_KEY` |
| SoYouStart | `SYS_APPLICATION_KEY`, `SYS_APPLICATION_SECRET`, `SYS_CONSUMER_KEY` |

Set them without leaving the values in the shell history, for example with `read -rs OVH_APPLICATION_SECRET && export OVH_APPLICATION_SECRET` for each variable, and close the shell after the run. Never put them in `.env`, in a file of this repo or in a merge request.

A provider whose three variables are absent is skipped, with a message. A provider with only some of them set is an error, and is not read.

## What it reads

`GET` only, standard library only (`api.py`). Any other path is refused before a request is sent.

| Call | Kept | Never kept |
|---|---|---|
| `GET /auth/time` (not signed) | the clock of the API, in memory, to sign the next calls | |
| `GET /dedicated/server` | the service name of each server | |
| `GET /dedicated/server/{serviceName}` | `datacenter` | everything else of the answer: IP address, reverse, rack, operating system, state, commercial range, contacts, monitoring, identifiers |

Endpoints: `https://eu.api.ovh.com/1.0` and `https://eu.api.soyoustart.com/1.0`. A call that fails is not retried. A redirect is not followed. A provider is read entirely or not at all: if one call fails, none of its servers is used, so that the others are not reported as gone.

## Neutral names

The ID of a `hosting-site` never comes from the name of its server: IDs are publishable and a server name is an infrastructure host name (ADR 0005; ADR 0007, amendment of 2026-11-13, item 6). [`neutral-names.json`](neutral-names.json) maps each server to its entity ID, `hosting-site/<neutral-name>`. A server without an entry is reported and never created.

**The file holds no server name.** It is committed outside `atlas/`, and the identifier table of `AGENTS.md` allows a host name in `atlas/` only. A server is named there by a key: the SHA-256, in hexadecimal, of `<provider>:<service name>`. The key hides the name from a reader of the file; it is not a secret (somebody who already knows a name can compute its key).

Procedure:

1. Run a dry run. The servers without an entry are listed by provider and key. Add `--show-names` to see their names next to the keys, in your terminal only.
2. Choose a neutral name for each: what the server is for (`ovh-gitlab`, `sys-backup-1`), never a part of its name. The collector refuses a neutral name that repeats the server name or its first label.
3. Add one line per server to `neutral-names.json`: `"<key>": "hosting-site/<neutral-name>"`.
4. To get the key of a server you know without running a collection: `atlas collect ovh --key <provider>` reads one service name on its standard input and prints the key, nothing else. It calls nothing.

Example with a fictional server `srv-example.invalid` at OVH:

```bash
printf 'srv-example.invalid\n' | atlas collect ovh --key ovh
# 94f7fe38f8591c10a54204283471672ff668f491b8362da475ee26859bcd6e10
```

```json
{
  "94f7fe38f8591c10a54204283471672ff668f491b8362da475ee26859bcd6e10": "hosting-site/example-backup"
}
```

Two servers cannot share an ID. An entry whose ID already belongs to an entity is how you tell the collector that the server is that entity (next section).

## What it writes

The natural key is `provider` + `hosts`, where `hosts` is the service name of the server ([`fields.json`](fields.json)).

- **Server whose entity exists** (same `provider`, `hosts` equal to the service name): `provider`, `hosts`, `location` (the datacentre; left as it is when the API gives none), and the provenance: `sources` (`ovh:dedicated/server` and `ovh:dedicated/server/{serviceName}`, the path template, never a server name; hand-written sources are kept), the `process:collect-ovh` entry of `verified`, `stale_after`, `generated`, `status`, and `unconfirmed` without the three collected fields. Every hand-written field and the body stay byte for byte. The entity keeps its ID whatever the table says.
- **Server with a table entry and no entity**: created as a draft with the ID of the table, `lifecycle: active`, `owner: unknown`, `operator: unknown` (both listed in `unconfirmed`), and a title and description built from the provider and the neutral name. Review them in the merge request.
- **Server without a table entry and without an entity**: nothing.
- Never written: a credential, a signature, an IP address, anything of an API answer other than the service name and the datacentre. Never deleted: an entity.

### An entity whose `hosts` is not the service name

`hosting-site/ovh-gitlab` was migrated by hand and its `hosts` holds the label of the server, not its service name. The rule, for it and for any entity like it:

**The collector never replaces a `hosts` value it does not recognise.** When the table maps a server to an existing entity whose `hosts` is something else (a label, several values, nothing) or whose `provider` differs, the entity is not written at all, and the run reports it with the reason. It is not reported as not seen, and no second entity is created.

To hand the entity over to the collector, an admin edits it once, in the branch of the run:

1. add the server to `neutral-names.json` with the ID of the entity;
2. run a dry run with `--show-names` to read the service name;
3. write the service name in `hosts`, and move the former value (the label) to the body, where the collector never writes; update the body lines that describe `hosts`;
4. run again: the entity is now matched by its key and refreshed.

Until step 3 the entity keeps what the admin wrote. An entity like this with no table entry is reported as not seen, since nothing links it to a server.

## What it reports

- The library summary: created, updated, unchanged, not seen, collisions, skipped.
- **Servers without a neutral name**, by provider and key. Names only with `--show-names`.
- **Servers mapped to an entity whose `hosts` differs**, with the entity ID and the reason.
- **Entities not seen**: an entity of a provider that was read, whose server is no longer listed. Never modified; an admin sets `lifecycle: decommissioned` (ADR 0007 decision 5). Entities of a provider that was not read, and of the other providers (`lab`, `on-prem`…), are out of scope.
- **Providers not read**: skipped (no credentials) or in error (HTTP 401 or 403: token invalid, expired or too narrow; 5xx: API side; network). The error names the call and the HTTP status, never a server or a credential.
- The `atlas/log.md` entry, with counts only.

The report may show server names in two places: the lines of the library for a skipped or duplicate natural key, and `--show-names`. Keep them in your terminal; in a merge request description, cite entity IDs and keys.

Exit code: `0` when every provider with credentials was read and nothing was skipped; `1` when a provider failed or an observation was skipped or collided; `2` when nothing could be read or the table is invalid (nothing is written).

## Run

```bash
atlas collect ovh --dry-run                       # computes and reports, writes nothing
atlas collect ovh --dry-run PROVIDER=soyoustart   # one provider
git switch --no-track -c collect/ovh-YYYY-MM-DD
atlas collect ovh --dry-run                           # writes atlas/hosting-site/ and atlas/log.md
atlas index && atlas validate && atlas scan
```

Options of `atlas collect ovh`: `--provider ovh|soyoustart|all`, `--dry-run`, `--show-names`, `--key <provider>`, `--run-at`, `--atlas`.

## Not verified

No access existed when this was written. Check these at the first dry run and fix the collector, not the atlas, if one is wrong:

- the two paths and the name of the `datacenter` field in the answer of `GET /dedicated/server/{serviceName}`;
- the form of a datacentre value and of a service name (`api.py` refuses unexpected characters and says so);
- the SoYouStart endpoint, and that SoYouStart tokens are created and scoped the same way as OVH ones;
- that a token limited to `GET /dedicated/server` and `GET /dedicated/server/*` is enough for both calls;
- the request signature against the real API (the test checks it against the documented formula only).
