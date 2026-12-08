"""GitLab collector: `repo` entities from the GitLab projects API (ADR 0007).

Run from the repository root: `python3 -m collect.gitlab --help`.

* `api`: the only module that talks to GitLab, through `glab api`, GET only.
* `mapping`: pure functions from API dicts to observations (no network, tested).
* `config`: the committed data files `exclude.json`, `not-person-names.json` and
  `kind-by-group.json`, validated at load.
* `collector`: the run (fetch, map, `collect.lib.run.Run`, report, log) and the CLI.
"""
