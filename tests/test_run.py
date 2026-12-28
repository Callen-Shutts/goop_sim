import random

import pytest

from goop_sim.content.equipment import Namer, level_grant, make_pump, price_of, starting_hand
from goop_sim.content.store import stock_store
from goop_sim.run.contract import MAX_YIELD_SHARE, make_contract, settle
from goop_sim.run.state import RESTARTS, START_MONEY, RunState
from goop_sim.sim.chemistry import generate_chemistry, parse
from goop_sim.sim.equipment import Outlet, Pump, Reactor, Separator, Tank
from goop_sim.sim.stream import Stream

SEEDS = range(60)


# -- chemistry ----------------------------------------------------------------


def test_chemistry_is_seeded():
    for seed in SEEDS:
        a, b = generate_chemistry(random.Random(seed)), generate_chemistry(random.Random(seed))
        assert [r.label for r in a.chain] == [r.label for r in b.chain]
        assert a.raws == b.raws and a.waste == b.waste


def test_each_step_builds_on_what_the_plant_already_makes():
    for seed in SEEDS:
        chem = generate_chemistry(random.Random(seed))
        # Nothing supplied is inert: an unreacted raw material would ride into the first
        # product, and the starting column could send it out with the product (unbeatable).
        assert set(chem.raws_at(1)) == set(chem.chain[0].reactants)
        known = list(chem.raws_at(1))
        made = []
        for level, reaction in enumerate(chem.chain, start=1):
            new = [s for s in chem.raws_at(level) if s not in known]
            if new:  # a raw material arriving with this contract is used by its reaction
                assert set(new) <= set(reaction.reactants) and level > 1
                known += new
            assert set(reaction.reactants) <= set(known)
            if level > 1:
                assert set(reaction.reactants) & set(made)  # uses something the plant already makes
            target = chem.target(level)
            assert target not in known and target != chem.waste
            known.append(target)
            made.append(target)
        assert len({frozenset(r.reactants) for r in chem.chain}) == len(chem.chain)
        assert chem.waste not in chem.species
        assert chem.target(len(chem.chain) + 3) == chem.target(len(chem.chain))


def test_letters_are_fixed_and_stoichiometry_varies():
    chems = [generate_chemistry(random.Random(s)) for s in SEEDS]
    for chem in chems:
        assert chem.waste == "W"
        letters = [s for s in chem.species if s != "X"]
        assert (
            "".join(letters) == "ABCDEFGH"[: len(letters)]
        )  # A (B) raw, then C, D, ... in unlock order; maybe X
    chains = {tuple(r.label for r in chem.chain) for chem in chems}
    assert len(chains) > 50  # nearly every run is different
    coefficients = {c for chem in chems for r in chem.chain for c in r.reactants.values()}
    assert coefficients == {1, 2, 3}
    assert any(len(c.raws_at(1)) == 2 for c in chems) and any(len(c.raws_at(1)) == 1 for c in chems)
    assert all(1 < c.raws["X"] <= len(c.chain) for c in chems)  # every run brings in a new raw material
    assert len({c.raws["X"] for c in chems}) == 3


def test_reactions_join_streams_and_release_byproducts():
    """No more 2C -> 2D -> 2E: later reactions always join two streams, branches come back
    together, and something is released that has to be dealt with."""
    for seed in SEEDS:
        chem = generate_chemistry(random.Random(seed))
        later = chem.chain[1:]
        assert all(len(r.reactants) == 2 for r in later), [r.label for r in later]
        assert any(set(r.reactants) <= set(chem.products) for r in later)  # two made products join
        assert any(r.byproducts for r in later)
        for i, r in enumerate(chem.chain):
            assert sum(r.products.values()) == sum(r.reactants.values())
            assert not set(r.products) & set(r.reactants)
            for s in r.byproducts:
                assert (
                    s == chem.waste or s in chem.raws_at(i + 1) or s in chem.products[:i]
                )  # already in the plant
                assert r.products[s] <= sum(r.products.values()) / 3


def test_feed_per_gal_follows_stoichiometry():
    chem = generate_chemistry(random.Random(0))
    chem.raws = {"A": 1}
    chem.chain = [parse("2A>B"), parse("A+B>C")]
    assert chem.feed_per_gal("A") == 1
    assert chem.feed_per_gal("B") == 2
    assert chem.feed_per_gal("C") == 3
    assert chem.breakdown("C", leaves=("B",)) == {"A": 1, "B": 1}


# -- dealing and pricing ----------------------------------------------------------


def test_starting_hand_can_make_the_first_product():
    for seed in range(10):
        chem = generate_chemistry(random.Random(seed))
        hand = starting_hand(random.Random(seed), chem, Namer())
        assert any(isinstance(e, Reactor) and e.reaction is chem.chain[0] for e in hand)
        assert sum(isinstance(e, Pump) for e in hand) >= 2
        assert any(isinstance(e, Separator) for e in hand)
        assert any(isinstance(e, Tank) for e in hand)
        assert len({e.name for e in hand}) == len(hand)
        for sep in (e for e in hand if isinstance(e, Separator)):
            assert set(sep.top) == set(chem.all_species)


def test_starting_hand_is_lean_and_can_meet_contract_1():
    from goop_sim.content import solver

    extra = 0
    for seed in SEEDS:
        run = RunState(seed=seed)
        base = 6 if len(run.chem.raws_at(1)) == 1 else 8  # two raw materials: a third pump and a mixer
        assert len(run.inventory) in (
            base,
            base + 1,
        )  # one more when the dealt column wasn't enough (a free fix)
        extra += len(run.inventory) == base + 1
        assert solver.first_unmet(run.owned, run.chem, run.contract) is None
    assert extra <= len(SEEDS) // 6  # the dealt hand usually does it alone (columns are modest)


def test_dealt_pumps_have_a_tunable_range():
    rng, namer, chem = random.Random(0), Namer(), generate_chemistry(random.Random(0))
    for _ in range(50):
        p = make_pump(rng, namer, chem)
        assert 0 < p.min_gpm < p.max_gpm
        assert p.min_gpm <= p.setpoint_gpm <= p.max_gpm


def test_better_stats_cost_more():
    assert price_of(Tank("a", capacity_gal=20_000)) > price_of(Tank("b", capacity_gal=2_000))
    assert price_of(Pump("a", min_gpm=40, max_gpm=400)) > price_of(Pump("b", min_gpm=40, max_gpm=150))
    assert price_of(Pump("a", min_gpm=30, max_gpm=300)) > price_of(Pump("b", min_gpm=90, max_gpm=300))
    rxn = parse("A>B")
    assert price_of(Reactor("a", reaction=rxn, conversion=0.9, rated_gpm=200)) > price_of(
        Reactor("b", reaction=rxn, conversion=0.5, rated_gpm=200)
    )
    assert price_of(Reactor("a", reaction=rxn, conversion=0.7, rated_gpm=250)) > price_of(
        Reactor("b", reaction=rxn, conversion=0.7, rated_gpm=80)
    )
    assert price_of(Reactor("a", reaction=rxn, conversion=0.7)) > price_of(
        Reactor("b", reaction=rxn, conversion=0.7, side=parse("A>E"), side_conversion=0.1)
    )
    sharp = Separator("a", top={"A": 0.98, "B": 0.02}, rated_gpm=200)
    dull = Separator("b", top={"A": 0.85, "B": 0.15}, rated_gpm=200)
    assert price_of(sharp) > price_of(dull)


def test_grant_and_store_only_use_known_reactions():
    rng = random.Random(2)
    chem = generate_chemistry(rng)
    namer = Namer()
    reactor, *pumps = level_grant(
        rng, chem, namer, 2
    )  # the new reaction's reactor, and a pump for a new inlet
    assert len(pumps) == (chem.raws["X"] == 2)
    assert reactor.reaction is chem.chain[1]
    assert level_grant(rng, chem, namer, 1) == []
    assert level_grant(rng, chem, namer, len(chem.chain) + 1) == []
    for _ in range(40):
        for offer in stock_store(rng, chem, namer, 2, None, []):
            if isinstance(offer.item, Reactor):
                assert offer.item.reaction in chem.chain[:2]


# -- contracts and money --------------------------------------------------------------


def deliver_all(run):
    for outlet, order in zip(run.products, run.contract.orders):
        outlet.take_in(Stream({order.species: order.quantity_gal}))


def test_contracts_escalate_and_stay_achievable():
    for seed in range(20):
        rng = random.Random(seed)
        chem = generate_chemistry(rng)
        contracts = [make_contract(level, chem, rng) for level in range(1, 8)]
        assert [c.orders[0].species for c in contracts[:4]] == [chem.target(n) for n in range(1, 5)]
        assert contracts[6].orders[0].purity > contracts[3].orders[0].purity
        assert not contracts[0].dirty() and contracts[0].bought is None  # contract 1: clean, nothing to buy
        assert contracts[6].dirty()  # past the chain: always dirty
        assert contracts[6].base_pay > contracts[0].base_pay
        assert len(contracts[0].orders) == 1 and len(contracts[2].orders) == 2
        for c in contracts:
            species = [o.species for o in c.orders]
            assert len(set(species)) == len(species)
            assert all(s in chem.products for s in species)  # only products, never raw materials or waste
            assert set(c.feeds) == set(chem.raws_at(c.level))
            cost = sum(o.quantity_gal * chem.feed_per_gal(o.species) for o in c.orders)
            # quantities round to 100 gal, with a 100 gal minimum per order
            rounding = sum(
                (100 if o.quantity_gal <= 100 else 50) * chem.feed_per_gal(o.species) for o in c.orders
            )
            assert cost <= MAX_YIELD_SHARE * c.feed_total * 1.1 + rounding


def test_contract_counts_only_on_spec_product():
    contract = make_contract(1, generate_chemistry(random.Random(0)), random.Random(0))
    order = contract.orders[0]
    sp, qty = order.species, order.quantity_gal
    out = Outlet("O", spec=order.spec)
    out.take_in(Stream({sp: qty, "zz": qty}))  # 50% pure: rejected
    assert not contract.check([out])
    out.take_in(Stream({sp: qty - 1}))
    assert not contract.check([out])
    out.take_in(Stream({sp: 1}))
    assert contract.check([out])


def test_multi_product_contract_needs_every_order():
    chem = generate_chemistry(random.Random(0))
    contract = make_contract(3, chem, random.Random(0))
    assert len(contract.orders) == 2
    outs = [Outlet(f"O{i}", spec=o.spec) for i, o in enumerate(contract.orders)]
    first, second = contract.orders
    outs[0].take_in(Stream({first.species: first.quantity_gal}))
    assert not contract.check(outs)
    outs[1].take_in(Stream({first.species: second.quantity_gal}))  # wrong product at the second outlet
    assert not contract.check(outs)
    outs[1].take_in(Stream({second.species: second.quantity_gal}))
    assert contract.check(outs)


def test_outlet_tracks_average_purity_of_accepted_product():
    out = Outlet("O", spec=("B", 0.8))
    out.take_in(Stream(B=90, A=10))
    out.take_in(Stream(B=100))
    out.take_in(Stream(B=10, A=90))  # rejected, does not drag the average down
    assert out.accepted_purity == pytest.approx(190 / 200)


def test_payout_rewards_purity_not_quantity_and_charges_waste():
    contract = make_contract(1, generate_chemistry(random.Random(0)), random.Random(0))
    spec = contract.orders[0].purity
    at_spec = settle(contract, [spec], 0, 0)
    purer = settle(contract, [(spec + 1) / 2], 0, 0)
    perfect = settle(contract, [1.0], 0, 0)
    assert at_spec.total == contract.base_pay
    assert at_spec.total < purer.total < perfect.total
    sloppy = settle(contract, [spec], 2000, 500)
    assert sloppy.total < at_spec.total
    assert settle(contract, [spec], 1e9, 1e9).total == round(contract.base_pay * 0.2)


def test_multi_order_bonus_is_weighted_by_size():
    contract = make_contract(3, generate_chemistry(random.Random(0)), random.Random(0))
    big, small = sorted(contract.orders, key=lambda o: -o.quantity_gal)
    i_big, i_small = contract.orders.index(big), contract.orders.index(small)
    purities = [o.purity for o in contract.orders]
    purities[i_big] = 1.0
    bonus_big = settle(contract, purities, 0, 0).purity_bonus
    purities = [o.purity for o in contract.orders]
    purities[i_small] = 1.0
    bonus_small = settle(contract, purities, 0, 0).purity_bonus
    assert bonus_big > bonus_small > 0


def test_run_meets_contract_and_gets_paid():
    run = RunState(seed=1)
    assert run.money == START_MONEY
    assert run.product.spec == run.contract.orders[0].spec
    assert not run.met
    deliver_all(run)
    assert run.met
    payout = run.complete_contract()
    assert payout.purity_bonus > 0  # 100% pure product
    assert run.money == START_MONEY + payout.total
    assert [o.slot for o in run.offers] == ["unit"] * 3 + ["upgrade"] * 3


def test_fees_survive_restarts():
    run = RunState(seed=1)
    run.product.rejected_gal = 1000
    run.net.spilled_gal = 200
    assert run.restart()
    assert run.product.rejected_gal == 0
    assert run.offspec_total == 1000 and run.spill_total == 200


def test_restarts_restock_and_run_out():
    run = RunState(seed=1)
    run.feed.stock.take(1e9)
    assert run.feed_empty
    for _ in range(RESTARTS):
        assert run.restart()
        assert not run.feed_empty
        run.feed.stock.take(1e9)
    assert not run.restart()


# -- store -------------------------------------------------------------------------------


def test_advance_keeps_the_plant_and_restocks():
    run = RunState(seed=3)
    pump = next(e for e in run.inventory if isinstance(e, Pump))
    run.inventory.remove(pump)
    pump.pos = (300, 300)
    pump.set_setpoint(pump.max_gpm)
    run.net.add(pump)
    run.feed.stock.take(5000)
    deliver_all(run)
    run.complete_contract()
    money = run.money

    grant = run.next_grant()
    run.advance(grant)

    assert run.level == 2
    assert pump in run.net.equipment
    assert pump.setpoint_gpm == pump.max_gpm  # settings carry over
    assert all(e in run.inventory for e in grant)
    assert run.money == money
    assert run.product.received.total() == 0
    assert run.product.spec == run.contract.orders[0].spec
    for s, stock in run.contract.feeds.items():
        assert run.feeds[f"FEED {s}"].stock.total() == pytest.approx(stock.total())
    assert run.restarts_left == RESTARTS
    assert run.offspec_total == 0


def test_product_outlets_are_added_as_contracts_grow():
    run = RunState(seed=5)
    assert len(run.products) == 1 and run.product.name == "PRODUCT"
    for _ in range(4):
        deliver_all(run)
        run.complete_contract()
        nxt = run.next_contract
        assert len(nxt.orders) >= len(run.products)  # never fewer orders than outlets already built
        run.advance(run.next_grant())
        assert run.contract is nxt
        assert len(run.products) == len(run.contract.orders)
        assert all(o in run.net.equipment for o in run.products)
        assert [o.spec for o in run.products] == [order.spec for order in run.contract.orders]
    assert len(run.products) >= 2 and run.products[1].name == "PRODUCT 2"


def test_next_contract_feed_is_sized_in_the_background():
    """Opening the store doesn't wait for feed sizing: it runs in a thread, the store applies it
    when done, and advance() waits for it."""
    run = RunState(seed=3)
    run.money = 10**9
    run.complete_contract()
    nxt = run.next_contract
    run.settle_feed(wait=True)
    assert not run.feed_pending
    assert nxt.rolled_feeds is not None
    assert all(nxt.feeds[s].total() >= nxt.rolled_feeds[s].total() - 1 for s in nxt.feeds)


def test_a_reroll_supersedes_the_earlier_feed_sizing():
    run = RunState(seed=5)
    run.money = 10**9
    run.complete_contract()
    first = run._feed_job
    run.reroll()
    assert first["cancel"].is_set()
    assert run._feed_job is not first
    run.advance(run.grant)  # waits for the latest sizing and starts the contract with it
    assert run._feed_job is None
    assert run.contract.feed_total > 0


# -- physical properties and the purity cap ---------------------------------------------


def test_every_run_rolls_physical_properties():
    from goop_sim.sim.chemistry import ALPHAS, CLOSE_ALPHA, FIRST_PRODUCT_MIN_ALPHA

    close = 0
    for seed in range(200):
        chem = generate_chemistry(random.Random(seed))
        again = generate_chemistry(random.Random(seed))
        p = chem.props
        assert (
            p.ladder == again.props.ladder and p.alpha == again.props.alpha and p.phase == again.props.phase
        )
        assert sorted(p.ladder) == sorted(chem.all_species) and len(p.alpha) == len(p.ladder) - 1
        assert all(a in ALPHAS or a == CLOSE_ALPHA for a in p.alpha)
        assert set(p.phase.values()) <= {"aq", "org"}
        first = chem.target(1)
        i = p.ladder.index(first)
        for j in (i - 1, i):
            if (
                0 <= j < len(p.alpha) and p.alpha[j] != CLOSE_ALPHA
            ):  # (a later product's close partner: not there at contract 1)
                assert p.alpha[j] >= FIRST_PRODUCT_MIN_ALPHA  # contract 1 is never a hard split
        if CLOSE_ALPHA in p.alpha:
            close += 1
            j = p.alpha.index(CLOSE_ALPHA)
            a, b = p.ladder[j], p.ladder[j + 1]

            # Called only within this iteration, so the loop variables it reads are the current ones.
            def way_around(product, partner):
                reaction = next((r for r in chem.chain[1:] if product in r.products), None)  # noqa: B023
                return reaction is not None and (
                    partner in reaction.reactants or p.phase[partner] != p.phase[product]  # noqa: B023
                )

            assert way_around(a, b) or way_around(b, a)  # react it away, or decant it
    assert 40 < close < 140


def test_contract_purities_are_capped_to_what_the_plant_can_reach():
    from goop_sim.content import solver

    for seed in range(10):
        run = RunState(seed=seed)
        assert solver.first_unmet(run.owned, run.chem, run.contract) is None  # contract 1: the hand is enough
        run.complete_contract()
        run.settle_feed(wait=True)
        for plant in run.rails():  # with the NEEDED offers, whichever of a pair you buy
            assert solver.first_unmet(plant, run.chem, run.next_contract) is None
        assert all(o.purity >= solver.MIN_PURITY for o in run.next_contract.orders)


def test_steam_is_charged_at_payout_and_carried_over_restarts():
    from goop_sim.run.contract import STEAM_FEE

    run = RunState(seed=3)
    run.net.steam = 1000.0
    pay = run.preview_payout()
    assert pay.steam_fee == pytest.approx(1000 * STEAM_FEE)
    run.restart()
    assert run.steam_total == pytest.approx(1000)


def test_a_spec_only_a_wasteful_plant_reaches_gets_easier_instead_of_tiny(monkeypatch):
    """Smaller orders don't help when filling the reactors is what needs the feed."""
    from goop_sim.content import solver

    run = RunState(seed=3)
    contract = run.contract
    asked = [(o.quantity_gal, o.purity) for o in contract.orders]
    eased = asked[0][1] - 0.02

    def measure(owned, chem, c, caps, cancel=None):
        return None if c.orders[0].purity > eased else Stream({"A": 1.0})

    monkeypatch.setattr(solver, "measure_feed", measure)
    monkeypatch.setattr(solver, "feed_required", lambda *a: Stream({"A": 1e6}))
    assert run._workable_need(contract, run.owned, {"A": 100.0}, None) == {"A": 1.0}
    for order, (quantity, purity) in zip(contract.orders, asked):
        assert order.quantity_gal == quantity
        assert order.purity == pytest.approx(purity - 0.04)
    monkeypatch.setattr(solver, "feed_required", lambda *a: None)  # purity out of reach: not our problem
    contract.orders[0].purity = 0.99
    assert run._workable_need(contract, run.owned, {"A": 100.0}, None) is None
