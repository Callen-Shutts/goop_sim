"""Product traits, and the crystalliser and membrane that answer them."""

import pickle
import random

import pytest

from goop_sim.content.archetypes import ARCHETYPES, make
from goop_sim.content.equipment import Namer
from goop_sim.content.purify import Purifier, Step
from goop_sim.sim.chemistry import (
    BOILS_TOGETHER_LIMIT,
    HEAT_LOSS,
    LARGE,
    MEDIUM,
    SMALL,
    Properties,
    generate_chemistry,
)
from goop_sim.sim.equipment import OPENINGS, Crystalliser, Decanter, Membrane, Separator
from goop_sim.sim.stream import Stream


def props(**extra) -> Properties:
    return Properties(
        ladder=["A", "B", "C", "W"],
        alpha=[3.0, 3.0, 3.0],
        phase={"A": "org", "B": "aq", "C": "org", "W": "aq"},
        size={"A": SMALL, "B": MEDIUM, "C": LARGE, "W": SMALL},
        **extra,
    )


def purity(stream: Stream, species: str) -> float:
    return stream[species] / stream.total()


# -- traits ------------------------------------------------------------------------------


def test_every_run_has_a_tricky_product_but_never_the_first():
    for seed in range(80):
        chem = generate_chemistry(random.Random(seed))
        p = chem.props
        tricky = [*p.boils_with, *p.heat_sensitive]
        assert tricky and len(set(tricky)) == len(tricky)
        assert chem.chain[0].product not in tricky
        for reaction in chem.chain:
            if reaction.product in p.boils_with:
                assert p.boils_with[reaction.product] in reaction.reactants
        assert set(p.size) == set(chem.all_species)
        assert set(p.size.values()) == {SMALL, MEDIUM, LARGE}


def test_a_column_cannot_pull_a_product_from_its_boiling_partner():
    fed = Stream({"B": 50.0, "C": 50.0})
    plain = Separator("C1", props=props(), stages=30, cut=1)
    tied = Separator("C2", props=props(boils_with={"C": "B"}), stages=30, cut=1)
    _, clean = plain.split(fed)
    top, bottom = tied.split(fed)
    assert purity(clean, "C") > 0.98
    assert purity(bottom, "C") == pytest.approx(BOILS_TOGETHER_LIMIT)
    assert top.total() + bottom.total() == pytest.approx(100)
    # going round again doesn't help: it is as pure as columns get it
    _, again = tied.split(bottom)
    assert purity(again, "C") == pytest.approx(BOILS_TOGETHER_LIMIT, abs=0.01)


def test_columns_cook_a_heat_sensitive_product_and_other_units_do_not():
    p = props(heat_sensitive=["C"])
    fed = Stream({"B": 20.0, "C": 80.0})
    top, bottom = Separator("C1", props=p, stages=12, cut=1).split(fed)
    assert top["C"] + bottom["C"] == pytest.approx(80 * (1 - HEAT_LOSS))
    assert top["W"] + bottom["W"] == pytest.approx(80 * HEAT_LOSS)
    assert dict(fed) == {"B": 20.0, "C": 80.0}  # the stream it was given is untouched
    for unit in (Decanter("D", props=p), Membrane("M", props=p), Crystalliser("X", props=p)):
        top, bottom = unit.split(fed)
        assert top.get("C", 0.0) + bottom.get("C", 0.0) == pytest.approx(80)


def test_properties_saved_before_traits_load_without_any():
    old = props()
    for name in ("size", "boils_with", "heat_sensitive", "waste"):
        del old.__dict__[name]
    loaded = pickle.loads(pickle.dumps(old))
    assert (loaded.size, loaded.boils_with, loaded.heat_sensitive) == ({}, {}, [])
    assert loaded.trait("C") == "" and loaded.cook(Stream({"C": 1.0})) == {"C": 1.0}


# -- crystalliser --------------------------------------------------------------------------


def test_crystalliser_needs_a_rich_stream():
    unit = Crystalliser("X", props=props(), rated_gpm=100)
    top, bottom = unit.split(Stream({"B": 45.0, "C": 55.0}))
    assert top.total() == 0 and bottom.total() == pytest.approx(100)
    top, bottom = unit.split(Stream({"B": 20.0, "C": 80.0}))
    assert purity(top, "C") >= unit.crystal_purity - 1e-9
    assert 0 < top["C"] < 80
    assert top.total() + bottom.total() == pytest.approx(100)
    richer, _ = unit.split(Stream({"B": 5.0, "C": 95.0}))
    assert richer["C"] / 95 > top["C"] / 80  # the richer the feed, the more of it freezes


def test_crystalliser_never_makes_a_pure_stream_worse_and_smears_when_overloaded():
    unit = Crystalliser("X", props=props(), rated_gpm=100)
    pure = Stream({"B": 1.0, "C": 99.0})
    top, _ = unit.split(pure)
    assert purity(top, "C") > 0.99
    fed = Stream({"B": 20.0, "C": 80.0})
    assert purity(unit.split(fed, 300)[0], "C") < purity(unit.split(fed, 100)[0], "C")
    assert unit.split(Stream())[1].total() == 0


# -- membrane ------------------------------------------------------------------------------


def test_membrane_sorts_by_size_and_opening_trades_purity_for_flow():
    unit = Membrane("M", props=props(), rated_gpm=100)
    fed = Stream({"A": 50.0, "C": 50.0})
    passed, purities = [], []
    for opening in range(len(OPENINGS)):
        unit.set_opening(opening)
        assert unit.top["A"] > unit.top["B"] > unit.top["C"]
        top, bottom = unit.split(fed)
        assert top.total() + bottom.total() == pytest.approx(100)
        passed.append(top.total())
        purities.append(purity(top, "A"))
    assert passed == sorted(passed) and purities == sorted(purities, reverse=True)
    unit.nudge(5)
    assert unit.opening == len(OPENINGS) - 1
    unit.nudge(-50)
    assert unit.opening == 0
    assert unit.steam_factor == 0


# -- the solver's fast copy of the units ---------------------------------------------------


@pytest.mark.parametrize("seed", range(12))
def test_the_solvers_shortcut_gives_the_same_split_as_the_real_units(seed):
    rng = random.Random(seed)
    chem = generate_chemistry(rng)
    species = sorted(chem.all_species)
    for key in ("column.sharp", "decanter.standard", "membrane.standard", "crystalliser.standard"):
        unit = make(ARCHETYPES[key], rng, Namer(), chem, "uncommon", chem.chain[-1])
        for product in [r.product for r in chem.chain]:
            amounts = {s: rng.random() * (6 if s == product else 1) for s in species}
            for config, top in unit.settings((1.0, 2.0)):
                unit.configure(config)
                # crystals are the top stream; elsewhere keep the side most of the product takes
                keep_top = isinstance(unit, Crystalliser) or top[product] >= 0.5
                fast = Step(unit, keep_top, config, top, product).runner(species)(
                    [amounts[s] for s in species]
                )
                real = unit.split(Stream(amounts))[0 if keep_top else 1]
                if isinstance(unit, Crystalliser) and Stream(amounts).dominant() != product:
                    continue  # it would freeze something else: the solver never plans that
                if isinstance(unit, Crystalliser) and amounts[product] / sum(amounts.values()) < 0.65:
                    assert sum(fast) == 0  # too close to where nothing freezes to count on
                    continue
                assert fast == pytest.approx([real.get(s, 0.0) for s in species], abs=1e-9)


def test_a_line_of_units_scores_what_the_line_really_makes():
    p = props(boils_with={"C": "B"}, heat_sensitive=["A"])
    column = Separator("C1", props=p, stages=20, cut=1)
    crystals = Crystalliser("X", props=p)
    steps = [Step(column, column.top["C"] >= 0.5, (1, 2.0), column.top, "C")]
    finish = [Step(crystals, True, None, crystals.top, "C")]
    species = ["A", "B", "C", "W"]
    purifier = Purifier(steps, finish, 3, species, "C", p, set(species))
    fed = Stream({"A": 10.0, "B": 45.0, "C": 45.0})
    results = purifier.results(fed)
    i = next(i for i, line in enumerate(purifier.lines) if len(line) == 2)
    _, bottom = column.split(fed)
    top, _ = crystals.split(bottom)
    assert results[i][0] == pytest.approx(purity(top, "C"))
    assert results[i][1] == pytest.approx(top.total())
    assert results[i][0] > BOILS_TOGETHER_LIMIT  # which no line of columns reaches
    assert purifier.after(i, fed)["C"] == pytest.approx(top["C"])
