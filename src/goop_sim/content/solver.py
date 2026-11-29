"""Level solver: can this equipment beat this contract? Answers it twice.

1. `solve` searches plant designs with the units' own steady-state math (Reactor.react and the
   columns' split fractions) and returns the best `Plan`. It is fast enough to call from the store.
2. `verify` builds that plan as a real `Network` (feed, one pump, splitters, mixers, the chosen
   reactors and columns, PRODUCT and WASTE outlets), tunes its splitters in the parts bin's 5%
   steps, then runs the whole contract through `Network.step` with real holdup and grading and
   reports whether every order was met.

The plant it builds is a canonical one, a lower bound on what a player can do (no recycles, no
tanks, at most MAX_TRAIN columns in series per product):

  * every reaction the contract needs gets one reactor (any owned one for that reaction);
  * the reactor is fed by its sources (the raw feed and/or the purified streams of earlier
    reactions), mixed at a ratio the search picks;
  * its outlet goes through a train of columns, keeping the product's side of each; the other
    sides go to WASTE;
  * the purified stream is split between its PRODUCT outlet (if ordered) and the reactors that
    consume it.

Pumps, splitters, mixers and tanks come from the parts bin and are assumed available. Only
reactors and columns are scarce: those must be in `owned`.

So `verify(...).ok` means "provably beatable with this equipment". The beatability tests run
whole runs through this (see tests/test_beatability.py and tools/beatability.py).
"""

import dataclasses
import math
from dataclasses import dataclass, field
from itertools import combinations

from goop_sim.sim.equipment import Feed, Mixer, Outlet, Pump, Reactor, Separator, Splitter
from goop_sim.sim.network import Network, Port
from goop_sim.sim.stream import Stream

FEED_BUDGET = 0.85  # a plan may use at most this share of the contract's feed (holdup, start-up)
PURITY_MARGIN = 0.02  # the design must clear each order's purity by this much (room for tuning and step size)
SHARE_GRID = [i / 20 for i in range(1, 20)]  # mixing ratios tried for a reactor with two sources
SHARE_SLOP = 0.05  # a design must hold its purity with the mixing ratio this far off in either
#                    direction, so a person with a 5%-step splitter can tune it (no knife edges)
MAX_TRAIN = 3  # columns in series per product
BEAM = 5  # designs kept per reaction (Pareto front) before branching
BRANCH = 3  # designs explored per reaction in the depth-first search
MAX_RELEVANT = 5  # columns considered per reaction (the most useful ones)
MAX_REACTORS = 2  # reactors considered per reaction (highest conversion, least side reaction)
TRACE = 0.002  # contaminant share below which a column isn't worth adding for it
SPLIT_STEP = 0.05  # parts-bin splitter
PUMP_MIN, PUMP_MAX = 20, 200  # parts-bin pump
VERIFY_DT = 2.0  # same substep as the game


# -- design ---------------------------------------------------------------------------


@dataclass(eq=False)
class Train:
    """How one reaction is run: its reactor, what feeds it, and the columns that purify it."""

    reaction: object
    reactor: Reactor
    sources: list  # "feed" or the Reaction whose purified product is used
    share: float  # share of the inlet volume from sources[0] (1.0 with one source)
    columns: tuple
    keep_top: tuple  # per column: True if the product leaves by the top
    comp: Stream  # composition of the purified product stream, per gallon
    robust_purity: float  # worst purity with the mixing ratio SHARE_SLOP off either way
    gain: float  # gallons of purified stream per gallon into the reactor
    cost: float  # gallons of raw feed per gallon of purified stream (upstream included)
    used: frozenset  # columns used by this train and everything upstream of it
    upstream: dict  # reaction -> Train for every train this one depends on

    @property
    def product(self) -> str:
        return next(iter(self.reaction.products))

    @property
    def purity(self) -> float:
        return self.robust_purity

    @property
    def unit_cost(self) -> float:
        """Gallons of raw feed per gallon of the product itself (junk doesn't count)."""
        p = self.comp.fraction(self.product)
        return self.cost / p if p > 1e-9 else math.inf


@dataclass(eq=False)
class Plan:
    trains: dict  # reaction -> Train, for every reaction the contract needs (missing = no reactor)
    orders: list
    purities: list[float]  # steady-state purity at each order's outlet
    feed_needed: float  # gallons of feed to deliver every order
    feed_available: float

    @property
    def purity_unmet(self) -> list:
        """Orders whose purity the design can't reach, strictest first."""
        bad = [o for o, p in zip(self.orders, self.purities) if p < o.purity + PURITY_MARGIN]
        return sorted(bad, key=lambda o: -o.purity)

    @property
    def unmet(self) -> list:
        """Orders the design can't meet, strictest first (all of them if feed runs short)."""
        bad = [o for o, p in zip(self.orders, self.purities) if p < o.purity + PURITY_MARGIN]
        if not bad and self.feed_needed > self.feed_available:
            bad = list(self.orders)
        return sorted(bad, key=lambda o: -o.purity)

    @property
    def ok(self) -> bool:
        return not self.unmet

    def contaminants(self, species: str) -> dict[str, float]:
        """What is left in `species`'s purified stream besides it, by share."""
        train = next((t for t in self.trains.values() if t.product == species), None)
        if train is None:
            return {}
        return {k: train.comp.fraction(k) for k in train.comp if k != species and train.comp.get(k, 0) > 0}


def reaction_making(chem, species):
    """The chain reaction that makes `species` (None for feed species)."""
    return next((r for r in chem.chain if species in r.products), None)


def needed_reactions(chem, species_list) -> list:
    """Every reaction needed to make `species_list`, upstream first."""
    need = set()

    def add(species):
        r = reaction_making(chem, species)
        if r is None or r in need:
            return
        need.add(r)
        for s in r.reactants:
            add(s)

    for s in species_list:
        add(s)
    return [r for r in chem.chain if r in need]


def sources_of(chem, reaction) -> list:
    out = []
    if any(s in chem.feed for s in reaction.reactants):
        out.append("feed")
    for s in reaction.reactants:
        if s not in chem.feed:
            r = reaction_making(chem, s)
            if r is not None and r not in out:
                out.append(r)
    return out


def _normal(stream: Stream) -> Stream:
    total = stream.total()
    return Stream({k: v / total for k, v in stream.items() if v > 1e-12}) if total > 0 else Stream()


_STEADY_CACHE: dict = {}


def _steady_out(reactor: Reactor, inlet: Stream) -> Stream:
    """Reactor.steady_out, cached by the reactor's settings and the exact inlet: the store asks
    the solver the same question many times with one unit changed."""
    key = (
        id(reactor.reaction), reactor.conversion, reactor.rated_gpm, bool(reactor.volume_gal),
        id(reactor.side), reactor.side_conversion,
        tuple((k, round(v, 12)) for k, v in inlet.items()),
    )
    out = _STEADY_CACHE.get(key)
    if out is None:
        if len(_STEADY_CACHE) > 200_000:
            _STEADY_CACHE.clear()
        out = _STEADY_CACHE[key] = reactor.steady_out(inlet)
    return out


def _kept(col: Separator, keep_top: bool, k: str) -> float:
    f = col.top.get(k, 0.5)
    return f if keep_top else 1 - f


def _trains_for(reaction, reactors, srcs, src_comp, src_cost, src_used, columns, chem, upstream) -> list[Train]:
    """Every design for one reaction given its sources' streams (before pruning to a beam)."""
    shares = [round(x, 6) for x in SHARE_GRID] if len(srcs) == 2 else [1.0]
    product = next(iter(reaction.products))
    out = []
    taken = frozenset().union(*src_used) if src_used else frozenset()
    free = [c for c in columns if c not in taken and product in c.top]
    memo: dict = {}

    def outflow(reactor, share):
        key = (id(reactor), round(share, 6))
        if key in memo:
            return memo[key]
        parts = [share, 1 - share] if len(srcs) == 2 else [1.0]
        inlet = Stream()
        cost_in = 0.0
        for w, comp, cost in zip(parts, src_comp, src_cost):
            inlet.add(comp.scaled(w))
            cost_in += w * cost
        memo[key] = _steady_out(reactor, inlet), cost_in  # the stirred tank's steady outflow, not react()
        return memo[key]

    def purity_after(stream: Stream, factors: dict) -> tuple[float, float]:
        """(purity, gallons left) of `stream` after columns with per-species keep `factors`."""
        total = sum(v * factors.get(k, 1.0) for k, v in stream.items())
        if total <= 1e-12:
            return 0.0, 0.0
        return stream.get(product, 0.0) * factors.get(product, 1.0) / total, total

    for reactor in reactors:
        outs = {share: outflow(reactor, share) for share in shares}
        # Columns worth trying: they keep the product and reject something present at some
        # mixing ratio (each contaminant at its worst share across the ratios tried).
        worst: dict = {}
        for mixed, _c in outs.values():
            vol = mixed.total()
            if vol <= 0:
                continue
            for k, v in mixed.items():
                if k != product:
                    worst[k] = max(worst.get(k, 0.0), v / vol)
        dirt = [k for k, f in worst.items() if f > TRACE]
        scored = []
        for col in free:
            up = col.top[product] >= 0.5
            ks = _kept(col, up, product)
            gain = sum(worst[k] * (1 - _kept(col, up, k) / max(ks, 1e-9)) for k in dirt)
            if gain > 0:
                scored.append((gain, col, up))
        scored.sort(key=lambda t: -t[0])
        scored = scored[:MAX_RELEVANT]
        species = set(chem.all_species)
        combos = []  # (columns, keep_top, per-species keep factors)
        for n in range(0, min(MAX_TRAIN, len(scored)) + 1):
            for combo in combinations(scored, n):
                factors = {k: math.prod(_kept(col, up, k) for _g, col, up in combo) for k in species}
                combos.append((tuple(c for _g, c, _u in combo), tuple(u for _g, _c, u in combo), factors))
        for share in shares:
            mixed, cost_in = outs[share]
            if mixed.total() <= 0 or mixed.get(product, 0.0) <= 1e-9:
                continue
            # the same design with the mixing ratio a splitter step off either way
            off = [outs[round(sh, 6)][0] for sh in (share - SHARE_SLOP, share + SHARE_SLOP) if round(sh, 6) in outs] if len(srcs) == 2 else []
            if len(srcs) == 2 and (share - SHARE_SLOP <= 0 or share + SHARE_SLOP >= 1):
                off.append(outflow(reactor, min(0.999, max(0.001, share + (SHARE_SLOP if share + SHARE_SLOP >= 1 else -SHARE_SLOP))))[0])
            for cols, ups, factors in combos:
                purity, total = purity_after(mixed, factors)
                if total <= 1e-12:
                    continue
                robust = min([purity] + [purity_after(m, factors)[0] for m in off])
                comp = Stream({k: v * factors.get(k, 1.0) / total for k, v in mixed.items()})
                out.append(Train(reaction, reactor, list(srcs), share, cols, ups, comp, robust, total, cost_in / total, taken | set(cols), upstream))
    return out


def _beam(trains: list[Train], width: int = BEAM) -> list[Train]:
    """Keep the Pareto front on (purity up, feed per gallon of product down), thinned to `width`
    evenly by purity."""
    trains = sorted(trains, key=lambda t: (-t.purity, t.unit_cost))
    front, best_cost = [], math.inf
    for t in trains:
        if t.unit_cost < best_cost - 1e-9:
            front.append(t)
            best_cost = t.unit_cost
    if len(front) <= width:
        return front
    step = (len(front) - 1) / (width - 1)
    return [front[round(i * step)] for i in range(width)]


def solve(owned, chem, contract, feed_budget: float = FEED_BUDGET, first: bool = False) -> Plan:
    """The best canonical design for `contract` using the reactors and columns in `owned`.

    Depth-first over the reactions the contract needs, upstream first: each reaction's designs
    are worked out for the upstream designs already chosen (so every consumer of a product uses
    the same stream) and with the columns still free; the BRANCH most promising are explored.
    Best = fewest unmet orders, then closest to spec, then least feed. With `first`, stop at the
    first design that reaches every purity (enough to answer "can this be done?")."""
    orders = list(contract.orders)
    feed_comp = _normal(Stream(contract.feed))
    feed_total = Stream(contract.feed).total()
    needed = needed_reactions(chem, [o.species for o in orders])
    owned = sorted(owned, key=lambda eq: eq.name)  # the same units in any order give the same plan
    reactors = {
        r: sorted((eq for eq in owned if isinstance(eq, Reactor) and eq.reaction is r),
                  key=lambda eq: (-eq.conversion, eq.side_conversion if eq.side else 0.0))[:MAX_REACTORS]
        for r in needed
    }
    columns = [eq for eq in owned if isinstance(eq, Separator)]
    ordered = {o.species: o for o in orders}
    available = feed_total * feed_budget
    best: list = [None, None]  # (key, plan)
    seen: dict = {}  # (reaction, upstream trains, columns in use) -> candidates

    def candidates(r, chosen: dict) -> list[Train]:
        srcs = sources_of(chem, r)
        if not reactors[r] or any(s != "feed" and s not in chosen for s in srcs):
            return []
        key = (r, tuple(id(chosen[s]) for s in srcs if s != "feed"), frozenset(c for t in chosen.values() for c in t.columns))
        if key not in seen:
            seen[key] = _candidates(r, srcs, chosen)
        return seen[key]

    def _candidates(r, srcs, chosen: dict) -> list[Train]:
        src_comp, src_cost, src_used, upstream = [], [], [], {}
        for s in srcs:
            if s == "feed":
                src_comp.append(feed_comp)
                src_cost.append(1.0)
            else:
                t = chosen[s]
                src_comp.append(t.comp)
                src_cost.append(t.cost)
                upstream.update(t.upstream)
                upstream[s] = t
        used = frozenset(c for t in chosen.values() for c in t.columns)
        cands = _trains_for(r, reactors[r], srcs, src_comp, src_cost, [used], columns, chem, upstream)
        order = ordered.get(next(iter(r.products)))
        if order is None:
            return _with_frugal(_beam(cands, BRANCH), cands)
        # An ordered product: only designs that meet its spec go on (its stream feeds both its
        # outlet and its consumers), the cheapest first, then the purest. If none does, the
        # purest tries, so the plan can say how close it gets.
        good = [t for t in cands if t.purity >= order.purity + PURITY_MARGIN]
        if not good:
            return _beam(cands, 2)
        cheap = sorted(good, key=lambda t: t.unit_cost)[:BRANCH]
        return _with_frugal(cheap + [t for t in _beam(good, BRANCH) if t not in cheap][: max(0, BRANCH - len(cheap) + 1)], good)

    def _with_frugal(options: list[Train], pool: list[Train]) -> list[Train]:
        """Add the purest design for each number of columns, so a design that leaves columns
        free for the reactions downstream is always explored (the purest ones grab them all)."""
        by_n: dict = {}
        for t in pool:
            n = len(t.columns)
            if n not in by_n or (t.purity, -t.unit_cost) > (by_n[n].purity, -by_n[n].unit_cost):
                by_n[n] = t
        extra = [by_n[n] for n in sorted(by_n) if by_n[n] not in options]
        return options + extra

    def visit(i: int, chosen: dict) -> bool:
        """Returns True to stop the whole search."""
        if i == len(needed):
            plan = _plan(dict(chosen), orders, available)
            key = (-len(plan.purity_unmet), -len(plan.unmet),
                   sum(min(0.0, p - o.purity - PURITY_MARGIN) for o, p in zip(orders, plan.purities)), -plan.feed_needed)
            if best[0] is None or key > best[0]:
                best[0], best[1] = key, plan
            return first and not plan.purity_unmet
        r = needed[i]
        options = candidates(r, chosen)
        if not options:
            return visit(i + 1, chosen)  # no reactor (or no upstream): the plan reports it unmet
        for t in options:
            chosen[r] = t
            if visit(i + 1, chosen):
                return True
            del chosen[r]
        return False

    visit(0, {})
    return best[1] if best[1] is not None else _plan({}, orders, available)


def _plan(trains, orders, feed_available) -> Plan:
    by_product = {t.product: t for t in trains.values()}
    purities, need = [], 0.0
    for o in orders:
        t = by_product.get(o.species)
        p = t.purity if t else 0.0
        purities.append(p)
        need += o.quantity_gal / p * t.cost if t and p > 0 else math.inf
    # each reactor ends the contract full: that liquid (in feed gallons) never reaches an outlet
    need += sum(t.reactor.volume_gal * t.cost * t.gain for t in trains.values())
    return Plan(trains, orders, purities, need, feed_available)


def first_unmet(owned, chem, contract):
    """The strictest order whose purity the equipment can't reach (by `solve`), or None."""
    unmet = solve(owned, chem, contract, first=True).purity_unmet
    return unmet[0] if unmet else None


# -- build and run --------------------------------------------------------------------


@dataclass
class Result:
    ok: bool
    plan: Plan
    delivered: list[float]  # gallons accepted per order
    purities: list[float]  # average accepted purity per order
    offspec_gal: float
    spilled_gal: float
    note: str = ""
    feed_needed: float = math.inf  # by the built plant's steady state (see feed_required)


@dataclass(eq=False)
class Built:
    net: Network
    feed: Feed
    pump: Pump
    outlets: list[Outlet]
    splitters: list[Splitter] = field(default_factory=list)


def _flows(plan: Plan, contract) -> tuple[dict, dict]:
    """Steady flows (per gallon of feed) into each reactor and to each outlet, using all the
    feed: every order gets the same headroom."""
    trains = plan.trains
    order_of = list(trains)  # upstream first
    demand_out = {}
    for o, p in zip(plan.orders, plan.purities):
        demand_out[o.species] = o.quantity_gal / max(p, 1e-6)
    t_in = {}
    for r in reversed(order_of):
        t = trains[r]
        d = demand_out.get(t.product, 0.0)
        for c in order_of:
            tc = trains[c]
            if r in tc.sources and c in t_in:
                d += t_in[c] * _share_of(tc, r)
        t_in[r] = d / t.gain
    feed = sum(t_in[r] * _share_of(trains[r], "feed") for r in order_of)
    scale = 1.0 / feed if feed > 0 else 0.0
    return {r: v * scale for r, v in t_in.items()}, {s: v * scale for s, v in demand_out.items()}


def _share_of(train: Train, source) -> float:
    if source not in train.sources:
        return 0.0
    if len(train.sources) == 1:
        return 1.0
    return train.share if train.sources[0] == source else 1 - train.share


def build(plan: Plan, chem, contract, gpm: float | None = None) -> Built:
    """The plan as a real Network, with fresh copies of the chosen units (owned ones untouched)."""
    net = Network()
    feed = Feed("FEED")
    feed.stock = Stream(contract.feed)
    waste = Outlet("WASTE", n_in=2)
    outlets = [Outlet(f"PRODUCT {i + 1}", spec=o.spec) for i, o in enumerate(plan.orders)]
    for eq in [feed, waste, *outlets]:
        net.add(eq)
    t_in, out_flow = _flows(plan, contract)

    copies = {}

    def copy(eq):
        if eq not in copies:
            fresh = dataclasses.replace(eq, pos=None, upgrades=list(eq.upgrades))
            fresh.reset()
            copies[eq] = fresh
            net.add(fresh)
        return copies[eq]

    rated = [t.reactor.rated_gpm for t in plan.trains.values()] + [c.rated_gpm for t in plan.trains.values() for c in t.columns]
    if gpm is None:
        # every unit's load is at most the feed rate (no recycles), so stay under the smallest rating
        gpm = max(PUMP_MIN, min([PUMP_MAX] + [0.9 * r for r in rated]))
    pump = Pump("P0", min_gpm=PUMP_MIN, max_gpm=PUMP_MAX, setpoint_gpm=gpm)
    net.add(pump)
    net.connect(Port(feed, "out"), Port(pump, "in"))
    built = Built(net, feed, pump, outlets)

    waste_in: list[Port] = []  # out ports to be collected into WASTE
    inlet_ports: dict = {}  # (reaction, source) -> in port
    product_port: dict = {}  # reaction -> out port carrying its purified stream
    for r, t in plan.trains.items():
        reactor = copy(t.reactor)
        if len(t.sources) == 2:
            mx = Mixer(f"MX-{t.product}")
            net.add(mx)
            net.connect(Port(mx, "out"), Port(reactor, "in"))
            inlet_ports[(r, t.sources[0])] = Port(mx, "in", 0)
            inlet_ports[(r, t.sources[1])] = Port(mx, "in", 1)
        else:
            inlet_ports[(r, t.sources[0])] = Port(reactor, "in")
        port = Port(reactor, "out")
        for col, up in zip(t.columns, t.keep_top):
            c = copy(col)
            net.connect(port, Port(c, "in"))
            port = Port(c, "out", 0 if up else 1)
            waste_in.append(Port(c, "out", 1 if up else 0))
        product_port[r] = port

    def route(src: Port, dests: list[tuple[Port, float]]):
        dests = [d for d in dests if d[1] > 1e-12]
        if not dests:
            waste_in.append(src)
            return
        if len(dests) == 1:
            net.connect(src, dests[0][0])
            return
        total = sum(f for _p, f in dests)
        small, rest = fine_split(src, dests[0][1] / total)
        net.connect(small, dests[0][0])
        route(rest, dests[1:])

    def fine_split(src: Port, f: float) -> tuple[Port, Port]:
        """Two 5% splitters and a mixer: splitter a sends a share to splitter b, which sends b of
        that on; everything else is mixed back together. The fine branch gets a*b of the flow
        (steps down to 0.25%), the other the rest. Returns (port carrying f, port carrying 1-f);
        the fine branch is whichever of the two is smaller."""
        flip = f > 0.5
        target = 1 - f if flip else f
        steps = [i * SPLIT_STEP for i in range(int(round(1 / SPLIT_STEP)) + 1)]
        a, b = min(((x, y) for x in steps for y in steps), key=lambda p: (abs(p[0] * p[1] - target), -p[0]))
        n = len(built.splitters)
        sa, sb, mx = Splitter(f"SP{n + 1}"), Splitter(f"SP{n + 2}"), Mixer(f"MXS{n + 1}")
        sa.set_ratio(a)
        sb.set_ratio(b)
        for eq in (sa, sb, mx):
            net.add(eq)
        built.splitters += [sa, sb]
        net.connect(src, Port(sa, "in"))
        net.connect(Port(sa, "out", 0), Port(sb, "in"))
        net.connect(Port(sa, "out", 1), Port(mx, "in", 0))
        net.connect(Port(sb, "out", 1), Port(mx, "in", 1))
        fine, other = Port(sb, "out", 0), Port(mx, "out")
        return (other, fine) if flip else (fine, other)

    # feed to every reactor that draws on it
    route(Port(pump, "out"), [(inlet_ports[(r, "feed")], t_in[r] * _share_of(t, "feed")) for r, t in plan.trains.items() if "feed" in t.sources])
    # each purified stream to its outlet and its consumers
    for r, t in plan.trains.items():
        dests = []
        for i, o in enumerate(plan.orders):
            if o.species == t.product:
                dests.append((Port(outlets[i], "in"), out_flow.get(o.species, 0.0)))
        for c, tc in plan.trains.items():
            if r in tc.sources:
                dests.append((inlet_ports[(c, r)], t_in[c] * _share_of(tc, r)))
        route(product_port[r], dests)
    # collect rejects into WASTE through a chain of mixers
    port = None
    for p in waste_in:
        if port is None:
            port = p
            continue
        mx = Mixer(f"MXW{len(net.equipment)}")
        net.add(mx)
        net.connect(port, Port(mx, "in", 0))
        net.connect(p, Port(mx, "in", 1))
        port = Port(mx, "out")
    if port is not None:
        net.connect(port, Port(waste, "in"))
    return built


def _steady(built: Built) -> tuple[list[Stream], dict]:
    """One instant step with every reactor at its settled state (Reactor.steady_out): the
    plant's steady-state outlet streams (per minute) and each reactor's load."""
    reactors = [eq for eq in built.net.equipment if isinstance(eq, Reactor)]
    for eq in reactors:  # each reactor passes its settled outflow straight through
        eq.run = lambda inflow, gpm, dt, eq=eq: eq.steady_out(inflow, gpm)
    stock = built.feed.stock
    built.feed.stock = Stream({k: v * 1e6 for k, v in _normal(stock).items()})
    built.net.step(60.0)
    flows = [o.inflow.copy() for o in built.outlets]
    loads = {eq: eq.load_gpm for eq in built.net.equipment if isinstance(eq, Reactor)}
    for eq in reactors:
        del eq.run
        eq.reset()
    for o in built.outlets:
        o.reset()
    built.feed.stock = stock
    built.net.clear_spills()
    return flows, loads


START_UP_ALLOWANCE = 0.95  # share of the run left after start-up (off-spec first streams)
SETTLE = 2.0  # residence times a reactor takes to fill and settle before its outflow is usable


def _delays(net: Network, loads: dict) -> dict:
    """Minutes before each unit's outflow is on spec: every reactor on the way has to fill to
    overflow and then settle (SETTLE residence times in all)."""
    preds: dict = {}
    for pipe in net.pipes:
        preds.setdefault(pipe.into.equipment, []).append(pipe.out.equipment)
    memo: dict = {}

    def delay(eq):
        if eq in memo:
            return memo[eq]
        memo[eq] = 0.0  # guard (no recycles in a built plan)
        d = max((delay(p) for p in preds.get(eq, [])), default=0.0)
        if isinstance(eq, Reactor) and eq.volume_gal:
            gpm = loads.get(eq, 0.0)
            d += SETTLE * eq.volume_gal / gpm if gpm > 1e-9 else math.inf
        memo[eq] = d
        return d

    return {eq: delay(eq) for eq in net.equipment}


def _assess(built: Built, plan: Plan, contract) -> tuple[float, float]:
    """(purity margin, feed required) at steady state.

    The purity margin is the worst order's purity minus its spec. The feed required is how many
    gallons the pump must draw for every order to be delivered: each outlet first waits for the
    reactors upstream of it to fill and settle, then fills its order at its steady rate."""
    flows, loads = _steady(built)
    delays = _delays(built.net, loads)
    gpm = built.pump.setpoint_gpm
    margin, minutes = math.inf, 0.0
    for o, s, out in zip(plan.orders, flows, built.outlets):
        rate = s.get(o.species, 0.0)  # the steady step is one minute long
        if s.total() <= 0 or rate <= 1e-9:
            return -1.0, math.inf
        margin = min(margin, s.fraction(o.species) - o.purity)
        minutes = max(minutes, delays[out] + o.quantity_gal / rate)
    return margin, gpm * minutes / START_UP_ALLOWANCE


def tune(built: Built, plan: Plan, contract, rounds: int = 4) -> tuple[float, float]:
    """Set the splitters, one at a time, to whichever of their steps is best: first every order
    on spec (by PURITY_MARGIN), then the least feed needed. Repeats while it improves. Returns
    (purity margin, feed required)."""

    def key(a):
        return (min(a[0], PURITY_MARGIN), -a[1])

    best = _assess(built, plan, contract)
    settings = [round(i * SPLIT_STEP, 4) for i in range(int(round(1 / SPLIT_STEP)) + 1)]
    for round_ in range(rounds):
        improved = False
        for sp in built.splitters:
            keep = sp.ratio
            # first round: every setting; after that, the neighbourhood of the current one
            near = settings if round_ == 0 else [r for r in settings if abs(r - keep) <= 2 * SPLIT_STEP + 1e-9]
            for ratio in near:
                if ratio == keep:
                    continue
                sp.ratio = ratio
                a = _assess(built, plan, contract)
                if key(a) > key(best) and (a[1] < best[1] * 0.999 or a[0] > best[0] + 1e-6):
                    best, keep, improved = a, ratio, True
            sp.ratio = keep
        if not improved:
            break
    return best


def prepare(owned, chem, contract, plan: Plan | None = None):
    """Solve, build and tune. Returns (plan, built plant or None, feed required in gallons;
    inf when no design reaches every purity)."""
    plan = plan or solve(owned, chem, contract)
    if plan.purity_unmet:
        return plan, None, math.inf
    built = build(plan, chem, contract)
    margin, feed = tune(built, plan, contract)
    return plan, built, (feed if margin >= 0 else math.inf)


def feed_required(owned, chem, contract) -> float:
    """Steady-state estimate of the gallons of feed the solver's built plant needs to deliver
    every order (inf if it can't reach every purity)."""
    return prepare(owned, chem, contract)[2]


MEASURE_DT = 20.0  # seconds per step when measuring feed (reactor kinetics are exact per step)
SETTLED_MINUTES = 20.0  # delivery rates are compared over two such windows
SETTLED_TOLERANCE = 0.10  # settled: no order's rate rose more than this between the windows ...
SETTLED_DIP = 0.005  # ... and none fell more than this


def measure_feed(owned, chem, contract, cap_gal: float, dt: float = MEASURE_DT, cancel=None) -> float:
    """Gallons of feed the solver's built plant actually draws before every order is met, run in
    the real Network with up to `cap_gal` of feed (contract composition). inf if it can't.
    Once delivery has settled, the rest is extrapolated instead of simulated. `cancel` (a
    threading.Event) stops early, returning inf."""
    plan, built, estimate = prepare(owned, chem, contract)
    if built is None or estimate == math.inf:
        return math.inf
    stock = _normal(Stream(contract.feed))
    built.feed.stock = stock.scaled(cap_gal)
    gpm = built.pump.setpoint_gpm
    per_step = gpm * dt / 60
    window = max(10, int(SETTLED_MINUTES * 60 / dt))
    history: list[list[float]] = []  # accepted gallons per order, step by step
    for i in range(int(cap_gal / per_step) + 2):
        if cancel is not None and i % 50 == 0 and cancel.is_set():
            return math.inf
        built.net.step(dt)
        got = [o.delivered(out) for o, out in zip(plan.orders, built.outlets)]
        if all(g >= o.quantity_gal - 1e-6 for g, o in zip(got, plan.orders)):
            return cap_gal - built.feed.stock.total()
        history.append(got)
        if len(history) > 2 * window:
            # Settled? Each order's delivery rate over the last window is close to the one before
            # it: from here on delivery is (nearly) linear, so the rest of the run is worked out.
            now, mid, old = history[-1], history[-1 - window], history[-1 - 2 * window]
            rates = [(a - b) / window for a, b in zip(now, mid)]
            before = [(b - c) / window for b, c in zip(mid, old)]
            # (Only once every unfinished order is receiving product: zero during start-up is
            # not "settled".)
            flowing = all(r > 1e-9 or g >= o.quantity_gal for r, g, o in zip(rates, now, plan.orders))
            # A rate still creeping up is fine to extrapolate (it overestimates the feed needed);
            # a falling one is not.
            if flowing and all(p * (1 - SETTLED_DIP) <= r <= p * (1 + SETTLED_TOLERANCE) for r, p in zip(rates, before)):
                steps = max((o.quantity_gal - g) / r for r, g, o in zip(rates, now, plan.orders) if g < o.quantity_gal)
                need = cap_gal - built.feed.stock.total() + steps * per_step
                return need if need <= cap_gal else math.inf
            history.pop(0)
    return math.inf


def run(built: Built, contract, dt: float = VERIFY_DT, orders=None) -> None:
    """Run the contract's whole feed through the plant, then let it drain. With `orders`, stop
    as soon as every one of them is met (as the game does)."""
    net = built.net
    steps = int(Stream(contract.feed).total() / built.pump.setpoint_gpm * 60 / dt) + 2
    for i in range(steps):
        net.step(dt)
        if orders and i % 10 == 0 and all(o.met(out) for o, out in zip(orders, built.outlets)):
            return
    for _ in range(int(600 / dt)):  # drain what is left in the pipes and vessels' overflow
        net.step(dt)
        if net.moved_gal <= 1e-9 and all(o.inflow.total() <= 1e-9 for o in built.outlets):
            break


def verify(owned, chem, contract, dt: float = VERIFY_DT, plan: Plan | None = None) -> Result:
    """Solve, build, tune and run: is the contract really met with this equipment?"""
    plan, built, need = prepare(owned, chem, contract, plan)
    n = len(plan.orders)
    if built is None:
        return Result(False, plan, [0.0] * n, [0.0] * n, 0.0, 0.0, "no design meets " + ", ".join(o.summary for o in plan.purity_unmet))
    run(built, contract, dt, plan.orders)
    delivered = [o.delivered(out) for o, out in zip(plan.orders, built.outlets)]
    ok = all(o.met(out) for o, out in zip(plan.orders, built.outlets))
    note = ""
    if not ok:
        note = "built plant fell short: " + ", ".join(
            f"{o.species} {d:,.0f}/{o.quantity_gal:,.0f} gal" for o, d in zip(plan.orders, delivered) if d < o.quantity_gal - 1e-6
        )
        note += f" (feed {Stream(contract.feed).total():,.0f}, solver said it needs {need:,.0f})"
    return Result(
        ok, plan, delivered, [out.accepted_purity for out in built.outlets],
        sum(out.rejected_gal for out in built.outlets), built.net.spilled_gal, note, need,
    )
