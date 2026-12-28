"""The level solver (content/solver.py): its pieces, on small hand-made plants."""

import os
import random
import subprocess
import sys
from pathlib import Path

import pytest

from goop_sim.content import solver
from goop_sim.content.equipment import Namer, starting_hand
from goop_sim.run.contract import Contract, Order
from goop_sim.sim.chemistry import Chemistry, generate_chemistry, parse
from goop_sim.sim.equipment import Reactor, Separator
from goop_sim.sim.stream import Stream


def contract(orders, feeds):
    """`feeds`: gallons of each raw material, each pure through its own inlet."""
    return Contract(1, orders, {s: Stream({s: gal}) for s, gal in feeds.items()}, 0)


def raw_feeds(chem, total):
    """`total` gallons shared evenly among the run's starting raw materials."""
    raws = chem.raws_at(1)
    return {s: total / len(raws) for s in raws}


def simple_chem():
    """A -> B, then B + A -> C (the only raw material is A)."""
    return Chemistry([parse("A>B"), parse("A+B>C")], {"A": 1}, "W")


def test_steady_out_matches_a_long_dynamic_run():
    """The solver's reactor model is the settled state of Reactor.run (the game's kinetics)."""
    cases = [
        ("A>B", None, 0.0, {"A": 1.0}),
        ("2A+B>C", "A>W", 0.15, {"A": 0.3, "B": 0.6, "C": 0.1}),
        ("2A+B>C", None, 0.0, {"A": 0.66, "B": 0.34}),
        ("3D>E", "D>W", 0.12, {"D": 0.8, "A": 0.2}),
    ]
    for main, side, xs, inflow in cases:
        for x in (0.5, 0.9):
            r = Reactor(
                "R",
                reaction=parse(main),
                conversion=x,
                side=parse(side) if side else None,
                side_conversion=xs,
                volume_gal=300,
                rated_gpm=500,
            )
            gpm, dt = 60.0, 2.0
            per_step = Stream({k: v * gpm * dt / 60 for k, v in inflow.items()})
            out = Stream()
            for i in range(6000):
                o = r.run(per_step.copy(), gpm, dt)
                if i >= 5000:
                    out.add(o)
            steady = r.steady_out(Stream(inflow), gpm)
            for k in set(out) | set(steady):
                assert out.get(k, 0) / 1000 / (gpm * dt / 60) == pytest.approx(steady.get(k, 0), abs=0.005)


def test_steady_out_of_a_single_reactant_is_the_listed_conversion():
    r = Reactor("R", reaction=parse("A>B"), conversion=0.7, volume_gal=250)
    out = r.steady_out(Stream({"A": 1.0}))
    assert out["B"] == pytest.approx(0.7)
    assert out["A"] == pytest.approx(0.3)


def test_needed_reactions_follow_the_chain_upstream_first():
    chem = simple_chem()
    assert solver.needed_reactions(chem, ["C"]) == chem.chain
    assert solver.needed_reactions(chem, ["B"]) == chem.chain[:1]
    assert solver.sources_of(chem, chem.chain[1]) == ["A", chem.chain[0]]


def test_a_reactor_alone_meets_a_loose_order_and_a_column_is_needed_for_a_strict_one():
    chem = simple_chem()
    r1 = Reactor("R101", reaction=chem.chain[0], conversion=0.9, volume_gal=250, rated_gpm=200)
    feed = {"A": 15_000}
    assert solver.first_unmet([r1], chem, contract([Order("B", 1000, 0.8)], feed)) is None
    strict = Order("B", 1000, 0.97)
    assert solver.first_unmet([r1], chem, contract([strict], feed)) is strict
    col = Separator("C101", top={"A": 0.02, "B": 0.98, "C": 0.5, "W": 0.5}, rated_gpm=200)
    assert solver.first_unmet([r1, col], chem, contract([strict], feed)) is None


def test_no_reactor_means_no_design():
    chem = simple_chem()
    order = Order("B", 100, 0.5)
    plan = solver.solve([], chem, contract([order], {"A": 15_000}))
    assert plan.purity_unmet == [order]


def test_a_column_reused_by_two_products_is_never_double_booked():
    chem = simple_chem()
    r1 = Reactor("R101", reaction=chem.chain[0], conversion=0.8, volume_gal=250, rated_gpm=200)
    r2 = Reactor("R102", reaction=chem.chain[1], conversion=0.8, volume_gal=250, rated_gpm=200)
    col = Separator("C101", top={"A": 0.02, "B": 0.98, "C": 0.98, "W": 0.5}, rated_gpm=200)
    plan = solver.solve(
        [r1, r2, col], chem, contract([Order("C", 200, 0.5), Order("B", 200, 0.9)], {"A": 15_000})
    )
    used = [c for t in plan.trains.values() for c in t.columns]
    assert len(used) == len(set(used))


def test_designs_must_survive_a_splitter_step_of_mixing_error():
    """A design that only works at the exact stoichiometric ratio is a knife edge no player can
    tune with a 5% splitter; the solver rates it by its worst purity a step off either way."""
    chem = Chemistry([parse("A>B"), parse("2A+3B>C")], {"A": 1.0}, "W")
    r1 = Reactor("R101", reaction=chem.chain[0], conversion=0.9, volume_gal=250, rated_gpm=200)
    r2 = Reactor("R102", reaction=chem.chain[1], conversion=0.85, volume_gal=250, rated_gpm=200)
    col = Separator("C101", top={"A": 0.03, "B": 0.97, "C": 0.5, "W": 0.5}, rated_gpm=200)
    plan = solver.solve([r1, r2, col], chem, contract([Order("C", 200, 0.75)], {"A": 15_000}))
    train = plan.trains[chem.chain[1]]
    assert train.robust_purity <= train.comp.fraction("C") + 1e-9


def test_built_plant_matches_the_plan_and_meets_the_contract():
    rng = random.Random(4)
    chem = generate_chemistry(rng)
    hand = starting_hand(rng, chem, Namer())
    c = contract([Order(chem.target(1), 800, 0.75)], raw_feeds(chem, 15_000))
    res = solver.verify(hand, chem, c, dt=5)
    assert res.ok, res.note
    # the built plant's steady state agrees with the design
    plan, built, _need = solver.prepare(hand, chem, c)
    flows, _loads = solver._steady(built)
    # (plan.purities are the worst with the mixing ratio a splitter step off, so it can do better)
    assert plan.purities[0] - 0.02 <= flows[0].fraction(chem.target(1)) <= plan.purities[0] + 0.08


def test_fine_split_reaches_small_fractions_with_5_percent_splitters():
    """Two 5% splitters and a mixer give a*b to one branch, so 2% is reachable."""
    chem = simple_chem()
    r1 = Reactor("R101", reaction=chem.chain[0], conversion=0.9, volume_gal=0, rated_gpm=500)
    r2 = Reactor("R102", reaction=chem.chain[1], conversion=0.9, volume_gal=0, rated_gpm=500)
    plan = solver.solve([r1, r2], chem, contract([Order("C", 100, 0.3)], {"A": 15_000}))
    built = solver.build(plan, chem, contract([Order("C", 100, 0.3)], {"A": 15_000}))
    for sp in built.splitters:
        assert round(sp.ratio / solver.SPLIT_STEP, 6) == round(sp.ratio / solver.SPLIT_STEP)  # 5% steps only
    ratios = {round(a * b, 4) for a in [i / 20 for i in range(21)] for b in [i / 20 for i in range(21)]}
    assert 0.0225 in ratios and 0.0025 in ratios


def test_measured_feed_is_enough_to_meet_the_contract():
    rng = random.Random(7)
    chem = generate_chemistry(rng)
    hand = starting_hand(rng, chem, Namer())
    c = contract([Order(chem.target(1), 600, 0.75)], raw_feeds(chem, 15_000))
    need = solver.measure_feed(hand, chem, c, 60_000)
    assert need is not None and 0 < need.total() < 60_000
    c.feeds = {s: Stream({s: need[s] * 1.1}) for s in c.feeds}
    assert solver.verify(hand, chem, c, dt=10).ok


def test_extrapolated_feed_matches_simulating_to_the_end(monkeypatch):
    """Once delivery settles, measure_feed works out the rest instead of simulating it; it must
    agree with a full run (and may only err on the side of more feed)."""
    for seed in (3, 11):
        rng = random.Random(seed)
        chem = generate_chemistry(rng)
        hand = starting_hand(rng, chem, Namer())
        c = contract([Order(chem.target(1), 2500, 0.75)], raw_feeds(chem, 15_000))
        quick = solver.measure_feed(hand, chem, c, 150_000)
        monkeypatch.setattr(solver, "SETTLED_TOLERANCE", -1.0)  # never settles: simulate to the end
        full = solver.measure_feed(hand, chem, c, 150_000)
        monkeypatch.undo()
        assert full is not None and full.total() < 150_000
        for s in full:
            assert full[s] * 0.98 <= quick[s] <= full[s] * 1.25


def test_measure_feed_can_be_cancelled():
    import threading

    rng = random.Random(7)
    chem = generate_chemistry(rng)
    hand = starting_hand(rng, chem, Namer())
    c = contract([Order(chem.target(1), 600, 0.75)], raw_feeds(chem, 15_000))
    stop = threading.Event()
    stop.set()
    assert solver.measure_feed(hand, chem, c, 60_000, cancel=stop) is None


def test_a_reactor_settles_the_same_in_every_launch():
    """Python shuffles set order per process. In the reactor balance that changed the last digit,
    and with it which of two near-tied designs the solver picked."""
    code = (
        "from goop_sim.sim.chemistry import parse\n"
        "from goop_sim.sim.equipment import Reactor\n"
        "from goop_sim.sim.stream import Stream\n"
        "side = dict(side=parse('A>W'), side_conversion=0.13)\n"
        "for i in range(40):\n"
        "    r = Reactor('R', reaction=parse('2A+B>3C'), conversion=0.6, rated_gpm=100, volume_gal=300, **side)\n"
        "    inlet = Stream({'A': 7.1 + i / 7, 'B': 3.3, 'X': 0.37, 'D': 0.11, 'W': 0.7 / (i + 1)})\n"
        "    print(list(r.steady_out(inlet, 90).items()))\n"
    )
    src = str(Path(__file__).resolve().parents[1] / "src")
    seen = {
        subprocess.run(
            [sys.executable, "-c", code],
            env={**os.environ, "PYTHONHASHSEED": str(h), "PYTHONPATH": src},
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        for h in (0, 1, 2)
    }
    assert len(seen) == 1
