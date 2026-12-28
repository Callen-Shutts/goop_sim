"""Player preferences kept between launches (settings.json in the game's data folder): the UI
scale, whether the game starts fullscreen, the music volume (0-10), and whether the tutorial has been started (the first
launch opens it). No pygame here."""

import json
import os

from goop_sim import settings
from goop_sim.run.saves import data_dir

DEFAULTS = {
    "ui_scale": settings.UI_SCALE,
    "fullscreen": settings.FULLSCREEN,
    "tutorial_seen": False,
    "music_volume": 6,
}


def path():
    return data_dir() / "settings.json"


def load() -> dict:
    """Saved preferences over the defaults; a missing or broken file gives the defaults."""
    prefs = dict(DEFAULTS)
    try:
        saved = json.loads(path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return prefs
    if isinstance(saved, dict):
        scale = saved.get("ui_scale")
        if scale is None or isinstance(scale, (int, float)):
            lo, hi = settings.UI_SCALE_RANGE
            prefs["ui_scale"] = None if scale is None else min(hi, max(lo, float(scale)))
        for key in ("fullscreen", "tutorial_seen"):
            if isinstance(saved.get(key), bool):
                prefs[key] = saved[key]
        volume = saved.get("music_volume")
        if isinstance(volume, int) and not isinstance(volume, bool):
            prefs["music_volume"] = min(10, max(0, volume))
    return prefs


def save(**changes) -> None:
    """Update some preferences. Failing to write is not an error worth stopping the game for."""
    prefs = load()
    prefs.update({k: v for k, v in changes.items() if k in DEFAULTS})
    try:
        target = path()
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps(prefs, indent=2), encoding="utf-8")
        os.replace(tmp, target)
    except OSError:
        pass
