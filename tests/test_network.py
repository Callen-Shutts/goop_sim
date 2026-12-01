import pytest

from goop_sim.sim.chemistry import parse
from goop_sim.sim.equipment import Decanter, Feed, Mixer, Outlet, Pump, Reactor, Separator, Splitter, Tank
from goop_sim.sim.network import MAX_UNIT_GPM, Network, Port
from goop_sim.sim.stream import Stream


def build(*equipment):
    net = Network()
    for eq in equipment:
        net.add(eq)
    return net


def link(net, a, b, out=0, into=0):
    pipe = net.connect(Port(a, "out", out), Port(b, "in", into))
    assert pipe is not None
    return pipe


def fixed_pump(name, gpm=60, **kw):
    """A pump fixed at `gpm` (range collapsed to one value)."""
    return Pump(name, min_gpm=gpm, max_gpm=gpm, **kw)


def feed(gal=1000, **extra):
    return Feed("F", stock=Stream({"A": gal, **extra}))


# -- streams and reactions --------------------------------------------------


def test_stream_take_keeps_composition():
    s = Stream(A=30, B=10)
    part = s.take(20)
    assert part == pytest.approx({"A": 15, "B": 5})
    assert s == pytest.approx({"A": 15, "B": 5})
    assert s.take(1000) == pytest.approx({"A": 15, "B": 5})
    assert s.total() == pytest.approx(0)


def test_reaction_uses_limiting_reactant():
    s = Stream(A=10, B=4)
    parse("A+B>C").apply(s, 0.5)  # limiting B=4 -> extent 2
    assert s == pytest.approx({"A": 8, "B": 2, "C": 2})


def test_reaction_coefficients_and_label():
    r = parse("2A>B")
    assert r.label == "2A → B"
    s = Stream(A=10)
    r.apply(s, 1.0)
    assert s == pytest.approx({"A": 0, "B": 5})


# -- connections ------------------------------------------------------------


def test_connect_rejects_invalid_pipes():
    src, pump, sink = feed(), fixed_pump("P"), Outlet("O")
    net = build(src, pump, sink)
    assert net.connect(Port(src, "out"), Port(pump, "in"))
    assert net.connect(Port(src, "out"), Port(sink, "in")) is None  # out port already used
    assert net.connect(Port(pump, "out"), Port(pump, "in")) is None  # same equipment
    assert net.connect(Port(src, "in"), Port(pump, "in")) is None  # two in ports
    assert net.connect(Port(sink, "in"), Port(pump, "out"))  # either click order


def test_removing_equipment_removes_its_pipes():
    src, pump = feed(), fixed_pump("P")
    net = build(src, pump)
    link(net, src, pump)
    net.remove(pump)
    assert net.pipes == []


# -- flow ---------------------------------------------------------------------


def test_pump_draws_feed_through_reactor_to_outlet():
    src, pump, reactor, out = (
        feed(),
        fixed_pump("P", 60),
        Reactor("R", reaction=parse("A>B"), conversion=0.5),
        Outlet("O"),
    )
    net = build(src, pump, reactor, out)
    link(net, src, pump)
    link(net, pump, reactor)
    link(net, reactor, out)
    net.step(10)  # 60 gpm for 10 s = 10 gal
    assert out.received == pytest.approx({"A": 5, "B": 5})
    assert src.stock["A"] == pytest.approx(990)
    assert pump.flow_gpm == pytest.approx(60)
    assert net.moved_gal == pytest.approx(10)


def test_separator_and_splitter_route_by_fraction():
    src, pump = Feed("F", stock=Stream(A=50, B=50)), fixed_pump("P", 600)
    sep = Separator("C", top={"A": 0.1, "B": 0.9})
    split = Splitter("S", ratio=0.25)
    top, purge, recycle = Outlet("T"), Outlet("U"), Outlet("V")
    net = build(src, pump, sep, split, top, purge, recycle)
    link(net, src, pump)
    link(net, pump, sep)
    link(net, sep, top, out=0)
    link(net, sep, split, out=1)
    link(net, split, purge, out=0)
    link(net, split, recycle, out=1)
    net.step(10)  # 100 gal at 600 GPM
    assert top.received == pytest.approx({"A": 5, "B": 45})
    assert purge.received == pytest.approx({"A": 11.25, "B": 1.25})
    assert recycle.received == pytest.approx({"A": 33.75, "B": 3.75})


def test_splitter_ratio_tunes_in_steps_and_clamps():
    s = Splitter("S")
    s.nudge(3)
    assert s.ratio == pytest.approx(0.65)
    s.nudge(-20)
    assert s.ratio == 0.0
    s.set_ratio(1.7)
    assert s.ratio == 1.0
    s.set_ratio(0.33)
    assert s.ratio == pytest.approx(0.35)


def test_pump_setpoint_starts_mid_range_and_clamps():
    p = Pump("P", min_gpm=50, max_gpm=300)
    assert p.setpoint_gpm == 175
    assert p.step_gpm == 10
    p.nudge(100)
    assert p.setpoint_gpm == 300
    p.set_setpoint(0)
    assert p.setpoint_gpm == 50


def test_pump_draws_its_setpoint():
    src, p, out = feed(), Pump("P", min_gpm=10, max_gpm=600, setpoint_gpm=120), Outlet("O")
    net = build(src, p, out)
    link(net, src, p)
    link(net, p, out)
    net.step(60)
    assert out.received["A"] == pytest.approx(120)
    p.set_setpoint(30)
    net.step(60)
    assert out.received["A"] == pytest.approx(150)


def test_overloaded_reactor_converts_less():
    r = Reactor("R", reaction=parse("A>B"), conversion=0.8, rated_gpm=100)
    assert r.effective_conversion(100) == pytest.approx(0.8)
    assert r.effective_conversion(200) < 0.8 * 0.6
    src, p, out = feed(), Pump("P", min_gpm=10, max_gpm=600, setpoint_gpm=200), Outlet("O")
    net = build(src, p, r, out)
    link(net, src, p)
    link(net, p, r)
    link(net, r, out)
    net.step(60)
    assert r.load_gpm == pytest.approx(200)
    assert out.received["B"] < 0.8 * 200 * 0.6


def test_flooded_column_smears_toward_half():
    c = Separator("C", top={"A": 0.9, "B": 0.1}, rated_gpm=100)
    assert c.effective_top(50) == pytest.approx({"A": 0.9, "B": 0.1})
    assert c.effective_top(200) == pytest.approx({"A": 0.7, "B": 0.3})
    top, _bottom = c.split(Stream(A=10, B=10), 200)
    assert top == pytest.approx({"A": 7, "B": 3})


def test_outlet_grades_each_stream_against_spec():
    out = Outlet("O", spec=("B", 0.8))
    out.take_in(Stream(B=90, A=10))
    out.take_in(Stream(B=50, A=50))
    assert out.accepted == pytest.approx({"B": 90})
    assert out.rejected_gal == pytest.approx(100)
    assert out.received.total() == pytest.approx(200)
    out.reset()
    assert out.accepted.total() == 0 and out.rejected_gal == 0


def test_mixer_joins_streams():
    f1, f2 = feed(100), Feed("G", stock=Stream(B=100))
    p1, p2, mix, out = fixed_pump("P1", 60), fixed_pump("P2", 60), Mixer("M"), Outlet("O")
    net = build(f1, f2, p1, p2, mix, out)
    link(net, f1, p1)
    link(net, f2, p2)
    link(net, p1, mix, into=0)
    link(net, p2, mix, into=1)
    link(net, mix, out)
    net.step(1)
    assert out.received == pytest.approx({"A": 1, "B": 1})


def test_full_tank_spills_the_excess():
    src, pump, tank = feed(), fixed_pump("P", 600), Tank("T", capacity_gal=4)
    net = build(src, pump, tank)
    link(net, src, pump)
    link(net, pump, tank)
    net.step(1)  # 10 gal into a 4 gal tank
    assert tank.volume_gal == pytest.approx(4)
    assert net.spilled_gal == pytest.approx(6)


def test_open_port_and_stopped_pump_spill():
    src, p1, reactor, p2 = (
        feed(),
        fixed_pump("P1", 60),
        Reactor("R", reaction=parse("A>B")),
        fixed_pump("P2", running=False),
    )
    net = build(src, p1, reactor, p2)
    link(net, src, p1)
    link(net, p1, reactor)
    net.step(1)
    assert net.spilled_gal == pytest.approx(1)  # reactor outlet is open
    link(net, reactor, p2)
    net.step(1)
    assert net.spilled_gal == pytest.approx(2)  # stopped pump blocks


def test_pump_without_outlet_draws_nothing():
    src, pump = feed(), fixed_pump("P")
    net = build(src, pump)
    link(net, src, pump)
    net.step(1)
    assert src.stock["A"] == 1000
    assert pump.flow_gpm == 0


def test_closed_loop_with_no_exit_overflows_instead_of_hanging():
    src, pump, mix, reactor = (
        feed(100_000),
        fixed_pump("P", 60),
        Mixer("M"),
        Reactor("R", reaction=parse("A>B")),
    )
    net = build(src, pump, mix, reactor)
    link(net, src, pump)
    link(net, pump, mix, into=0)
    link(net, mix, reactor)
    link(net, reactor, mix, into=1)  # closed loop, no exit
    net.step(1)
    assert net.spilled_gal == 0  # the first gallons just circulate
    for _ in range(100):
        net.step(1)
    assert net.spilled_gal > 0
    assert reactor.load_gpm <= MAX_UNIT_GPM + 1e-6  # bounded, not runaway
    key = next(iter(net.spills))
    assert net.spill_reason(key) == "LOOP HAS NO EXIT"


def test_recycle_loop_without_a_tank_reaches_steady_state():
    """feed -> P -> mixer -> reactor -> splitter: half to PRODUCT, half back to the mixer."""
    src, pump, mix, out = feed(100_000), fixed_pump("P", 60), Mixer("M"), Outlet("O")
    reactor = Reactor("R", reaction=parse("A>B"), conversion=0.5, rated_gpm=1000)
    split = Splitter("S", ratio=0.5)
    net = build(src, pump, mix, reactor, split, out)
    link(net, src, pump)
    link(net, pump, mix, into=0)
    link(net, mix, reactor)
    link(net, reactor, split)
    link(net, split, out, out=0)
    link(net, split, mix, out=1, into=1)  # recycle, no tank
    for _ in range(200):
        net.step(1)
    assert net.spilled_gal == 0
    assert out.inflow.total() == pytest.approx(1, rel=1e-3)  # what goes in comes out
    assert out.inflow["B"] == pytest.approx(2 / 3, rel=1e-3)  # better than 1/2 from one pass
    assert reactor.load_gpm == pytest.approx(120, rel=1e-3)  # fresh + recycle


def test_recycle_through_tank_beats_single_pass():
    """feed -> P1 -> tank -> P2 -> reactor -> separator: B top to product, A bottom back to the tank."""

    def plant(recycle):
        src = feed(1000)
        p1, tank, p2 = (
            fixed_pump("P1", 600),
            Tank("T", capacity_gal=5000, level_control=False),
            fixed_pump("P2", 600),
        )
        reactor = Reactor("R", reaction=parse("A>B"), conversion=0.5)
        sep = Separator("C", top={"A": 0.0, "B": 1.0})
        product, waste = Outlet("O"), Outlet("W")
        net = build(src, p1, tank, p2, reactor, sep, product, waste)
        link(net, src, p1)
        link(net, p1, tank)
        link(net, tank, p2)
        link(net, p2, reactor)
        link(net, reactor, sep)
        link(net, sep, product, out=0)
        if recycle:
            link(net, sep, tank, out=1, into=1)
        else:
            link(net, sep, waste, out=1)
        for _ in range(2000):
            net.step(1)
        return product, tank, net

    single, _, _ = plant(False)
    product, tank, net = plant(True)
    assert single.received["B"] == pytest.approx(500)
    assert product.received["B"] > 990
    assert product.received.total() + tank.volume_gal + net.spilled_gal == pytest.approx(1000)


def test_streams_from_different_pumps_mix_before_reacting():
    """Pure Z and pure K from two pumps meet at a mixer; the K+Z reactor must see them together."""
    tz, tk = (
        Tank("TZ", capacity_gal=5000, level_control=False),
        Tank("TK", capacity_gal=5000, level_control=False),
    )
    tz.content = Stream(Z=1000.0)
    tk.content = Stream(K=1000.0)
    pz, pk = fixed_pump("PZ", 60), fixed_pump("PK", 60)
    mix, boost = Mixer("M"), fixed_pump("PB", 60)
    reactor = Reactor("R", reaction=parse("K+Z>T"), conversion=0.5, rated_gpm=500)
    out = Outlet("O")
    net = build(tz, tk, pz, pk, mix, boost, reactor, out)
    link(net, tz, pz)
    link(net, tk, pk)
    link(net, pz, mix, into=0)
    link(net, pk, mix, into=1)
    link(net, mix, boost)
    link(net, boost, reactor)
    link(net, reactor, out)
    net.step(1)  # 1 gal of each
    assert out.received["T"] == pytest.approx(0.5)
    assert out.received["Z"] == pytest.approx(0.5)
    assert reactor.load_gpm == pytest.approx(120)  # both pumps' flow counts toward the rating
    assert boost.flow_gpm == pytest.approx(120)


# -- holdup: pipes and reactors take time to fill ------------------------------


def test_pipe_is_plug_flow():
    a, b = fixed_pump("A"), fixed_pump("B")
    a.pos, b.pos = (0, 0), (100, 0)
    net = build(a, b)
    pipe = link(net, a, b)
    cap = pipe.capacity_gal
    assert cap > 0
    first = pipe.push(Stream(A=cap * 0.6))
    assert first.total() == 0 and pipe.fill == pytest.approx(0.6)
    out = pipe.push(Stream(B=cap * 0.6))  # fills it; 0.2 of the A leaves the far end first
    assert out["A"] == pytest.approx(cap * 0.2) and "B" not in out
    out = pipe.push(Stream(B=cap * 0.5))  # rest of the A, then some B
    assert out["A"] == pytest.approx(cap * 0.4) and out["B"] == pytest.approx(cap * 0.1)


def test_placed_plant_takes_time_to_deliver():
    src, pump, out = feed(), fixed_pump("P", 60), Outlet("O")
    src.pos, pump.pos, out.pos = (0, 0), (200, 0), (400, 0)
    net = build(src, pump, out)
    link(net, src, pump)
    link(net, pump, out)
    hold = sum(p.capacity_gal for p in net.pipes)
    net.step(hold * 60 / 60 * 0.9)  # not enough to fill both pipes
    assert out.received.total() == 0
    for _ in range(10):
        net.step(1)
    assert out.received.total() > 0


def test_reactor_holds_liquid_then_overflows_at_listed_conversion():
    src, pump, out = feed(10_000), fixed_pump("P", 60), Outlet("O")
    reactor = Reactor("R", reaction=parse("A>B"), conversion=0.6, rated_gpm=500, volume_gal=100)
    net = build(src, pump, reactor, out)
    link(net, src, pump)
    link(net, pump, reactor)
    link(net, reactor, out)
    for _ in range(90):  # 90 gal in at 1 gal/s
        net.step(1)
    assert out.received.total() == 0 and reactor.level == pytest.approx(0.9)
    for _ in range(1000):
        net.step(1)
    out.reset()
    net.step(1)
    assert out.inflow.total() == pytest.approx(1)
    assert out.inflow["B"] == pytest.approx(0.6, abs=0.02)


def test_reactants_arriving_at_different_times_still_react_in_the_vessel():
    reactor = Reactor("R", reaction=parse("K+Z>T"), conversion=0.8, rated_gpm=500, volume_gal=100)
    reactor.run(Stream(Z=50.0), 60, 1)
    reactor.run(Stream(K=50.0), 60, 1)
    for _ in range(20):
        reactor.run(Stream(), 60, 1)  # keeps reacting while stirred at that rate
    assert reactor.content.get("T", 0) > 5


def test_restart_empties_pipes_and_reactors():
    from goop_sim.run.state import RunState

    run = RunState(seed=3)
    reactor = next(eq for eq in run.inventory if isinstance(eq, Reactor))
    run.inventory.remove(reactor)
    reactor.pos = (300, 300)
    run.net.add(reactor)
    run.feed.pos = (80, 300)
    pipe = run.net.connect(Port(run.feed, "out"), Port(reactor, "in"))
    pipe.push(Stream(A=5.0))
    reactor.content = Stream(A=50.0)
    run.restart()
    assert pipe.held_gal == 0 and reactor.content.total() == 0


def test_spills_are_tracked_where_they_happen():
    src, pump, col, stopped = (
        feed(),
        fixed_pump("P", 60),
        Separator("C", top={"A": 0.5}),
        fixed_pump("S", running=False),
    )
    net = build(src, pump, col, stopped)
    link(net, src, pump)
    link(net, pump, col)
    link(net, col, stopped, out=1)  # top left open; bottom into a stopped pump
    net.step(1)
    top = Port(col, "out", 0)
    assert net.spills[top].total() == pytest.approx(0.5)
    assert net.spills[stopped].total() == pytest.approx(0.5)
    assert net.spill_reason(top) == "OUTLET NOT PIPED" and net.spill_reason(stopped) == "PUMP STOPPED"
    assert net.spilled_by(col) == pytest.approx(0.5) and net.spilled_gal == pytest.approx(1)
    net.step(1)
    assert net.spilled_by(col) == pytest.approx(1.0)  # totals accumulate; last-step dict is fresh
    net.clear_spills()
    assert net.spilled_gal == 0 and not net.spills and not net.spill_totals


def test_full_tank_spill_is_on_the_tank():
    src, pump, tank = feed(), fixed_pump("P", 60), Tank("T", capacity_gal=0.4)
    net = build(src, pump, tank)
    link(net, src, pump)
    link(net, pump, tank)
    net.step(1)
    assert net.spills[tank].total() == pytest.approx(0.6)
    assert net.spill_reason(tank) == "TANK FULL"


# -- mass balance -----------------------------------------------------------


def test_generated_reactions_keep_volume():
    import random

    from goop_sim.sim.chemistry import generate_chemistry

    for seed in range(300):
        for r in generate_chemistry(random.Random(seed)).chain:
            assert sum(r.products.values()) == sum(r.reactants.values()), r.label
            s = Stream({sp: 10.0 * c for sp, c in r.reactants.items()})
            r.apply(s, 0.7)
            assert s.total() == pytest.approx(10.0 * sum(r.reactants.values()))


def test_plant_mass_balance_closes():
    """Every gallon drawn from the feed is at an outlet, spilled, or still in the plant
    (reactor vessels, pipes, recycle in transit), through a chain of reactions with holdup,
    a column and a recycle (the plant that showed 15 GPM in and about 3 out)."""
    from goop_sim.sim.chemistry import conserving

    src = feed(100_000)
    pump, mix, out, waste = fixed_pump("P", 60), Mixer("M"), Outlet("O"), Outlet("W")
    chain = [conserving({"A": 2}, "B"), conserving({"A": 1, "B": 1}, "C"), conserving({"A": 2, "C": 3}, "D")]
    r1, r2, r3 = (
        Reactor(f"R{i}", reaction=r, conversion=0.7, rated_gpm=500, volume_gal=80)
        for i, r in enumerate(chain)
    )
    col = Separator("C", top={"D": 0.9, "A": 0.2, "B": 0.3, "C": 0.4}, rated_gpm=500)
    split = Splitter("S", ratio=0.5)
    units = [src, pump, mix, r1, r2, r3, col, split, out, waste]
    for i, eq in enumerate(units):
        eq.pos = (100 * i, 50 * (i % 3))  # placed, so pipes hold liquid too
    net = build(*units)
    link(net, src, pump)
    link(net, pump, mix, into=0)
    link(net, mix, r1)
    link(net, r1, r2)
    link(net, r2, r3)
    link(net, r3, col)
    link(net, col, out, out=0)
    link(net, col, split, out=1)
    link(net, split, waste, out=0)
    link(net, split, mix, out=1, into=1)  # recycle without a tank
    drawn = 0.0
    for _ in range(3000):
        net.step(1)
        drawn += net.moved_gal
    held = sum(r.content.total() for r in (r1, r2, r3)) + sum(p.held_gal for p in net.pipes)
    in_transit = sum(s.total() for s in net._next.values())
    leaving = out.received.total() + waste.received.total() + net.spilled_gal
    assert leaving + held + in_transit == pytest.approx(drawn, rel=1e-9)
    assert out.inflow.total() + waste.inflow.total() == pytest.approx(1, rel=1e-3)  # steady: in = out


# -- splicing ---------------------------------------------------------------


def test_splice_cuts_a_unit_into_a_pipe_along_the_flow():
    src, pump, out = feed(), fixed_pump("P", 60), Outlet("O")
    mix = Mixer("M")
    net = build(src, pump, out, mix)
    link(net, src, pump)
    old = link(net, pump, out)
    old.slugs = [Stream(A=3.0)]
    assert net.splice(mix, old)
    assert old not in net.pipes
    up, down = net.pipe_at(Port(mix, "in", 0)), net.pipe_at(Port(mix, "out", 0))
    assert up.out == Port(pump, "out") and down.into == Port(out, "in")
    assert up.held_gal == 3.0  # what was in the line stays in the plant
    net.step(1)
    assert out.received.total() == pytest.approx(1)


def test_splice_refuses_units_already_piped_or_without_both_ends():
    src, pump, out, tank = feed(), fixed_pump("P", 60), Outlet("O"), Tank("TK")
    other = Outlet("O2")
    net = build(src, pump, out, tank, other)
    link(net, src, pump)
    line = link(net, pump, out)
    assert not net.splice(other, line)  # no outlet port
    link(net, tank, other)
    assert not net.splice(tank, line)  # already piped
    loose = Mixer("M")
    assert not net.splice(loose, line)  # not on the plant
    assert line in net.pipes


# -- level control --------------------------------------------------------------


def lic_plant(sp=0.5, capacity=1000, **tank_kw):
    """feed -> P1 (60 GPM) -> tank -> P2 (max 300) -> outlet."""
    src, p1, tank, out = (
        feed(100_000),
        fixed_pump("P1", 60),
        Tank("T", capacity_gal=capacity, level_sp=sp, **tank_kw),
        Outlet("O"),
    )
    p2 = Pump("P2", min_gpm=20, max_gpm=300, setpoint_gpm=20)
    net = build(src, p1, tank, p2, out)
    link(net, src, p1)
    link(net, p1, tank)
    link(net, tank, p2)
    link(net, p2, out)
    return net, tank, p2, out


def test_level_controller_holds_the_tank_at_its_setpoint():
    net, tank, p2, _out = lic_plant(sp=0.4)
    assert net.controller_of(p2) is tank
    for _ in range(1500):
        net.step(1)
    assert tank.level == pytest.approx(0.4, abs=0.01)
    assert p2.flow_gpm == pytest.approx(60, rel=0.01)  # pumps out what comes in, whatever its own setpoint
    assert net.spilled_gal == 0
    tank.set_level_sp(0.8)  # raise the setpoint: the pump slows until the level gets there
    net.step(1)
    assert p2.flow_gpm < 60
    for _ in range(1500):
        net.step(1)
    assert tank.level == pytest.approx(0.8, abs=0.01)


def test_level_controller_off_runs_the_pump_at_its_setpoint():
    net, tank, p2, _out = lic_plant(level_control=False)
    assert net.controller_of(p2) is None
    for _ in range(100):
        net.step(1)
    assert p2.flow_gpm == pytest.approx(20)
    assert tank.volume_gal == pytest.approx(100 * 40 / 60, rel=0.02)  # 60 in, 20 out


def test_level_controlled_recycle_settles():
    """feed -> P1 -> tank -> P2 -> reactor -> splitter: half to PRODUCT, half back to the tank."""
    src, p1, tank, out = feed(100_000), fixed_pump("P1", 60), Tank("T", capacity_gal=2000), Outlet("O")
    p2 = Pump("P2", min_gpm=20, max_gpm=600)
    reactor = Reactor("R", reaction=parse("A>B"), conversion=0.5, rated_gpm=1000)
    split = Splitter("S", ratio=0.5)
    net = build(src, p1, tank, p2, reactor, split, out)
    link(net, src, p1)
    link(net, p1, tank)
    link(net, tank, p2)
    link(net, p2, reactor)
    link(net, reactor, split)
    link(net, split, out, out=0)
    link(net, split, tank, out=1, into=1)
    for _ in range(3000):
        net.step(1)
    assert tank.level == pytest.approx(tank.level_sp, abs=0.01)
    assert out.inflow.total() == pytest.approx(1, rel=1e-3)
    assert p2.flow_gpm == pytest.approx(120, rel=0.01)  # fresh + recycle
    assert net.spilled_gal == 0


# -- distillation and decanting ---------------------------------------------------------


def _props(alpha=(2.0, 1.25, 1.1), phases=None):
    from goop_sim.sim.chemistry import Properties

    ladder = ["A", "B", "C", "D"][: len(alpha) + 1]
    return Properties(ladder, list(alpha), phases or dict.fromkeys(ladder, "org"))


def test_column_splits_by_volatility_around_its_cut():
    props = _props()
    col = Separator("C", props=props, stages=12, cut=0)  # A | B, alpha 2.0
    assert col.keys == ("A", "B")
    assert col.top["A"] == pytest.approx(1 / (1 + 2.0**-6), abs=1e-9)  # ~98.4%
    assert col.top["B"] == pytest.approx(1 - col.top["A"], abs=1e-9)  # keys mirror each other
    assert col.top["D"] < col.top["C"] < col.top["B"]  # further from the cut, cleaner
    col.set_cut(1)  # B | C, alpha 1.25: much harder
    assert col.top["B"] == pytest.approx(1 / (1 + 1.25**-6), abs=1e-9)  # ~79%
    tall = Separator("C2", props=props, stages=40, cut=1)
    assert tall.top["B"] == pytest.approx(0.9886, abs=1e-3)
    col.nudge(1)  # wheel up: cut one place lighter
    assert col.cut == 0
    col.nudge(5)
    assert col.cut == 0  # clamped
    col.set_cut(99)
    assert col.cut == props.cuts - 1


def test_reflux_trades_capacity_and_steam_for_stages():
    col = Separator("C", props=_props(), stages=12, cut=1, rated_gpm=150)
    base = col.top["B"]
    assert (
        col.effective_stages() == pytest.approx(12)
        and col.capacity_gpm == pytest.approx(150)
        and col.steam_factor == pytest.approx(1)
    )
    col.set_reflux(4)
    assert col.top["B"] > base and col.effective_stages() == pytest.approx(14.4)
    assert col.capacity_gpm == pytest.approx(90) and col.steam_factor == pytest.approx(5 / 3)
    col.set_reflux(1)
    assert col.top["B"] < base and col.capacity_gpm == pytest.approx(225)
    col.set_reflux(9)
    assert col.reflux == 4.0


def test_decanter_splits_by_phase_not_boiling_point():
    props = _props(phases={"A": "org", "B": "aq", "C": "org", "D": "aq"})
    dec = Decanter("D1", props=props, leak=0.03, rated_gpm=300)
    top, bottom = dec.split(Stream(A=10, B=10, C=10, D=10))
    assert top == pytest.approx({"A": 9.7, "B": 0.3, "C": 9.7, "D": 0.3})
    top, bottom = dec.split(Stream(A=10, C=10))  # one phase only: it all leaves by that outlet
    assert top.total() == pytest.approx(19.4) and bottom.total() == pytest.approx(0.6)
    dec.set_cut(2)
    dec.nudge(1)
    assert dec.steam_factor == 0 and not dec.distills


def test_columns_use_steam_and_decanters_do_not():
    props = _props()
    src, pump = feed(10_000), fixed_pump("P", 60)
    col = Separator("C", props=props, stages=12, cut=0, rated_gpm=500)
    dec = Decanter("D1", props=props, rated_gpm=500)
    o1, o2, o3 = Outlet("O1"), Outlet("O2"), Outlet("O3")
    net = build(src, pump, col, dec, o1, o2, o3)
    link(net, src, pump)
    link(net, pump, col)
    link(net, col, dec, out=0)
    link(net, col, o1, out=1)
    link(net, dec, o2, out=0)
    link(net, dec, o3, out=1)
    for _ in range(10):
        net.step(1)
    assert net.steam == pytest.approx(10)  # 1 gal/s through the column at default reflux
    col.set_reflux(4)
    net.step(1)
    assert net.steam == pytest.approx(10 + 5 / 3)
    net.clear_spills()
    assert net.steam == 0
