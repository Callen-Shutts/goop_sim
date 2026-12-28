"""Save slots: one autosave plus three manual slots, each a file in the game's data folder.

A save file is two pickles back to back: a small header (format version and a summary for the
LOAD list, readable without loading the run) and the payload (the whole RunState plus a scene
record saying which screen it was on). pickle keeps the object graph, so pipes still point at
the same units after loading. Files are only ever read from the game's own folder.

No pygame here: the scenes decide what goes in the scene record.
"""

import os
import pickle
import time
from dataclasses import dataclass
from pathlib import Path

# Bump whenever a change to run/, content/ or sim/ changes what a RunState holds. 4: product traits,
# molecule sizes, crystallisers and membranes. 3: one inlet per raw material, bought feeds. 2:
# distillation columns, decanters, steam.
SAVE_VERSION = 4
STILL_LOADS = (3,)  # older versions whose runs load as they are: what they lack has defaults
MAGIC = "goop_sim save"
AUTOSAVE = "autosave"
MANUAL = ("slot1", "slot2", "slot3")
SLOTS = (AUTOSAVE, *MANUAL)
LABELS = {AUTOSAVE: "AUTOSAVE", "slot1": "SLOT 1", "slot2": "SLOT 2", "slot3": "SLOT 3"}


class SaveError(Exception):
    """A save can't be loaded: missing, from another version, or damaged."""


def data_dir() -> Path:
    """Where the game keeps its files: GOOP_DATA_DIR if set (tests use this), else
    %APPDATA%\\goop_sim on Windows, ~/.local/share/goop_sim elsewhere."""
    if os.environ.get("GOOP_DATA_DIR"):
        return Path(os.environ["GOOP_DATA_DIR"])
    if os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / "goop_sim"
    return Path.home() / ".local" / "share" / "goop_sim"


def save_dir() -> Path:
    return data_dir() / "saves"


def path_of(slot: str) -> Path:
    if slot not in SLOTS:
        raise ValueError(f"unknown save slot {slot!r}")
    return save_dir() / f"{slot}.sav"


@dataclass
class SlotInfo:
    """What the LOAD list shows for one slot."""

    slot: str
    status: str  # "ok", "empty", "incompatible" (other version) or "damaged"
    level: int = 0
    money: int = 0
    seed: int = 0
    scene: str = ""  # "play", "store" or "win"
    saved_at: float = 0.0  # time.time()

    @property
    def ok(self) -> bool:
        return self.status == "ok"

    @property
    def label(self) -> str:
        return LABELS[self.slot]

    @property
    def where(self) -> str:
        return {"store": "STORE", "win": "WON"}.get(self.scene, "PLANT")

    @property
    def summary(self) -> str:
        """'CONTRACT 4 · STORE · $1,240' or the reason it can't be loaded."""
        if self.status == "empty":
            return "EMPTY"
        if self.status == "incompatible":
            return "INCOMPATIBLE (OLDER VERSION)"
        if self.status == "damaged":
            return "DAMAGED SAVE"
        return f"CONTRACT {self.level} · {self.where} · ${self.money:,}"


def age_text(saved_at: float, now: float | None = None) -> str:
    """'just now', '5 min ago', '3 h ago', '2 days ago'."""
    secs = max(0.0, (time.time() if now is None else now) - saved_at)
    if secs < 60:
        return "just now"
    if secs < 3600:
        return f"{int(secs // 60)} min ago"
    if secs < 86400:
        return f"{int(secs // 3600)} h ago"
    days = int(secs // 86400)
    return f"{days} day{'s' if days > 1 else ''} ago"


def write(slot: str, run, scene: dict | None = None) -> SlotInfo:
    """Save `run` (a RunState) and the scene record to `slot`. Atomic: the old file stays intact
    until the new one is fully written. A background feed sizing still running is not waited
    for; RunState drops it when pickled and loading starts it again."""
    scene = dict(scene or {"scene": "play"})
    meta = {
        "level": run.level,
        "money": run.money,
        "seed": run.seed,
        "scene": scene.get("scene", "play"),
        "saved_at": time.time(),
    }
    header = {"magic": MAGIC, "version": SAVE_VERSION, "meta": meta}
    target = path_of(slot)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    payload = pickle.dumps({"run": run, "scene": scene}, protocol=pickle.HIGHEST_PROTOCOL)
    with open(tmp, "wb") as f:
        pickle.dump(header, f, protocol=pickle.HIGHEST_PROTOCOL)
        f.write(payload)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, target)
    return SlotInfo(slot, "ok", **meta)


def _header(f) -> dict:
    header = pickle.load(f)
    if not isinstance(header, dict) or header.get("magic") != MAGIC:
        raise SaveError("not a goop_sim save")
    return header


def read_meta(slot: str) -> SlotInfo:
    """The slot's summary, without loading the run."""
    path = path_of(slot)
    if not path.exists():
        return SlotInfo(slot, "empty")
    try:
        with open(path, "rb") as f:
            header = _header(f)
        if header.get("version") not in (SAVE_VERSION, *STILL_LOADS):
            return SlotInfo(slot, "incompatible")
        return SlotInfo(slot, "ok", **header["meta"])
    except Exception:
        return SlotInfo(slot, "damaged")


def list_slots() -> list[SlotInfo]:
    return [read_meta(s) for s in SLOTS]


def newest() -> SlotInfo | None:
    """The most recently written loadable save (what CONTINUE loads)."""
    good = [info for info in list_slots() if info.ok]
    return max(good, key=lambda info: info.saved_at) if good else None


def load(slot: str):
    """(RunState, scene record) from `slot`. Raises SaveError if it can't be loaded."""
    path = path_of(slot)
    if not path.exists():
        raise SaveError(f"{LABELS[slot]} is empty")
    try:
        with open(path, "rb") as f:
            header = _header(f)
            if header.get("version") not in (SAVE_VERSION, *STILL_LOADS):
                raise SaveError(f"{LABELS[slot]} is from another version of the game")
            payload = pickle.load(f)
    except SaveError:
        raise
    except Exception as exc:
        raise SaveError(f"{LABELS[slot]} is damaged") from exc
    run = payload["run"]
    run.resume()
    return run, payload.get("scene") or {"scene": "play"}


def delete(slot: str) -> None:
    path_of(slot).unlink(missing_ok=True)
