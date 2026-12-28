"""The store between contracts: six cards in two rows, plus comparisons that tell you how an offer
stacks up against what you already own.

Rows:
  unit    - three equipment cards. If your plant (plus the free reactor) can't reach an order's
            purity, the first ones are guaranteed fixes (flagged NEEDED, fairly priced); can you
            afford them is the run's main money pressure. Otherwise the first card is a column,
            reactor or pump for the next contract and the others are anything.
  upgrade - three upgrades for units you own.
Store cards are marked up by rarity (MARKUP): commons are usually overpriced for what they do,
rares are sometimes a real deal. One offer per visit is on sale. A locked offer survives a reroll.
Units in the inventory can be sold back for half their price.
"""

import random
from dataclasses import dataclass
from itertools import combinations

from goop_sim.content import solver
from goop_sim.content.archetypes import (
    ARCHETYPES,
    RARITIES,
    archetype_of,
    kind_of,
    make,
    roll_rarity,
    sold,
    tier,
)
from goop_sim.content.equipment import Namer, price_of, split_sharpness
from goop_sim.content.upgrades import Upgrade, roll_upgrade
from goop_sim.sim.chemistry import Chemistry
from goop_sim.sim.equipment import Decanter, Equipment, Mixer, Pump, Reactor, Separator, Splitter, Tank

UNIT_SLOTS = UPGRADE_SLOTS = 3
SLOTS = ("unit",) * UNIT_SLOTS + ("upgrade",) * UPGRADE_SLOTS  # top row units, bottom row upgrades
SLOT_TITLES = {"unit": "EQUIPMENT", "upgrade": "UPGRADE"}
SALE_DISCOUNT = 0.3
SELL_BACK = 0.5
STRICT_PURITY = 0.85  # an order this strict makes the contract-focused card lean to sharp columns
PRICE_GROWTH = 0.35  # store prices rise this much per contract after the first store
# Price multiplier range per rarity for regular store cards (not NEEDED fixes): commons usually
# cost more than they are worth, rares can be a bargain.
MARKUP = {"common": (1.1, 1.45), "uncommon": (0.95, 1.25), "rare": (0.75, 1.05)}


@dataclass(eq=False)
class Offer:
    item: object  # Equipment or Upgrade
    slot: str
    base_price: int
    sale: bool = False
    locked: bool = False
    sold: bool = False
    needed: str = ""  # set when this is the guaranteed fix: e.g. "D AT 90%+"
    markup: float = 1.0  # price multiplier rolled for this card (see MARKUP)

    @property
    def deal(self) -> str:
        """'DEAL' for a card priced well under its worth, 'PRICEY' for one well over, else ''."""
        if self.needed:
            return ""
        return "DEAL" if self.markup < 0.95 else "PRICEY" if self.markup > 1.3 else ""

    @property
    def price(self) -> int:
        return int(round(self.base_price * (1 - SALE_DISCOUNT) / 10) * 10) if self.sale else self.base_price

    @property
    def key(self) -> str:
        """The archetype or upgrade type on the card."""
        return self.item.key if isinstance(self.item, Upgrade) else self.item.trait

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


def item_price(item, level: int = 2, markup: float = 1.0) -> int:
    base = item.base_price if isinstance(item, Upgrade) else price_of(item)
    return int(round(base * price_factor(level) * markup / 10) * 10)


def roll_markup(rng, rarity: str) -> float:
    return rng.uniform(*MARKUP[rarity])


def sell_price(eq: Equipment) -> int:
    """Half of what the unit is worth, less any discount it was bought at: a parts-bin unit sells
    for half its fixed price, so buying parts to resell never pays."""
    return int(round((price_of(eq) - eq.discount) * SELL_BACK / 10) * 10)


# -- what goes in each slot ---------------------------------------------------------


def _reaction_for(rng, chem: Chemistry, level: int, species: list[str] | None = None):
    known = chem.known(level)
    making = [r for r in known if species and next(iter(r.products)) in species]
    return rng.choice(making or known)


def _equipment(rng, chem, namer, level, arch, rarity, species=None):
    reaction = None
    if arch.kind in ("reactor", "column") or arch.needs_reaction:
        reaction = _reaction_for(rng, chem, level, species)  # a column's cut starts next to its product
    return make(arch, rng, namer, chem, rarity, reaction)


FIX_KINDS = {"column.sharp": 4, "column.capacity": 1, "decanter.standard": 2, "reactor.catalyst": 2}
FIX_TRIES = 4  # candidates per rarity


# Never a superfractionator: a near-perfect column is a lucky find, not something the store owes you.
KITS = (("column.sharp", "decanter.standard"), ("column.sharp", "column.sharp"))
SINGLE_KITS = (("decanter.standard",), ("column.sharp",))


def kit_size(level: int) -> tuple[int, str]:
    """How many backstops (and how rare) the store may lean on for the visit before `level`: one
    uncommon before contracts 2 and 3, two after. A contract with a hard split then asks for less
    purity instead of a stack of must-buys (the plant shouldn't just grow a column per product)."""
    return (1, "uncommon") if level <= 3 else (2, "uncommon")


def backstop_kit(rng, chem, contract=None, owned=(), level: int = 99) -> list[Equipment]:
    """The best the store can always fall back on (see kit_size): two packed columns, or one and
    a decanter (just one of either early on), whichever lets `owned` reach the contract's purities best (the decanter
    only helps when phases differ). Contract purities are capped to what the plant reaches with
    these (see solver.cap_purities), and the NEEDED offers always converge on that."""
    size, rarity = kit_size(level)
    scratch = Namer()
    if size == 1:
        kits = [[make(ARCHETYPES[keys[0]], rng, scratch, chem, rarity)] for keys in SINGLE_KITS]
    else:
        kits = [[make(ARCHETYPES[key], rng, scratch, chem, rarity) for key in keys[:size]] for keys in KITS]
    if contract is None:
        return kits[0]

    def reach(kit):
        plan = solver.solve(list(owned) + kit, chem, contract)
        return (
            sum(min(p, o.purity + solver.PURITY_MARGIN) for o, p in zip(contract.orders, plan.purities)),
            -sum(price_of(eq) for eq in kit),  # equally good: the cheaper backstops
        )

    return max(kits, key=reach)


def _reaches_all(units, chem, contract) -> bool:
    return not solver.solve(units, chem, contract, first=True).purity_unmet


def fixing_item(
    rng, chem, namer, level, order, owned, contract, kit=(), slots_after: int = 0
) -> tuple[Equipment, list]:
    """The cheapest unit that, with what's owned, gets `order` to its purity in the level
    solver's best design: more stages (a packed column or superfractionator), a decanter, or a
    higher-conversion reactor for one of the reactions it needs. Commons are tried first.

    `kit` are backstops (backstop_kit) of which `slots_after` can still be bought after this
    one: a candidate is only taken if the plant can still reach every order with some of them,
    so the NEEDED offers always converge. If no candidate does, a backstop is offered. Returns
    (item, backstops still in reserve)."""
    kit = list(kit)
    scratch = Namer()  # trial units don't use up real tag numbers
    reactions = solver.needed_reactions(chem, [order.species])

    def fixes(cand) -> bool:
        return order not in solver.solve([*owned, cand], chem, contract, first=True).purity_unmet

    def reserve_after(cand, pool):
        """Backstops to keep in reserve if `cand` is bought, or None if it would strand the plant."""
        if not pool:
            return [] if _reaches_all([*owned, cand], chem, contract) else None
        k = min(slots_after, len(pool))
        for combo in combinations(pool, k):
            if _reaches_all([*owned, cand, *list(combo)], chem, contract):
                return list(combo)
        return None

    cands = []
    for rarity in RARITIES:
        for _ in range(FIX_TRIES):
            key = rng.choices(list(FIX_KINDS), weights=list(FIX_KINDS.values()))[0]
            reaction = (
                rng.choice(reactions)
                if reactions and key.startswith("reactor")
                else _reaction_for(rng, chem, level, [order.species])
            )
            cands.append(make(ARCHETYPES[key], rng, scratch, chem, rarity, reaction))
    cands.sort(key=price_of)
    for cand in cands:
        if fixes(cand):
            reserve = reserve_after(cand, kit)
            if reserve is not None:
                return _named(cand, namer), reserve
    for item in kit:  # the backstops: one that helps and keeps the rest workable
        rest = [k for k in kit if k is not item]
        if fixes(item) and reserve_after(item, rest) is not None:
            return _named(item, namer), rest
    if kit:
        return _named(kit[0], namer), kit[1:]
    return _named(cands[-1], namer), []


def _named(eq: Equipment, namer) -> Equipment:
    eq.name = namer({"Reactor": "R", "Decanter": "D"}.get(type(eq).__name__, "C"))
    return eq


def contract_item(rng, chem, namer, level, contract=None) -> Equipment:
    """Equipment for the next contract: a column, reactor or pump for its products."""
    species = [o.species for o in contract.orders] if contract else [chem.target(level)]
    strict = bool(contract) and max(o.purity for o in contract.orders) >= STRICT_PURITY
    rarity = roll_rarity(rng, level)
    roll = rng.random()
    if roll < 0.55:
        weights = (
            {"column.sharp": 3, "column.polisher": 3, "column.capacity": 1, "decanter.standard": 2}
            if strict
            else {"column.sharp": 2, "column.polisher": 1, "column.capacity": 2, "decanter.standard": 2}
        )
    elif roll < 0.8:
        weights = {"reactor.catalyst": 1, "reactor.throughput": 1, "reactor.selective": 1}
    else:
        weights = {"pump.metering": 1, "pump.booster": 1, "pump.variable": 1}
    weights = {k: w for k, w in weights.items() if tier(ARCHETYPES[k].min_rarity) <= tier(rarity)}
    key = rng.choices(list(weights), weights=list(weights.values()))[0]
    return _equipment(rng, chem, namer, level, ARCHETYPES[key], rarity, species)


_WILD_KINDS = {"pump": 3, "tank": 2, "reactor": 2, "column": 2, "decanter": 1, "splitter": 1, "mixer": 1}


def wildcard_item(rng, chem, namer, level) -> Equipment:
    """Any unit, at the visit's usual rarity odds."""
    kind = rng.choices(list(_WILD_KINDS), weights=list(_WILD_KINDS.values()))[0]
    rarity = roll_rarity(rng, level)
    arch = rng.choice(sold(kind, rarity) or sold(kind))
    return _equipment(rng, chem, namer, level, arch, rarity)


def upgrade_item(rng, chem, namer, level, owned, avoid=()):
    """An upgrade for something owned, preferring a type not in `avoid` (keys already on the
    row); a unit if nothing owned can be upgraded."""
    up = None
    for _ in range(6):
        up = roll_upgrade(rng, level, list(owned))
        if up is None or up.key not in avoid:
            break
    if up:
        return up
    return wildcard_item(rng, chem, namer, level)


def roll_offer(
    slot: str,
    rng: random.Random,
    chem: Chemistry,
    namer: Namer,
    level: int,
    contract,
    owned,
    focused: bool = False,
    avoid=(),
) -> Offer:
    """A regular offer for `slot` (no guarantee involved), marked up by its rarity. `focused`:
    a unit for the next contract rather than anything."""
    if slot == "upgrade":
        item = upgrade_item(rng, chem, namer, level, owned, avoid)
    elif focused:
        item = contract_item(rng, chem, namer, level, contract)
    else:
        item = wildcard_item(rng, chem, namer, level)
    markup = roll_markup(rng, item.rarity)
    return Offer(item, slot, item_price(item, level, markup), markup=markup)


def _fill(
    slots, rng, chem, namer, level, contract, owned, kit=(), focus: bool = True, taken=()
) -> list[Offer]:
    """Offers for `slots` (in order). While the plant (owned + fixes so far) can't reach the
    contract's purities (by the level solver), the next unit slot gets the cheapest fix for the
    strictest unmet order (flagged needed, not marked up), so buying the flagged offers is always
    enough: contract purities are capped to what owned + the backstop `kit` reach. The first
    other unit slot is focused on the next contract when `focus`. Feed quantity is handled
    separately: RunState tops up the contract's feed (see RunState.ensure_feed)."""
    have = list(owned)
    reserve = list(kit)
    keys = list(taken)  # upgrade types already on the row
    out = []
    unit_slots = [i for i, s in enumerate(slots) if s == "unit"]
    for i, slot in enumerate(slots):
        unmet = None
        if slot == "unit" and contract is not None:
            unmet = solver.first_unmet(have, chem, contract)
        if unmet is not None:
            after = sum(1 for j in unit_slots if j > i)
            item, reserve = fixing_item(rng, chem, namer, level, unmet, have, contract, reserve, after)
            have.append(item)
            out.append(
                Offer(item, slot, item_price(item, level), needed=f"{unmet.species} AT {unmet.purity:.0%}+")
            )
            continue
        offer = roll_offer(
            slot, rng, chem, namer, level, contract, owned, focused=slot == "unit" and focus, avoid=keys
        )
        if slot == "unit":
            focus = False
        elif offer.is_upgrade:
            keys.append(offer.item.key)
        out.append(offer)
    return out


def stock_store(rng, chem, namer, level, contract, owned, kit=()) -> list[Offer]:
    """A fresh store for the visit before `level`: three units then three upgrades, one of them
    on sale. `owned` should include the free grant: it is what the plant will have for the
    contract."""
    offers = _fill(SLOTS, rng, chem, namer, level, contract, owned, kit)
    rng.choice(offers).sale = True
    return offers


def reroll_offers(offers: list[Offer], rng, chem, namer, level, contract, owned, kit=()) -> list[Offer]:
    """New offers in every slot except locked ones (which keep their price and sale). The
    guarantee counts a locked unit as something you'll have."""
    kept = [o for o in offers if o.locked]
    have = list(owned) + [o.item for o in kept if not o.is_upgrade]
    focus = not any(o.slot == "unit" and not o.needed for o in kept)
    taken = [o.item.key for o in kept if o.is_upgrade]
    filled = iter(
        _fill(
            [o.slot for o in offers if not o.locked],
            rng,
            chem,
            namer,
            level,
            contract,
            have,
            kit,
            focus,
            taken,
        )
    )
    return [o if o.locked else next(filled) for o in offers]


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
            Stat(
                "TURNDOWN",
                1 - eq.min_gpm / eq.max_gpm,
                f"{eq.min_gpm:.0f}-{eq.max_gpm:.0f} GPM",
                1.0,
                points=True,
            ),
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
    if isinstance(eq, Decanter):
        return [
            Stat("CLEAN SPLIT", 1 - eq.leak, f"{1 - eq.leak:.0%} BY PHASE", 1.0, points=True),
            Stat("RATED FLOW", eq.rated_gpm, f"{eq.rated_gpm:.0f} GPM", 580),
        ]
    if isinstance(eq, Separator) and eq.distills:
        return [
            Stat("STAGES", eq.stages, f"{eq.stages:.0f}", 32),
            Stat("RATED FLOW", eq.rated_gpm, f"{eq.rated_gpm:.0f} GPM", 580),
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
        return [Stat("INLETS", eq.n_in, str(eq.n_in), 4)]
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
    """What a separator does, in one line: a column's stages and current cut, or which species
    a decanter or fixed column sends where ('TOP: C W | BTM: A B')."""
    if eq.distills:
        light, heavy = eq.keys
        return f"{eq.stages:.0f} STAGES, CUT {light}|{heavy}"
    top = " ".join(s for s, f in eq.top.items() if f >= 0.5) or "-"
    bottom = " ".join(s for s, f in eq.top.items() if f < 0.5) or "-"
    return f"TOP: {top} | BTM: {bottom}"


__all__ = [
    "ARCHETYPES",
    "SLOTS",
    "SLOT_TITLES",
    "Offer",
    "Stat",
    "column_cut",
    "compare",
    "contract_item",
    "delta_text",
    "item_price",
    "reroll_offers",
    "roll_offer",
    "sell_price",
    "stats",
    "stock_store",
    "tier",
    "upgrade_item",
    "wildcard_item",
]
