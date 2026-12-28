"""Feedstocks: one inlet per raw material, contaminated feeds, a late raw material, bought
intermediates (make or buy)."""

import random

import pytest

from goop_sim.content import solver
from goop_sim.content.equipment import Namer, level_grant, starting_hand
from goop_sim.run.contract import BLEND_SHARE, BUY_CHANCE, CONTAM_MIN, Bought, Order, make_contract, settle
from goop_sim.run.state import RunState
from goop_sim.sim.chemistry import LATE_RAW, generate_chemistry
from goop_sim.sim.equipment import Feed, Pump
from goop_sim.sim.network import Port
from goop_sim.sim.stream import Stream
from tests.test_solver import contract as hand_contract
from tests.test_solver import raw_feeds


def seed_where(test, start=0):
    return next(s for s in range(start, start + 500) if test(generate_chemistry(random.Random(s))))


def test_each_raw_material_has_its_own_pure_inlet():
    seed = seed_where(lambda c: len(c.raws_at(1)) == 2)
    run = RunState(seed)
    assert set(run.contract.feeds) == {"A", "B"}
    for s in ("A", "B"):
        inlet = run.feeds[f"FEED {s}"]
        assert isinstance(inlet, Feed) and inlet in run.net.equipment
        assert inlet.stock.fraction(s) == pytest.approx(1.0)  # contract 1 is clean, never premixed
        assert inlet.stock.total() == pytest.approx(run.contract.feeds[s].total())
    assert run.feed is run.feeds["FEED A"]


def test_running_one_raw_dry_is_out_of_feed():
    seed = seed_where(lambda c: len(c.raws_at(1)) == 2)
    run = RunState(seed)
    assert not run.feed_empty
    run.feeds["FEED B"].stock.take(1e9)
    assert run.feed_empty
    assert run.restart() and not run.feed_empty


def test_feeds_get_dirtier_but_contract_1_is_clean():
    dirty = dict.fromkeys(range(1, 8), 0)
    shares, blends = [], 0
    for seed in range(60):
        rng = random.Random(seed)
        chem = generate_chemistry(rng)
        for level in range(1, 8):
            c = make_contract(level, chem, rng)
            ordered = {o.species for o in c.orders}
            for s, stock in c.feeds.items():
                others = {k for k, v in stock.items() if k != s and v > 0}
                if not others:
                    continue
                dirty[level] += 1
                (k,) = others  # one contaminant per feed
                assert k not in ordered  # never something you could sell straight on
                assert k == chem.waste or k in chem.raws or k in chem.products[: level - 1]
                if (
                    stock.fraction(k) >= BLEND_SHARE[0] - 1e-9
                ):  # a blend: something useful, never the level's own reactant
                    blends += 1
                    assert k != chem.waste
                    assert k in chem.raws or k not in chem.chain[min(level, len(chem.chain)) - 1].reactants
                shares.append(stock.fraction(k))
    assert dirty[1] == 0
    assert 0 < dirty[2] < dirty[4]
    assert dirty[7] >= 60  # past the chain every feed is dirty
    assert min(shares) >= CONTAM_MIN - 1e-9 and max(shares) <= BLEND_SHARE[1] + 1e-9
    assert blends > 60


def test_a_late_raw_material_brings_a_new_inlet_and_a_pump():
    seed = seed_where(lambda c: LATE_RAW in c.raws)
    chem = generate_chemistry(random.Random(seed))
    level = chem.raws[LATE_RAW]
    assert LATE_RAW in chem.chain[level - 1].reactants
    assert LATE_RAW not in chem.raws_at(level - 1) and LATE_RAW in chem.raws_at(level)
    grant = level_grant(random.Random(0), chem, Namer(), level)
    assert any(isinstance(eq, Pump) for eq in grant)

    run = RunState(seed)
    run.money = 10**9
    while run.level < level:
        for outlet, order in zip(run.products, run.contract.orders):
            outlet.take_in(Stream({order.species: order.quantity_gal}))
        run.complete_contract()
        run.advance(run.grant)
    assert f"FEED {LATE_RAW}" in run.feeds and run.feeds[f"FEED {LATE_RAW}"].stock.total() > 0


def test_some_contracts_offer_an_intermediate_to_buy():
    offers = 0
    for seed in range(80):
        rng = random.Random(seed)
        chem = generate_chemistry(rng)
        for level in range(1, 6):
            c = make_contract(level, chem, rng)
            if c.bought is None:
                continue
            offers += 1
            b = c.bought
            assert level >= 2
            assert b.species in chem.products[: min(level, len(chem.chain)) - 1]  # already made by the plant
            assert b.species not in {o.species for o in c.orders}  # never resold straight
            assert (
                b.species not in chem.chain[min(level, len(chem.chain)) - 1].reactants
            )  # never skips to the level's reaction
            assert b.price >= 0.05 and b.stream.total() >= 200
            assert 0.88 <= b.stream.fraction(b.species) <= 0.97
    assert 0.1 * 80 * 4 * BUY_CHANCE < offers < 80 * 4 * BUY_CHANCE


def test_bought_feed_is_charged_per_gallon_drawn():
    run = RunState(1)
    c = run.contract
    s = run.chem.products[0]
    c.bought = Bought(s, Stream({s: 900, "W": 100}), 0.4)
    run.start_contract(c)
    inlet = run.feeds[c.bought.name]
    assert inlet.price == c.bought.price and inlet.stock.total() == pytest.approx(c.bought.stream.total())
    before = run.preview_payout()
    inlet.stock.take(100)
    after = run.preview_payout()
    assert after.bought_fee == pytest.approx(100 * c.bought.price)
    assert before.total - after.total == pytest.approx(100 * c.bought.price, abs=1)
    assert run.restart()  # a restart restocks it but keeps the charge
    assert run.bought_total == pytest.approx(100 * c.bought.price)


def test_the_bought_fee_is_not_covered_by_the_pay_floor():
    c = hand_contract([Order("B", 100, 0.9)], {"A": 1000})
    c.base_pay = 600
    pay = settle(c, [0.0], 10_000, 10_000, 0.0, bought=200)
    assert pay.total == round(pay.floor - 200)


def test_the_solver_builds_one_pump_per_raw_feed():
    seed = seed_where(lambda c: len(c.raws_at(1)) == 2)
    rng = random.Random(seed)
    chem = generate_chemistry(rng)
    hand = starting_hand(rng, chem, Namer())
    c = hand_contract([Order(chem.target(1), 800, 0.6)], raw_feeds(chem, 15_000))
    _plan, built, need = solver.prepare(hand, chem, c)
    assert built is not None and set(built.pumps) == {"A", "B"}
    for s, pump in built.pumps.items():
        assert built.net.pipe_at(Port(pump, "in")).out.equipment is built.feeds[s]
    assert set(need) == {"A", "B"} and all(v > 0 for v in need.values())
    res = solver.verify(hand, chem, c, dt=5)
    assert res.ok, res.note


def test_bought_feed_never_puts_the_balance_below_zero():
    run = RunState(seed=3)
    run.money = 100
    run.carried_bought = 5000.0  # drew a lot of bought feed over several attempts
    payout = run.complete_contract()
    assert payout.total < -100
    assert run.money == 0 and run.earned == -100
