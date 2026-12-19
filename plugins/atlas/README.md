# Plugin `atlas`

The Claude Code plugin of okf-atlas (ADR 0001, amendment of 2026-12-08). It works on any atlas: one installed in the atlas home of the machine (ADR 0012, `~/.config/okf-atlas/`), or the folder that holds `atlas.json`, found from `--atlas`/`--root`, `$OKF_ATLAS_ROOT`, the working directory, or the linked repositories of the nearest `context.json`.

| Part | Use |
|---|---|
| `/atlas:lookup <name>` | A name to the entities of the installed atlases: citation, zone, facts, local clone, relations across atlases and link layers (`atlas home lookup`, ADR 0012). |
| `/atlas:repos resolve\|add\|remove\|scan\|check` | The per-machine map of `repo` entities to local clones, `local-repos.json` (ADR 0010): in the home for an installed atlas, so it works from any folder. |
| agent `repo-to-atlas` | Reads local clones and completes the hand-written fields and body of their existing `repo` entities; never creates one (ADR 0007). |
| `/atlas:repo-onboard <forge path or clone> [replaces <repo> ...]` | A new repository in one pass: forge collector, hand-written part, replaced repositories, checks, merge or pull request, each outward step confirmed first. |

## Install

```bash
claude plugin marketplace add rubijn/okf-atlas      # this repository is also a marketplace
claude plugin install atlas@okf-atlas
```

The plugin calls the `atlas` command of the engine: install it in the same environment (`pip install git+https://github.com/rubijn/okf-atlas@<tag>`). The plugin version follows the engine tags.

## Stale-install hook (opt-in)

A `SessionStart` hook prints one line per atlas of the home whose last check is more than 7 days old. It is silent unless `OKF_ATLAS_HOME_HOOK=1` is set, in the shell or in the `env` of the Claude Code settings:

```json
{ "env": { "OKF_ATLAS_HOME_HOOK": "1" } }
```

It reads only `installed.json`; it never downloads anything. `atlas home update` refreshes the installs.
