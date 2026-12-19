# ADR 0012: Atlas home

- Status: Accepted
- Date: 2026-12-19

## Context

An agent learns about an atlas only when it runs inside the atlas repository, or when a project lists the atlas among its linked repositories. Started anywhere else, in a clone of one of the repositories the atlas describes, or in a new folder, it does not know that the atlas exists. It guesses, or the user pastes paths.

People who use atlases often run several coding agents (Claude Code, Codex, Gemini CLI) and read more than one atlas, for example `example-atlas` for work and `second-atlas` for their own projects. Each agent has a user-level instruction file that it reads at every start.

The exports (ADR 0006, `export-format.md`) already hold what an agent needs: the entities with their bodies in the private export, `index/` with names and relations, the catalogue. ADR 0010 put the map of local clones, `local-repos.json`, at the root of each atlas clone, so it too is only found from inside that clone.

## Decision

1. **One atlas home per machine.** `~/.config/okf-atlas/`, or the folder `$OKF_ATLAS_HOME` names, created with mode `0700`:

   ```text
   ~/.config/okf-atlas/
   ├── AGENTS.md                 generated: installed atlases and the lookup protocol
   ├── okf/                      engine documents at the installed engine version
   ├── example-atlas/            one folder per installed atlas, named by its `atlas` key
   │   ├── current -> versions/2026.12.19.4
   │   ├── versions/<version>/   an extracted export, read-only
   │   ├── installed.json        version, channel, archive_sha256, installed_at, checked_at, source
   │   └── local-repos.json      repo entity ID -> local clone(s)
   └── second-atlas/
   ```

   `okf/` holds `entity-writing-guide.md`, `export-format.md`, `consumer-contract.md`, `log-format.md` and the engine ADRs. `atlas home install` refuses a home inside a Git working tree or inside a folder a sync client owns (iCloud Drive, Dropbox, OneDrive, Google Drive): the home holds private exports and stays on the machine. Other files in the home are left alone.

2. **Content: the full export.** A private install is the private export unchanged: entities with their bodies, `index/` (names, relations, catalogue), `catalogue.json`. A public export installs too; its lookup then says that bodies and private fields are not available. Whoever installs a private export already holds the same data in the atlas clone or is entitled to the private prefix of the bucket.

3. **Sources.** `atlas home install <source>` reads the folder `atlas exports` wrote, or one channel folder of it, given as a path or a `file://` URL; `s3://<bucket>[/<prefix>]`, through the AWS CLI and a named profile (`--profile`), so that the engine stays on the standard library and never sees a credential; or `https://`, with no credential in the URL. The engine holds no bucket, account or host. Every install applies the checks of `export-format.md` §1 and §2: `format`, MAJOR version, `atlas`, `export` and `version` of the descriptor and of the manifest, the SHA-256 and size of the archive, and safe extraction (no absolute path, no `..`, no link). The switch of `current` is atomic (a symlink replaced by rename). `update` keeps the last three versions.

4. **Agents.** The generated `AGENTS.md` lists the installed atlases (key, citation prefix, version, channel, date) and gives the lookup protocol in imperative form: run `atlas home lookup <name>` (or read `index/names.json`) when the user names a tool, repository, service, product, account, site, deployment or alert; read the entity and cite it `<atlas>:<id>`; read the listed clone's `AGENTS.md` or `CLAUDE.md`, then its `docs/okf/`, then the code, read-only unless asked; follow relations; check `status`, `unconfirmed`, `stale_after`, `verified` and the install age; never edit the home; never copy a body, a non-publishable field or a local path to a public-bound place. `install` writes a managed block between `<!-- okf-atlas:begin -->` and `<!-- okf-atlas:end -->` into `~/.claude/CLAUDE.md` (an `@` import of the generated file), `~/.codex/AGENTS.md` and `~/.gemini/GEMINI.md` (two lines telling the agent to read it). It does so only for the files that exist, after showing the diff and getting a yes; `--no-agent-files` skips it; `uninstall` of the last atlas removes it. The block holds no fact.

5. **`local-repos.json` moves into the home** (amends ADR 0010 decision 2). The map of an installed atlas is `<home>/<atlas>/local-repos.json`: same format and same rules (written only through `/atlas:repos`, after confirmation, each remote checked against the entity's `resource`). `install` offers to move an existing root file; once moved, the root file holds the one-line pointer `{"$moved_to": "<new path>"}` until the next `update` removes it. `update` proposes the new ID of an entry whose ID became an alias, and rewrites it after a yes. An atlas that is not installed keeps the root file of ADR 0010.

6. **Freshness without a daemon.** An install whose last check (`checked_at`, written by `install` and `update`) is more than 7 days old is stale. `atlas home status`, `atlas home lookup` and the generated `AGENTS.md` say so, and an opt-in `SessionStart` hook of the plugin `atlas` prints it at the start of a session. Nothing downloads in the background.

## Consequences

- Any agent on the machine answers "what is X, and where is its clone?" from any folder, with a citation, without opening an atlas repository and without a project's list of linked repositories.
- A private export sits outside the atlas clone, in a folder of mode `0700` that no Git repository and no sync client sees. Losing the machine loses no more than losing the clone did.
- The answers are only as fresh as the last `update`; the 7-day signal makes the age visible.
- The agent files of the user gain a two-line block, which the user approves once.
- Tools that read `local-repos.json` look in the home first, then at the atlas root (the plugin `atlas` does both).

## Rejected options

- **`~/.okf-atlas/`.** Another dot folder in the home directory; `~/.config/` is where user configuration and per-user tool data already go, and it can be moved with `$OKF_ATLAS_HOME`.
- **Copying facts into the agent files.** They would go stale with no signal, and the private part would sit in files that are often synced or versioned. The block only points to the home.
- **The atlas clone as the only source of truth on the machine.** It needs an admin's checkout and a pull before every question, and it has no stable path for an agent started elsewhere.
- **A background update.** A daemon or scheduled download needs credentials at rest and fails silently; an explicit `update` and a visible age are simpler.
