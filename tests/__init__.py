"""Tests of okf-atlas. Every value is fictional; the atlas they run on is
tests/fixtures/example-atlas (set as $OKF_ATLAS_ROOT for the whole run)."""
import os
from pathlib import Path

FIXTURE_ATLAS = Path(__file__).resolve().parent / "fixtures" / "example-atlas"
os.environ["OKF_ATLAS_ROOT"] = str(FIXTURE_ATLAS)
