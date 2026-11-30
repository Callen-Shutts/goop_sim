"""Player preferences kept between launches (settings.json in the game's data folder): the UI
scale and whether the game starts fullscreen. No pygame here."""

import json
import os

from goop_sim import settings
from goop_sim.run.saves import data_dir

DEFAULTS = {"ui_scale": settings.UI_SCALE, "fullscreen": settings.FULLSCREEN}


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
        if isinstance(saved.get("fullscreen"), bool):
            prefs["fullscreen"] = saved["fullscreen"]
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
