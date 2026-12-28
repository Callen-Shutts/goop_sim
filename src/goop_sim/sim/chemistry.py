"""Species and reactions. Letters are fixed (raw materials A or A+B, products in alphabetical
order after them, a late raw material X, waste W); every run rolls its own reaction stoichiometry."""

import math
import random
from dataclasses import dataclass, field

from goop_sim.sim.stream import Stream

LETTERS = "ABCDEFGH"  # raw species first, then each new product in the order it is unlocked
WASTE = "W"
LATE_RAW = "X"  # a raw material a later reaction brings in, with its own inlet
CHAIN_LENGTH = 4
TWO_FEED_CHANCE = 0.75
LATE_RAW_STEPS = [
    1,
    1,
    2,
    2,
    3,
]  # every run has one later reaction (contract 2-4) that needs a new raw material
COEFFICIENTS = [1, 1, 2, 2, 3]
BYPRODUCT_CHANCE = 0.45  # a later reaction also makes a by-product; every run has at least one


@dataclass(eq=False)
class Reaction:
    reactants: dict[str, float]
    products: dict[str, float]

    @property
    def product(self) -> str:
        """What the reaction is run for (any other product is a by-product)."""
        return next(iter(self.products))

    @property
    def byproducts(self) -> list[str]:
        return list(self.products)[1:]

    @property
    def label(self) -> str:
        def side(terms):
            return " + ".join(f"{'' if c == 1 else f'{c:g}'}{s}" for s, c in terms.items())

        return f"{side(self.reactants)} → {side(self.products)}"

    def apply(self, stream: Stream, conversion: float) -> None:
        """Convert `conversion` of the limiting reactant in place."""
        extent = conversion * min(stream.get(s, 0.0) / c for s, c in self.reactants.items())
        if extent <= 0:
            return
        for s, c in self.reactants.items():
            stream[s] = max(0.0, stream[s] - extent * c)
        for s, c in self.products.items():
            stream[s] = stream.get(s, 0.0) + extent * c


def conserving(reactants: dict[str, float], product: str, byproduct: str | None = None) -> Reaction:
    """A reaction that keeps volume: streams are gallons per species (all liquids the same
    density), so the product coefficient is the sum of the reactants' (2A + 3C -> 5D). Without
    this a plant destroyed most of its feed and never closed its mass balance. A `byproduct`
    takes one part of it (2A + B -> 2C + D), at most a third."""
    total = sum(reactants.values())
    if byproduct is None:
        return Reaction(dict(reactants), {product: total})
    scale = math.ceil(3 / total)  # A + B -> C + D would lose half of it: 2A + 2B -> 3C + D
    return Reaction({s: scale * c for s, c in reactants.items()}, {product: scale * total - 1, byproduct: 1})


def parse(spec: str) -> Reaction:
    """'A+2B>C' -> Reaction({'A': 1, 'B': 2}, {'C': 1})."""

    def terms(text):
        out = {}
        for raw in text.split("+"):
            term = raw.strip()
            coef = float(term[:-1]) if len(term) > 1 else 1.0
            out[term[-1]] = coef
        return out

    left, right = spec.split(">")
    return Reaction(terms(left), terms(right))


AQUEOUS, ORGANIC = "aq", "org"

# Relative volatility between neighbours of the ladder: how hard that split is by distillation.
ALPHAS = [3.0, 2.0, 1.5, 1.25, 1.1]
ALPHA_WEIGHTS = [2, 3, 3, 2, 1]
CLOSE_ALPHA = 1.03  # "always together": distillation can't usefully split the pair
CLOSE_PAIR_CHANCE = 0.45  # a run has one close-boiling pair involving a later product
FIRST_PRODUCT_MIN_ALPHA = 1.5  # contract 1's product is never right next to a hard split
AQUEOUS_CHANCE = 0.3
WASTE_AQUEOUS_CHANCE = 0.6

# Traits: what makes a product awkward for a distillation column, so it needs another answer.
TRAIT_CHANCE = 0.55  # each product after the first; every run has at least one
BOILS_TOGETHER_LIMIT = 0.85  # the purest a column gets a product against the partner it boils with
HEAT_LOSS = 0.12  # share of a heat-sensitive species each pass through a column turns into waste
SMALL, MEDIUM, LARGE = 0, 1, 2  # molecule sizes, which is what a membrane sorts by
SIZE_NAMES = ("SMALL", "MEDIUM", "LARGE")


@dataclass(eq=False)
class Properties:
    """Physical properties of a run's species, fixed for the whole run.

    `ladder` is the boiling order, lightest first; `alpha[i]` is the relative volatility between
    `ladder[i]` and `ladder[i + 1]` (> 1; near 1 = hard to split by distillation). `phase` says
    which liquid phase each species goes to in a decanter (aqueous or organic).

    `size` is each species' molecule size, which a membrane sorts by. Two traits stop columns from
    being the answer to everything: `boils_with` maps a product to the partner a column can't boil
    it away from past BOILS_TOGETHER_LIMIT, and each pass through a column turns HEAT_LOSS of every
    `heat_sensitive` species into `waste`."""

    ladder: list[str]
    alpha: list[float]
    phase: dict[str, str]
    size: dict[str, int] = field(default_factory=dict)
    boils_with: dict[str, str] = field(default_factory=dict)
    heat_sensitive: list[str] = field(default_factory=list)
    waste: str = WASTE

    def __setstate__(self, state: dict) -> None:
        """Runs saved before traits and sizes existed simply have none."""
        self.__dict__.update({"size": {}, "boils_with": {}, "heat_sensitive": [], "waste": WASTE, **state})

    def trait(self, species: str) -> str:
        """The species' trait in plain words, or ''."""
        if species in self.boils_with:
            return f"BOILS WITH {self.boils_with[species]}"
        return "HEAT-SENSITIVE" if species in self.heat_sensitive else ""

    def cook(self, stream: Stream) -> Stream:
        """What a column's heat does to `stream` before it separates."""
        hurt = [s for s in self.heat_sensitive if stream.get(s, 0.0) > 0]
        if not hurt:
            return stream
        out = stream.copy()
        for s in hurt:
            lost = HEAT_LOSS * out[s]
            out[s] -= lost
            out[self.waste] = out.get(self.waste, 0.0) + lost
        return out

    def carry_over(self, fed: Stream, top: Stream, bottom: Stream) -> None:
        """Move each product's boiling partner back into the product's side of a column until the
        product is no purer against it than BOILS_TOGETHER_LIMIT (or all of the partner is there)."""
        for product, partner in self.boils_with.items():
            if fed.get(product, 0.0) <= 0 or fed.get(partner, 0.0) <= 0:
                continue
            side, other = (top, bottom) if top[product] >= bottom[product] else (bottom, top)
            tied = min(fed[partner], side[product] * (1 / BOILS_TOGETHER_LIMIT - 1))
            if side[partner] < tied:
                side[partner], other[partner] = tied, fed[partner] - tied

    def volatility(self) -> dict[str, float]:
        """ln relative volatility of each species against the heaviest (which is 0)."""
        v, out = 0.0, {}
        for i in range(len(self.ladder) - 1, -1, -1):
            out[self.ladder[i]] = v
            if i:
                v += math.log(self.alpha[i - 1])
        return out

    @property
    def cuts(self) -> int:
        """Places a column can cut the ladder (between each pair of neighbours)."""
        return len(self.ladder) - 1

    def keys(self, cut: int) -> tuple[str, str]:
        """The light and heavy key of a cut: the neighbours it splits between."""
        return self.ladder[cut], self.ladder[cut + 1]

    def split(self, cut: int, stages: float) -> dict[str, float]:
        """Top share of every species for a column cutting between ladder[cut] and
        ladder[cut + 1] with `stages` effective stages (Fenske-style): species lighter than the
        cut go up, heavier go down, and the keys split by alpha ** (stages / 2)."""
        v = self.volatility()
        mid = (v[self.ladder[cut]] + v[self.ladder[cut + 1]]) / 2
        out = {}
        for s, vs in v.items():
            x = max(-60.0, min(60.0, stages * (vs - mid)))
            out[s] = 1 / (1 + math.exp(-x))
        return out


@dataclass(eq=False)
class Chemistry:
    """One run's chemistry.

    `raws` are the raw materials, each with the contract that first needs it (A, or A and B, from
    contract 1; maybe X later). Each arrives through its own FEED inlet, never premixed.
    `chain[n]` makes the product contract n+1 asks for, from species the plant already has.
    `waste` is what side reactions make; never a target. `props` are the species' physical
    properties (boiling order and phase), which decide what separations are easy.
    """

    chain: list[Reaction]
    raws: dict[str, int]
    waste: str
    props: Properties | None = None

    @property
    def species(self) -> list[str]:
        """Raw species, then each chain product in order. Excludes waste."""
        out = list(self.raws)
        for reaction in self.chain:
            if reaction.product not in out:
                out.append(reaction.product)
        return out

    @property
    def products(self) -> list[str]:
        return [r.product for r in self.chain]

    def raws_at(self, level: int) -> list[str]:
        """Raw materials a contract at `level` is supplied with (every one introduced so far)."""
        return [s for s, first in self.raws.items() if first <= level]

    @property
    def all_species(self) -> list[str]:
        return [*self.species, self.waste]

    def target(self, level: int) -> str:
        """Species a contract at `level` asks for. Past the end of the chain it stays on the last one."""
        reaction = self.chain[min(level, len(self.chain)) - 1]
        return next(iter(reaction.products))

    def known(self, level: int) -> list[Reaction]:
        return self.chain[: min(level, len(self.chain))]

    def breakdown(self, species: str, leaves=()) -> dict[str, float]:
        """Gallons of each raw material (and of any species in `leaves`, taken as bought in)
        per gallon of `species` at 100% conversion."""
        if species in self.raws or species in leaves:
            return {species: 1.0}
        for reaction in self.chain:
            if species == reaction.product:
                made = reaction.products[species]
                out: dict[str, float] = {}
                for s, c in reaction.reactants.items():
                    for k, v in self.breakdown(s, leaves).items():
                        out[k] = out.get(k, 0.0) + c * v / made
                return out
        raise KeyError(species)

    def feed_per_gal(self, species: str) -> float:
        """Rough gallons of raw material needed per gallon of `species` at 100% conversion (all
        inlets together); used to keep contract sizes achievable for whatever chain was rolled."""
        return sum(self.breakdown(species).values())


def generate_chemistry(rng: random.Random) -> Chemistry:
    """A run's chemistry. The chain is fixed for the whole run and unlocks one reaction per level.

    Reaction 1 makes the first product from the raw materials: from both when there are two (so
    nothing supplied is inert), or by cracking the only one into product and waste. Every later
    reaction joins two streams, never just turns one product into the next:
      * one of them brings in a new raw material, X, through its own inlet from that contract on;
      * the others join two products the plant makes whenever there are two, so branches of the
        plant come back together (contract 2, with one product, adds a raw material instead).
    At least one later reaction also gives off a by-product: a species the plant already handles
    (a raw material or earlier product worth recycling) or waste. Coefficients are random (1-3).
    """
    initial = ["A", "B"] if rng.random() < TWO_FEED_CHANCE else ["A"]
    raws = dict.fromkeys(initial, 1)
    products = list(LETTERS[len(initial) : len(initial) + CHAIN_LENGTH])
    late = rng.choice(LATE_RAW_STEPS)
    releases = [i for i in range(1, CHAIN_LENGTH) if rng.random() < BYPRODUCT_CHANCE] or [
        rng.randrange(1, CHAIN_LENGTH)
    ]

    made: list[str] = []
    chain: list[Reaction] = []
    for i, product in enumerate(products):
        for _try in range(20):
            if not made:
                reactants = {s: rng.choice(COEFFICIENTS) for s in initial}
            else:
                anchor = rng.choices(made, weights=range(1, len(made) + 1))[0]
                others = [s for s in made if s != anchor] or initial
                partner = LATE_RAW if i == late else rng.choice(others)
                reactants = {anchor: rng.choice(COEFFICIENTS), partner: rng.choice(COEFFICIENTS)}
            if all(set(reactants) != set(r.reactants) for r in chain):
                break  # each reaction uses a different set of species
        g = math.gcd(*reactants.values())
        reactants = {sp: c // g for sp, c in sorted(reactants.items())}
        byproduct = None
        if len(reactants) == 1:
            byproduct = WASTE
        elif i in releases:
            byproduct = rng.choice([s for s in [*raws, *made] if s not in reactants] + [WASTE])
        chain.append(conserving(reactants, product, byproduct))
        if i == late:
            raws[LATE_RAW] = i + 1  # contract i + 1 makes this reaction's product
        made.append(product)
    chem = Chemistry(chain, raws, WASTE)
    chem.props = generate_properties(rng, chem)
    return chem


def generate_properties(rng: random.Random, chem: Chemistry) -> Properties:
    """Boiling order, relative volatilities and phases for a run's species.

    The ladder is a random order with a random alpha between each pair of neighbours (mostly
    workable, some hard). Contract 1's product never sits next to a hard split, so the dealt
    column can always make it. With CLOSE_PAIR_CHANCE, a later product gets a close-boiling
    partner ("always together"), always one the plant has another way around: one of its own
    reactants (react it away: excess co-reactant, high conversion) or a species in the other
    phase (decant it). Then every species gets a molecule size and some later products a trait
    (roll_traits).
    """
    species = chem.all_species
    phase = {
        s: AQUEOUS
        if rng.random() < (WASTE_AQUEOUS_CHANCE if s == chem.waste else AQUEOUS_CHANCE)
        else ORGANIC
        for s in species
    }
    ladder = list(species)
    rng.shuffle(ladder)
    alpha = [rng.choices(ALPHAS, weights=ALPHA_WEIGHTS)[0] for _ in range(len(ladder) - 1)]
    close = None
    if len(chem.chain) > 1 and rng.random() < CLOSE_PAIR_CHANCE:
        reaction = rng.choice(chem.chain[1:])
        product = next(iter(reaction.products))
        if rng.random() < 0.5:
            partner = rng.choice(sorted(reaction.reactants))
        else:
            partner = rng.choice([s for s in species if s != product])
            phase[partner] = AQUEOUS if phase[product] == ORGANIC else ORGANIC
        ladder.remove(partner)
        i = ladder.index(product)
        ladder.insert(i + rng.randint(0, 1), partner)
        close = {product, partner}
    first = next(iter(chem.chain[0].products))
    for i in range(len(alpha)):
        pair = {ladder[i], ladder[i + 1]}
        if close and pair == close:
            alpha[i] = CLOSE_ALPHA
        elif first in pair:
            alpha[i] = max(alpha[i], FIRST_PRODUCT_MIN_ALPHA)
    sizes = [(SMALL, MEDIUM, LARGE)[i % 3] for i in range(len(species))]  # some of each, always
    rng.shuffle(sizes)
    size = dict(zip(species, sizes))
    props = Properties(ladder, alpha, phase, size, waste=chem.waste)
    roll_traits(rng, chem, props, close or set())
    return props


def roll_traits(rng: random.Random, chem: Chemistry, props: Properties, close: set[str]) -> None:
    """Give some of the later products (at least one) a trait. Never contract 1's, which has only
    the dealt column to work with, and never two on one product. A product that already has a
    close-boiling partner isn't given another one. The partner is one of the product's own
    reactants, so running the other reactant in excess is one more way around it."""
    later = chem.chain[1:]
    if not later:
        return
    marked = [r for r in later if rng.random() < TRAIT_CHANCE] or [rng.choice(later)]
    for reaction in marked:
        if reaction.product not in close and rng.random() < 0.6:
            props.boils_with[reaction.product] = rng.choice(sorted(reaction.reactants))
        else:
            props.heat_sensitive.append(reaction.product)


def side_reaction_for(rng: random.Random, main: Reaction, waste: str) -> Reaction:
    """A side reaction that degrades one of the main reaction's species into waste."""
    involved = sorted(set(main.reactants) | set(main.products))
    return Reaction({rng.choice(involved): 1}, {waste: 1})
