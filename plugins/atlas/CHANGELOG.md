# Changelog — atlas

Versions follow semver and must match the `atlas` entry in `.claude-plugin/marketplace.json` at
the repository root.

## 0.3.2

- Agent `repo-to-atlas` and skill `repo-onboard`: the engine is found with `atlas engine-path`,
  so an engine installed with `uv tool` or `pipx` works (needs engine 0.3.2).
- Both write one `Edit` entry in `atlas/log.md` for the hand-written changes (engine ADR 0002,
  amendment of 2026-12-28).
- Agent `repo-to-atlas`: says why `generated` is left as it is (engine ADR 0004, amendment of
  2026-12-28).

## 0.3.1

- Skill `repo-onboard`: the GitLab collector runs without `--group` when the forge entry of
  `atlas.json` lists `groups` or `users`. With an engine that lacks the matching fix, `--group`
  listed every user of a shared host and did not end.

## 0.3.0

- Skill `lookup`: relations across atlases and through link layers, both ways, with their
  source (`via`); a target whose atlas is not installed is said as such; the zone of each
  entity, and the zone rule before writing into a repository (engine ADR 0012, amendment of
  2026-12-20). It replaces the "public-bound place" rule.

## 0.2.0

- New skill `lookup` (`/atlas:lookup <name>`): answers from the atlases installed in the atlas
  home (engine ADR 0012, `atlas home lookup`), with citation, clone and relations.
- Skill `repos`: an atlas installed in the home is read and written there first
  (`<home>/<atlas>/local-repos.json`, the installed catalogue), so every mode works outside an
  atlas clone; `--atlas` also takes an installed key; the pointer left at the root by
  `atlas home install` is followed.
- Opt-in `SessionStart` hook: a stale-install line when `OKF_ATLAS_HOME_HOOK=1`.

## 0.1.1

- `CHANGELOG.md` added; no behaviour change.

## 0.1.0

- First version: skills `repos` (map repo entities to local clones through `local-repos.json`)
  and `repo-onboard` (onboard a repository end to end), agent `repo-to-atlas` (complete a `repo`
  entity from its clone).
