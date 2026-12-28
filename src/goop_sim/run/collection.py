"""The player's collection of rare cards, kept across every run (collection.json in the game's
data folder). No pygame here.

A run counts the rares it buys itself (`RunState.rares`), so the file is a copy that can always
be brought up to date: `record` keeps, per run, the most copies of each card that run has held.
Reloading a save and buying the same card again therefore adds nothing, and a write that failed
is made good by the next one.
"""

import contextlib
import json
import os
import random
from collections import Counter
from dataclasses import dataclass, field

from goop_sim.content.archetypes import RARITIES, sold, tier
from goop_sim.content.upgrades import TYPES
from goop_sim.run.saves import data_dir

FILE_VERSION = 1
RARE = RARITIES[-1]
WIN_CHOICES = 3  # missing cards offered for winning a run


@dataclass(frozen=True)
class RareCard:
    """One entry of the collection: an archetype or an upgrade that can be rare."""

    key: str
    title: str
    kind: str  # the unit's kind, or the kind an upgrade is drawn on
    blurb: str
    upgrade: bool = False


def rare_cards() -> list[RareCard]:
    """Everything the store can sell as a rare: equipment, then upgrades."""
    units = [
        RareCard(a.key, a.title, a.kind, a.blurb)
        for a in sold(rarity=RARE)
        if tier(a.max_rarity) >= tier(RARE)
    ]
    return units + [RareCard(t.key, t.title, t.kinds[0], t.blurb, upgrade=True) for t in TYPES]


@dataclass
class Collection:
    runs: dict[str, dict[str, int]] = field(default_factory=dict)  # run id -> card key -> copies bought
    rewards: dict[str, str] = field(default_factory=dict)  # run id -> the card its win gave

    @property
    def counts(self) -> Counter:
        """Copies collected of each card still in the game."""
        total: Counter = Counter(self.rewards.values())
        for bought in self.runs.values():
            total.update(bought)
        known = {c.key for c in rare_cards()}
        return Counter({k: n for k, n in total.items() if k in known})

    def missing(self) -> list[RareCard]:
        counts = self.counts
        return [c for c in rare_cards() if not counts[c.key]]

    def win_choices(self, run) -> list[RareCard]:
        """Up to WIN_CHOICES missing cards for winning `run`; none once it has given its card.
        Drawn from the run's id, not its rng: the store must not depend on the collection."""
        if run.run_id in self.rewards:
            return []
        missing = self.missing()
        return random.Random(run.run_id).sample(missing, min(WIN_CHOICES, len(missing)))


def path():
    return data_dir() / "collection.json"


def _parse(data) -> Collection:
    """Raises ValueError if `data` isn't a collection."""
    if not isinstance(data, dict) or not isinstance(data.get("runs"), dict):
        raise ValueError("not a collection")
    runs = {}
    for run_id, bought in data["runs"].items():
        if not isinstance(bought, dict) or not all(type(n) is int and n > 0 for n in bought.values()):
            raise ValueError("bad run entry")
        runs[run_id] = bought
    rewards = data.get("rewards", {})
    if not isinstance(rewards, dict) or not all(isinstance(k, str) for k in rewards.values()):
        raise ValueError("bad rewards")
    return Collection(runs, rewards)


def load() -> Collection:
    """The saved collection; empty if there is none. A damaged file is set aside, not overwritten."""
    try:
        return _parse(json.loads(path().read_text(encoding="utf-8")))
    except OSError:
        return Collection()
    except ValueError:
        with contextlib.suppress(OSError):
            os.replace(path(), path().with_suffix(".damaged"))
        return Collection()


def _save(collection: Collection) -> None:
    """Atomic. Failing to write is not an error worth stopping the game for."""
    try:
        target = path()
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".tmp")
        data = {"version": FILE_VERSION, "runs": collection.runs, "rewards": collection.rewards}
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, target)
    except OSError:
        pass


def record(run) -> Collection:
    """Bring the collection up to date with the rares `run` has bought. The tutorial never counts."""
    collection = load()
    if run.tutorial or not run.rares:
        return collection
    had = collection.runs.get(run.run_id, {})
    now = {k: max(had.get(k, 0), run.rares.get(k, 0)) for k in {*had, *run.rares}}
    if now != had:
        collection.runs[run.run_id] = now
        _save(collection)
    return collection


def reward(run, key: str) -> Collection:
    """Add the card picked for winning `run`. One per run, however often the win is reloaded."""
    collection = load()
    if run.run_id not in collection.rewards:
        collection.rewards[run.run_id] = key
        _save(collection)
    return collection
