# ADR 0010: Local paths

- Status: Accepted
- Date: 2026-11-12

## Context

Notes about repositories often record where the repository is cloned: an absolute path in the frontmatter, in a links section, or as the key a tool uses to find an existing note. These paths are specific to one machine and one person. They are useless to another admin, misleading to an agent on another workstation, and they expose a user name.

Agents still need to find the clone of a repository on the machine they run on.

## Decision

1. **No local path in any entity**, in the frontmatter or in the body. The secret scan (`atlas scan`, rule `local-path`) rejects absolute paths into a user home (ADR 0005).
2. **`local-repos.json`** at the root of the atlas repository maps a `repo` entity ID to the path of its clone on the current machine. It is git-ignored and specific to each machine.

   ```json
   {
     "repo/example-group/tools/fleetboard": "/path/to/fleetboard",
     "repo/example-group/portal/fleetboard-api": [
       "/path/to/fleetboard-api",
       "/path/to/another-checkout"
     ]
   }
   ```

   A value is one path, or a list of paths when several checkouts exist; the first is the canonical one.
3. **`local-repos.example.json`** is committed as the model, with fictional IDs and placeholder paths.
4. **The file is not a list of linked repositories.** A project's list of the few repositories it links to is a different file with a different purpose; `local-repos.json` maps up to every `repo` entity of the atlas.
5. **A tool, not a person, reads and edits the file** (not built in the engine yet; the Claude plugin `atlas` is to hold it). It:
   - resolves an entity ID (or a name or alias, through `index/names.json`) to a local path, and a local path to an entity ID;
   - adds or removes an entry after checking that the path is a Git repository whose remote matches the entity's `resource`, and writes only after confirmation;
   - can scan a folder and propose entries by matching remotes against `index/catalog.jsonl`;
   - reports entries whose path no longer exists or whose entity was renamed, using `aliases`;
   - never writes a path into the atlas.
6. **Collectors do not depend on local clones** (ADR 0007). `local-repos.json` serves agents that need to read or change code.

## Consequences

- Each admin builds a `local-repos.json` once; the scan mode makes this a single command.
- The file can drift from the disk; the check mode is the remedy.
- A repository transferred on its forge changes ID; the tool follows `aliases`.
- Repositories that exist only locally, without a forge remote, have no entity and cannot be mapped.
- A path never appears in an entity, the index, a log entry, an export or a merge request.

## Rejected options

- **Keeping the local path in the entity.** It makes the entity unshareable and exposes a user name.
- **One environment variable per repository.** It does not scale to hundreds of entries.
- **A path convention (`~/<forge-path>`).** Clones sit under different roots, with several checkouts of the same remote.

## Amendments

### 2026-12-19 — `local-repos.json` of an installed atlas lives in the atlas home (ADR 0012)

Decision 2 put `local-repos.json` at the root of the atlas repository, so it was found only from inside that clone. When the atlas is installed in the atlas home of the machine (ADR 0012), the file is `<home>/<atlas>/local-repos.json`, by default `~/.config/okf-atlas/<atlas>/local-repos.json`. Format, the rules of decision 5 and the example of decision 3 are unchanged. `atlas home install` offers to move an existing root file and leaves the one-line pointer `{"$moved_to": "<new path>"}` until the next `atlas home update`. An atlas that is not installed keeps the root file, git-ignored.
