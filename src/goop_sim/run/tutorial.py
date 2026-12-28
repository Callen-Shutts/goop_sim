"""The tutorial: one small, fixed contract with a hand dealt for it, then a fixed store.

Nothing here is random, so the guidance (scenes/tutorial.py) can point at the same things every
time. Contract 1's reaction is A -> B, with B the lightest species: feed A through a pump into the
reactor, split the reactor's outflow in a column (B over the top to PRODUCT, leftover A out the
bottom to WASTE). A second reaction, B -> C, is what the store's next contract would bring.
`tutorial_store` pays the contract and stocks a store that shows every kind of card (a NEEDED
column, a PRICEY and a DEAL card, three upgrades, one on sale) and a bonus contract. The run is
flagged `tutorial`: it is never saved, and it ends back at the title screen or in a new run.
"""

import random

from goop_sim.content.archetypes import ARCHETYPES, make
from goop_sim.content.store import Offer, item_price
from goop_sim.content.upgrades import UPGRADE_TYPES, Upgrade
from goop_sim.run.contract import Contract, Order
from goop_sim.run.state import RunState
from goop_sim.sim.chemistry import ORGANIC, Chemistry, Properties, conserving
from goop_sim.sim.equipment import Pump, Reactor, Separator
from goop_sim.sim.stream import Stream

SEED = 0
ORDER_GAL = 500
PURITY = 0.90
FEED_GAL = 2_000
RESTARTS = 99  # running dry just restocks the feed; the tutorial can't be lost
MONEY = 0  # nothing to buy: the hand is all the mission needs
STORE_MIN_MONEY = 600  # the store's lessons need the NEEDED card affordable, however messy the run
NEXT_ORDER = ("C", 600, 0.85)  # what the store's next contract asks for


def tutorial_chemistry() -> Chemistry:
    """A -> B (then B -> C, the store's next contract), boiling order B (light), A, C, W (heavy),
    easy splits, all one phase."""
    chem = Chemistry([conserving({"A": 1}, "B"), conserving({"B": 1}, "C")], {"A": 1}, "W")
    chem.props = Properties(
        ladder=["B", "A", "C", "W"], alpha=[3.0, 2.0, 1.5], phase=dict.fromkeys(("A", "B", "C", "W"), ORGANIC)
    )
    return chem


def tutorial_contract() -> Contract:
    return Contract(1, [Order("B", ORDER_GAL, PURITY)], {"A": Stream({"A": FEED_GAL})}, base_pay=600)


def tutorial_run() -> RunState:
    """A RunState for the tutorial: the fixed chemistry, a pump, a reactor and a column, and the
    tutorial contract started."""
    run = RunState.__new__(RunState)
    run._setup(SEED, tutorial_chemistry(), deal=False)
    run.tutorial = True
    run.money = MONEY
    chem, namer = run.chem, run.namer
    run.inventory = [
        Pump(namer("P"), min_gpm=50, max_gpm=200, trait="pump.standard"),
        Reactor(
            namer("R"),
            reaction=chem.chain[0],
            conversion=0.85,
            rated_gpm=250,
            volume_gal=200,
            trait="reactor.standard",
        ),
        Separator(namer("C"), props=chem.props, stages=7, rated_gpm=250, cut=0, trait="column.standard"),
    ]
    contract = tutorial_contract()
    contract.rolled_feeds = {s: Stream(st) for s, st in contract.feeds.items()}
    run.start_contract(contract)
    run.restarts_left = RESTARTS
    return run


def unit(run: RunState, kind: type):
    """The tutorial's one unit of `kind`, placed or not."""
    for eq in run.net.equipment + run.inventory:
        if type(eq) is kind:
            return eq
    return None


def placed(run: RunState, kind: type) -> bool:
    eq = unit(run, kind)
    return eq is not None and eq in run.net.equipment


def piped(run: RunState, source, target, out_index: int | None = None) -> bool:
    """True if a pipe runs from `source` (out port `out_index`, or any) into `target`."""
    return any(
        p.out.equipment is source
        and p.into.equipment is target
        and (out_index is None or p.out.index == out_index)
        for p in run.net.pipes
    )


def tutorial_store(run: RunState) -> None:
    """Pay the met tutorial contract and stock the store with fixed cards, the next contract (C,
    a new reaction with its free reactor) and a bonus contract, ready to show (no background
    sizing). Call once, when the contract is met."""
    pay = run.preview_payout()
    run.money += pay.total
    run.earned += pay.total
    run.last_payout = pay
    chem, namer, rng = run.chem, run.namer, random.Random(SEED)
    species, gal, purity = NEXT_ORDER
    run.next_contract = Contract(2, [Order(species, gal, purity)], {"A": Stream({"A": 8_000})}, base_pay=700)
    run.next_contract.rolled_feeds = {s: Stream(st) for s, st in run.next_contract.feeds.items()}
    run.grant = [
        Reactor(
            namer("R"),
            reaction=chem.chain[1],
            conversion=0.75,
            rated_gpm=200,
            volume_gal=250,
            trait="reactor.standard",
        )
    ]

    def unit_offer(key, rarity, markup=1.0, needed=""):
        eq = make(ARCHETYPES[key], rng, namer, chem, rarity, chem.chain[1])
        return Offer(eq, "unit", item_price(eq, 2, markup), markup=markup, needed=needed)

    def upgrade_offer(key, rarity, sale=False):
        up = Upgrade(UPGRADE_TYPES[key], rarity)
        return Offer(up, "upgrade", item_price(up, 2), sale=sale)

    run.offers = [
        unit_offer("tank.storage", "common", markup=1.4),  # PRICEY
        unit_offer("column.sharp", "common", needed=f"{species} AT {purity:.0%}+"),
        unit_offer("pump.variable", "rare", markup=0.8),  # DEAL
        upgrade_offer("upgrade.catalyst", "common"),
        upgrade_offer("upgrade.retray", "uncommon", sale=True),
        upgrade_offer("upgrade.impeller", "rare"),
    ]
    run.money = max(run.money, STORE_MIN_MONEY)
    done = run.contract
    run.bonus = Contract(
        1,
        [Order(o.species, o.quantity_gal + 100, min(0.97, o.purity + 0.05)) for o in done.orders],
        {"A": Stream({"A": 900})},
        base_pay=round(done.base_pay * 0.8, -1),
        bonus=True,
    )
    run.bonus.rolled_feeds = {s: Stream(st) for s, st in run.bonus.feeds.items()}
    run.bonus_ready = True
    run.bonus_result = None


def needed_offer(run: RunState) -> Offer | None:
    return next((o for o in run.offers if o.needed), None)
