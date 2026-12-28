"""What is left of a reactor's outflow after each way of lining up the separators (for the solver).

Most separators send a fixed share of every species each way, so a line of them is just a product
of shares and thousands of designs can be scored with a dot product. Three things break that: a
column that cooks a heat-sensitive species, a column that can't pull a product from the partner it
boils with, and a crystalliser, whose yield depends on how rich its stream is. Designs that meet
one of those are followed separator by separator with the units' own split instead.
"""

import math
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from itertools import combinations
from operator import mul

from goop_sim.sim.chemistry import BOILS_TOGETHER_LIMIT, HEAT_LOSS
from goop_sim.sim.equipment import Crystalliser, Separator
from goop_sim.sim.stream import Stream

# A design may only count on crystals from a stream this much richer than where freezing starts. Right
# at the edge a hair's change in the feed stops the crystals, or a few gallons cost thousands.
RICH_MARGIN = 0.05
PARTNER_PER_GAL = 1 / BOILS_TOGETHER_LIMIT - 1  # what a column leaves with each gallon of the product


@dataclass(frozen=True, eq=False)
class Step:
    """One separator as a design uses it: its setting, the top shares that gives, and whether the
    product's stream is the top one."""

    unit: Separator
    keep_top: bool
    config: object
    top: dict
    product: str

    def kept(self, species: str) -> float:
        share = self.top.get(species, 0.5)
        return share if self.keep_top else 1 - share

    def runner(self, species: list[str]) -> Callable[[list[float]], list[float]]:
        """The product's side of the unit's split, at a flow it can take, on plain lists of
        gallons in the order of `species`. It is Separator.split without building both streams:
        the search runs it about a million times per store."""
        if isinstance(self.unit, Crystalliser):
            return partial(_crystals, self.unit, species.index(self.product))
        shares = [self.kept(s) for s in species]
        props = self.unit.props if self.unit.distills else None
        if props is None:
            return partial(_shares_only, shares)
        at = species.index
        cooked = [at(s) for s in props.heat_sensitive if s in species]
        pairs = [
            (at(p), at(q), self.kept(p) >= 0.5)
            for p, q in props.boils_with.items()
            if p in species and q in species
        ]
        return partial(_column, shares, cooked, at(props.waste), pairs)


def _shares_only(shares, amounts):
    return list(map(mul, amounts, shares))


def _column(shares, cooked, waste, pairs, amounts):
    if cooked:
        amounts = amounts[:]
        for i in cooked:
            lost = HEAT_LOSS * amounts[i]
            amounts[i] -= lost
            amounts[waste] += lost
    out = list(map(mul, amounts, shares))
    for product, partner, product_kept in pairs:
        fed = amounts[partner]
        if product_kept:
            out[partner] = max(out[partner], min(fed, out[product] * PARTNER_PER_GAL))
        else:
            tied = min(fed, (amounts[product] - out[product]) * PARTNER_PER_GAL)
            out[partner] = min(out[partner], fed - tied)
    return out


def _crystals(unit, product, amounts):
    total = sum(amounts)
    if amounts[product] < (unit.freeze_from + RICH_MARGIN) * total:
        return [0.0] * len(amounts)
    solid, trapped = unit.crystals(total, amounts[product])
    out = [v * trapped for v in amounts]
    out[product] = solid
    return out


def _columns_misbehave(props, present: set[str]) -> bool:
    """Whether a column would do more to these species than send a fixed share of each up."""
    if props is None:
        return False
    return any(s in present for s in props.heat_sensitive) or any(
        p in present and q in present for p, q in props.boils_with.items()
    )


class Purifier:
    """Every line of up to `longest` of `steps`, and the ones that finish in a crystalliser.

    `present` are the species worth caring about in the streams it will be given."""

    def __init__(
        self, steps: list[Step], finishers: list[Step], longest: int, species, product, props, present
    ):
        self.species = list(species)
        self.product = product
        self.main = self.species.index(product)
        self.tricky = _columns_misbehave(props, present)
        if self.tricky:
            # Columns first: what they cook or can't split is then there for the others to remove.
            steps = sorted(steps, key=lambda s: not s.unit.distills)
        lines = []
        for n in range(min(longest, len(steps)) + 1):
            for line in combinations(steps, n):
                if len({id(s.unit) for s in line}) == n:  # one unit can only be in one place
                    lines.append(line)
        lines += [(*line, last) for last in finishers for line in lines if len(line) < longest]
        self.lines = lines
        self._shares = [self._line_shares(line) for line in lines]
        self._runners = {step: step.runner(self.species) for step in (*steps, *finishers)}

    def _line_shares(self, line) -> list[float] | None:
        """Share of each species the line keeps, or None if that depends on the stream."""
        if any(isinstance(s.unit, Crystalliser) or (self.tricky and s.unit.distills) for s in line):
            return None
        return [math.prod(s.kept(k) for s in line) for k in self.species]

    def results(self, stream: Stream) -> list[tuple[float, float]]:
        """(purity, gallons left) after each line."""
        amounts = [stream.get(k, 0.0) for k in self.species]
        reached: dict = {(): amounts}  # lines share their first units, so each prefix runs once
        rows = []
        for line, shares in zip(self.lines, self._shares):
            left = list(map(mul, amounts, shares)) if shares is not None else self._follow(line, reached)
            total = sum(left)
            rows.append((left[self.main] / total, total) if total > 1e-12 else (0.0, 0.0))
        return rows

    def _follow(self, line, reached: dict) -> list[float]:
        if line not in reached:
            reached[line] = self._runners[line[-1]](self._follow(line[:-1], reached))
        return reached[line]

    def after(self, i: int, stream: Stream) -> Stream:
        """What line `i` leaves of `stream`."""
        amounts = [stream.get(k, 0.0) for k in self.species]
        return Stream(zip(self.species, self._follow(self.lines[i], {(): amounts})))
