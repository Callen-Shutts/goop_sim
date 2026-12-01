import itertools
import random

from goop_sim.sim.chemistry import parse
from goop_sim.sim.equipment import Feed, Mixer, Outlet, Pump, Reactor, Separator, Splitter, Tank
from goop_sim.sim.network import Network, Port
from goop_sim.ui.geometry import port_pos, rect_of
from goop_sim.ui.layout import back_edges, tidy

ORIGIN = (80, 360)


def plant(*units):
    net = Network()
    feed = Feed("FEED", pos=(80, 340))
    product = Outlet("PRODUCT", pos=(960, 220))
    waste = Outlet("WASTE", n_in=3, pos=(960, 460))
    for eq in (feed, product, waste, *units):
        net.add(eq)
    return net, feed, product, waste


def apply(net):
    moves = tidy(net, ORIGIN)
    for eq, pos in moves.items():
        eq.pos = pos
    return moves


def test_series_chain_is_straight_and_left_to_right():
    tank, pump, reactor = (
        Tank("TK", pos=(500, 600)),
        Pump("P", pos=(100, 100)),
        Reactor("R", reaction=parse("A>B"), pos=(300, 500)),
    )
    net, feed, product, _waste = plant(tank, pump, reactor)
    net.connect(Port(feed, "out"), Port(tank, "in"))
    net.connect(Port(tank, "out"), Port(pump, "in"))
    net.connect(Port(pump, "out"), Port(reactor, "in"))
    net.connect(Port(reactor, "out"), Port(product, "in"))
    apply(net)
    assert feed.pos == ORIGIN
    assert feed.pos[0] < tank.pos[0] < pump.pos[0] < reactor.pos[0] < product.pos[0]
    for pipe in net.pipes:  # in ports line up with the out port feeding them
        assert abs(port_pos(pipe.out)[1] - port_pos(pipe.into)[1]) <= 1


def test_recycle_flows_back_and_outlets_end_up_last():
    tank, pump, column, split = Tank("TK"), Pump("P"), Separator("C", top={"A": 0.9}), Splitter("SP")
    for i, eq in enumerate((split, column, pump, tank)):
        eq.pos = (200 + 150 * i, 300)  # placed backwards
    net, feed, product, waste = plant(tank, pump, column, split)
    net.connect(Port(feed, "out"), Port(tank, "in", 0))
    net.connect(Port(tank, "out"), Port(pump, "in"))
    net.connect(Port(pump, "out"), Port(column, "in"))
    net.connect(Port(column, "out", 0), Port(product, "in"))
    net.connect(Port(column, "out", 1), Port(split, "in"))
    recycle = net.connect(Port(split, "out", 0), Port(tank, "in", 1))
    net.connect(Port(split, "out", 1), Port(waste, "in"))
    apply(net)
    assert back_edges(net) == {recycle}
    assert (
        feed.pos[0]
        < tank.pos[0]
        < pump.pos[0]
        < column.pos[0]
        < split.pos[0]
        < product.pos[0]
        == waste.pos[0]
    )


def test_unpiped_units_are_parked_above_the_plant():
    loose = Mixer("MX", pos=(500, 900))
    pump = Pump("P")
    net, feed, product, waste = plant(loose, pump)
    pump.pos = (300, 300)
    net.connect(Port(feed, "out"), Port(pump, "in"))
    net.connect(Port(pump, "out"), Port(product, "in"))
    apply(net)
    assert all(rect_of(loose).bottom < rect_of(eq).top for eq in (feed, pump, product, waste))


def test_pipe_skipping_columns_keeps_its_lane_clear():
    # FEED -> SP -> P1 -> M -> R -> PRODUCT, and SP -> TK -> WASTE, whose last pipe skips columns.
    p1, mix, r, tank = Pump("P1"), Mixer("M"), Reactor("R", reaction=parse("A>B")), Tank("TK")
    for i, eq in enumerate((p1, mix, r, tank)):
        eq.pos = (300 + 90 * i, 300 + 40 * i)
    net, feed, product, waste = plant(p1, mix, r, tank)
    split = Splitter("SP", pos=(150, 500))
    net.add(split)
    net.connect(Port(feed, "out"), Port(split, "in"))
    net.connect(Port(split, "out", 0), Port(p1, "in"))
    net.connect(Port(p1, "out"), Port(mix, "in", 0))
    net.connect(Port(mix, "out"), Port(r, "in"))
    net.connect(Port(r, "out"), Port(product, "in"))
    net.connect(Port(split, "out", 1), Port(tank, "in"))
    net.connect(Port(tank, "out"), Port(waste, "in"))  # long pipe: tank's column to the outlets
    apply(net)
    long_pipe = net.pipes[-1]
    (x1, y1), (x2, _y2) = port_pos(long_pipe.out), port_pos(long_pipe.into)
    for eq in (p1, mix, r):
        r_ = rect_of(eq)
        if x1 < r_.centerx < x2:
            assert not (r_.top - 4 <= y1 <= r_.bottom + 4), eq.name  # nothing sits on the pipe's run


def test_random_tangles_flow_right_without_overlaps():
    for seed in range(40):
        rng = random.Random(seed)
        kinds = [Tank, Pump, Pump, Reactor, Separator, Splitter, Mixer, Pump, Tank]
        units = []
        for i, cls in enumerate(rng.sample(kinds, rng.randint(3, len(kinds)))):
            kw = (
                {"reaction": parse("A>B")}
                if cls is Reactor
                else {"top": {"A": 0.9}}
                if cls is Separator
                else {}
            )
            units.append(cls(f"U{i}", pos=(rng.randint(100, 900), rng.randint(100, 600)), **kw))
        net, feed, product, waste = plant(*units)
        outs = [Port(eq, "out", i) for eq in [feed, *units] for i in range(eq.n_out)]
        ins = [Port(eq, "in", i) for eq in [product, waste, *units] for i in range(eq.n_in)]
        rng.shuffle(outs)
        for out in outs:
            if rng.random() < 0.8:
                net.connect(out, rng.choice(ins))
        apply(net)
        back = back_edges(net)
        for pipe in net.pipes:
            if pipe not in back:
                assert pipe.out.equipment.pos[0] < pipe.into.equipment.pos[0], seed
        assert all(
            feed.pos[0] < eq.pos[0]
            for eq in net.equipment
            if eq is not feed and any(eq in (p.out.equipment, p.into.equipment) for p in net.pipes)
        ), seed
        assert product.pos[0] == waste.pos[0] >= max(eq.pos[0] for eq in units), seed
        rects = [(eq, rect_of(eq).inflate(0, 2 * 20)) for eq in net.equipment]
        for i, (a, ra) in enumerate(rects):
            for b, rb in rects[i + 1 :]:
                assert not ra.colliderect(rb), (seed, a.name, b.name)


def chain(n):
    """FEED -> n units in series -> PRODUCT: a long, thin plant."""
    units = [Pump(f"P{i}") if i % 2 else Reactor(f"R{i}", reaction=parse("A>B")) for i in range(n)]
    net, feed, product, _waste = plant(*units)
    prev = feed
    for eq in units:
        net.connect(Port(prev, "out"), Port(eq, "in"))
        prev = eq
    net.connect(Port(prev, "out"), Port(product, "in"))
    return net, feed, product, units


def test_long_plant_wraps_into_rows_that_fit_the_view():
    from goop_sim.ui.geometry import pipe_points

    net, feed, _product, units = chain(16)
    moves = tidy(net, ORIGIN, aspect=16 / 9)
    for eq, pos in moves.items():
        eq.pos = pos
    assert feed.pos == ORIGIN
    rows = sorted({eq.pos[1] for eq in [feed, *units]})
    assert len(rows) >= 2  # wrapped
    xs = [eq.pos[0] for eq in net.equipment]
    ys = [eq.pos[1] for eq in net.equipment]
    assert (max(xs) - min(xs)) / (max(ys) - min(ys)) < 4  # no longer one long strip
    rects = [rect_of(eq).inflate(0, 2 * 20) for eq in net.equipment]
    assert not any(a.colliderect(b) for i, a in enumerate(rects) for b in rects[i + 1 :])
    for pipe in net.pipes:
        a, b = pipe.out.equipment, pipe.into.equipment
        if b.pos[1] > a.pos[1]:  # wraps down to the next row: through the gap, over no unit
            pts = pipe_points(pipe, 0, net.equipment)
            for (x1, y1), (x2, y2) in itertools.pairwise(pts):
                if y1 == y2:
                    seg = (min(x1, x2), y1, abs(x2 - x1) + 1, 1)
                    assert not any(
                        rect_of(eq).colliderect(seg) for eq in net.equipment if eq not in (a, b)
                    ), pipe
        else:  # within a row: still left to right
            assert a.pos[0] < b.pos[0]


def test_short_plant_stays_one_row():
    net, feed, _product, units = chain(3)
    moves = tidy(net, ORIGIN, aspect=16 / 9)
    assert len({moves[eq][1] for eq in [feed, *units]}) == 1


def test_several_inlets_stack_and_line_up_with_what_they_feed():
    """FEED A and FEED B each pumped into a mixer, plus an unpiped BUY inlet: the inlets share
    the first column without overlapping, FEED A stays at the origin, and each inlet lines up
    with its pump."""
    pa, pb, mx = Pump("PA", pos=(300, 200)), Pump("PB", pos=(300, 500)), Mixer("MX", pos=(500, 300))
    reactor = Reactor("R", reaction=parse("A+B>C"), pos=(700, 300))
    net, feed, product, _waste = plant(pa, pb, mx, reactor)
    feed_b, buy = Feed("FEED B", pos=(80, 440)), Feed("BUY C", pos=(80, 240))
    net.add(feed_b)
    net.add(buy)
    net.connect(Port(feed, "out"), Port(pa, "in"))
    net.connect(Port(feed_b, "out"), Port(pb, "in"))
    net.connect(Port(pa, "out"), Port(mx, "in", 0))
    net.connect(Port(pb, "out"), Port(mx, "in", 1))
    net.connect(Port(mx, "out"), Port(reactor, "in"))
    net.connect(Port(reactor, "out"), Port(product, "in"))
    apply(net)
    assert feed.pos == ORIGIN
    inlets = [feed, feed_b, buy]
    assert len({eq.pos[0] for eq in inlets}) == 1
    for a in inlets:
        for b in inlets:
            if a is not b:
                assert not rect_of(a).colliderect(rect_of(b))
    for inlet, pump in ((feed, pa), (feed_b, pb)):
        assert abs(port_pos(Port(inlet, "out"))[1] - port_pos(Port(pump, "in"))[1]) <= 1
