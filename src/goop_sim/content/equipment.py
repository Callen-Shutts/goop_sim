"""What a run can deal you, and what it costs. All randomness goes through the run's `random.Random`."""

import random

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

SIDE_REACTION_CHANCE = 0.35


class Namer:
    """HMI-style tags: P101, P102, TK101, ..."""

    def __init__(self):
        self.counts: dict[str, int] = {}

    def __call__(self, prefix: str) -> str:
        self.counts[prefix] = self.counts.get(prefix, 0) + 1
        return f"{prefix}{100 + self.counts[prefix]}"


def make_pump(rng: random.Random, namer: Namer, chem: Chemistry) -> Pump:
    """Random turndown range; the player tunes the setpoint inside it."""
    max_gpm = rng.choice([150, 200, 300, 400, 600])
    min_gpm = round(max_gpm * rng.choice([0.1, 0.2, 0.3]) / 5) * 5
    return Pump(namer("P"), min_gpm=min_gpm, max_gpm=max_gpm, trait="pump.standard")


def make_tank(rng: random.Random, namer: Namer, chem: Chemistry) -> Tank:
    return Tank(namer("TK"), capacity_gal=rng.choice([2_000, 5_000, 10_000, 20_000]), trait="tank.standard")


def make_reactor(rng: random.Random, namer: Namer, chem: Chemistry, reaction: Reaction) -> Reactor:
    reactor = Reactor(
        namer("R"),
        reaction=reaction,
        conversion=round(rng.uniform(0.45, 0.9), 2),
        rated_gpm=rng.choice([80, 120, 160, 200, 250]),
        trait="reactor.standard",
    )
    if rng.random() < SIDE_REACTION_CHANCE:
        reactor.side = side_reaction_for(rng, reaction, chem.waste)
        reactor.side_conversion = round(rng.uniform(0.03, 0.15), 2)
    reactor.volume_gal = rng.choice([200, 250, 300, 350])  # holdup: liquid takes a while to come through
    return reactor


def make_column(
    rng: random.Random, namer: Namer, chem: Chemistry, stages=(5, 6, 7, 8), rated=(100, 150, 200, 300)
) -> Separator:
    """A tray column: distils by the run's volatility ladder at a cut the player sets."""
    return Separator(
        namer("C"),
        props=chem.props,
        stages=rng.choice(stages),
        rated_gpm=rng.choice(rated),
        cut=default_cut(chem),
        trait="column.standard",
    )


def default_cut(chem: Chemistry, species: str | None = None) -> int:
    """A sensible starting cut: next to `species` (default contract 1's product), on its easier
    side, so a new column already does something useful."""
    props = chem.props
    target = species or next(iter(chem.chain[0].products))
    i = props.ladder.index(target)
    sides = [(props.alpha[i - 1], i - 1)] if i > 0 else []
    if i < len(props.alpha):
        sides.append((props.alpha[i], i))
    return max(sides)[1]


def make_decanter(
    rng: random.Random, namer: Namer, chem: Chemistry, leak=(0.03, 0.06), rated=(200, 300)
) -> Decanter:
    return Decanter(
        namer("D"),
        props=chem.props,
        leak=round(rng.uniform(*leak), 3),
        rated_gpm=rng.choice(rated),
        trait="decanter.standard",
    )


def make_splitter(rng: random.Random, namer: Namer, chem: Chemistry) -> Splitter:
    return Splitter(namer("SP"), trait="splitter.standard")


def make_mixer(rng: random.Random, namer: Namer, chem: Chemistry) -> Mixer:
    return Mixer(namer("MX"), trait="mixer.standard")


RARITY_PREMIUM = {"common": 1.0, "uncommon": 1.4, "rare": 1.8}  # rarer units cost more than their stats alone


def split_sharpness(eq: Separator) -> float:
    """0 = no separation (everything 50/50), 1 = perfect (fixed columns)."""
    return sum(abs(f - 0.5) * 2 for f in eq.top.values()) / max(1, len(eq.top))


def price_of(eq: Equipment) -> int:
    """Store price from stats (so a bigger tank or sharper column is worth paying more for),
    times a small premium for rarity."""
    if isinstance(eq, Pump):
        turndown = 1 - eq.min_gpm / eq.max_gpm  # wider range = more room to tune
        value = 80 + 0.6 * eq.max_gpm + 120 * turndown
    elif isinstance(eq, Tank):
        value = 60 + eq.capacity_gal / 50
    elif isinstance(eq, Reactor):
        value = 150 + 600 * eq.conversion + 1.1 * eq.rated_gpm - (130 if eq.side else 0)
    elif isinstance(eq, Decanter):
        value = 150 + 0.5 * eq.rated_gpm + 3000 * max(0.0, 0.06 - eq.leak)
    elif isinstance(eq, Crystalliser):
        value = 220 + 0.8 * eq.rated_gpm + 3000 * max(0.0, eq.crystal_purity - 0.95)
    elif isinstance(eq, Membrane):
        value = 160 + 0.5 * eq.rated_gpm + 600 * max(0.0, 0.35 - eq.medium_pass)
    elif isinstance(eq, Separator) and eq.distills:
        value = 60 + 20 * eq.stages + 0.7 * eq.rated_gpm  # stages are what you pay for
    elif isinstance(eq, Separator):
        value = 100 + 600 * split_sharpness(eq) ** 4 + 0.7 * eq.rated_gpm
    elif isinstance(eq, Splitter):
        value = 120 + 3000 * max(0.0, 0.05 - eq.step)  # finer steps cost more
    elif isinstance(eq, Mixer):
        value = 80 + 70 * (eq.n_in - 2)
    else:
        value = 0
    value *= RARITY_PREMIUM.get(eq.rarity, 1.0)
    return int(round(value / 10) * 10)


def starting_hand(rng: random.Random, chem: Chemistry, namer: Namer) -> list[Equipment]:
    """Just enough to make contract 1's product: a reactor, a tray column (its cut starts next to
    the product), two pumps, a tank and a splitter; with two raw materials, a third pump and a
    mixer to join their inlets. Everything else is bought. RunState makes sure the hand can beat
    contract 1."""
    hand = [
        make_reactor(rng, namer, chem, chem.chain[0]),
        make_pump(rng, namer, chem),
        make_pump(rng, namer, chem),
        make_tank(rng, namer, chem),
        make_column(rng, namer, chem, stages=(6, 7, 8)),
        make_splitter(rng, namer, chem),
    ]
    if len(chem.raws_at(1)) > 1:
        hand += [make_pump(rng, namer, chem), make_mixer(rng, namer, chem)]
    return hand


def level_grant(rng: random.Random, chem: Chemistry, namer: Namer, level: int) -> list[Equipment]:
    """Free equipment for reaching `level`: the new reaction's reactor. Purifying its product is
    up to you; the store guarantees an offer that can (see content/store.contract_item). A
    reaction that brings a new raw material comes with a pump for its inlet."""
    if 1 < level <= len(chem.chain):
        grant = [make_reactor(rng, namer, chem, chem.chain[level - 1])]
        if any(first == level for first in chem.raws.values()):
            grant.append(make_pump(rng, namer, chem))
        return grant
    return []
