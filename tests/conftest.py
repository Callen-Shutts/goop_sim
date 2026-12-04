import os

import pytest

os.environ["SDL_AUDIODRIVER"] = "dummy"  # no music out of the speakers while testing


@pytest.fixture(autouse=True)
def _isolated_data_dir(tmp_path, monkeypatch):
    """Saves and preferences written by any test go to a temp folder, never the player's own."""
    monkeypatch.setenv("GOOP_DATA_DIR", str(tmp_path / "goop_data"))
