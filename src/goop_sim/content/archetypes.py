"""Archetypes: what kind of unit something is, beyond its type.

A store item is not "a pump with random numbers" but a *Booster pump* or a *Metering pump*: an
archetype with one plain-English trait whose stats follow from it. Rarity (common, uncommon,
rare) picks how good those stats are within the archetype's profile, so a rare Booster is a
bigger booster, not a different thing. Rarer items show up more often at later levels.

Units dealt at the start of a run and the free grants are "standard" archetypes.
"""

import random
from collections.abc import Callable
from dataclasses import dataclass

from goop_sim.content.equipment import Namer, default_cut
from goop_sim.sim.chemistry import Chemistry, Reaction, side_reaction_for
from goop_sim.sim.equipment import (
    Crystalliser,
    Decanter,
    Equipment,
    Membrane,
    Mixer,
    Pump,
    Reactor,
    Separator,
    Splitter,
    Tank,
)

RARITIES = ("common", "uncommon", "rare")


def tier(rarity: str) -> int:
    return RARITIES.index(rarity)


def rarity_weights(level: int) -> list[float]:
    """Odds of (common, uncommon, rare) for a store visit before `level`. Rares get likelier."""
    rare = min(0.25, 0.04 + 0.04 * (level - 2))
    common = max(0.35, 0.72 - 0.07 * (level - 2))
    return [common, 1 - common - rare, rare]


def roll_rarity(rng: random.Random, level: int, floor: str = "common") -> str:
    weights = rarity_weights(level)
    for i in range(tier(floor)):
        weights[i] = 0.0
    return rng.choices(RARITIES, weights=weights)[0]


@dataclass(frozen=True)
class Archetype:
    key: str  # stored on the unit as `trait`
    kind: str  # "pump", "tank", "reactor", "column", "decanter", "crystalliser", "membrane", "splitter", "mixer"
    title: str
    blurb: str  # one line: what it is for
    build: Callable | None = (
        None  # (rng, namer, chem, tier, reaction) -> Equipment; None = standard (dealt, not sold)
    )
    min_rarity: str = "common"
    max_rarity: str = "rare"  # lower when a rarer one would be no better
    needs_reaction: bool = False  # reactors: which reaction they run


def _pick(values, t: int, rng: random.Random, jitter: float = 0.0):
    """The tier's value, optionally jittered by +-jitter (relative)."""
    v = values[t]
    return v * rng.uniform(1 - jitter, 1 + jitter) if jitter else v


def _round(x: float, step: float) -> float:
    return round(x / step) * step


# -- builders ------------------------------------------------------------------------


def _pump(max_gpm, min_frac):
    def build(rng, namer, chem, t, reaction=None):
        top = _round(_pick(max_gpm, t, rng, 0.06), 10)
        low = max(5, _round(top * _pick(min_frac, t, rng, 0.1), 5))
        return Pump(namer("P"), min_gpm=low, max_gpm=top)

    return build


def _tank(capacity):
    def build(rng, namer, chem, t, reaction=None):
        return Tank(namer("TK"), capacity_gal=_round(_pick(capacity, t, rng, 0.08), 250))

    return build


def _reactor(conversion, rated, side_chance, volume):
    def build(rng, namer, chem, t, reaction=None):
        r = Reactor(
            namer("R"),
            reaction=reaction,
            conversion=round(min(0.97, _pick(conversion, t, rng, 0.03)), 2),
            rated_gpm=_round(_pick(rated, t, rng, 0.08), 10),
            volume_gal=volume,
        )
        if rng.random() < side_chance[t]:
            r.side = side_reaction_for(rng, reaction, chem.waste)
            r.side_conversion = round(rng.uniform(0.03, 0.12), 2)
        return r

    return build


def _column(stages, rated):
    """A distillation column: per tier, its stages and rated flow. Any column can make any cut
    (the player sets it), so what you buy is stages (how hard a split it can do) and capacity."""

    def build(rng, namer, chem, t, reaction=None):
        return Separator(
            namer("C"),
            props=chem.props,
            stages=round(_pick(stages, t, rng, 0.08)),
            rated_gpm=_round(_pick(rated, t, rng, 0.08), 10),
            cut=default_cut(chem, _product(reaction)),
        )

    return build


def _decanter(leak, rated):
    def build(rng, namer, chem, t, reaction=None):
        return Decanter(
            namer("D"),
            props=chem.props,
            leak=round(_pick(leak, t, rng, 0.1), 3),
            rated_gpm=_round(_pick(rated, t, rng, 0.08), 10),
        )

    return build


def _crystalliser(purity, rated):
    def build(rng, namer, chem, t, reaction=None):
        return Crystalliser(
            namer("CR"),
            props=chem.props,
            crystal_purity=round(_pick(purity, t, rng), 3),
            rated_gpm=_round(_pick(rated, t, rng, 0.08), 10),
        )

    return build


def _membrane(medium_pass, large_pass, rated):
    def build(rng, namer, chem, t, reaction=None):
        return Membrane(
            namer("MB"),
            props=chem.props,
            medium_pass=round(_pick(medium_pass, t, rng, 0.1), 3),
            large_pass=round(_pick(large_pass, t, rng, 0.1), 3),
            rated_gpm=_round(_pick(rated, t, rng, 0.08), 10),
        )

    return build


def _product(reaction):
    return next(iter(reaction.products)) if reaction is not None else None


def _splitter(step):
    def build(rng, namer, chem, t, reaction=None):
        return Splitter(namer("SP"), step=step[t])

    return build


def _mixer(inlets):
    def build(rng, namer, chem, t, reaction=None):
        return Mixer(namer("MX"), n_in=inlets[t])

    return build


# Per-tier values are (common, uncommon, rare). Profiles are deliberately lopsided: each archetype
# is great at one thing and gives something up for it.
CATALOG: list[Archetype] = [
    # pumps
    Archetype("pump.standard", "pump", "Pump", "General purpose."),
    Archetype(
        "pump.metering",
        "pump",
        "Metering pump",
        "Fine control at low flow.",
        _pump((150, 200, 260), (0.10, 0.06, 0.03)),
    ),
    Archetype(
        "pump.booster",
        "pump",
        "Booster pump",
        "Moves a lot of liquid, but can't go slow.",
        _pump((450, 620, 820), (0.45, 0.40, 0.33)),
    ),
    Archetype(
        "pump.variable",
        "pump",
        "Variable-speed pump",
        "Wide tuning range at a decent size.",
        _pump((300, 420, 540), (0.10, 0.07, 0.04)),
        "uncommon",
    ),
    # tanks
    Archetype("tank.standard", "tank", "Tank", "General purpose."),
    Archetype(
        "tank.surge",
        "tank",
        "Surge drum",
        "Small, cheap buffer for a recycle loop.",
        _tank((1000, 1500, 2500)),
    ),
    Archetype("tank.storage", "tank", "Storage tank", "Holds a lot.", _tank((8000, 13000, 20000))),
    # reactors
    Archetype("reactor.standard", "reactor", "Reactor", "General purpose.", needs_reaction=True),
    Archetype(
        "reactor.catalyst",
        "reactor",
        "Catalyst bed",
        "High conversion, low throughput.",
        _reactor((0.80, 0.86, 0.92), (60, 80, 110), (0.35, 0.15, 0.0), 200),
        needs_reaction=True,
    ),
    Archetype(
        "reactor.throughput",
        "reactor",
        "High-throughput reactor",
        "Takes big flows, converts less.",
        _reactor((0.48, 0.55, 0.63), (220, 300, 400), (0.35, 0.2, 0.1), 350),
        needs_reaction=True,
    ),
    Archetype(
        "reactor.selective",
        "reactor",
        "Selective reactor",
        "Never makes waste.",
        _reactor((0.62, 0.70, 0.78), (120, 150, 190), (0.0, 0.0, 0.0), 250),
        needs_reaction=True,
    ),
    # columns: stages against capacity
    Archetype("column.standard", "column", "Tray column", "General purpose: set its cut on the faceplate."),
    Archetype(
        "column.flash", "column", "Flash drum", "2 stages: rough cuts of easy splits only (parts bin)."
    ),
    Archetype(
        "column.sharp",
        "column",
        "Packed column",
        "More stages, less capacity.",
        _column((10, 13, 16), (90, 120, 160)),
    ),
    Archetype(
        "column.capacity",
        "column",
        "High-capacity tower",
        "Takes big flows, few stages.",
        _column((4, 5, 6), (300, 420, 560)),
    ),
    Archetype(
        "column.polisher",
        "column",
        "Superfractionator",
        "Very many stages, small: for close boilers.",
        _column((30, 30, 30), (80, 80, 80)),
        "rare",
    ),
    # decanters
    Archetype(
        "decanter.standard",
        "decanter",
        "Decanter",
        "Splits by phase: organics up, water down. No steam.",
        _decanter((0.06, 0.04, 0.02), (200, 300, 420)),
    ),
    # units for what columns can't do
    Archetype(
        "crystalliser.standard",
        "crystalliser",
        "Crystalliser",
        "Freezes out the main species, very pure. Needs a stream over 60% rich; recycle its liquid.",
        _crystalliser((0.95, 0.97, 0.985), (90, 130, 180)),
    ),
    Archetype(
        "membrane.standard",
        "membrane",
        "Membrane",
        "Small molecules pass, large ones don't. Close it for purity.",
        _membrane((0.30, 0.22, 0.15), (0.06, 0.04, 0.02), (140, 200, 280)),
    ),
    # splitters and mixers
    Archetype("splitter.standard", "splitter", "Splitter", "Splits a stream two ways in 5% steps."),
    Archetype(
        "splitter.precision",
        "splitter",
        "Precision splitter",
        "Tunes in 1% steps.",
        _splitter((0.01, 0.01, 0.01)),
        "uncommon",
        "uncommon",
    ),
    Archetype("mixer.standard", "mixer", "Mixer", "Joins two streams."),
    Archetype(
        "mixer.manifold",
        "mixer",
        "Manifold",
        "Joins three streams, four if rare.",
        _mixer((3, 3, 4)),
        "uncommon",
    ),
]
ARCHETYPES = {a.key: a for a in CATALOG}
_KIND_OF = {
    Pump: "pump",
    Tank: "tank",
    Reactor: "reactor",
    Decanter: "decanter",
    Crystalliser: "crystalliser",
    Membrane: "membrane",
    Separator: "column",
    Splitter: "splitter",
    Mixer: "mixer",
}


def kind_of(eq: Equipment) -> str:
    return next((k for cls, k in _KIND_OF.items() if isinstance(eq, cls)), "")


def archetype_of(eq: Equipment) -> Archetype:
    """The unit's archetype; units without one count as their kind's standard."""
    return (
        ARCHETYPES.get(eq.trait)
        or ARCHETYPES.get(f"{kind_of(eq)}.standard")
        or Archetype("", "", eq.name, "")
    )


def sold(kind: str | None = None, rarity: str = RARITIES[-1]) -> list[Archetype]:
    """Archetypes the store can stock at `rarity` (standard ones are only dealt)."""
    return [
        a
        for a in CATALOG
        if a.build and (kind is None or a.kind == kind) and tier(a.min_rarity) <= tier(rarity)
    ]


def make(
    arch: Archetype,
    rng: random.Random,
    namer: Namer,
    chem: Chemistry,
    rarity: str,
    reaction: Reaction | None = None,
) -> Equipment:
    """Build a unit of `arch` at `rarity` (kept within the archetype's range). A reactor runs
    `reaction`; a column starts with its cut next to `reaction`'s product."""
    if tier(rarity) < tier(arch.min_rarity):
        rarity = arch.min_rarity
    if tier(rarity) > tier(arch.max_rarity):
        rarity = arch.max_rarity
    eq = arch.build(rng, namer, chem, tier(rarity), reaction)
    eq.trait, eq.rarity = arch.key, rarity
    return eq
