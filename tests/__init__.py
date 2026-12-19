"""Tests of okf-atlas. Every value is fictional; the atlas they run on is
tests/fixtures/example-atlas (set as $OKF_ATLAS_ROOT for the whole run).

The atlas home and the agent files of this machine are never read nor written: the whole run
gets an empty temporary $OKF_ATLAS_HOME and $HOME (ADR 0012), which tests replace as they need."""
import atexit
import os
import shutil
import tempfile
from pathlib import Path

FIXTURE_ATLAS = Path(__file__).resolve().parent / "fixtures" / "example-atlas"
os.environ["OKF_ATLAS_ROOT"] = str(FIXTURE_ATLAS)

_SANDBOX = Path(tempfile.mkdtemp(prefix="okf-atlas-tests-")).resolve()
atexit.register(shutil.rmtree, _SANDBOX, True)
os.environ["OKF_ATLAS_HOME"] = str(_SANDBOX / "home")
os.environ["HOME"] = str(_SANDBOX / "user")
for _var in ("CLAUDE_CONFIG_DIR", "CODEX_HOME"):
    os.environ.pop(_var, None)
