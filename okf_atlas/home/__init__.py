"""The atlas home: the exports of one or more atlases, installed once per machine (ADR 0012).

    <home>/                       $OKF_ATLAS_HOME, else ~/.config/okf-atlas (mode 0700)
    ├── AGENTS.md                 generated: the installed atlases and the lookup protocol
    ├── okf/                      the engine documents, at the installed engine version
    └── <atlas>/                  one folder per installed atlas, named by its `atlas` key
        ├── current -> versions/<version>
        ├── versions/<version>/   an extracted export, read-only
        ├── installed.json        version, channel, archive sha256, dates, source
        └── local-repos.json      repo entity ID -> local clone(s) (ADR 0010, ADR 0012)

`atlas home install|update|status|lookup|uninstall` (`okf_atlas/home/cli.py`).
"""
