# Link layer

The format of a link layer (ADR 0012, amendment of 2026-12-20), version **1**. A link layer
holds relations between entities of atlases that may not cite each other: its two ends are both
qualified, and it is kept outside every atlas, in its own repository or folder. `atlas home links
install <source>` installs it into `<home>/links/<name>/`; `atlas home lookup` merges its
relations with those of the installed atlases, in both directions. `okf_atlas/home/links.py` is
the reference implementation, and `atlas home links check <source>` runs the checks below
without installing.

## 1. File

One JSON file, `links.json` (UTF-8). A source names the file, or a folder that holds it, as a
path, a `file://` URL, `s3://<bucket>/<prefix>` (through the AWS CLI, `--profile`) or `https://`.

```json
{
  "link_layer": 1,
  "name": "example-links",
  "atlases": {
    "example-atlas": {"name": "team", "rank": 1, "side": "alpha"},
    "second-atlas": {"name": "own", "rank": 1, "side": "beta"}
  },
  "relations": [
    {
      "source": "second-atlas:repo/example-group/tools/fleetboard",
      "field": "part_of",
      "target": "example-atlas:product/fleetboard-suite",
      "note": "The same application, listed in both atlases."
    }
  ]
}
```

| Key | Meaning |
| --- | --- |
| `link_layer` | this format, the integer `1` |
| `name` | the name of the layer: lowercase letters, digits and hyphens; its folder in the home |
| `atlases` | every atlas the relations name, each with its zone (`name`, `rank`, optional `side`, as in `atlas.json`); at least two |
| `relations` | the relations, a non-empty list |
| `relations[].source`, `relations[].target` | `<atlas>:<id>`, an entity of an atlas listed in `atlases` |
| `relations[].field` | a relation field (`x-relation`) of the source's type in the engine schemas |
| `relations[].note` | optional free text, for the people who maintain the layer |

## 2. Checks

`install` and `check` refuse the whole file, and say every problem, when:

- a key is missing or unknown, `link_layer` is not `1`, or `name` is malformed;
- `atlases` names fewer than two atlases, or a zone is malformed;
- an end is not qualified (`<atlas>:<id>`), its ID breaks the ID grammar of `export-format.md`
  §3, or its atlas is not listed in `atlases`;
- both ends are in the same atlas: such a relation belongs in that atlas;
- `field` is not a relation of the source's type, or the target's type is not one that field
  allows (the `x-relation` list of the engine schemas);
- the same (`source`, `field`, `target`) appears twice.

The ends are not checked against the atlases: an atlas may not be installed where the layer is.
A target whose atlas is not installed is shown as "not installed here" by `lookup`, never as
an error. When an installed atlas declares a zone that differs from the one the layer gives it,
`install` warns.

## 3. Zone

The zone of a layer is the most restricted zone of its atlases (highest rank; on a tie, a zone
with a side). Its facts may be written only where the facts of every one of its atlases may
flow: a layer between two sides flows into no zone of either side. The generated `AGENTS.md`
of the home says, for each installed atlas and layer, the installed zones it may flow into.

## 4. Installed layer

```text
<home>/links/<name>/
├── links.json       the file as read, read-only
└── installed.json   name, source, sha256, installed_at, checked_at, relations, zone, zones
```

`atlas home update` reads each installed layer again from its recorded source. `atlas home
links uninstall <name>` removes its folder.
