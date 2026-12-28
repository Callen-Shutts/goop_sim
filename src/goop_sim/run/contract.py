import random
from dataclasses import dataclass

from goop_sim.sim.chemistry import Chemistry
from goop_sim.sim.stream import Stream

# Target delivery of the level's new product, before capping to what the rolled chemistry can yield.
BASE_QUANTITY = {1: 3000, 2: 1500, 3: 1000, 4: 800}
MAX_YIELD_SHARE = (
    0.35  # never ask for more than this share of the theoretical max yield (all orders together)
)
BASE_PURITY = 0.75
SIDE_ORDER_PURITIES = [
    0.6,
    0.65,
    0.7,
    0.8,
    0.85,
    0.9,
]  # extra orders can be looser or stricter than the main one
SIDE_ORDER_SHARE = (0.3, 0.6)  # extra order size relative to the main one
FEED_GAL = 15_000  # generous: tuning a plant live wastes feed

# Money. Pay rewards purity above spec, never extra quantity. Waste costs money, time doesn't,
# so slow or odd settings are safe to explore; sloppy product is what hurts.
BASE_PAY = 675  # economy constants tuned with tools/economy_sim.py (see docs/BALANCE.md)
PAY_PER_LEVEL = 25
PAY_PER_EXTRA_ORDER = 0.35  # base pay multiplier added for each order beyond the first
PURITY_BONUS = 0.5  # bonus = base * PURITY_BONUS * (how far from spec toward 100% pure)
OFFSPEC_FEE = 0.08  # $ per gallon rejected at a PRODUCT outlet
SPILL_FEE = 0.15  # $ per gallon spilled
STEAM_FEE = 0.004  # $ per gallon a distillation column processes at default reflux (x steam factor)
PAY_FLOOR = 0.2  # completing a contract always pays at least this share of base


@dataclass
class Order:
    """Deliver `quantity_gal` of `species` in streams at least `purity` pure, to one PRODUCT outlet.

    Grading happens per stream at the outlet (see Outlet.take_in): off-spec product does not count.
    """

    species: str
    quantity_gal: float
    purity: float

    @property
    def spec(self) -> tuple[str, float]:
        return self.species, self.purity

    def delivered(self, outlet) -> float:
        return outlet.accepted.get(self.species, 0.0)

    def met(self, outlet) -> bool:
        return self.delivered(outlet) >= self.quantity_gal - 1e-6

    @property
    def summary(self) -> str:
        return f"{self.quantity_gal:,.0f} GAL {self.species} AT {self.purity:.0%}+"


@dataclass
class Bought:
    """An earlier product the contract offers to sell you (make or buy): its own BUY inlet,
    charged per gallon drawn. Optional: every contract can be met without it."""

    species: str
    stream: Stream
    price: float  # $ per gallon drawn

    @property
    def name(self) -> str:
        return f"BUY {self.species}"

    @property
    def summary(self) -> str:
        return f"{self.species} {self.stream.fraction(self.species):.0%} AT ${self.price:.2f}/GAL, UP TO {self.stream.total():,.0f} GAL"


def feed_name(species: str) -> str:
    """The inlet a raw material arrives through."""
    return f"FEED {species}"


def grade(stream: Stream, species: str) -> str:
    """'A 88%, D 12%' (or just 'A' when it is pure)."""
    total = stream.total()
    if total <= 0 or stream.fraction(species) > 0.9995:
        return species
    parts = sorted(((v / total, k) for k, v in stream.items() if v / total > 0.0005), reverse=True)
    return ", ".join(f"{k} {f:.0%}" for f, k in parts)


@dataclass
class Contract:
    """One or more orders, each graded at its own PRODUCT outlet (order i -> outlet i).

    `feeds` is the free stock of each raw material, keyed by species (each through its own FEED
    inlet); a supplier may ship one contaminated. `bought` is an optional extra inlet you pay
    for per gallon."""

    level: int
    orders: list[Order]
    feeds: dict[str, Stream]
    base_pay: float
    rolled_feeds: dict[str, Stream] | None = None  # as rolled, before RunState.ensure_feed tops them up
    bought: Bought | None = None
    bonus: bool = False  # an optional harder replay offered in the store (see make_bonus)

    @property
    def forfeit(self) -> int:
        """What failing a bonus contract costs (0 for a regular one: failing that ends the run)."""
        return int(round(self.base_pay * BONUS_FORFEIT, -1)) if self.bonus else 0

    def check(self, outlets) -> bool:
        return all(order.met(outlet) for order, outlet in zip(self.orders, outlets))

    @property
    def summary(self) -> str:
        return " + ".join(order.summary for order in self.orders)

    @property
    def feed_total(self) -> float:
        return sum(s.total() for s in self.feeds.values())

    def dirty(self) -> dict[str, str]:
        """Raw feeds that don't arrive pure: species -> grade."""
        return {s: grade(st, s) for s, st in self.feeds.items() if grade(st, s) != s}

    def topped_up(self) -> list[str]:
        """Raw feeds supplied beyond what was rolled (RunState.ensure_feed)."""
        if not self.rolled_feeds:
            return []
        return [
            s
            for s, st in self.feeds.items()
            if st.total() > self.rolled_feeds.get(s, Stream()).total() * 1.01
        ]


@dataclass
class Payout:
    base: float
    purity_bonus: float
    offspec_fee: float
    spill_fee: float
    avg_purity: float
    floor: float
    steam_fee: float = 0.0
    bought_fee: float = 0.0  # bought feed drawn (not subject to the floor: you chose to buy it)

    @property
    def total(self) -> int:
        raw = self.base + self.purity_bonus - self.offspec_fee - self.spill_fee - self.steam_fee
        return round(max(self.floor, raw) - self.bought_fee)


def settle(
    contract: Contract,
    purities: list[float],
    offspec_gal: float,
    spill_gal: float,
    steam: float = 0.0,
    bought: float = 0.0,
) -> Payout:
    """`purities[i]` is the average purity of what order i accepted. Each order's bonus share is
    weighted by its size. `steam` is the columns' duty (Network.steam); `bought` is the dollars
    of bought feed drawn."""
    total_qty = sum(o.quantity_gal for o in contract.orders) or 1.0
    above = avg = 0.0
    for order, purity in zip(contract.orders, purities):
        headroom = max(1e-9, 1 - order.purity)
        weight = order.quantity_gal / total_qty
        above += weight * max(0.0, min(1.0, (purity - order.purity) / headroom))
        avg += weight * purity
    return Payout(
        base=contract.base_pay,
        purity_bonus=contract.base_pay * PURITY_BONUS * above,
        offspec_fee=offspec_gal * OFFSPEC_FEE,
        spill_fee=spill_gal * SPILL_FEE,
        avg_purity=avg,
        floor=contract.base_pay * PAY_FLOOR,
        steam_fee=steam * STEAM_FEE,
        bought_fee=bought,
    )


def order_count(level: int, rng: random.Random) -> int:
    """How many products a contract asks for: one at first, up to three later."""
    if level <= 1:
        return 1
    if level == 2:
        return rng.choice([1, 2])
    if level == 3:
        return 2
    return rng.choice([2, 3])


def make_contract(level: int, chem: Chemistry, rng: random.Random, min_orders: int = 1) -> Contract:
    """The main order is the level's new product; extra orders ask for earlier products at their
    own purity. Past the end of the chain, contracts get bigger, purer and dirtier."""
    step = min(level, len(chem.chain))
    extra = level - step  # contracts past the end of the chain
    feed_gal = FEED_GAL + 1000 * (level - 1)
    main = chem.target(level)
    earlier = [chem.target(n) for n in range(1, step) if chem.target(n) != main]
    n_orders = min(max(order_count(level, rng), min_orders), 1 + len(earlier))

    main_qty = BASE_QUANTITY[step] * (1 + 0.25 * extra)
    orders = [Order(main, main_qty, min(0.95, BASE_PURITY + 0.05 * extra))]
    for species in rng.sample(earlier, n_orders - 1):
        purity = min(0.95, rng.choice(SIDE_ORDER_PURITIES) + 0.03 * extra)
        orders.append(Order(species, main_qty * rng.uniform(*SIDE_ORDER_SHARE), purity))

    # Keep the whole contract achievable for whatever chain was rolled.
    cost = sum(o.quantity_gal * chem.feed_per_gal(o.species) for o in orders)
    scale = min(1.0, MAX_YIELD_SHARE * feed_gal / cost)
    for o in orders:
        o.quantity_gal = max(100, round(o.quantity_gal * scale * rng.uniform(0.9, 1.1), -2))

    # Each raw material through its own inlet, in proportion to what the orders use.
    need = dict.fromkeys(chem.raws_at(level), 0.0)
    for o in orders:
        for s, v in chem.breakdown(o.species).items():
            need[s] += o.quantity_gal * v
    total_need = sum(need.values()) or 1.0
    feeds = {s: Stream({s: max(MIN_RAW_GAL, round(feed_gal * n / total_need, -2))}) for s, n in need.items()}
    ordered = {o.species for o in orders}
    blend = rng.choice(list(feeds)) if rng.random() < BLEND_CHANCE.get(level, 0.5) else None
    for s, stream in feeds.items():
        if s != blend or not blend_feed(stream, s, level, chem, ordered, rng):
            contaminate(stream, s, level, extra, chem, ordered, rng)

    base = round((BASE_PAY + PAY_PER_LEVEL * (level - 1)) * (1 + PAY_PER_EXTRA_ORDER * (len(orders) - 1)), -1)
    bought = offer_intermediate(level, chem, orders, base, rng)
    return Contract(level, orders, feeds, base, bought=bought)


MIN_RAW_GAL = 1500  # every raw inlet gets at least this much
CONTAM_CHANCE = {1: 0.0, 2: 0.5, 3: 0.65}  # chance a raw feed arrives contaminated; 0.8 from contract 4
CONTAM_MAX = {2: 0.10, 3: 0.14}  # most of the feed the contaminant can be; 0.18 from contract 4
CONTAM_MIN = 0.04
BLEND_CHANCE = {1: 0.0, 2: 0.35}  # chance one raw feed is a blend instead; 0.5 from contract 3
BLEND_SHARE = (0.2, 0.35)  # how much of a blend is the other species


def contaminate(
    stream: Stream, raw: str, level: int, extra: int, chem: Chemistry, ordered: set, rng: random.Random
) -> None:
    """Maybe swap part of a raw feed for a contaminant: waste, another raw material, or a product
    the plant already makes (never one this contract orders). Never on contract 1; likelier and
    dirtier as contracts go on, and always past the end of the chain."""
    chance = 1.0 if extra > 0 else CONTAM_CHANCE.get(level, 0.8)
    if rng.random() >= chance:
        return
    step = min(level, len(chem.chain))
    options = (
        [chem.waste]
        + [s for s in chem.raws_at(level) if s != raw]
        + [p for p in chem.products[: step - 1] if p not in ordered]
    )
    dirt = rng.choice(options)
    share = rng.uniform(max(CONTAM_MIN, 0.05 if extra else 0.0), CONTAM_MAX.get(level, 0.18))
    total = stream.total()
    stream[raw] = total * (1 - share)
    stream[dirt] = stream.get(dirt, 0.0) + total * share


def blend_feed(
    stream: Stream, raw: str, level: int, chem: Chemistry, ordered: set, rng: random.Random
) -> bool:
    """Ship a raw feed as a blend: a good share of it is another species the plant can use,
    worth splitting off at the front. Another raw material, or an earlier product; never one
    this contract orders or that its own new reaction runs on (you could skip making it).
    False if there is nothing to blend in."""
    step = min(level, len(chem.chain))
    direct = set(chem.chain[step - 1].reactants)
    options = [s for s in chem.raws_at(level) if s != raw] + [
        p for p in chem.products[: step - 1] if p not in ordered and p not in direct
    ]
    if not options:
        return False
    other, share, total = rng.choice(options), rng.uniform(*BLEND_SHARE), stream.total()
    stream[raw] = total * (1 - share)
    stream[other] = total * share
    return True


BUY_CHANCE = 0.75  # chance a contract offers an upstream product for sale (when it has one: from contract 3)
BUY_PURITY = (0.88, 0.97)
BUY_STOCK = (0.8, 1.4)  # stock relative to what the orders need at 100% conversion
BUY_COST = (0.3, 0.6)  # buying all that need costs this share of the contract's base pay


def offer_intermediate(
    level: int, chem: Chemistry, orders: list[Order], base: float, rng: random.Random
) -> Bought | None:
    """Make or buy: maybe offer an earlier product the orders are made from as a priced extra
    inlet. Never one they ask for (you could just resell it) and never a reactant of the
    contract's own new reaction (you could skip straight to it): only something further
    upstream, so the level's reaction still runs on what you make. Buying it means you can skip
    or shrink the train that makes it; making it is free per gallon."""
    if level < 2 or rng.random() >= BUY_CHANCE:
        return None
    step = min(level, len(chem.chain))
    ordered = {o.species for o in orders}
    direct = set(chem.chain[step - 1].reactants)
    needs = {}
    for p in chem.products[: step - 1]:
        if p in ordered or p in direct:
            continue
        n = sum(o.quantity_gal * chem.breakdown(o.species, leaves=(p,)).get(p, 0.0) for o in orders)
        if n > 0:
            needs[p] = n
    if not needs:
        return None
    species = rng.choice(sorted(needs))
    need = needs[species]
    purity = rng.uniform(*BUY_PURITY)
    dirt = rng.choice([chem.waste, *chem.raws_at(level)])
    gal = max(200, round(need * rng.uniform(*BUY_STOCK) / purity, -2))
    price = max(0.05, round(base * rng.uniform(*BUY_COST) / need, 2))
    return Bought(species, Stream({species: gal * purity, dirt: gal * (1 - purity)}), price)


BONUS_PURITY = (0.05, 0.10)  # a bonus contract's orders are this much stricter than the ones it repeats
BONUS_QUANTITY = (1.0, 1.2)  # ... and this much bigger
MAX_BONUS_PURITY = 0.97
BONUS_PAY = 0.8  # its base pay, as a share of the repeated contract's
BONUS_FORFEIT = 0.5  # failing it (out of feed with no restarts left) costs this share of its base pay


def make_bonus(done: Contract, rng: random.Random) -> Contract:
    """The store's bonus contract: the contract just completed, harder. Same products to the same
    outlets (so the plant you built can do it), stricter purities, bigger orders and a tight feed
    allowance (RunState.size_bonus sets it from what the plant really needs). Optional, played
    before the next contract; it pays BONUS_PAY of the original and failing it costs money
    (Contract.forfeit) instead of ending the run."""
    orders = [
        Order(
            o.species,
            max(100, round(o.quantity_gal * rng.uniform(*BONUS_QUANTITY), -2)),
            min(MAX_BONUS_PURITY, round(o.purity + rng.uniform(*BONUS_PURITY), 2)),
        )
        for o in done.orders
    ]
    feeds = {s: Stream(st) for s, st in done.feeds.items()}  # composition only: sized later
    return Contract(done.level, orders, feeds, round(done.base_pay * BONUS_PAY, -1), bonus=True)
