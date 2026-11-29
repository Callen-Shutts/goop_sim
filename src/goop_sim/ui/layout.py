"""Automatic plant layout ("tidy"): the flowsheet laid out so liquid runs left to right.

A layered (Sugiyama-style) layout in world coordinates (the canvas scrolls and zooms, so it
is not squeezed to fit the screen):

1. Recycle pipes are found with a depth-first search from FEED and set aside, so the rest of
   the plant is a DAG. Recycles are drawn as loops back under the plant.
2. Each unit goes in the column of its longest path from FEED: FEED alone in the first column,
   the outlets (PRODUCT..., WASTE) together in the last, so every other pipe points right.
3. A pipe that skips columns gets a placeholder in each column it passes, which reserves a
   lane so no unit is placed on top of it.
4. Columns are spaced by their widths plus room for the pipes' vertical legs between them.
5. Inside each column, units line their in port up with the out port feeding them (so units
   in series sit on one straight line), keep that order, and are pushed apart around those
   heights without overlapping tags or readouts. A pass from the right places units that
   nothing feeds next to what they feed.

Units with no pipes are parked in a row above the plant.
"""

from goop_sim.sim.equipment import Equipment, Feed, Outlet
from goop_sim.sim.network import Network, Port
from goop_sim.ui.geometry import GRID, port_pos, size_of

TAG_ROOM = 24  # the name tag drawn above a unit
READOUT_ROOM = 48  # value boxes drawn below a unit
UNIT_GAP = 26  # between one unit's readouts and the next unit's tag
LANE_ROOM = 9  # half-height reserved for a pipe passing through a column
COL_GAP = 90  # between columns, plus PIPE_ROOM for each pipe leaving the column
PIPE_ROOM = 14
MAX_COL_GAP = 220
PARK_GAP = 40


class _Lane:
    """Placeholder for a pipe passing through a column."""

    fixed = False

    def __init__(self, pipe, k):
        self.pipe, self.k = pipe, k


def _port_dy(port: Port) -> int:
    """Port height relative to its unit's center."""
    return port_pos(port, (0, 0))[1]


def _extent(node) -> tuple[float, float]:
    """(above, below) the node's center, including tag and readouts."""
    if isinstance(node, _Lane):
        return LANE_ROOM, LANE_ROOM
    h = size_of(node)[1]
    return h / 2 + TAG_ROOM, h / 2 + READOUT_ROOM


def _gap(a, b) -> float:
    return UNIT_GAP if not isinstance(a, _Lane) and not isinstance(b, _Lane) else 6


def back_edges(net: Network) -> set:
    """Pipes that close a loop, found by DFS from FEED first (so recycles point backward)."""
    succ = {eq: [] for eq in net.equipment}
    for pipe in net.pipes:
        succ[pipe.out.equipment].append(pipe)
    for edges in succ.values():
        edges.sort(key=lambda p: p.out.index)
    state, back = {}, set()

    def visit(eq):
        state[eq] = "open"
        for pipe in succ[eq]:
            nxt = pipe.into.equipment
            if state.get(nxt) == "open":
                back.add(pipe)
            elif nxt not in state:
                visit(nxt)
        state[eq] = "done"

    for eq in sorted(net.equipment, key=lambda e: not isinstance(e, Feed)):
        if eq not in state:
            visit(eq)
    return back


def _layers(units: list[Equipment], forward: list) -> dict[Equipment, int]:
    """Longest path over forward pipes. Only FEED sits in column 0; outlets share the last."""
    preds = {eq: [p.out.equipment for p in forward if p.into.equipment is eq] for eq in units}
    layer: dict[Equipment, int] = {}

    def depth(eq):
        if eq not in layer:
            layer[eq] = 0  # guard; forward pipes have no cycles
            base = 0 if isinstance(eq, Feed) else 1
            layer[eq] = max([base] + [depth(p) + 1 for p in preds[eq]])
        return layer[eq]

    for eq in units:
        depth(eq)
    last = max([layer[eq] for eq in units if not isinstance(eq, (Feed, Outlet))], default=0) + 1
    for eq in units:
        if isinstance(eq, Outlet):
            layer[eq] = last
    return layer


def _spread(items) -> dict:
    """items: [(node, desired_y)] in top-to-bottom order. Positions as close to the desired
    heights as possible without overlap: overlapping runs merge into blocks centered on their
    members' wishes (pool adjacent violators)."""
    offs = [0.0]  # each item's offset from the first item when packed tight
    for i in range(1, len(items)):
        prev, cur = items[i - 1][0], items[i][0]
        offs.append(offs[-1] + _extent(prev)[1] + _extent(cur)[0] + _gap(prev, cur))
    blocks = []  # [first index, last index, y of first item]
    for i in range(len(items)):
        blocks.append([i, i, items[i][1]])
        while len(blocks) > 1:
            a, b = blocks[-2], blocks[-1]
            a_last_y = a[2] + offs[a[1]] - offs[a[0]]
            if b[2] >= a_last_y + offs[b[0]] - offs[a[1]] - 1e-9:
                break
            first, last = a[0], b[1]
            y = sum(items[k][1] - (offs[k] - offs[first]) for k in range(first, last + 1)) / (last - first + 1)
            blocks[-2:] = [[first, last, y]]
    out = {}
    for first, last, y in blocks:
        for k in range(first, last + 1):
            out[items[k][0]] = y + offs[k] - offs[first]
    return out


def tidy(net: Network, origin: tuple[int, int] = (80, 360)) -> dict[Equipment, tuple[int, int]]:
    """New centers for every placed unit (FEED, PRODUCT and WASTE included), with FEED's center
    at `origin`. Does not move anything; the caller applies the result (so it can record an
    undo point first)."""
    piped = {p.out.equipment for p in net.pipes} | {p.into.equipment for p in net.pipes}
    loose = [eq for eq in net.equipment if eq not in piped and not eq.fixed]
    units = [eq for eq in net.equipment if eq in piped or eq.fixed]
    if not units:
        return {}

    back = back_edges(net)
    forward = [p for p in net.pipes if p not in back]
    layer = _layers(units, forward)
    n_cols = max(layer.values()) + 1
    columns: list[list] = [[] for _ in range(n_cols)]
    for eq in units:
        columns[layer[eq]].append(eq)

    # Links between neighbouring columns; a pipe that skips columns is chained through lanes.
    ins = {eq: [] for eq in units}  # node -> [(upstream node, its out dy, my in dy)]
    outs = {eq: [] for eq in units}
    for pipe in forward:
        a, b = pipe.out.equipment, pipe.into.equipment
        chain = [a]
        for k in range(layer[a] + 1, layer[b]):
            lane = _Lane(pipe, k)
            columns[k].append(lane)
            ins[lane], outs[lane] = [], []
            chain.append(lane)
        chain.append(b)
        for u, v in zip(chain, chain[1:]):
            du = _port_dy(pipe.out) if u is a else 0
            dv = _port_dy(pipe.into) if v is b else 0
            ins[v].append((u, du, dv))
            outs[u].append((v, du, dv))

    # Column x: widths plus room for the vertical legs of the pipes leaving each column.
    widths = [max((size_of(n)[0] for n in col if not isinstance(n, _Lane)), default=20) for col in columns]
    xs = [float(origin[0])]
    for i in range(1, n_cols):
        leaving = sum(len(outs[n]) for n in columns[i - 1])
        gap = min(MAX_COL_GAP, COL_GAP + PIPE_ROOM * leaving)
        x = xs[-1] + widths[i - 1] / 2 + gap + widths[i] / 2
        xs.append(round(x / GRID) * GRID)

    y: dict = {n: float(origin[1]) for n in columns[0]}

    def from_ins(n):
        wants = [y[u] + du - dv for u, du, dv in ins[n] if u in y]
        return sum(wants) / len(wants) if wants else None

    def from_outs(n):
        wants = [y[v] + dv - du for v, du, dv in outs[n] if v in y]
        return sum(wants) / len(wants) if wants else None

    def place(i, wants):
        """Units with a wish go where they want; the rest (nothing piped in or out yet) are
        stacked under them so they don't pull anything off its line."""
        col = columns[i]
        placed = sorted((n for n in col if wants.get(n) is not None), key=lambda n: (wants[n], col.index(n)))
        y.update(_spread([(n, wants[n]) for n in placed]))
        last = placed[-1] if placed else None
        for n in (n for n in col if wants.get(n) is None):
            if last is None:
                y[n] = float(origin[1])
            else:
                y[n] = y[last] + _extent(last)[1] + _gap(last, n) + _extent(n)[0]
            last = n

    # Left to right: line up with what feeds each unit.
    for i in range(1, n_cols):
        place(i, {n: from_ins(n) for n in columns[i]})
    # Right to left: units nothing feeds follow what they feed.
    for i in range(n_cols - 2, 0, -1):
        place(i, {n: from_ins(n) if ins[n] else from_outs(n) for n in columns[i]})

    out: dict[Equipment, tuple[int, int]] = {}
    for i, col in enumerate(columns):
        for n in col:
            if not isinstance(n, _Lane):
                out[n] = (int(xs[i]), round(y[n]))

    # Park unpiped units in a row above the plant.
    if loose:
        top = min(out[eq][1] - size_of(eq)[1] / 2 - TAG_ROOM for eq in out)
        tallest = max(size_of(eq)[1] for eq in loose)
        row_y = top - PARK_GAP - READOUT_ROOM - tallest / 2
        x = xs[0] - widths[0] / 2
        for eq in loose:
            w = size_of(eq)[0]
            out[eq] = (round((x + w / 2) / GRID) * GRID, round(row_y))
            x += w + PARK_GAP
    return out


def bounds(net: Network):
    """(left, top, right, bottom) around every placed unit with its tag and readouts, or None."""
    rects = []
    for eq in net.equipment:
        if eq.pos is None:
            continue
        w, h = size_of(eq)
        x, y = eq.pos
        rects.append((x - w / 2 - 30, y - h / 2 - TAG_ROOM - 16, x + w / 2 + 70, y + h / 2 + READOUT_ROOM + 30))
    if not rects:
        return None
    return min(r[0] for r in rects), min(r[1] for r in rects), max(r[2] for r in rects), max(r[3] for r in rects)
