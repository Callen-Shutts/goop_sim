import random
import statistics

import pytest

from goop_sim.content.archetypes import (
    ARCHETYPES,
    CATALOG,
    RARITIES,
    archetype_of,
    make,
    rarity_weights,
    roll_rarity,
    sold,
)
from goop_sim.content.equipment import Namer, make_column, make_pump, make_reactor, make_tank, price_of
from goop_sim.content.store import (
    MARKUP,
    SALE_DISCOUNT,
    SLOTS,
    Stat,
    compare,
    delta_text,
    fix_routes,
    item_price,
    sell_price,
    stats,
)
from goop_sim.content.upgrades import TYPES, UPGRADE_TYPES, Upgrade, roll_upgrade
from goop_sim.run.state import RunState
from goop_sim.sim.chemistry import generate_chemistry, parse
from goop_sim.sim.equipment import (
    Crystalliser,
    Decanter,
    Membrane,
    Mixer,
    Pump,
    Reactor,
    Separator,
    Splitter,
    Tank,
)
from goop_sim.sim.stream import Stream

SEEDS = range(30)


def chem_and_tools(seed=0):
    rng = random.Random(seed)
    return rng, generate_chemistry(random.Random(seed)), Namer()


def build(key, rarity, seed=0):
    rng, chem, namer = chem_and_tools(seed)
    arch = ARCHETYPES[key]
    reaction = chem.chain[0] if (arch.needs_reaction or arch.kind == "column") else None
    return make(arch, rng, namer, chem, rarity, reaction)


def primary(eq):
    return stats(eq)[0].value


# -- archetypes and rarity -----------------------------------------------------------


def test_every_sold_archetype_builds_a_tagged_unit_of_its_kind():
    kinds = {
        "pump": Pump,
        "tank": Tank,
        "reactor": Reactor,
        "column": Separator,
        "decanter": Decanter,
        "crystalliser": Crystalliser,
        "membrane": Membrane,
        "splitter": Splitter,
        "mixer": Mixer,
    }
    for arch in sold():
        for rarity in RARITIES:
            eq = build(arch.key, rarity)
            assert isinstance(eq, kinds[arch.kind])
            assert eq.trait == arch.key and archetype_of(eq) is arch
            assert RARITIES.index(eq.rarity) >= RARITIES.index(arch.min_rarity)  # raised to the minimum
            assert price_of(eq) > 0
            assert arch.title and arch.blurb


def test_standard_archetypes_are_dealt_not_sold():
    for kind in ("pump", "tank", "reactor", "column", "splitter", "mixer"):
        assert ARCHETYPES[f"{kind}.standard"] not in sold()
    rng, chem, namer = chem_and_tools()
    for eq in (
        make_pump(rng, namer, chem),
        make_tank(rng, namer, chem),
        make_reactor(rng, namer, chem, chem.chain[0]),
        make_column(rng, namer, chem),
    ):
        assert eq.trait.endswith(".standard") and eq.rarity == "common"


@pytest.mark.parametrize("key", [a.key for a in CATALOG if a.build and a.min_rarity == "common"])
def test_rarer_means_better_and_pricier(key):
    by_rarity = {r: [build(key, r, seed) for seed in SEEDS] for r in RARITIES}
    means = {r: statistics.mean(primary(eq) for eq in by_rarity[r]) for r in RARITIES}
    prices = {r: statistics.mean(price_of(eq) for eq in by_rarity[r]) for r in RARITIES}
    assert means["common"] <= means["uncommon"] <= means["rare"]
    assert prices["common"] < prices["uncommon"] < prices["rare"]


def test_archetypes_are_lopsided():
    """Each archetype gives something up for its strength."""
    booster, metering = build("pump.booster", "rare"), build("pump.metering", "rare")
    assert booster.max_gpm > metering.max_gpm and booster.min_gpm > metering.min_gpm
    catalyst, throughput = build("reactor.catalyst", "uncommon"), build("reactor.throughput", "uncommon")
    assert catalyst.conversion > throughput.conversion and catalyst.rated_gpm < throughput.rated_gpm
    sharp, bulk = build("column.sharp", "uncommon"), build("column.capacity", "uncommon")
    assert sharp.stages > bulk.stages and sharp.rated_gpm < bulk.rated_gpm
    superfrac = build("column.polisher", "rare")
    assert superfrac.stages >= 1.6 * build("column.sharp", "rare").stages and superfrac.rated_gpm < 100
    assert (
        superfrac.rarity == build("column.polisher", "common").rarity == "rare"
    )  # near-perfect splits are a lucky find
    assert all(eq.distills for eq in (sharp, bulk, superfrac))
    decanter = build("decanter.standard", "rare")
    assert not decanter.distills and decanter.steam_factor == 0 and decanter.n_in == 2
    for seed in SEEDS:
        assert build("reactor.selective", "common", seed).side is None
    assert build("splitter.precision", "common").step == pytest.approx(0.01)
    assert build("mixer.manifold", "common").n_in == 3 and build("mixer.manifold", "rare").n_in == 4
    assert build("splitter.precision", "rare").rarity == "uncommon"  # a rare one would be no better


def test_rare_odds_rise_with_level():
    early, late = rarity_weights(2), rarity_weights(8)
    assert sum(early) == pytest.approx(1) and sum(late) == pytest.approx(1)
    assert late[2] > early[2] and late[0] < early[0]
    rng = random.Random(0)
    assert all(roll_rarity(rng, 2, floor="uncommon") != "common" for _ in range(200))


def test_precision_splitter_tunes_in_one_percent_steps():
    sp = Splitter("S", step=0.01)
    sp.nudge(3)
    assert sp.ratio == pytest.approx(0.53)
    plain = Splitter("S")
    plain.nudge(3)
    assert plain.ratio == pytest.approx(0.65)


# -- upgrades ---------------------------------------------------------------------------


def upgrade(key, rarity="uncommon"):
    return Upgrade(UPGRADE_TYPES[key], rarity)


def test_catalyst_refresh_raises_conversion_and_caps():
    r = Reactor("R", reaction=parse("A>B"), conversion=0.6)
    up = upgrade("upgrade.catalyst", "rare")
    assert up.preview(r) == "CONVERSION 60% -> 75%"
    up.apply(r)
    assert r.conversion == pytest.approx(0.75)
    r.conversion = 0.97
    assert not up.fits(r)
    with pytest.raises(ValueError, match="does not fit"):
        up.apply(r)


def test_suppressor_only_fits_reactors_with_a_side_reaction():
    r = Reactor("R", reaction=parse("A>B"), conversion=0.6, side=parse("A>W"), side_conversion=0.1)
    up = upgrade("upgrade.suppressor", "rare")
    assert up.fits(r)
    up.apply(r)
    assert r.side is None and r.side_conversion == 0 and r.conversion == pytest.approx(0.65)
    assert not up.fits(r)


def test_retray_adds_stages_and_sharpens_the_cut():
    _rng, chem, _namer = chem_and_tools()
    c = Separator("C", props=chem.props, stages=12, cut=1)
    light, heavy = c.keys
    before = c.top[light] - c.top[heavy]
    up = upgrade("upgrade.retray", "rare")
    assert up.preview(c) == f"STAGES 12 -> {12 + up.strength:.0f}"
    up.apply(c)
    assert c.stages == 12 + up.strength and c.top[light] - c.top[heavy] > before
    assert not upgrade("upgrade.retray").fits(Separator("C", top={"A": 0.9, "B": 0.1}))  # a fixed splitter
    assert not upgrade("upgrade.retray").fits(Decanter("D", props=chem.props))


def test_impeller_debottleneck_and_extension():
    p = Pump("P", min_gpm=20, max_gpm=200)
    p.set_setpoint(200)
    upgrade("upgrade.impeller", "common").apply(p)  # x1.25
    assert p.max_gpm == 250 and p.min_gpm == 20 and p.setpoint_gpm == 200
    r = Reactor("R", reaction=parse("A>B"), rated_gpm=100)
    c = Separator("C", top={"A": 0.9}, rated_gpm=200)
    deb = upgrade("upgrade.debottleneck", "rare")  # x1.8
    assert deb.fits(r) and deb.fits(c) and not deb.fits(p) and deb.fits(Decanter("D"))
    deb.apply(r)
    deb.apply(c)
    assert r.rated_gpm == 180 and c.rated_gpm == 360
    t = Tank("T", capacity_gal=2000)
    upgrade("upgrade.extension", "uncommon").apply(t)  # x2
    assert t.capacity_gal == 4000


def test_upgrades_never_fit_fixed_units_and_rarer_is_stronger():
    run = RunState(seed=0)
    for t in TYPES:
        assert not Upgrade(t, "rare").fits(run.feed)
        assert list(t.strength) == sorted(t.strength)
        assert list(t.price)[RARITIES.index(t.min_rarity) :] == sorted(
            t.price[RARITIES.index(t.min_rarity) :]
        )


def test_every_upgrade_previews_and_applies_on_a_fitting_unit():
    units = {
        "reactor": Reactor(
            "R", reaction=parse("A>B"), conversion=0.6, rated_gpm=100, side=parse("A>W"), side_conversion=0.1
        ),
        "column": Separator("C", props=generate_chemistry(random.Random(0)).props, stages=12, rated_gpm=100),
        "decanter": Decanter("D", props=generate_chemistry(random.Random(0)).props, rated_gpm=100),
        "crystalliser": Crystalliser("CR", props=generate_chemistry(random.Random(0)).props, rated_gpm=100),
        "membrane": Membrane("MB", props=generate_chemistry(random.Random(0)).props, rated_gpm=100),
        "pump": Pump("P", min_gpm=20, max_gpm=200),
        "tank": Tank("T", capacity_gal=2000),
    }
    for t in TYPES:
        for rarity in RARITIES[RARITIES.index(t.min_rarity) :]:
            up = Upgrade(t, rarity)
            for kind in t.kinds:
                eq = units[kind]
                if not up.fits(eq):
                    continue
                before, after = up.preview(eq).split(" -> ", 1)
                assert before and after and up.effect
                up.apply(eq)


def test_roll_upgrade_only_offers_what_fits():
    rng = random.Random(0)
    tank = Tank("T")
    for _ in range(50):
        up = roll_upgrade(rng, 3, [tank])
        assert up.key == "upgrade.extension"
    assert roll_upgrade(rng, 3, []) is None


# -- the store ----------------------------------------------------------------------------


def paid_run(seed):
    run = RunState(seed=seed)
    for outlet, order in zip(run.products, run.contract.orders):
        outlet.take_in(Stream({order.species: order.quantity_gal}))
    run.complete_contract()
    return run


def test_store_has_one_offer_per_slot_and_exactly_one_sale():
    for seed in SEEDS:
        run = paid_run(seed)
        assert [o.slot for o in run.offers] == list(SLOTS)
        assert sum(o.sale for o in run.offers) == 1
        sale = next(o for o in run.offers if o.sale)
        assert sale.price == round(sale.base_price * (1 - SALE_DISCOUNT) / 10) * 10 < sale.base_price
        for o in run.offers:
            if o.needed:
                assert o.markup == 1.0 and o.base_price == item_price(o.item, 2) > 0  # a fair must-buy
            else:
                lo, hi = MARKUP[o.rarity]
                assert lo <= o.markup <= hi
                assert o.base_price == item_price(o.item, 2, o.markup) > 0


def test_rows_do_their_jobs():
    """Top row: equipment (NEEDED fixes first, then one for the next contract, then anything);
    bottom row: upgrades that fit something owned."""
    for seed in SEEDS:
        run = paid_run(seed)
        units, ups = run.offers[:3], run.offers[3:]
        assert not any(o.is_upgrade for o in units)
        needed = [o for o in units if o.needed]
        assert units[: len(needed)] == needed  # fixes come first
        for o in needed:
            assert isinstance(o.item, (Separator, Reactor))
        if len(needed) < 3:
            item = units[len(needed)].item  # the contract-focused card
            wanted = {o.species for o in run.next_contract.orders}
            if isinstance(item, Reactor):
                assert next(iter(item.reaction.products)) in wanted
                assert item.reaction in run.chem.known(run.level + 1)
            elif isinstance(item, Separator):  # a column (any cut) or another way to separate
                assert item.distills or isinstance(item, (Decanter, Crystalliser, Membrane))
            else:
                assert isinstance(item, Pump)
        for o in ups:
            assert o.is_upgrade and run.targets(o) and not o.needed
        keys = [o.item.key for o in ups]
        assert len(set(keys)) == len(keys) or len(set(keys)) >= 2  # mostly different upgrades


def test_markup_makes_commons_pricey_and_rares_sometimes_a_deal():
    deals = {r: [] for r in RARITIES}
    for seed in range(20):
        run = paid_run(seed)
        for o in run.offers:
            if not o.needed:
                deals[o.rarity].append(o.markup)
    assert statistics.mean(deals["common"]) > 1.15
    if deals["rare"]:
        assert statistics.mean(deals["rare"]) < statistics.mean(deals["common"])


def test_store_guarantees_a_fix_when_the_plant_cant_meet_the_next_contract():
    from goop_sim.content import solver

    needed_seen = 0
    for seed in range(40):
        run = paid_run(seed)
        future = run.owned + run.grant
        unmet = solver.first_unmet(future, run.chem, run.next_contract)
        contract_offer = run.offers[0]
        if unmet is None:
            assert not contract_offer.needed
            continue
        needed_seen += 1
        assert contract_offer.needed == f"{unmet.species} AT {unmet.purity:.0%}+"
        assert isinstance(contract_offer.item, (Separator, Reactor))  # stages, a decanter or a better reactor
        # with every NEEDED offer, the level solver can reach every purity
        for route in fix_routes(run.offers):
            fixes = [o.item for o in route]
            assert solver.first_unmet(future + fixes, run.chem, run.next_contract) is None
        # a reroll keeps the guarantee
        run.money = 10_000
        run.reroll()
        assert run.offers[0].needed and isinstance(run.offers[0].item, (Separator, Reactor))
        for route in fix_routes(run.offers):
            fixes = [o.item for o in route]
            assert solver.first_unmet(future + fixes, run.chem, run.next_contract) is None
    assert needed_seen > 5  # many runs need something new for contract 2


def test_the_fix_is_the_cheapest_that_works_and_never_strands_the_plant():
    from goop_sim.content import solver
    from goop_sim.content.store import backstop_kit, fixing_item

    for seed in range(12):
        run = paid_run(seed)
        contract, have = run.next_contract, run.owned + run.grant
        unmet = solver.first_unmet(have, run.chem, contract)
        if unmet is None:
            continue
        kit = backstop_kit(run.rng, run.chem, contract, have)
        assert not solver.solve(
            have + kit, run.chem, contract, first=True
        ).purity_unmet  # purities are capped to this
        item, reserve = fixing_item(random.Random(seed), run.chem, Namer(), 2, unmet, have, contract, kit, 2)
        assert len(reserve) <= 2
        assert not solver.solve([*have, item, *reserve], run.chem, contract, first=True).purity_unmet


def test_prices_rise_with_level():
    from goop_sim.content.store import price_factor

    tank = Tank("T", capacity_gal=5000)
    assert item_price(tank, 2) == price_of(tank)
    assert item_price(tank, 6) > item_price(tank, 2)
    from goop_sim.content.store import PRICE_GROWTH

    assert price_factor(6) == pytest.approx(1 + 4 * PRICE_GROWTH)


def test_parts_bin_sells_basics_at_fixed_prices():
    from goop_sim.content.parts import PARTS

    run = RunState(seed=0)
    run.money = 1000
    for part in PARTS:
        before = len(run.inventory)
        eq = run.buy_part(part.key)
        assert eq is not None and eq in run.inventory and len(run.inventory) == before + 1
    assert run.money == 1000 - sum(p.price for p in PARTS)
    run.money = 10
    assert run.buy_part("pump") is None and run.money == 10


def test_flash_drum_is_a_cheap_three_stage_column_on_the_run_ladder():
    from goop_sim.content.parts import FLASH_STAGES, PART

    run = RunState(seed=0)
    run.money = 1000
    drum = run.buy_part("flash")
    assert isinstance(drum, Separator) and drum.distills and drum.props is run.chem.props
    assert drum.stages == FLASH_STAGES and drum.rated_gpm >= 600
    assert archetype_of(drum).title == "Flash drum"
    assert PART["flash"].price < min(price_of(build("column.sharp", r)) for r in RARITIES)
    tray = Separator("T", props=run.chem.props, stages=14, cut=drum.cut)
    light, _heavy = drum.keys
    assert drum.top[light] < tray.top[light]  # rough: the keys split worse than on a tray column


def test_upgrades_are_recorded_on_the_unit():
    r = Reactor("R", reaction=parse("A>B"), conversion=0.6)
    upgrade("upgrade.catalyst").apply(r)
    upgrade("upgrade.debottleneck").apply(r)
    assert r.upgrades == ["Catalyst refresh", "Debottleneck"]


def test_buying_a_unit_puts_it_in_the_inventory():
    run = paid_run(4)
    offer = run.offers[0]
    run.money = 10_000
    assert run.buy(offer)
    assert offer.item in run.inventory and offer.sold
    assert run.money == 10_000 - offer.price
    assert not run.buy(offer)  # already sold


def test_buying_an_upgrade_needs_a_fitting_target():
    run = paid_run(4)
    plant = run.offers[3]
    run.money = 10_000
    assert not run.buy(plant)  # no target
    misfit = next(eq for eq in run.owned if not plant.item.fits(eq))
    assert not run.buy(plant, misfit)
    assert not run.buy(plant, run.feed)
    target = run.targets(plant)[0]
    before = [st.value for st in stats(target)]
    assert run.buy(plant, target)
    assert plant.sold and run.money == 10_000 - plant.price
    after = [st.value for st in stats(target)]
    assert after != before and all(a >= b - 1e-9 for a, b in zip(after, before))  # better, never worse


def test_cannot_buy_without_money():
    run = paid_run(4)
    run.money = 0
    assert not run.buy(run.offers[0])
    assert not run.offers[0].sold


def test_lock_survives_reroll_and_only_one_lock():
    run = paid_run(6)
    run.money = 10_000
    a, b, _c, d, e, f = run.offers
    run.toggle_lock(a)
    run.toggle_lock(e)  # moves the lock
    assert e.locked and not a.locked
    first = run.reroll_cost
    assert run.reroll()
    assert run.offers[4] is e and all(run.offers[i] is not o for i, o in enumerate((a, b, _c, d, None, f)))
    assert [o.slot for o in run.offers] == list(SLOTS)
    assert run.reroll_cost > first and run.money == 10_000 - first
    run.toggle_lock(b)
    assert not b.locked


def test_sold_offers_cannot_be_locked_and_rerolls_need_money():
    run = paid_run(6)
    run.money = 10_000
    offer = run.offers[0]
    assert run.buy(offer, next(iter(run.targets(offer)), None))  # an upgrade needs a unit to go on
    run.toggle_lock(offer)
    assert not run.offers[0].locked
    run.money = 0
    assert not run.reroll()


def test_selling_gives_half_back_only_from_the_inventory():
    run = paid_run(7)
    eq = run.inventory[0]
    money = run.money
    assert sell_price(eq) == round(price_of(eq) * 0.5 / 10) * 10
    assert run.sell(eq)
    assert eq not in run.inventory and run.money == money + sell_price(eq)
    placed = run.inventory.pop()
    placed.pos = (300, 300)
    run.net.add(placed)
    assert not run.sell(placed)
    assert placed in run.net.equipment


def test_store_survives_advancing_and_next_store_restocks():
    run = paid_run(8)
    run.money = 10_000
    bought = run.offers[0].item
    run.buy(run.offers[0])
    run.advance(run.next_grant())
    assert bought in run.inventory and run.offers == []
    for outlet, order in zip(run.products, run.contract.orders):
        outlet.take_in(Stream({order.species: order.quantity_gal}))
    run.complete_contract()
    assert len(run.offers) == 6 and run.reroll_cost == 50


# -- comparisons --------------------------------------------------------------------------


def test_compare_against_best_owned_of_the_same_kind():
    big = Pump("P1", min_gpm=50, max_gpm=600)
    small = Pump("P2", min_gpm=10, max_gpm=200)
    offer = Pump("P3", min_gpm=20, max_gpm=400)
    rows = compare(offer, [big, small, Tank("T")])
    (flow, best_flow), (turndown, best_turn) = rows
    assert best_flow == 600 and best_turn == pytest.approx(0.95)
    assert delta_text(flow, best_flow) == ("-33% VS BEST", -1)
    assert delta_text(turndown, best_turn) == (
        "SAME AS BEST",
        0,
    )  # 20-400 has the same 95% turndown as 10-200


def test_reactors_compare_only_within_a_reaction():
    ab, bc = parse("A>B"), parse("B>C")
    mine = Reactor("R1", reaction=ab, conversion=0.5)
    offer = Reactor("R2", reaction=bc, conversion=0.8)
    assert all(best is None for _s, best in compare(offer, [mine]))
    same = Reactor("R3", reaction=ab, conversion=0.8)
    (conv, best), *_ = compare(same, [mine])
    assert best == 0.5 and delta_text(conv, best) == ("+30 PTS VS BEST", 1)


def test_delta_text_cases():
    s = Stat("X", 1.0, "", 1.0)
    assert delta_text(s, None) == ("NONE OWNED", 0)
    assert delta_text(s, 1.0) == ("SAME AS BEST", 0)
    assert delta_text(Stat("X", 120, "", 200), 100) == ("+20% VS BEST", 1)


def test_reselling_a_part_never_pays():
    from goop_sim.content.parts import PARTS
    from goop_sim.content.upgrades import UPGRADE_TYPES, Upgrade

    run = RunState(seed=0)
    for part in PARTS:
        run.money = 1000
        eq = run.buy_part(part.key)
        assert sell_price(eq) == pytest.approx(part.price / 2, abs=5)  # half, to the nearest $10
        assert run.sell(eq) and run.money < 1000
    run.money = 1000
    drum = run.buy_part("flash")
    before, worth = sell_price(drum), price_of(drum)
    Upgrade(UPGRADE_TYPES["upgrade.retray"], "rare").apply(drum)
    assert sell_price(drum) - before == pytest.approx(
        (price_of(drum) - worth) / 2, abs=10
    )  # upgrades still count


# -- two ways to fix the plant ---------------------------------------------------------


def runs_with_a_pair(seeds=range(40)):
    for seed in seeds:
        run = paid_run(seed)
        if len(fix_routes(run.offers)) > 1:
            yield run


def test_some_stores_offer_two_different_fixes_and_buying_one_is_enough():
    seen = 0
    for run in runs_with_a_pair():
        seen += 1
        first, second = [o for o in run.offers if o.choice]
        assert first.needed == second.needed
        assert type(first.item) is not type(second.item)  # a real choice, not two columns
        run.money = 10_000
        run.buy(second)
        assert second.sold and not first.needed and not first.choice
        assert not any(o.choice for o in run.offers)
        assert len(fix_routes(run.offers)) == 1
    assert seen >= 5


def test_feed_is_enough_for_either_fix():
    from goop_sim.content import solver

    checked = 0
    for run in runs_with_a_pair(range(16)):
        run.settle_feed(wait=True)
        contract = run.next_contract
        for plant in run.rails():
            stock = {s: st.total() for s, st in contract.feeds.items()}
            assert solver.measure_feed(plant, run.chem, contract, stock) is not None, contract.summary
        checked += 1
    assert checked


def test_a_locked_card_is_not_half_of_a_pair_after_a_reroll():
    run = next(runs_with_a_pair())
    run.money = 10_000
    offer = next(o for o in run.offers if o.choice)
    offer.locked = True
    run.reroll()
    assert offer in run.offers
    pair = [o for o in run.offers if o.choice]
    assert offer not in pair and len(pair) in (0, 2)
