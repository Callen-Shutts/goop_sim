"""What a run can deal you, and what it costs. All randomness goes through the run's `random.Random`."""

import random

from goop_sim.sim.chemistry import Chemistry, Reaction, side_reaction_for
from goop_sim.sim.equipment import Equipment, Mixer, Pump, Reactor, Separator, Splitter, Tank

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


def split_lights(rng: random.Random, chem: Chemistry, apart: Reaction | None = None, against=()) -> set[str]:
    """Which species a column sends to the top.

    With `apart`, that reaction's product goes one way and all of its reactants (and every
    species in `against`, e.g. what else is in the stream) the other (which way is random), so the
    product can be purified. Otherwise a random subset of 1-3 species.
    """
    species = chem.all_species
    if apart:
        product = next(iter(apart.products))
        others = [s for s in species if s != product and s not in apart.reactants and s not in against]
        tag_along = set(rng.sample(others, rng.randint(0, min(2, len(others)))))
        lights = {product} | tag_along
        if rng.random() < 0.5:  # flip: product to the bottom instead
            lights = set(species) - lights
        return lights
    return set(rng.sample(species, rng.randint(1, min(3, len(species) - 1))))


def column_top(rng: random.Random, chem: Chemistry, lights: set[str], leak: tuple[float, float]) -> dict[str, float]:
    """Top-outlet share per species: lights go up, the rest down, each leaking a little the wrong way."""
    return {s: round(1 - rng.uniform(*leak) if s in lights else rng.uniform(*leak), 3) for s in chem.all_species}


def make_separator(rng: random.Random, namer: Namer, chem: Chemistry, apart: Reaction | None = None, against=()) -> Separator:
    """Sharp for a random subset of species: those mostly go top, the rest mostly go bottom.
    With `apart`, a high-purity column that can separate that reaction's product (see split_lights)."""
    lights = split_lights(rng, chem, apart, against)
    leak = (0.01, 0.05) if apart else (0.02, 0.15)  # the guaranteed column is a high-purity one
    top = column_top(rng, chem, lights, leak)
    return Separator(namer("C"), top=top, rated_gpm=rng.choice([100, 150, 200, 300]), trait="column.standard")


def make_splitter(rng: random.Random, namer: Namer, chem: Chemistry) -> Splitter:
    return Splitter(namer("SP"), trait="splitter.standard")


def make_mixer(rng: random.Random, namer: Namer, chem: Chemistry) -> Mixer:
    return Mixer(namer("MX"), trait="mixer.standard")


RARITY_PREMIUM = {"common": 1.0, "uncommon": 1.4, "rare": 1.8}  # rarer units cost more than their stats alone


def split_sharpness(eq: Separator) -> float:
    """0 = no separation (everything 50/50), 1 = perfect."""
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
    elif isinstance(eq, Separator):
        value = 100 + 600 * split_sharpness(eq) ** 4 + 0.7 * eq.rated_gpm  # the last few % of purity cost the most
    elif isinstance(eq, Splitter):
        value = 120 + 3000 * max(0.0, 0.05 - eq.step)  # finer steps cost more
    elif isinstance(eq, Mixer):
        value = 80 + 70 * (eq.n_in - 2)
    else:
        value = 0
    value *= RARITY_PREMIUM.get(eq.rarity, 1.0)
    return int(round(value / 10) * 10)


def starting_hand(rng: random.Random, chem: Chemistry, namer: Namer) -> list[Equipment]:
    """Just enough to make contract 1's product: a reactor, a column that purifies its product,
    two pumps, a tank and a splitter. Everything else is bought."""
    return [
        make_reactor(rng, namer, chem, chem.chain[0]),
        make_pump(rng, namer, chem),
        make_pump(rng, namer, chem),
        make_tank(rng, namer, chem),
        make_separator(rng, namer, chem, apart=chem.chain[0], against=[*chem.feed, chem.waste]),
        make_splitter(rng, namer, chem),
    ]


def level_grant(rng: random.Random, chem: Chemistry, namer: Namer, level: int) -> list[Equipment]:
    """Free equipment for reaching `level`: the new reaction's reactor. Purifying its product is
    up to you; the store guarantees an offer that can (see content/store.contract_item)."""
    if 1 < level <= len(chem.chain):
        return [make_reactor(rng, namer, chem, chem.chain[level - 1])]
    return []
