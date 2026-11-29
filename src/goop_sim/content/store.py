"""The store between contracts: three offers, each in a slot with a job, plus comparisons that tell
you how an offer stacks up against what you already own.

Slots:
  contract - helps with the next contract. If your plant (plus the free reactor) can't reach an
             order's purity, it is guaranteed to be a column that can (flagged NEEDED); can you
             afford it is the run's main money pressure. Otherwise a column, reactor, pump or
             upgrade for the contract.
  plant    - an upgrade for a unit you already own.
  wildcard - anything, at least uncommon.
One offer per visit is on sale. Locked offers survive a reroll. Units in the inventory can be
sold back for half their price.
"""

import random
from dataclasses import dataclass

from goop_sim.content.archetypes import ARCHETYPES, RARITIES, archetype_of, kind_of, make, roll_rarity, sold, tier
from goop_sim.content import solver
from goop_sim.content.equipment import Namer, price_of, split_sharpness
from goop_sim.content.upgrades import Upgrade, roll_upgrade
from goop_sim.sim.chemistry import Chemistry
from goop_sim.sim.equipment import Equipment, Mixer, Pump, Reactor, Separator, Splitter, Tank

SLOTS = ("contract", "plant", "wildcard")
SLOT_TITLES = {"contract": "FOR NEXT CONTRACT", "plant": "PLANT UPGRADE", "wildcard": "WILDCARD"}
SALE_DISCOUNT = 0.3
SELL_BACK = 0.5
WILDCARD_UPGRADE_CHANCE = 0.25
STRICT_PURITY = 0.85  # an order this strict makes the contract slot lean to sharp columns
PRICE_GROWTH = 0.35  # store prices rise this much per contract after the first store


@dataclass(eq=False)
class Offer:
    item: object  # Equipment or Upgrade
    slot: str
    base_price: int
    sale: bool = False
    locked: bool = False
    sold: bool = False
    needed: str = ""  # set when this is the guaranteed fix: e.g. "D AT 90%+"

    @property
    def price(self) -> int:
        return int(round(self.base_price * (1 - SALE_DISCOUNT) / 10) * 10) if self.sale else self.base_price

    @property
    def rarity(self) -> str:
        return self.item.rarity

    @property
    def is_upgrade(self) -> bool:
        return isinstance(self.item, Upgrade)

    @property
    def title(self) -> str:
        return self.item.title if self.is_upgrade else archetype_of(self.item).title

    @property
    def blurb(self) -> str:
        return self.item.blurb if self.is_upgrade else archetype_of(self.item).blurb


def price_factor(level: int) -> float:
    """Store prices for the visit before `level` (2 = first store)."""
    return 1 + PRICE_GROWTH * max(0, level - 2)


def item_price(item, level: int = 2) -> int:
    base = item.base_price if isinstance(item, Upgrade) else price_of(item)
    return int(round(base * price_factor(level) / 10) * 10)


def sell_price(eq: Equipment) -> int:
    return int(round(price_of(eq) * SELL_BACK / 10) * 10)


# -- what goes in each slot ---------------------------------------------------------


def _reaction_for(rng, chem: Chemistry, level: int, species: list[str] | None = None):
    known = chem.known(level)
    making = [r for r in known if species and next(iter(r.products)) in species]
    return rng.choice(making or known)


def _equipment(rng, chem, namer, level, arch, rarity, species=None):
    reaction = None
    if arch.kind == "reactor" or arch.needs_reaction:
        reaction = _reaction_for(rng, chem, level, species)
    elif arch.kind == "column" and (species or rng.random() < 0.5):
        reaction = _reaction_for(rng, chem, level, species)  # a column that separates a product
    return make(arch, rng, namer, chem, rarity, reaction)


def fixing_column(rng, chem, namer, level, order, owned, contract) -> Equipment:
    """A column that, with what's owned, gets `order` to its purity in the level solver's best
    design (see content/solver.py), with the contract's other orders still taken into account.
    It separates the product from what is actually left in its stream (reactants, species carried
    over from upstream, waste), not just from the reaction's reactants. It is the cheapest that
    works: commons are tried first and rarity only climbs if it has to (a rare polisher is the
    backstop), so the must-buy is fair rather than a luck-of-the-roll price spike."""
    reaction = solver.reaction_making(chem, order.species)
    plan = solver.solve(owned, chem, contract)
    against = [k for k, f in plan.contaminants(order.species).items() if f > solver.TRACE]
    scratch = Namer()  # trial units don't use up real tag numbers
    strict = order.purity >= STRICT_PURITY

    def fixes(cand) -> bool:
        return order not in solver.solve(owned + [cand], chem, contract, first=True).purity_unmet

    options = {"column.sharp": 3, "column.polisher": 2} if strict else {"column.sharp": 3, "column.capacity": 2, "column.polisher": 1}
    best = None
    for rarity in RARITIES:
        for _ in range(8):
            key = rng.choices(list(options), weights=list(options.values()))[0]
            cand = make(ARCHETYPES[key], rng, scratch, chem, rarity, reaction, against)
            if fixes(cand) and (best is None or price_of(cand) < price_of(best)):
                best = cand
        if best is not None:
            break
    if best is None:
        best = make(ARCHETYPES["column.polisher"], rng, scratch, chem, "rare", reaction, against)
    best.name = namer("C")
    return best


def contract_item(rng, chem, namer, level, contract=None, owned=()) -> Equipment:
    """Something useful for the next contract (when the plant can already meet it): a column,
    reactor or pump for it, or an upgrade for a unit you own."""
    species = [o.species for o in contract.orders] if contract else [chem.target(level)]
    strict = bool(contract) and max(o.purity for o in contract.orders) >= STRICT_PURITY
    rarity = roll_rarity(rng, level)
    roll = rng.random()
    if roll < 0.25 and owned:
        up = roll_upgrade(rng, level, list(owned))
        if up:
            return up
    if roll < 0.55:
        weights = {"column.sharp": 3, "column.polisher": 3, "column.capacity": 1} if strict else {
            "column.sharp": 2, "column.polisher": 1, "column.capacity": 2}
    elif roll < 0.8:
        weights = {"reactor.catalyst": 1, "reactor.throughput": 1, "reactor.selective": 1}
    else:
        weights = {"pump.metering": 1, "pump.booster": 1, "pump.variable": 1}
    key = rng.choices(list(weights), weights=list(weights.values()))[0]
    return _equipment(rng, chem, namer, level, ARCHETYPES[key], rarity, species)


_WILD_KINDS = {"pump": 3, "tank": 2, "reactor": 2, "column": 2, "splitter": 1, "mixer": 1}


def wildcard_item(rng, chem, namer, level, owned):
    """Anything, at least uncommon: sometimes an upgrade, usually a unit."""
    if owned and rng.random() < WILDCARD_UPGRADE_CHANCE:
        up = roll_upgrade(rng, level, owned, floor="uncommon")
        if up:
            return up
    kind = rng.choices(list(_WILD_KINDS), weights=list(_WILD_KINDS.values()))[0]
    arch = rng.choice(sold(kind))
    return _equipment(rng, chem, namer, level, arch, roll_rarity(rng, level, floor="uncommon"))


def plant_item(rng, chem, namer, level, owned):
    """An upgrade for something owned (a unit if nothing owned can be upgraded)."""
    up = roll_upgrade(rng, level, owned)
    if up:
        return up
    arch = rng.choice(sold())
    return _equipment(rng, chem, namer, level, arch, roll_rarity(rng, level))


def roll_offer(slot: str, rng: random.Random, chem: Chemistry, namer: Namer, level: int, contract, owned) -> Offer:
    """A regular offer for `slot` (no guarantee involved)."""
    if slot == "contract":
        item = contract_item(rng, chem, namer, level, contract, owned)
    elif slot == "plant":
        item = plant_item(rng, chem, namer, level, owned)
    else:
        item = wildcard_item(rng, chem, namer, level, owned)
    return Offer(item, slot, item_price(item, level))


def _fill(slots, rng, chem, namer, level, contract, owned) -> dict:
    """Offers for `slots`. While the plant (owned + fixes so far) can't reach the contract's
    purities (by the level solver), the next slot gets a column that fixes the strictest unmet
    order (flagged needed), so buying the flagged offers is always enough. Feed quantity is
    handled separately: RunState tops up the contract's feed (see RunState.ensure_feed)."""
    have = list(owned)
    out = {}
    for slot in slots:
        unmet = solver.first_unmet(have, chem, contract) if contract is not None else None
        if unmet is not None:
            col = fixing_column(rng, chem, namer, level, unmet, have, contract)
            have.append(col)
            out[slot] = Offer(col, slot, item_price(col, level), needed=f"{unmet.species} AT {unmet.purity:.0%}+")
        else:
            out[slot] = roll_offer(slot, rng, chem, namer, level, contract, owned)
    return out


def stock_store(rng, chem, namer, level, contract, owned) -> list[Offer]:
    """A fresh store for the visit before `level`: one offer per slot, one of them on sale.
    `owned` should include the free grant: it is what the plant will have for the contract."""
    filled = _fill(SLOTS, rng, chem, namer, level, contract, owned)
    offers = [filled[slot] for slot in SLOTS]
    rng.choice(offers).sale = True
    return offers


def reroll_offers(offers: list[Offer], rng, chem, namer, level, contract, owned) -> list[Offer]:
    """New offers in every slot except locked ones (which keep their price and sale). The
    guarantee counts a locked unit as something you'll have."""
    kept = [o for o in offers if o.locked]
    have = list(owned) + [o.item for o in kept if not o.is_upgrade]
    filled = _fill([o.slot for o in offers if not o.locked], rng, chem, namer, level, contract, have)
    return [o if o.locked else filled[o.slot] for o in offers]


# -- comparisons ---------------------------------------------------------------------


@dataclass(frozen=True)
class Stat:
    label: str
    value: float  # higher is better
    text: str
    scale: float  # value at a full bar
    points: bool = False  # a 0-1 share: compare in percentage points, not relative %


def stats(eq: Equipment) -> list[Stat]:
    """The two or three numbers that matter for this kind of unit."""
    if isinstance(eq, Pump):
        return [
            Stat("MAX FLOW", eq.max_gpm, f"{eq.max_gpm:.0f} GPM", 850),
            Stat("TURNDOWN", 1 - eq.min_gpm / eq.max_gpm, f"{eq.min_gpm:.0f}-{eq.max_gpm:.0f} GPM", 1.0, points=True),
        ]
    if isinstance(eq, Tank):
        return [Stat("CAPACITY", eq.capacity_gal, f"{eq.capacity_gal:,.0f} GAL", 20_000)]
    if isinstance(eq, Reactor):
        side = f"{eq.side.label} {eq.side_conversion:.0%}" if eq.side else "NONE"
        return [
            Stat("CONVERSION", eq.conversion, f"{eq.conversion:.0%}", 1.0, points=True),
            Stat("RATED FLOW", eq.rated_gpm, f"{eq.rated_gpm:.0f} GPM", 420),
            Stat("NO SIDE RXN", 1 - eq.side_conversion if eq.side else 1.0, side, 1.0, points=True),
        ]
    if isinstance(eq, Separator):
        clean = split_sharpness(eq)
        return [
            Stat("CLEAN SPLIT", clean, f"{clean:.1%}", 1.0, points=True),
            Stat("RATED FLOW", eq.rated_gpm, f"{eq.rated_gpm:.0f} GPM", 580),
        ]
    if isinstance(eq, Splitter):
        return [Stat("FINE TUNING", (0.06 - eq.step) / 0.05, f"{eq.step:.0%} STEPS", 1.0)]
    if isinstance(eq, Mixer):
        return [Stat("INLETS", eq.n_in, str(eq.n_in), 3)]
    return []


def comparable(eq: Equipment, other: Equipment) -> bool:
    """Same kind; reactors only against reactors running the same reaction."""
    if other is eq or kind_of(other) != kind_of(eq):
        return False
    if isinstance(eq, Reactor):
        return other.reaction is eq.reaction
    return True


def compare(eq: Equipment, owned: list[Equipment]) -> list[tuple[Stat, float | None]]:
    """Each stat of `eq` with the best value among comparable owned units (None if none)."""
    rivals = [o for o in owned if comparable(eq, o)]
    out = []
    for i, stat in enumerate(stats(eq)):
        values = [stats(o)[i].value for o in rivals]
        out.append((stat, max(values) if values else None))
    return out


def delta_text(stat: Stat, best: float | None) -> tuple[str, int]:
    """("+12% vs best", +1/-1/0) for showing how a stat compares; sign is better/worse/same."""
    if best is None:
        return "NONE OWNED", 0
    diff = stat.value - best
    if stat.points:
        pts = diff * 100
        if abs(pts) < 0.5:
            return "SAME AS BEST", 0
        return f"{pts:+.0f} PTS VS BEST", 1 if pts > 0 else -1
    if best <= 0:
        return "NEW", 0
    rel = diff / best
    if abs(rel) < 0.005:
        return "SAME AS BEST", 0
    return f"{rel:+.0%} VS BEST", 1 if rel > 0 else -1


def column_cut(eq: Separator) -> str:
    """'TOP: C W | BTM: A B' — which species a column sends where."""
    top = " ".join(s for s, f in eq.top.items() if f >= 0.5) or "-"
    bottom = " ".join(s for s, f in eq.top.items() if f < 0.5) or "-"
    return f"TOP: {top} | BTM: {bottom}"


__all__ = [
    "ARCHETYPES", "Offer", "SLOTS", "SLOT_TITLES", "Stat", "column_cut", "compare", "contract_item", "delta_text",
    "item_price", "plant_item", "reroll_offers", "roll_offer", "sell_price", "stats", "stock_store", "tier", "wildcard_item",
]
