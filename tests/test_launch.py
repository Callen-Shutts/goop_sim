"""Launch smoke test: start the real game through its entry point, the way a player does, let it run
for a couple of seconds headless, and check that it quits cleanly.

This covers what the unit tests don't see: main.py, the window setup and the first frames of the
real game loop. tools/check.py runs the same command again from the built wheel in a fresh venv.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.e2e

SRC = Path(__file__).resolve().parents[1] / "src"
FRAMES = 120


def test_game_launches_runs_and_quits_cleanly(tmp_path):
    env = {
        **os.environ,
        "SDL_VIDEODRIVER": "dummy",
        "SDL_AUDIODRIVER": "dummy",
        "PYTHONPATH": os.pathsep.join(filter(None, [str(SRC), os.environ.get("PYTHONPATH")])),
    }
    result = subprocess.run(
        [sys.executable, "-m", "goop_sim", "--frames", str(FRAMES)],
        check=False,
        env=env,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, f"exit {result.returncode}\n{result.stdout}\n{result.stderr}"
    assert "Traceback" not in result.stderr
