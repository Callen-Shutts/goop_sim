"""Level solver: can this equipment beat this contract? Answers it twice.

1. `solve` searches plant designs with the units' own steady-state math (Reactor.react and the
   columns' split fractions) and returns the best `Plan`. It is fast enough to call from the store.
2. `verify` builds that plan as a real `Network` (a pump per raw feed, splitters, mixers, the chosen
   reactors and columns, PRODUCT and WASTE outlets), tunes its splitters in the parts bin's 5%
   steps, then runs the whole contract through `Network.step` with real holdup and grading and
   reports whether every order was met.

The plant it builds is a canonical one, a lower bound on what a player can do (no recycles, no
tanks, at most MAX_TRAIN columns in series per product):

  * every reaction the contract needs gets one reactor (any owned one for that reaction);
  * the reactor is fed by its sources (raw feeds, each from its own inlet, and/or the purified
    streams of earlier reactions), mixed at a ratio the search picks;
  * its outlet goes through a train of columns, keeping the product's side of each; the other
    sides go to WASTE;
  * the purified stream is split between its PRODUCT outlet (if ordered) and the reactors that
    consume it.

Pumps, splitters, mixers and tanks come from the parts bin and are assumed available. Only
reactors and columns are scarce: those must be in `owned`. A bought intermediate (Contract.bought)
is never used: every contract must be beatable without paying for one.

So `verify(...).ok` means "provably beatable with this equipment". The beatability tests run
whole runs through this (see tests/test_beatability.py and tools/beatability.py).
"""

import dataclasses
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cached_property, partial
from typing import NamedTuple

from goop_sim.content.purify import Purifier, Step
from goop_sim.sim.equipment import (
    REFLUX_DEFAULT,
    REFLUX_MAX,
    Crystalliser,
    Feed,
    Mixer,
    Outlet,
    Pump,
    Reactor,
    Separator,
    Splitter,
)
from goop_sim.sim.network import Network, Port
from goop_sim.sim.stream import Stream

FEED_BUDGET = 0.85  # a plan may use at most this share of each raw feed (holdup, start-up)
PURITY_MARGIN = 0.02  # the design must clear each order's purity by this much (room for tuning and step size)
SHARE_GRID = [i / 20 for i in range(1, 20)]  # mixing ratios tried for a reactor with two sources
SHARE_SLOP = 0.05  # a design must hold its purity with the mixing ratio this far off in either
#                    direction, so a person with a 5%-step splitter can tune it (no knife edges)
MAX_TRAIN = 3  # columns in series per product
BEAM = 5  # designs kept per reaction (Pareto front) before branching
BRANCH = 3  # designs explored per reaction in the depth-first search
MAX_RELEVANT = 8  # column settings considered per reaction (the most useful ones)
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
    sources: list  # a raw species (its FEED inlet) or the Reaction whose purified product is used
    share: float  # share of the inlet volume from sources[0] (1.0 with one source)
    columns: tuple
    keep_top: tuple  # per column: True if the product leaves by the top
    configs: tuple  # per column: how to set it (Separator.configure), None if there is nothing to set
    purified: Callable[[], Stream]  # the product's stream after the columns, per gallon in
    cost_in: Stream  # gallons of each raw feed per gallon into the reactor (upstream included)
    nominal: float  # purity at exactly `share`
    robust_purity: float  # worst purity with the mixing ratio SHARE_SLOP off either way
    gain: float  # gallons of purified stream per gallon into the reactor
    used: frozenset  # columns used by this train and everything upstream of it
    upstream: dict  # reaction -> Train for every train this one depends on

    @property
    def product(self) -> str:
        return next(iter(self.reaction.products))

    @property
    def purity(self) -> float:
        return self.robust_purity

    # The search makes thousands of designs and keeps a few, so streams are worked out on demand.
    @cached_property
    def comp(self) -> Stream:
        """Composition of the purified product stream, per gallon."""
        return self.purified().scaled(1 / self.gain)

    @cached_property
    def cost(self) -> Stream:
        """Gallons of each raw feed per gallon of purified stream (upstream included)."""
        return self.cost_in.scaled(1 / self.gain)

    @cached_property
    def unit_cost(self) -> float:
        """Gallons of raw feed (all inlets) per gallon of the product itself (junk doesn't count)."""
        return self.cost_in.total() / self.gain / self.nominal if self.nominal > 1e-9 else math.inf


@dataclass(eq=False)
class Plan:
    trains: dict  # reaction -> Train, for every reaction the contract needs (missing = no reactor)
    orders: list
    purities: list[float]  # steady-state purity at each order's outlet
    feed_needed: Stream  # gallons of each raw feed to deliver every order
    feed_available: Stream

    @property
    def feed_short(self) -> bool:
        return any(v > self.feed_available.get(s, 0.0) for s, v in self.feed_needed.items())

    @property
    def purity_unmet(self) -> list:
        """Orders whose purity the design can't reach, strictest first."""
        bad = [o for o, p in zip(self.orders, self.purities) if p < o.purity + PURITY_MARGIN]
        return sorted(bad, key=lambda o: -o.purity)

    @property
    def unmet(self) -> list:
        """Orders the design can't meet, strictest first (all of them if feed runs short)."""
        bad = [o for o, p in zip(self.orders, self.purities) if p < o.purity + PURITY_MARGIN]
        if not bad and self.feed_short:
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
    """The chain reaction that makes `species` (None for raw materials)."""
    return next((r for r in chem.chain if species == r.product), None)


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
    """What feeds `reaction`'s reactor: a raw species (its own FEED inlet), or the reaction making
    a product (at most two: reactions have at most two reactants)."""
    out = []
    for s in reaction.reactants:
        src = s if s in chem.raws else reaction_making(chem, s)
        if src is not None and src not in out:
            out.append(src)
    return out


def _normal(stream: Stream) -> Stream:
    total = stream.total()
    return Stream({k: v / total for k, v in stream.items() if v > 1e-12}) if total > 0 else Stream()


_STEADY_CACHE: dict = {}


def _steady_out(reactor: Reactor, inlet: Stream) -> Stream:
    """Reactor.steady_out, cached by the reactor's settings and the exact inlet: the store asks
    the solver the same question many times with one unit changed."""
    key = (
        id(reactor.reaction),
        reactor.conversion,
        reactor.rated_gpm,
        bool(reactor.volume_gal),
        id(reactor.side),
        reactor.side_conversion,
        tuple((k, round(v, 12)) for k, v in inlet.items()),
    )
    out = _STEADY_CACHE.get(key)
    if out is None:
        if len(_STEADY_CACHE) > 200_000:
            _STEADY_CACHE.clear()
        out = _STEADY_CACHE[key] = reactor.steady_out(inlet)
    return out


REFLUXES = (REFLUX_DEFAULT, REFLUX_MAX)  # reflux settings the solver tries on a distillation column
MAX_PER_COLUMN = 2  # columns considered per cut, per reaction
MAX_PER_OTHER = 2  # settings considered per decanter or membrane, per reaction
MAX_FINISHERS = 1  # crystallisers considered per reaction


def _useful_steps(free, product: str, worst: dict) -> list[Step]:
    """The separators and settings worth trying: they keep the product and reject something that
    is there. `worst` is each contaminant's biggest share across the mixing ratios tried.

    Each column at each cut (its best reflux there); then, per cut, the best few columns (ties to
    the one with fewer stages, so an easy cut doesn't use up a big column), so designs can combine
    different cuts: one removing the lights, one the heavies. A decanter or membrane keeps its few
    best settings, and is always tried: it may be the only way round a pair columns can't split."""
    dirt = [k for k, f in worst.items() if f > TRACE]
    columns: dict = {}
    others = []
    for unit in free:
        best: dict = {}
        for config, top in unit.settings(REFLUXES):
            step = Step(unit, top[product] >= 0.5, config, top, product)
            ks = step.kept(product)
            # keeping the product counts too
            gain = sum(worst[k] * (1 - step.kept(k) / max(ks, 1e-9)) for k in dirt) * ks
            if gain <= 1e-9:
                continue
            # coarse: a hair's change in feed must not flip the choice
            entry = (round(gain, 4), -unit.stages, step)
            place = config[0] if unit.distills else config
            if place not in best or entry[:2] > best[place][:2]:
                best[place] = entry
        if unit.distills:
            for cut, entry in best.items():
                columns.setdefault(cut, []).append(entry)
        else:
            others += sorted(best.values(), key=lambda e: -e[0])[:MAX_PER_OTHER]
    scored = []
    for entries in columns.values():
        entries.sort(key=lambda e: (-e[0], -e[1]))
        scored += entries[:MAX_PER_COLUMN]
    scored.sort(key=lambda e: (-e[0], -e[1]))
    others.sort(key=lambda e: -e[0])
    scored = scored[: max(MAX_RELEVANT - len(others), MAX_RELEVANT // 2)] + others[: MAX_RELEVANT // 2]
    scored.sort(key=lambda e: (-e[0], -e[1]))
    return [step for _gain, _stages, step in scored]


def _finishers(free, product: str) -> list[Step]:
    """The best crystallisers, used last: they need a stream that is already rich."""
    units = sorted((c for c in free if isinstance(c, Crystalliser)), key=lambda c: -c.crystal_purity)
    return [Step(c, True, None, c.top, product) for c in units[:MAX_FINISHERS]]


class Row(NamedTuple):
    """A design as the search compares it. A store looks at millions and keeps a few hundred, so the
    Train is only made (`train`) for those that are kept."""

    purity: float  # Train.robust_purity
    unit_cost: float  # Train.unit_cost
    n_columns: int
    line: int  # which of the purifier's lines
    nominal: float
    gain: float
    make: Callable  # (line, nominal, robust purity, gain) -> Train

    def train(self) -> Train:
        return self.make(self.line, self.nominal, self.purity, self.gain)


def _rows_for(  # noqa: C901 - complexity debt, see CONTRIBUTING.md
    reaction, reactors, srcs, src_comp, src_cost, src_used, columns, chem, upstream, least=0.0
) -> list[Row]:
    """Every design for one reaction given its sources' streams (before pruning to a beam), except
    those less pure than `least`."""
    shares = [round(x, 6) for x in SHARE_GRID] if len(srcs) == 2 else [1.0]
    product = next(iter(reaction.products))
    out = []
    taken = frozenset().union(*src_used) if src_used else frozenset()
    free = [c for c in columns if c not in taken and product in c.top]
    sorters = [c for c in free if not isinstance(c, Crystalliser)]
    finishers = _finishers(free, product)
    memo: dict = {}

    def outflow(reactor, share):
        key = (id(reactor), round(share, 6))
        if key in memo:
            return memo[key]
        parts = [share, 1 - share] if len(srcs) == 2 else [1.0]
        inlet, cost_in = Stream(), Stream()
        for w, comp, cost in zip(parts, src_comp, src_cost):
            inlet.add(comp.scaled(w))
            cost_in.add(cost.scaled(w))
        memo[key] = _steady_out(reactor, inlet), cost_in  # the stirred tank's steady outflow, not react()
        return memo[key]

    for reactor in reactors:
        outs = {share: outflow(reactor, share) for share in shares}
        worst: dict = {}
        for mixed, _c in outs.values():
            vol = mixed.total()
            if vol <= 0:
                continue
            for k, v in mixed.items():
                if k != product:
                    worst[k] = max(worst.get(k, 0.0), v / vol)
        species = sorted(set(chem.all_species).union(*(mixed for mixed, _c in outs.values())))
        present = {product, *(k for k, f in worst.items() if f > TRACE)}
        steps = _useful_steps(sorters, product, worst)
        purifier = Purifier(steps, finishers, MAX_TRAIN, species, product, chem.props, present)
        lines = [
            (
                units := tuple(s.unit for s in line),
                tuple(s.keep_top for s in line),
                tuple(s.config for s in line),
                taken.union(units),
            )
            for line in purifier.lines
        ]
        sizes = [len(line) for line in purifier.lines]
        after: dict = {}

        def purities(share, reactor=reactor, purifier=purifier, after=after) -> list[tuple[float, float]]:
            """(purity, gallons left) after each line of separators, at this mixing ratio. The
            defaults bind this reactor's values, not whatever the loop holds later."""
            if share not in after:
                after[share] = purifier.results(outflow(reactor, share)[0])
            return after[share]

        for share in shares:
            mixed, cost_in = outs[share]
            if mixed.total() <= 0 or mixed.get(product, 0.0) <= 1e-9:
                continue
            here = robust = purities(share)
            if len(srcs) == 2:  # the worst with the mixing ratio a splitter step off either way
                off = [
                    purities(round(min(0.999, max(0.001, share + d)), 6)) for d in (-SHARE_SLOP, SHARE_SLOP)
                ]
                robust = [min(trio) for trio in zip(here, *off)]

            def make(
                i,
                nominal,
                robust_purity,
                gain,
                reactor=reactor,
                lines=lines,
                purifier=purifier,
                share=share,
                mixed=mixed,
                cost_in=cost_in,
            ) -> Train:
                units, ups, configs, used = lines[i]
                left = partial(purifier.after, i, mixed)
                return Train(
                    reaction,
                    reactor,
                    list(srcs),
                    share,
                    units,
                    ups,
                    configs,
                    left,
                    cost_in,
                    nominal,
                    robust_purity,
                    gain,
                    used,
                    upstream,
                )

            spent = cost_in.total()
            for i, (n, (nominal, total), (worst_purity, _t)) in enumerate(zip(sizes, here, robust)):
                if total > 1e-12 and worst_purity >= least:
                    cost = spent / total / nominal if nominal > 1e-9 else math.inf
                    out.append(Row(worst_purity, cost, n, i, nominal, total, make))
    return out


def _beam(rows: list[Row], width: int = BEAM) -> list[Row]:
    """Keep the Pareto front on (purity up, feed per gallon of product down), thinned to `width`
    evenly by purity."""
    rows = sorted(rows, key=lambda t: (-t.purity, t.unit_cost))
    front, best_cost = [], math.inf
    for t in rows:
        if t.unit_cost < best_cost - 1e-9:
            front.append(t)
            best_cost = t.unit_cost
    if len(front) <= width:
        return front
    step = (len(front) - 1) / (width - 1)
    return [front[round(i * step)] for i in range(width)]


def reaches_all(owned, chem, contract) -> bool:
    """Whether some design reaches every order's purity. Much quicker than a full `solve` when the
    answer is no: a design that already misses one order isn't followed any further."""
    plan = solve(owned, chem, contract, first=True, strict=True)
    return not plan.purity_unmet


def solve(  # noqa: C901 - complexity debt, see CONTRIBUTING.md
    owned, chem, contract, feed_budget: float = FEED_BUDGET, first: bool = False, strict: bool = False
) -> Plan:
    """The best canonical design for `contract` using the reactors and columns in `owned`.

    Depth-first over the reactions the contract needs, upstream first: each reaction's designs
    are worked out for the upstream designs already chosen (so every consumer of a product uses
    the same stream) and with the columns still free; the BRANCH most promising are explored.
    Best = fewest unmet orders, then closest to spec, then least feed. With `first`, stop at the
    first design that reaches every purity (enough to answer "can this be done?"). With `strict`,
    drop every design that misses an order: see reaches_all."""
    orders = list(contract.orders)
    feed_comp = {s: _normal(Stream(st)) for s, st in contract.feeds.items()}
    needed = needed_reactions(chem, [o.species for o in orders])
    owned = sorted(owned, key=lambda eq: eq.name)  # the same units in any order give the same plan
    reactors = {
        r: sorted(
            (eq for eq in owned if isinstance(eq, Reactor) and eq.reaction is r),
            key=lambda eq: (-eq.conversion, eq.side_conversion if eq.side else 0.0),
        )[:MAX_REACTORS]
        for r in needed
    }
    columns = [eq for eq in owned if isinstance(eq, Separator)]
    ordered = {o.species: o for o in orders}
    available = Stream({s: Stream(st).total() * feed_budget for s, st in contract.feeds.items()})
    best: list = [None, None]  # (key, plan)
    seen: dict = {}  # (reaction, upstream trains, columns in use) -> candidates

    def candidates(r, chosen: dict) -> list[Train]:
        srcs = sources_of(chem, r)
        if not reactors[r] or any(
            s not in feed_comp if isinstance(s, str) else s not in chosen for s in srcs
        ):
            return []
        key = (
            r,
            tuple(id(chosen[s]) for s in srcs if not isinstance(s, str)),
            frozenset(c for t in chosen.values() for c in t.columns),
        )
        if key not in seen:
            seen[key] = _candidates(r, srcs, chosen)
        return seen[key]

    def _candidates(r, srcs, chosen: dict) -> list[Train]:
        src_comp, src_cost, upstream = [], [], {}
        for s in srcs:
            if isinstance(s, str):
                src_comp.append(feed_comp[s])
                src_cost.append(Stream({s: 1.0}))
            else:
                t = chosen[s]
                src_comp.append(t.comp)
                src_cost.append(t.cost)
                upstream.update(t.upstream)
                upstream[s] = t
        used = frozenset(c for t in chosen.values() for c in t.columns)
        order = ordered.get(r.product)
        least = order.purity + PURITY_MARGIN if order is not None else 0.0
        rows = _rows_for(
            r,
            reactors[r],
            srcs,
            src_comp,
            src_cost,
            [used],
            columns,
            chem,
            upstream,
            least if strict else 0.0,
        )
        return [row.train() for row in _promising(rows, None if order is None else least)]

    def _promising(cands: list[Row], least: float | None) -> list[Row]:
        if least is None:
            return _with_frugal(_beam(cands, BRANCH), cands)
        # An ordered product: only designs that meet its spec go on (its stream feeds both its
        # outlet and its consumers), the cheapest first, then the purest. If none does, the
        # purest tries, so the plan can say how close it gets.
        good = [t for t in cands if t.purity >= least]
        if not good:
            return _beam(cands, 2)
        cheap = sorted(good, key=lambda t: t.unit_cost)[:BRANCH]
        return _with_frugal(
            cheap + [t for t in _beam(good, BRANCH) if t not in cheap][: max(0, BRANCH - len(cheap) + 1)],
            good,
        )

    def _with_frugal(options: list[Row], pool: list[Row]) -> list[Row]:
        """Add the purest design for each number of columns, so a design that leaves columns
        free for the reactions downstream is always explored (the purest ones grab them all)."""
        by_n: dict = {}
        for t in pool:
            n = t.n_columns
            if n not in by_n or (t.purity, -t.unit_cost) > (by_n[n].purity, -by_n[n].unit_cost):
                by_n[n] = t
        extra = [by_n[n] for n in sorted(by_n) if by_n[n] not in options]
        return options + extra

    def visit(i: int, chosen: dict) -> bool:
        """Returns True to stop the whole search."""
        if i == len(needed):
            plan = _plan(dict(chosen), orders, available)
            key = (
                -len(plan.purity_unmet),
                -len(plan.unmet),
                sum(min(0.0, p - o.purity - PURITY_MARGIN) for o, p in zip(orders, plan.purities)),
                -plan.feed_needed.total(),
            )
            if best[0] is None or key > best[0]:
                best[0], best[1] = key, plan
            return first and not plan.purity_unmet
        r = needed[i]
        options = candidates(r, chosen)
        if not options:
            if strict:
                return False
            return visit(i + 1, chosen)  # no reactor (or no upstream): the plan reports it unmet
        order = ordered.get(r.product)
        for t in options:
            if strict and order is not None and t.purity < order.purity + PURITY_MARGIN:
                continue
            chosen[r] = t
            if visit(i + 1, chosen):
                return True
            del chosen[r]
        return False

    visit(0, {})
    return best[1] if best[1] is not None else _plan({}, orders, available)


def _plan(trains, orders, feed_available: Stream) -> Plan:
    by_product = {t.product: t for t in trains.values()}
    purities, need, missing = [], Stream(), False
    for o in orders:
        t = by_product.get(o.species)
        p = t.purity if t else 0.0
        purities.append(p)
        if t and p > 0:
            need.add(t.cost.scaled(o.quantity_gal / p))
        else:
            missing = True
    # each reactor ends the contract full: that liquid (in feed gallons) never reaches an outlet
    for t in trains.values():
        need.add(t.cost.scaled(t.reactor.volume_gal * t.gain))
    if missing:
        need = Stream(dict.fromkeys(feed_available, math.inf))
    return Plan(trains, orders, purities, need, feed_available)


MIN_PURITY = 0.25  # an order is never capped below this


def cap_purities(contract, owned, chem, rounds: int = 5) -> list:
    """Lower any order's purity that `owned` can't reach in the solver's best design to what it
    can (minus PURITY_MARGIN, rounded down to a whole percent). Separation is now limited by
    physics (close boilers, few stages), so a dealt contract must ask only for what the run can
    possibly make; `owned` should include the store's backstop kit, so the cap is what the
    player could reach by buying the NEEDED offers. Returns the orders that were lowered."""
    lowered = []
    if reaches_all(owned, chem, contract):
        return lowered
    for _ in range(rounds):
        plan = solve(owned, chem, contract)
        changed = False
        for o, p in zip(contract.orders, plan.purities):
            if p < o.purity + PURITY_MARGIN:
                reach = max(MIN_PURITY, math.floor((p - PURITY_MARGIN - 0.005) * 100) / 100)
                if reach < o.purity - 1e-9:
                    o.purity = reach
                    changed = True
                    if o not in lowered:
                        lowered.append(o)
        if not changed:
            break
    return lowered


def first_unmet(owned, chem, contract):
    """The strictest order whose purity the equipment can't reach (by `solve`), or None."""
    if reaches_all(owned, chem, contract):
        return None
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
    feed_needed: Stream | None = None  # by the built plant's steady state (see feed_required)


@dataclass(eq=False)
class Built:
    net: Network
    feeds: dict  # raw species -> its FEED inlet
    pumps: dict  # raw species -> the pump drawing on it (only the feeds the plan uses)
    outlets: list[Outlet]
    splitters: list[Splitter] = field(default_factory=list)

    def drawn(self) -> Stream:
        """Gallons drawn so far from each raw feed."""
        return Stream({s: f.drawn_gal for s, f in self.feeds.items()})


def _flows(plan: Plan) -> tuple[dict, dict, Stream]:
    """Steady flows per gallon of raw feed (all inlets together): into each reactor, to each
    outlet, and drawn from each raw feed. Every order gets the same headroom."""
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
    draw = Stream()
    for r in order_of:
        for s in trains[r].sources:
            if isinstance(s, str):
                draw[s] = draw.get(s, 0.0) + t_in[r] * _share_of(trains[r], s)
    total = draw.total()
    scale = 1.0 / total if total > 0 else 0.0
    return (
        {r: v * scale for r, v in t_in.items()},
        {s: v * scale for s, v in demand_out.items()},
        draw.scaled(scale),
    )


def _share_of(train: Train, source) -> float:
    if source not in train.sources:
        return 0.0
    if len(train.sources) == 1:
        return 1.0
    return train.share if train.sources[0] == source else 1 - train.share


def build(plan: Plan, chem, contract, gpm: float | None = None) -> Built:  # noqa: C901 - complexity debt, see CONTRIBUTING.md
    """The plan as a real Network, with fresh copies of the chosen units (owned ones untouched).
    `gpm` is the total rate drawn from the raw feeds."""
    net = Network()
    feeds = {}
    for s, stock in contract.feeds.items():
        feeds[s] = Feed(f"FEED {s}")
        feeds[s].restock(Stream(stock))
    waste = Outlet("WASTE", n_in=2)
    outlets = [Outlet(f"PRODUCT {i + 1}", spec=o.spec) for i, o in enumerate(plan.orders)]
    for eq in [*feeds.values(), waste, *outlets]:
        net.add(eq)
    t_in, out_flow, draw = _flows(plan)

    copies = {}

    def copy(eq):
        if eq not in copies:
            fresh = dataclasses.replace(eq, pos=None, upgrades=list(eq.upgrades))
            fresh.reset()
            copies[eq] = fresh
            net.add(fresh)
        return copies[eq]

    rated = [t.reactor.rated_gpm for t in plan.trains.values()] + [
        c.capacity_with(cfg) for t in plan.trains.values() for c, cfg in zip(t.columns, t.configs)
    ]
    if gpm is None:
        # every unit's load is at most the total feed rate (no recycles), so stay under the
        # smallest rating; no feed pump over its maximum
        gpm = max(PUMP_MIN, min([PUMP_MAX / max(draw.values(), default=1.0)] + [0.9 * r for r in rated]))
    pumps, want = {}, {}
    for s, share in draw.items():
        if share <= 1e-12:
            continue
        want[s] = gpm * share
        # a feed needing less than the pump's minimum: the pump runs at its minimum and the
        # surplus is split off to WASTE
        pumps[s] = Pump(f"P-{s}", min_gpm=PUMP_MIN, max_gpm=PUMP_MAX, setpoint_gpm=max(PUMP_MIN, want[s]))
        net.add(pumps[s])
        net.connect(Port(feeds[s], "out"), Port(pumps[s], "in"))
    built = Built(net, feeds, pumps, outlets)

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
        for col, up, cfg in zip(t.columns, t.keep_top, t.configs):
            c = copy(col)
            c.configure(cfg)
            net.connect(port, Port(c, "in"))
            port = Port(c, "out", 0 if up else 1)
            waste_in.append(Port(c, "out", 1 if up else 0))
        product_port[r] = port

    def send(src: Port, dest: Port | None):
        if dest is None:
            waste_in.append(src)
        else:
            net.connect(src, dest)

    def route(src: Port, dests: list[tuple[Port | None, float]]):
        """Split `src` among `dests` in proportion to their flows (a None port is WASTE)."""
        dests = [d for d in dests if d[1] > 1e-12]
        if not dests:
            waste_in.append(src)
            return
        if len(dests) == 1:
            send(src, dests[0][0])
            return
        total = sum(f for _p, f in dests)
        small, rest = fine_split(src, dests[0][1] / total)
        send(small, dests[0][0])
        route(rest, dests[1:])

    def fine_split(src: Port, f: float) -> tuple[Port, Port]:
        """Two 5% splitters and a mixer: splitter a sends a share to splitter b, which sends b of
        that on; everything else is mixed back together. The fine branch gets a*b of the flow
        (steps down to 0.25%), the other the rest. Returns (port carrying f, port carrying 1-f);
        the fine branch is whichever of the two is smaller."""
        flip = f > 0.5
        target = 1 - f if flip else f
        steps = [i * SPLIT_STEP for i in range(round(1 / SPLIT_STEP) + 1)]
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

    # each raw feed to every reactor that draws on it
    for s, pump in pumps.items():
        dests = [
            (inlet_ports[(r, s)], t_in[r] * _share_of(t, s)) for r, t in plan.trains.items() if s in t.sources
        ]
        surplus = pump.setpoint_gpm - want[s]
        if surplus > 1e-9:
            dests.append((None, draw[s] * surplus / want[s]))
        route(Port(pump, "out"), dests)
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
    stocks = {s: f.stock for s, f in built.feeds.items()}
    for f in built.feeds.values():
        f.stock = Stream({k: v * 1e6 for k, v in _normal(f.stock).items()})
    built.net.step(60.0)
    flows = [o.inflow.copy() for o in built.outlets]
    loads = {eq: eq.load_gpm for eq in built.net.equipment if isinstance(eq, Reactor)}
    for eq in reactors:
        del eq.run
        eq.reset()
    for o in built.outlets:
        o.reset()
    for s, f in built.feeds.items():
        f.stock = stocks[s]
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


def _total(feed: Stream | None) -> float:
    return feed.total() if feed is not None else math.inf


def _assess(built: Built, plan: Plan, contract) -> tuple[float, Stream | None]:
    """(purity margin, feed required per raw feed) at steady state.

    The purity margin is the worst order's purity minus its spec. The feed required is how many
    gallons each pump must draw for every order to be delivered: each outlet first waits for the
    reactors upstream of it to fill and settle, then fills its order at its steady rate."""
    flows, loads = _steady(built)
    delays = _delays(built.net, loads)
    margin, minutes = math.inf, 0.0
    for o, s, out in zip(plan.orders, flows, built.outlets):
        rate = s.get(o.species, 0.0)  # the steady step is one minute long
        if s.total() <= 0 or rate <= 1e-9:
            return -1.0, None
        margin = min(margin, s.fraction(o.species) - o.purity)
        minutes = max(minutes, delays[out] + o.quantity_gal / rate)
    if minutes == math.inf:
        return margin, None
    return margin, Stream({s: p.setpoint_gpm * minutes / START_UP_ALLOWANCE for s, p in built.pumps.items()})


def tune(built: Built, plan: Plan, contract, rounds: int = 4) -> tuple[float, Stream | None]:
    """Set the splitters, one at a time, to whichever of their steps is best: first every order
    on spec (by PURITY_MARGIN), then the least feed needed. Repeats while it improves. Returns
    (purity margin, feed required per raw feed)."""

    def key(a):
        return (min(a[0], PURITY_MARGIN), -_total(a[1]))

    best = _assess(built, plan, contract)
    settings = [round(i * SPLIT_STEP, 4) for i in range(round(1 / SPLIT_STEP) + 1)]
    for round_ in range(rounds):
        improved = False
        for sp in built.splitters:
            keep = sp.ratio
            # first round: every setting; after that, the neighbourhood of the current one
            near = (
                settings if round_ == 0 else [r for r in settings if abs(r - keep) <= 2 * SPLIT_STEP + 1e-9]
            )
            for ratio in near:
                if ratio == keep:
                    continue
                sp.ratio = ratio
                a = _assess(built, plan, contract)
                if key(a) > key(best) and (_total(a[1]) < _total(best[1]) * 0.999 or a[0] > best[0] + 1e-6):
                    best, keep, improved = a, ratio, True
            sp.ratio = keep
        if not improved:
            break
    return best


def prepare(owned, chem, contract, plan: Plan | None = None):
    """Solve, build and tune. Returns (plan, built plant or None, feed required per raw feed;
    None when no design reaches every purity)."""
    plan = plan or solve(owned, chem, contract)
    if plan.purity_unmet:
        return plan, None, None
    built = build(plan, chem, contract)
    margin, feed = tune(built, plan, contract)
    return plan, built, (feed if margin >= 0 else None)


def feed_required(owned, chem, contract) -> Stream | None:
    """Steady-state estimate of the gallons of each raw feed the solver's built plant needs to
    deliver every order (None if it can't reach every purity)."""
    return prepare(owned, chem, contract)[2]


MEASURE_DT = 20.0  # seconds per step when measuring feed (reactor kinetics are exact per step)
SETTLED_MINUTES = 20.0  # delivery rates are compared over two such windows
SETTLED_TOLERANCE = 0.10  # settled: no order's rate rose more than this between the windows ...
SETTLED_DIP = 0.005  # ... and none fell more than this


def feed_caps(contract, total: float) -> dict:
    """`total` gallons shared among the raw feeds in the contract's proportions."""
    whole = contract.feed_total or 1.0
    return {s: total * Stream(st).total() / whole for s, st in contract.feeds.items()}


def measure_feed(owned, chem, contract, caps, dt: float = MEASURE_DT, cancel=None) -> Stream | None:
    """Gallons of each raw feed the solver's built plant actually draws before every order is
    met, run in the real Network with up to `caps[species]` of each (contract composition; a
    number is shared out by feed_caps). None if it can't. Once delivery has settled, the rest is
    extrapolated instead of simulated. `cancel` (a threading.Event) stops early, returning None."""
    if not isinstance(caps, dict):
        caps = feed_caps(contract, caps)
    plan, built, estimate = prepare(owned, chem, contract)
    if built is None or estimate is None:
        return None
    for s, f in built.feeds.items():
        f.restock(_normal(Stream(contract.feeds[s])).scaled(caps.get(s, 0.0)))
    per_step = Stream({s: p.setpoint_gpm * dt / 60 for s, p in built.pumps.items()})
    window = max(10, int(SETTLED_MINUTES * 60 / dt))
    history: list[list[float]] = []  # accepted gallons per order, step by step
    limit = max((caps.get(s, 0.0) / v for s, v in per_step.items()), default=0.0)
    for i in range(int(limit) + 2):
        if cancel is not None and i % 50 == 0 and cancel.is_set():
            return None
        built.net.step(dt)
        got = [o.delivered(out) for o, out in zip(plan.orders, built.outlets)]
        if all(g >= o.quantity_gal - 1e-6 for g, o in zip(got, plan.orders)):
            return built.drawn()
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
            if flowing and all(
                p * (1 - SETTLED_DIP) <= r <= p * (1 + SETTLED_TOLERANCE) for r, p in zip(rates, before)
            ):
                steps = max(
                    (o.quantity_gal - g) / r for r, g, o in zip(rates, now, plan.orders) if g < o.quantity_gal
                )
                need = built.drawn()
                need.add(per_step.scaled(steps))
                return need if all(v <= caps.get(s, 0.0) for s, v in need.items()) else None
            history.pop(0)
    return None


def run(built: Built, contract, dt: float = VERIFY_DT, orders=None) -> None:
    """Run the contract's whole feed through the plant, then let it drain. With `orders`, stop
    as soon as every one of them is met (as the game does)."""
    net = built.net
    minutes = max(
        (built.feeds[s].stock.total() / p.setpoint_gpm for s, p in built.pumps.items()), default=0.0
    )
    steps = int(minutes * 60 / dt) + 2
    for i in range(steps):
        net.step(dt)
        if orders and i % 10 == 0 and all(o.met(out) for o, out in zip(orders, built.outlets)):
            return
    for _ in range(int(600 / dt)):  # drain what is left in the pipes and vessels' overflow
        net.step(dt)
        if net.moved_gal <= 1e-9 and all(o.inflow.total() <= 1e-9 for o in built.outlets):
            break


def _gallons(feed) -> str:
    return ", ".join(f"{s} {v:,.0f}" for s, v in feed.items())


def verify(owned, chem, contract, dt: float = VERIFY_DT, plan: Plan | None = None) -> Result:
    """Solve, build, tune and run: is the contract really met with this equipment?"""
    plan, built, need = prepare(owned, chem, contract, plan)
    n = len(plan.orders)
    if built is None:
        return Result(
            False,
            plan,
            [0.0] * n,
            [0.0] * n,
            0.0,
            0.0,
            "no design meets " + ", ".join(o.summary for o in plan.purity_unmet),
        )
    run(built, contract, dt, plan.orders)
    delivered = [o.delivered(out) for o, out in zip(plan.orders, built.outlets)]
    ok = all(o.met(out) for o, out in zip(plan.orders, built.outlets))
    note = ""
    if not ok:
        note = "built plant fell short: " + ", ".join(
            f"{o.species} {d:,.0f}/{o.quantity_gal:,.0f} gal"
            for o, d in zip(plan.orders, delivered)
            if d < o.quantity_gal - 1e-6
        )
        supplied = Stream({s: Stream(st).total() for s, st in contract.feeds.items()})
        note += f" (feed {_gallons(supplied)}, solver said it needs {_gallons(need) if need else 'more'})"
    return Result(
        ok,
        plan,
        delivered,
        [out.accepted_purity for out in built.outlets],
        sum(out.rejected_gal for out in built.outlets),
        built.net.spilled_gal,
        note,
        need,
    )
