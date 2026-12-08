"""Tests of the collectors. They run on the fictional atlas of tests/fixtures/."""
from pathlib import Path

from okf_atlas.collect.lib import paths

FIXTURE_ATLAS = Path(__file__).resolve().parents[1] / "fixtures" / "example-atlas"
paths.set_root(FIXTURE_ATLAS)
