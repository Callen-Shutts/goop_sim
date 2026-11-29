"""Upgrades: improve a unit you already own (on the plant or in the inventory) instead of buying
a new one. Each has a rarity that sets how strong it is, a test for which units it fits, a
before -> after preview, and the change itself."""

import random
from dataclasses import dataclass

from goop_sim.content.archetypes import RARITIES, kind_of, roll_rarity, tier
from goop_sim.content.equipment import split_sharpness
from goop_sim.sim.equipment import Equipment, Pump, Reactor, Separator, Tank

MAX_CONVERSION = 0.97
PRICE_SCALE = 1.8  # all upgrade prices (tuned with tools/economy_sim.py)


@dataclass(frozen=True)
class UpgradeType:
    key: str
    title: str
    blurb: str
    kinds: tuple[str, ...]  # unit kinds it fits
    strength: tuple[float, float, float]  # per rarity
    price: tuple[int, int, int]  # per rarity
    min_rarity: str = "common"


TYPES = [
    UpgradeType("upgrade.catalyst", "Catalyst refresh", "Raise one reactor's conversion.", ("reactor",), (0.06, 0.10, 0.15), (220, 320, 460)),
    UpgradeType(
        "upgrade.suppressor", "Side-reaction suppressor", "Stop one reactor making waste.", ("reactor",), (0.0, 0.0, 0.05), (0, 300, 420), "uncommon"
    ),
    UpgradeType("upgrade.retray", "Re-tray", "Sharpen one column's split.", ("column",), (0.6, 0.45, 0.3), (200, 300, 430)),
    UpgradeType("upgrade.impeller", "Bigger impeller", "Raise one pump's top speed.", ("pump",), (1.25, 1.4, 1.6), (150, 220, 320)),
    UpgradeType("upgrade.debottleneck", "Debottleneck", "Raise one reactor's or column's rated flow.", ("reactor", "column"), (1.3, 1.5, 1.8), (200, 300, 430)),
    UpgradeType("upgrade.extension", "Tank extension", "Make one tank bigger.", ("tank",), (1.5, 2.0, 2.5), (120, 180, 260)),
]
UPGRADE_TYPES = {t.key: t for t in TYPES}


@dataclass(eq=False)
class Upgrade:
    """One store item: an upgrade of `type` at `rarity`."""

    type: UpgradeType
    rarity: str

    @property
    def key(self) -> str:
        return self.type.key

    @property
    def title(self) -> str:
        return self.type.title

    @property
    def blurb(self) -> str:
        return self.type.blurb

    @property
    def strength(self) -> float:
        return self.type.strength[tier(self.rarity)]

    @property
    def base_price(self) -> int:
        return int(round(self.type.price[tier(self.rarity)] * PRICE_SCALE / 10) * 10)

    @property
    def effect(self) -> str:
        """What it does, in one line."""
        k, s = self.key, self.strength
        if k == "upgrade.catalyst":
            return f"CONVERSION +{s * 100:.0f} PTS (MAX {MAX_CONVERSION:.0%})"
        if k == "upgrade.suppressor":
            return "REMOVES THE SIDE REACTION" + (f", CONVERSION +{s * 100:.0f} PTS" if s else "")
        if k == "upgrade.retray":
            return f"WRONG-WAY LEAKS x{s:.2f}"
        if k == "upgrade.impeller":
            return f"MAX GPM x{s:.2f}"
        if k == "upgrade.debottleneck":
            return f"RATED GPM x{s:.2f}"
        if k == "upgrade.extension":
            return f"CAPACITY x{s:.1f}"
        return ""

    def fits(self, eq: Equipment) -> bool:
        if kind_of(eq) not in self.type.kinds or eq.fixed:
            return False
        if self.key == "upgrade.catalyst":
            return eq.conversion < MAX_CONVERSION - 1e-9
        if self.key == "upgrade.suppressor":
            return eq.side is not None
        if self.key == "upgrade.retray":
            return any(min(f, 1 - f) > 0.0005 for f in eq.top.values())
        return True

    def preview(self, eq: Equipment) -> str:
        """Before -> after for the stat it changes."""
        k, s = self.key, self.strength
        if k == "upgrade.catalyst":
            return f"CONVERSION {eq.conversion:.0%} -> {min(MAX_CONVERSION, eq.conversion + s):.0%}"
        if k == "upgrade.suppressor":
            extra = f", CONVERSION {eq.conversion:.0%} -> {min(MAX_CONVERSION, eq.conversion + s):.0%}" if s else ""
            return f"SIDE {eq.side.label} -> NONE{extra}"
        if k == "upgrade.retray":
            after = Separator(eq.name, top=_retrayed(eq.top, s))
            return f"SPLIT {split_sharpness(eq):.1%} -> {split_sharpness(after):.1%} CLEAN"
        if k == "upgrade.impeller":
            return f"MAX {eq.max_gpm:.0f} -> {_round10(eq.max_gpm * s):.0f} GPM"
        if k == "upgrade.debottleneck":
            return f"RATED {eq.rated_gpm:.0f} -> {_round10(eq.rated_gpm * s):.0f} GPM"
        if k == "upgrade.extension":
            return f"CAPACITY {eq.capacity_gal:,.0f} -> {_round10(eq.capacity_gal * s):,.0f} GAL"
        return ""

    def apply(self, eq: Equipment) -> None:
        if not self.fits(eq):
            raise ValueError(f"{self.title} does not fit {eq.name}")
        eq.upgrades.append(self.title)
        k, s = self.key, self.strength
        if k == "upgrade.catalyst":
            eq.conversion = round(min(MAX_CONVERSION, eq.conversion + s), 2)
        elif k == "upgrade.suppressor":
            eq.side, eq.side_conversion = None, 0.0
            eq.conversion = round(min(MAX_CONVERSION, eq.conversion + s), 2)
        elif k == "upgrade.retray":
            eq.top = _retrayed(eq.top, s)
        elif k == "upgrade.impeller":
            eq.max_gpm = _round10(eq.max_gpm * s)
            eq.set_setpoint(eq.setpoint_gpm)
        elif k == "upgrade.debottleneck":
            eq.rated_gpm = _round10(eq.rated_gpm * s)
        elif k == "upgrade.extension":
            eq.capacity_gal = _round10(eq.capacity_gal * s)


def _round10(x: float) -> float:
    return round(x / 10) * 10


def _retrayed(top: dict[str, float], factor: float) -> dict[str, float]:
    """Each species' wrong-way share times `factor`."""
    return {sp: round(1 - (1 - f) * factor if f >= 0.5 else f * factor, 4) for sp, f in top.items()}


def roll_upgrade(rng: random.Random, level: int, owned: list[Equipment], floor: str = "common") -> Upgrade | None:
    """An upgrade that fits at least one owned unit, or None if nothing owned can be upgraded."""
    rarity = roll_rarity(rng, level, floor)
    options = []
    for t in TYPES:
        r = rarity if tier(rarity) >= tier(t.min_rarity) else t.min_rarity
        up = Upgrade(t, r)
        if any(up.fits(eq) for eq in owned):
            options.append(up)
    return rng.choice(options) if options else None


__all__ = ["RARITIES", "TYPES", "UPGRADE_TYPES", "Upgrade", "UpgradeType", "roll_upgrade"]
