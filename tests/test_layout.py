import random

from goop_sim.sim.chemistry import parse
from goop_sim.sim.equipment import Feed, Mixer, Outlet, Pump, Reactor, Separator, Splitter, Tank
from goop_sim.sim.network import Network, Port
from goop_sim.ui.geometry import port_pos, rect_of
from goop_sim.ui.layout import READOUT_ROOM, TAG_ROOM, back_edges, tidy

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
    tank, pump, reactor = Tank("TK", pos=(500, 600)), Pump("P", pos=(100, 100)), Reactor("R", reaction=parse("A>B"), pos=(300, 500))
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
    assert feed.pos[0] < tank.pos[0] < pump.pos[0] < column.pos[0] < split.pos[0] < product.pos[0] == waste.pos[0]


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
            kw = {"reaction": parse("A>B")} if cls is Reactor else {"top": {"A": 0.9}} if cls is Separator else {}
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
        assert all(feed.pos[0] < eq.pos[0] for eq in net.equipment if eq is not feed and any(eq in (p.out.equipment, p.into.equipment) for p in net.pipes)), seed
        assert product.pos[0] == waste.pos[0] >= max(eq.pos[0] for eq in units), seed
        rects = [(eq, rect_of(eq).inflate(0, 2 * 20)) for eq in net.equipment]
        for i, (a, ra) in enumerate(rects):
            for b, rb in rects[i + 1 :]:
                assert not ra.colliderect(rb), (seed, a.name, b.name)
