import itertools

import pytest

from goop_sim.sim.equipment import Mixer, Outlet, Pump
from goop_sim.sim.network import Network, Port
from goop_sim.ui.geometry import HOP_RADIUS, LANE, rect_of, route_pipes


def placed(eq, pos):
    eq.pos = pos
    return eq


def test_horizontal_run_jumps_over_crossing_vertical():
    # Pumps have centered ports (width 40). Pipe 1 runs straight along y=300 from x=120 to 680.
    # Pipe 2 runs (320,100) -> (500,500), so its vertical leg is at x=410 from y=100 to 500.
    a, b = placed(Pump("A"), (100, 300)), placed(Pump("B"), (700, 300))
    c, d = placed(Pump("C"), (300, 100)), placed(Pump("D"), (520, 500))
    net = Network()
    for eq in (a, b, c, d):
        net.add(eq)
    flat = net.connect(Port(a, "out"), Port(b, "in"))
    tall = net.connect(Port(c, "out"), Port(d, "in"))
    routes = route_pipes(net.pipes)

    _path, hops = routes[flat]
    assert len(hops) == 1
    xs = [p[0] for p in hops[0]]
    assert min(xs) == pytest.approx(410 - HOP_RADIUS) and max(xs) == pytest.approx(410 + HOP_RADIUS)
    assert min(p[1] for p in hops[0]) < 300  # arcs up over the other pipe
    assert routes[tall][1] == []  # the vertical pipe does not jump


def test_parallel_pipes_get_separate_lanes():
    # Two forward pipes whose middle legs would land on the same x.
    a, b = placed(Pump("A"), (100, 200)), placed(Pump("B"), (700, 400))
    c, d = placed(Pump("C"), (100, 260)), placed(Pump("D"), (700, 460))
    net = Network()
    for eq in (a, b, c, d):
        net.add(eq)
    p1 = net.connect(Port(a, "out"), Port(b, "in"))
    p2 = net.connect(Port(c, "out"), Port(d, "in"))
    routes = route_pipes(net.pipes)

    def leg(pipe):
        """x of the pipe's first vertical leg."""
        return next(x1 for (x1, y1), (x2, y2) in itertools.pairwise(routes[pipe][0]) if x1 == x2 and y1 != y2)

    assert abs(leg(p1) - leg(p2)) >= LANE


def test_no_jumps_without_crossings():
    a, b = placed(Mixer("A"), (100, 300)), placed(Outlet("B"), (700, 300))
    net = Network()
    net.add(a)
    net.add(b)
    pipe = net.connect(Port(a, "out"), Port(b, "in"))
    path, hops = route_pipes(net.pipes)[pipe]
    assert hops == []
    assert path[0][0] < path[-1][0]


def test_line_jump_fills_only_once_the_liquid_front_reaches_it():
    from goop_sim.ui.widgets import color_at

    points = [(0, 0), (50, 0), (100, 0)]
    red = (255, 0, 0)
    assert color_at(points, [(0.0, 0.4, red)], (50, 0)) is None  # front not there yet
    assert color_at(points, [(0.0, 0.6, red)], (50, 0)) == red
    assert color_at(points, [], (50, 0)) is None


def test_moving_units_does_not_change_what_a_pipe_holds():
    from goop_sim.sim.equipment import Pump
    from goop_sim.sim.network import Network, Port
    from goop_sim.sim.stream import Stream

    a, b = Pump("A", pos=(0, 0)), Pump("B", pos=(100, 0))
    net = Network()
    net.add(a)
    net.add(b)
    pipe = net.connect(Port(a, "out"), Port(b, "in"))
    pipe.push(Stream(A=pipe.capacity_gal))
    assert pipe.fill == 1.0
    b.pos = (2000, 900)  # dragged far away, or moved by tidy
    assert pipe.fill == 1.0


def _rows():
    """Two rows of a wrapped plant: R1 -> R2 on top, with a unit under them in the next row."""
    from goop_sim.sim.equipment import Pump, Reactor
    from goop_sim.sim.network import Network

    r1, r2 = Reactor("R1", pos=(200, 100)), Reactor("R2", pos=(700, 100))
    low1, low2 = Pump("P1", pos=(450, 500)), Pump("P2", pos=(800, 500))
    net = Network()
    for eq in (r1, r2, low1, low2):
        net.add(eq)
    return net, r1, r2, low1, low2


def test_recycle_within_a_row_stays_above_the_next_row():
    from goop_sim.sim.network import Port
    from goop_sim.ui.geometry import pipe_points

    net, r1, r2, low1, _low2 = _rows()
    loop = net.connect(Port(r2, "out"), Port(r1, "in"))
    pts = pipe_points(loop, 0, net.equipment)
    bottom_run = max(y for _x, y in pts)
    assert rect_of(r1).bottom < bottom_run < rect_of(low1).top  # in the gap, not under row 2


def test_recycle_back_up_a_row_rises_through_the_gap():
    from goop_sim.sim.network import Port
    from goop_sim.ui.geometry import pipe_points

    net, r1, _r2, low1, low2 = _rows()
    loop = net.connect(Port(low2, "out"), Port(r1, "in"))
    pts = pipe_points(loop, 0, net.equipment)
    assert max(y for _x, y in pts) <= rect_of(low2).centery  # never dips under its own row
    run = [ya for (xa, ya), (xb, yb) in itertools.pairwise(pts) if ya == yb and abs(xa - xb) > 100]
    assert run and rect_of(r1).bottom < run[0] < rect_of(low1).top
