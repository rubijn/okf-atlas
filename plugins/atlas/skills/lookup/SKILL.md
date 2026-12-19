---
name: lookup
description: Look a name up in the technical atlases installed on this machine (the atlas home, okf-atlas ADR 0012) and answer with the entity, its citation, its zone, its local clone and its relations, across atlases and link layers. Use when the user names a tool, repository, service, product, cloud account, hosting site, deployment or alert and asks what it is, where it runs, who owns it, what depends on it or where its clone is, or when the user runs /atlas:lookup.
argument-hint: <name|id|citation> [--atlas KEY]
allowed-tools: ["Read", "Bash(atlas home lookup:*)", "Bash(atlas home status:*)", "Bash(python3 -m okf_atlas home lookup:*)", "Bash(python3 -m okf_atlas home status:*)"]
---

Answer from the atlases installed in the atlas home of this machine: `$OKF_ATLAS_HOME`, else
`~/.config/okf-atlas/`. Its generated `AGENTS.md` lists them and holds the full protocol.

1. Run `atlas home lookup "$ARGUMENTS" --json` (or `python3 -m okf_atlas home lookup ...` when
   `atlas` is not on PATH). No argument: ask which name, and stop. No atlas installed: say so
   and give `atlas home install <source>`; stop.
2. No hit: say so, and try once with a shorter form of the name (its last word, without a
   suffix such as `-api` or `-prod`). Several hits: list them with their citations and ask
   which one, unless the question settles it.
3. Read `entity_file` (the Markdown entity, body included). For a public install
   (`body_available` false) say that the body and the private fields are not available here.
4. Answer, citing `<atlas>:<id>` (the `citation`) for every fact taken from the atlas.
   - Give the clone path from `clones` when asked where the code is; a path marked missing,
     or "not cloned here", is said as such. To record a clone, use `/atlas:repos add`.
   - Follow `relations_out` and `relations_in` when the question is about what runs where,
     what depends on what, or who owns it: look each related `citation` up the same way. They
     merge every installed atlas and link layer, both ways. Say where each relation comes from:
     `via` is the atlas that holds it, or `links:<name>` for a link layer. A relation whose
     `installed` is false points to an atlas not installed here: name the citation and say
     so, never guess what it is. `found` false means its atlas is installed but has no such
     entity (renamed or removed): say so.
   - `status: draft`, fields in `unconfirmed`, a past `stale_after` (`entity_stale`) and a
     stale install (`install_stale`) are said next to the facts they touch. For a stale
     install, suggest `atlas home update`.
5. To go into the code, read the clone's `AGENTS.md` or `CLAUDE.md`, then its `docs/okf/`,
   then the code. Read-only unless the user asks for a change there.

6. `zone` is the zone of the entity's atlas (`declared` false: none declared, treated as the
   most restricted installed). Show it when the answer is meant to be written somewhere.

## Before writing anything from the answer into a repository

Find the repository's zone: the zone of the atlas that holds its repo entity
(`/atlas:repos resolve <path>`, then look the entity up; the least restricted when several
atlases hold it), or ask the user when none does. Write there nothing (name, ID, citation,
body, fact) from an atlas or link layer whose zone may not flow into it: rank not higher, and
no side or the same side. The home's `AGENTS.md` has the table of where each source may flow.

## Never

- Edit, move or delete anything in the atlas home.
- Write a local path from the home, or an export hash, into any repository.
- Guess an atlas for an unknown citation prefix, or write a bare `atlas:` citation.
