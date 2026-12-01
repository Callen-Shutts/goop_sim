"""Launch smoke test: start the game through its real entry point, as a separate process, and run
`--smoke-test` (the title screen, a new run, the store and a save/load round trip, headless, with
saves in a temporary folder).

tests/test_release.py runs the same smoke in-process; this one also covers `python -m goop_sim`,
the argument parsing and a fresh interpreter. tools/check.py runs it again from the built wheel in
a fresh venv, and tools/release.py from the packaged exe.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.e2e

SRC = Path(__file__).resolve().parents[1] / "src"


def test_game_launches_runs_every_screen_and_quits_cleanly(tmp_path):
    env = {
        **os.environ,
        "SDL_VIDEODRIVER": "dummy",
        "SDL_AUDIODRIVER": "dummy",
        "PYTHONPATH": os.pathsep.join(filter(None, [str(SRC), os.environ.get("PYTHONPATH")])),
    }
    result = subprocess.run(
        [sys.executable, "-m", "goop_sim", "--smoke-test"],
        check=False,
        env=env,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, f"exit {result.returncode}\n{result.stdout}\n{result.stderr}"
    assert "Traceback" not in result.stderr
