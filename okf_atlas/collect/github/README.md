# GitHub collector

Collector of `repo` entities from the GitHub REST API (ADR 0007, amendment of 2026-12-08). Fields: [`fields.json`](fields.json). Natural key: `forge` + `forge_id` (ADR 0011 §2).

## Configuration (`atlas.json`)

```json
"forges": {
  "github": {"type": "github", "host": "github.com", "owners": ["example-org"],
             "personal_namespaces": "skip", "include_private": false}
}
```

- `owners`: the user and organisation logins whose repositories are read.
- `personal_namespaces`: `collect` to read the repositories of user accounts too (an atlas of one person's projects; ADR 0005, amendment of 2026-12-08), else `skip`.
- `include_private`: `true` to collect private repositories (their names become public in a public export), default `false`.
- Add `github` to `collectors` so that `atlas/log.md` accepts its entries.

## Commands

```bash
export ATLAS_GITHUB_TOKEN=...                      # optional: a read-only fine-grained token
atlas collect github --dry-run                     # every owner, writes nothing
atlas collect github                               # writes atlas/ and atlas/log.md
atlas collect github --owner example-org --dry-run # one owner
```

Without a token only public repositories can be read, at the unauthenticated rate. With `include_private`, the private repositories of a user are read only when the token belongs to that user. The token is sent in the `Authorization` header only; redirects are refused; errors give the path and the HTTP status, never a body.

## What is not collected

Forks, private repositories without `include_private`, user-account repositories without `personal_namespaces: "collect"`, repositories listed in the atlas's `collect/github/exclude.json`, and new empty repositories (no default branch). A skipped repository is never also reported as not seen: the forge returned it. An existing entity of a skipped repository is left untouched, and the run names it in a warning by repository ID only (or in the skipped list, on a redaction or schema error). Archived repositories are collected, `archived: true`, and a new entity starts as `lifecycle: legacy`, listed in `unconfirmed`.

Then, as for every collection: `atlas index && atlas validate && atlas scan`, and a merge request with the `atlas/log.md` entry.
