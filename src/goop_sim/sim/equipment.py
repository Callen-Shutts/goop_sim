import math
from dataclasses import dataclass, field

from goop_sim.sim.chemistry import LARGE, MEDIUM, ORGANIC, SMALL, Properties, Reaction
from goop_sim.sim.stream import Stream


@dataclass(eq=False)
class Equipment:
    """A placeable piece of process equipment. pos is the canvas center, None while in the inventory."""

    name: str
    n_in: int = 1
    n_out: int = 1
    pos: tuple[int, int] | None = None
    fixed: bool = False
    trait: str = ""  # archetype key, e.g. "pump.booster" (see content/archetypes.py); "" = plain
    rarity: str = "common"  # "common", "uncommon" or "rare"
    upgrades: list[str] = field(default_factory=list)  # titles of store upgrades applied, in order
    discount: int = 0  # how far below its worth it was bought (parts bin): not paid back on selling

    def reset(self) -> None:
        """Clear anything the process left behind (contents, readings)."""


@dataclass(eq=False)
class Feed(Equipment):
    """Fixed supply inlet, restocked at the start of every attempt: a raw material (free) or a
    bought intermediate (`price` per gallon drawn)."""

    n_in: int = 0
    fixed: bool = True
    stock: Stream = field(default_factory=Stream)
    price: float = 0.0
    stocked_gal: float = 0.0  # what it held when last restocked

    def restock(self, stream: Stream | None, price: float = 0.0) -> None:
        self.stock = Stream(stream or {})
        self.stocked_gal = self.stock.total()
        self.price = price

    @property
    def drawn_gal(self) -> float:
        return max(0.0, self.stocked_gal - self.stock.total())


@dataclass(eq=False)
class Outlet(Equipment):
    """Fixed outlet. Everything piped here is counted in `received`.

    With a `spec` of (species, purity), each arriving stream is graded: if it is pure enough,
    its target species counts in `accepted`; otherwise the whole stream is `rejected_gal`.
    """

    n_in: int = 2
    n_out: int = 0
    fixed: bool = True
    spec: tuple[str, float] | None = None
    received: Stream = field(default_factory=Stream)
    accepted: Stream = field(default_factory=Stream)
    accepted_volume: float = 0.0  # total gallons of the accepted streams (for average purity)
    rejected_gal: float = 0.0
    inflow: Stream = field(default_factory=Stream)  # arrived during the last step

    def take_in(self, stream: Stream) -> None:
        self.received.add(stream)
        self.inflow.add(stream)
        if self.spec:
            species, purity = self.spec
            if stream.fraction(species) >= purity - 1e-9:
                self.accepted.add({species: stream.get(species, 0.0)})
                self.accepted_volume += stream.total()
            else:
                self.rejected_gal += stream.total()

    @property
    def accepted_purity(self) -> float:
        """Average purity of everything accepted so far."""
        if not self.spec or self.accepted_volume <= 0:
            return 0.0
        return self.accepted.get(self.spec[0], 0.0) / self.accepted_volume

    def reset(self) -> None:
        self.received = Stream()
        self.accepted = Stream()
        self.accepted_volume = 0.0
        self.rejected_gal = 0.0
        self.inflow = Stream()


@dataclass(eq=False)
class Tank(Equipment):
    """Holds liquid. Two inlets so a recycle can join; a pump draws from the outlet."""

    n_in: int = 2
    capacity_gal: float = 10_000
    content: Stream = field(default_factory=Stream)
    # Level controller (LIC): while on, the pump drawing from the tank is run by the controller
    # to hold the level at `level_sp` (a fraction of capacity) instead of at its own setpoint.
    level_control: bool = True
    level_sp: float = 0.1  # low by default: the tank fills to here before anything flows on
    inflow_gpm: float = 0.0  # what arrived during the last step (the controller's feed-forward)
    arrived_gal: float = 0.0  # arriving during the current step

    @property
    def volume_gal(self) -> float:
        return self.content.total()

    @property
    def free_gal(self) -> float:
        return max(0.0, self.capacity_gal - self.volume_gal)

    @property
    def level(self) -> float:
        return self.volume_gal / self.capacity_gal if self.capacity_gal else 0.0

    def set_level_sp(self, fraction: float) -> None:
        self.level_sp = round(min(1.0, max(0.0, fraction)) / LEVEL_STEP) * LEVEL_STEP

    def nudge(self, steps: int) -> None:
        self.set_level_sp(self.level_sp + steps * LEVEL_STEP)

    def toggle_level_control(self) -> None:
        self.level_control = not self.level_control

    def controlled_draw_gpm(self, max_gpm: float) -> float:
        """The LIC's output: pump out what is coming in, plus enough to close the gap to the
        setpoint over `LEVEL_TAU` seconds; between 0 and the pump's `max_gpm`."""
        error = self.volume_gal - self.level_sp * self.capacity_gal
        return min(max_gpm, max(0.0, self.inflow_gpm + error * 60 / LEVEL_TAU))

    def reset(self) -> None:
        self.content = Stream()
        self.inflow_gpm = 0.0
        self.arrived_gal = 0.0


LEVEL_STEP = 0.05
LEVEL_TAU = 30.0  # seconds for the level controller to close a gap to its setpoint


@dataclass(eq=False)
class Pump(Equipment):
    """Draws `setpoint_gpm` from a feed or tank on its inlet and pushes it downstream.

    The setpoint can be tuned anywhere in [min_gpm, max_gpm]; it starts mid-range.
    A running pump also passes through whatever is pushed into it.
    """

    min_gpm: float = 50
    max_gpm: float = 300
    setpoint_gpm: float | None = None
    running: bool = True
    flow_gpm: float = 0.0

    def __post_init__(self):
        mid = round((self.min_gpm + self.max_gpm) / 2 / 5) * 5
        self.set_setpoint(mid if self.setpoint_gpm is None else self.setpoint_gpm)

    @property
    def step_gpm(self) -> float:
        return max(5, round((self.max_gpm - self.min_gpm) / 20 / 5) * 5)

    def set_setpoint(self, gpm: float) -> None:
        self.setpoint_gpm = min(self.max_gpm, max(self.min_gpm, gpm))

    def nudge(self, steps: int) -> None:
        self.set_setpoint(self.setpoint_gpm + steps * self.step_gpm)

    def toggle(self) -> None:
        self.running = not self.running

    def reset(self) -> None:
        self.flow_gpm = 0.0


def overload(rated_gpm: float, gpm: float) -> float:
    """1.0 at or under rated flow, falling toward 0 as flow exceeds it."""
    return 1.0 if gpm <= rated_gpm else rated_gpm / gpm


@dataclass(eq=False)
class Reactor(Equipment):
    """A stirred vessel running one main reaction, plus an optional side reaction.

    With a `volume_gal` it holds liquid like a small tank: inflow mixes into `content`, the
    content reacts over time, and nothing leaves until it is full (then outflow = overflow).
    The reaction rate is set from the current flow so that running steadily at `gpm` converts
    `effective_conversion(gpm)` of the limiting reactant, as listed. Above `rated_gpm` there
    is less residence time, so conversion drops. With volume 0 it converts each inflow
    instantly (no holdup).
    """

    reaction: Reaction | None = None
    conversion: float = 0.7
    side: Reaction | None = None
    side_conversion: float = 0.0
    rated_gpm: float = 10_000
    load_gpm: float = 0.0  # flow through during the last step
    volume_gal: float = 0.0
    content: Stream = field(default_factory=Stream)

    @property
    def level(self) -> float:
        return min(1.0, self.content.total() / self.volume_gal) if self.volume_gal else 0.0

    def effective_conversion(self, gpm: float) -> float:
        return self.conversion * overload(self.rated_gpm, gpm) ** 0.8

    def react(self, stream: Stream, gpm: float = 0.0) -> None:
        """Instant conversion of a passing stream (the no-holdup case)."""
        if self.reaction:
            self.reaction.apply(stream, self.effective_conversion(gpm))
        if self.side:
            self.side.apply(stream, self.side_conversion)

    def steady_out(self, inflow: Stream, gpm: float = 0.0) -> Stream:  # noqa: C901 - complexity debt, see CONTRIBUTING.md
        """What leaves per unit of `inflow` once `run` has settled at a steady flow.

        In the vessel the reactions act on the content (= the outlet composition), not on what
        comes in, so with two reactants or a side reaction the main conversion can differ from
        `conversion`. Solves the stirred-tank balance for the extents r (main) and s (side):
          out = in + nu_main * r + nu_side * s
          r = a * Q * min_i(out_i / c_i) / O      a = x / (1 - x), Q = inflow, O = outflow
          s = b * Q * out_side / O                b = xs / (1 - xs)
        (from run(): k = x / (1 - x) / tau with tau = V / Q, so the volume cancels).
        """
        if not self.volume_gal:
            out = inflow.copy()
            self.react(out, gpm)
            return out
        q = inflow.total()
        if q <= 0:
            return Stream()
        main, side = self.reaction, self.side
        x = min(self.effective_conversion(gpm), 0.99) if main else 0.0
        xs = min(self.side_conversion, 0.99) if side else 0.0
        a, b = x / (1 - x), xs / (1 - xs)
        nu_m: dict[str, float] = {}
        if main:
            for s, c in main.reactants.items():
                nu_m[s] = nu_m.get(s, 0.0) - c
            for s, c in main.products.items():
                nu_m[s] = nu_m.get(s, 0.0) + c
        nu_s: dict[str, float] = {}
        if side and b > 0:
            for s, c in side.reactants.items():
                nu_s[s] = nu_s.get(s, 0.0) - c
            for s, c in side.products.items():
                nu_s[s] = nu_s.get(s, 0.0) + c
        s_in = next(iter(side.reactants)) if side and b > 0 else None
        species = dict.fromkeys(
            (*inflow, *nu_m, *nu_s)
        )  # not a set: its order changes from one launch to the next
        flow_out = q
        out: dict = {}
        for _ in range(60):
            # For a given outflow O both balances are linear: r = alpha_L + beta_L * s for each
            # reactant L (the limiting one gives the smallest r) and s = gamma + delta * r.
            if s_in is not None:
                k = b * q / (side.reactants[s_in] * (flow_out + b * q))
                gamma, delta = k * inflow.get(s_in, 0.0), k * nu_m.get(s_in, 0.0)
            else:
                gamma = delta = 0.0
            r = s_ext = 0.0
            if main and a > 0:
                best = None
                for sp, c in main.reactants.items():
                    k = a * q / (c * (flow_out + a * q))
                    alpha, beta = k * inflow.get(sp, 0.0), k * nu_s.get(sp, 0.0)
                    rr = (
                        (alpha + beta * gamma) / (1 - beta * delta)
                        if abs(1 - beta * delta) > 1e-12
                        else alpha
                    )
                    ss = gamma + delta * rr
                    if ss < 0:
                        rr, ss = alpha, 0.0
                    if rr < 0:
                        rr, ss = 0.0, max(0.0, gamma)
                    if best is None or rr < best[0]:
                        best = (rr, ss)
                r, s_ext = best
            else:
                s_ext = max(0.0, gamma)
            out = {
                sp: max(0.0, inflow.get(sp, 0.0) + nu_m.get(sp, 0.0) * r + nu_s.get(sp, 0.0) * s_ext)
                for sp in species
            }
            o_new = sum(out.values())
            if abs(o_new - flow_out) < 1e-10 * q:
                break
            flow_out = o_new
        return Stream({sp: v for sp, v in out.items() if v > 0 or sp in inflow})

    def run(self, inflow: Stream, gpm: float, dt: float) -> Stream:
        """Take `inflow` (arriving at `gpm` over `dt` seconds); return what overflows out."""
        if not self.volume_gal:
            out = inflow.copy()
            self.react(out, gpm)
            return out
        self.content.add(inflow)
        if gpm > 0:
            u = gpm * dt / 60  # gallons in per step
            v = self.volume_gal
            for reaction, x in (
                (self.reaction, self.effective_conversion(gpm)),
                (self.side, self.side_conversion),
            ):
                if reaction and x > 0:
                    # Stirred-tank kinetics, exact for any step size: each step the inflow mixes
                    # in, the content keeps r of its reactant, and u gallons overflow. Steady
                    # running then leaves 1 - x unconverted when
                    #   r * u / (v * (1 - r) + u) = 1 - x.
                    # (A fixed rate constant made big steps convert more, so game speed changed
                    # conversion.) As dt -> 0 this is the k*tau/(1+k*tau) = x stirred tank.
                    left = 1 - min(x, 0.99)
                    r = left * (v + u) / (u + left * v)
                    reaction.apply(self.content, 1 - r)
        excess = self.content.total() - self.volume_gal
        return self.content.take(excess) if excess > 1e-9 else Stream()

    def reset(self) -> None:
        self.load_gpm = 0.0
        self.content = Stream()


REFLUX_DEFAULT = 2.0
REFLUX_MIN, REFLUX_MAX, REFLUX_STEP = 1.0, 4.0, 0.5


@dataclass(eq=False)
class Separator(Equipment):
    """Sends `top[species]` of each species to the top outlet (0), the rest to the bottom outlet (1).

    A distillation column (with the run's `props`) has `stages` and a `cut` the player sets:
    ladder[0..cut] (the lighter side) go up, the rest go down, and how cleanly depends on
    the relative volatility of the species around the cut and the effective stages (see
    Properties.split). `reflux` trades capacity and steam for stages: at REFLUX_DEFAULT the
    column runs at its listed stages and rated flow. `top` is recomputed by `retune()` whenever
    those change. Without `props`, `top` is fixed as given (a plain splitter by species).

    Above its capacity the column floods and every split smears toward 50/50.
    """

    n_out: int = 2
    top: dict[str, float] = field(default_factory=dict)
    rated_gpm: float = 10_000
    load_gpm: float = 0.0
    props: Properties | None = None
    stages: float = 12
    cut: int = 0
    reflux: float = REFLUX_DEFAULT

    def __post_init__(self):
        if self.props is not None:
            self.cut = min(max(0, self.cut), self.props.cuts - 1)
            self.retune()

    @property
    def distills(self) -> bool:
        return self.props is not None

    def effective_stages(self, reflux: float | None = None) -> float:
        r = self.reflux if reflux is None else reflux
        return self.stages * r / (r + 1) * (REFLUX_DEFAULT + 1) / REFLUX_DEFAULT

    def split_for(self, cut: int, reflux: float | None = None) -> dict[str, float]:
        """Top shares at `cut` and `reflux` (no change to the column)."""
        return self.props.split(cut, self.effective_stages(reflux))

    def capacity_at(self, reflux: float | None = None) -> float:
        """Flow the column takes before flooding: more reflux, less room."""
        if not self.distills:
            return self.rated_gpm
        r = self.reflux if reflux is None else reflux
        return self.rated_gpm * (REFLUX_DEFAULT + 1) / (r + 1)

    @property
    def capacity_gpm(self) -> float:
        return self.capacity_at()

    @property
    def steam_factor(self) -> float:
        """Steam per gallon processed, relative to running at REFLUX_DEFAULT."""
        return (self.reflux + 1) / (REFLUX_DEFAULT + 1) if self.distills else 0.0

    def retune(self) -> None:
        if self.distills:
            self.top = self.split_for(self.cut)

    def set_cut(self, cut: int) -> None:
        if self.distills:
            self.cut = min(max(0, cut), self.props.cuts - 1)
            self.retune()

    def set_reflux(self, reflux: float) -> None:
        r = round(min(REFLUX_MAX, max(REFLUX_MIN, reflux)) / REFLUX_STEP) * REFLUX_STEP
        self.reflux = r
        self.retune()

    def nudge(self, steps: int) -> None:
        """Wheel / arrows: move the cut one place lighter (+) or heavier (-) on the ladder."""
        self.set_cut(self.cut - steps)

    @property
    def keys(self) -> tuple[str, str] | None:
        return self.props.keys(self.cut) if self.distills else None

    def effective_top(self, gpm: float) -> dict[str, float]:
        k = overload(self.capacity_gpm, gpm)
        return {s: 0.5 + (f - 0.5) * k for s, f in self.top.items()}

    def split(self, stream: Stream, gpm: float = 0.0) -> tuple[Stream, Stream]:
        return self.split_by(stream, self.effective_top(gpm))

    def split_by(self, stream: Stream, fractions: dict[str, float]) -> tuple[Stream, Stream]:
        """Split with these top shares (whatever the unit is set to now)."""
        if self.distills:
            stream = self.props.cook(stream)
        top = Stream({s: v * fractions.get(s, 0.5) for s, v in stream.items()})
        bottom = Stream({s: v - top[s] for s, v in stream.items()})
        if self.distills:
            self.props.carry_over(stream, top, bottom)
        return top, bottom

    # How the level solver sees any separator: the settings it can run at, and how to set one.

    def settings(self, refluxes=(REFLUX_DEFAULT,)) -> list[tuple]:
        """(config, top shares) for every way this unit can be run; config is None if it has
        nothing to set."""
        if not self.distills:
            return [(None, self.top)]
        return [((cut, r), self.split_for(cut, r)) for cut in range(self.props.cuts) for r in refluxes]

    def configure(self, config) -> None:
        if config is not None:
            self.cut, self.reflux = config
            self.retune()

    def capacity_with(self, config) -> float:
        return self.capacity_at(config[1]) if config else self.rated_gpm

    def reset(self) -> None:
        self.load_gpm = 0.0


@dataclass(eq=False)
class Decanter(Separator):
    """A settling drum: splits by phase, not by boiling point. Organic species float to the top
    outlet (0), aqueous ones settle to the bottom (1), each but `leak` of it (mutual
    solubility). No stages, no cut, no reflux, no steam. Two inlets. With only one phase in the
    stream it all leaves by that phase's outlet."""

    n_in: int = 2
    leak: float = 0.04

    @property
    def distills(self) -> bool:
        return False

    def retune(self) -> None:
        if self.props is not None:
            self.top = {
                s: (1 - self.leak if ph == ORGANIC else self.leak) for s, ph in self.props.phase.items()
            }

    def __post_init__(self):
        self.retune()

    def set_cut(self, cut: int) -> None:
        pass

    def set_reflux(self, reflux: float) -> None:
        pass

    def nudge(self, steps: int) -> None:
        pass


# How far a membrane can be opened: low passes little but only the smallest, high passes nearly all.
OPENINGS = (0.25, 0.5, 1.0, 1.5, 2.5, 4.0, 7.0, 12.0)


@dataclass(eq=False)
class Membrane(Separator):
    """Sorts by molecule size: small species pass through to the top outlet (0), large ones are
    held back and leave by the bottom (1), medium ones in between. `medium_pass` and `large_pass`
    are how easily those get through compared with a small one. The player sets `opening` (an index
    into OPENINGS): open it wide to pass more of everything, close it for a purer, smaller stream."""

    medium_pass: float = 0.30
    large_pass: float = 0.06
    opening: int = 4

    @property
    def distills(self) -> bool:
        return False

    def top_at(self, opening: int) -> dict[str, float]:
        if self.props is None:
            return {}
        ease = {SMALL: 1.0, MEDIUM: self.medium_pass, LARGE: self.large_pass}
        return {
            s: 1 - math.exp(-ease[self.props.size.get(s, MEDIUM)] * OPENINGS[opening])
            for s in self.props.ladder
        }

    def retune(self) -> None:
        self.top = self.top_at(self.opening)

    def __post_init__(self):
        self.retune()

    def set_opening(self, opening: int) -> None:
        self.opening = min(len(OPENINGS) - 1, max(0, opening))
        self.retune()

    def nudge(self, steps: int) -> None:
        self.set_opening(self.opening + steps)

    def set_cut(self, cut: int) -> None:
        pass

    def set_reflux(self, reflux: float) -> None:
        pass

    def settings(self, refluxes=()) -> list[tuple]:
        return [(i, self.top_at(i)) for i in range(len(OPENINGS))]

    def configure(self, config) -> None:
        if config is not None:
            self.set_opening(config)

    def capacity_with(self, config) -> float:
        return self.rated_gpm


@dataclass(eq=False)
class Crystalliser(Separator):
    """Freezes out whichever species the stream is mostly made of. Crystals leave by the top
    outlet (0) at `crystal_purity` or better; everything still liquid leaves by the bottom (1).

    It only works on a stream that is already rich: nothing freezes until one species is more than
    `freeze_from` of the stream, and freezing stops when the liquid is back down to that share
    (the lever rule), so a barely rich stream gives few crystals. Enrich first, and send the
    liquid round again. Over its rating the crystals form too fast and trap more liquid."""

    freeze_from: float = 0.6
    crystal_purity: float = 0.95

    @property
    def distills(self) -> bool:
        return False

    def __post_init__(self):
        self.retune()

    def retune(self) -> None:
        """`top` only says which species it can handle; what freezes depends on the stream."""
        if self.props is not None:
            self.top = dict.fromkeys(self.props.ladder, 0.5)

    def set_cut(self, cut: int) -> None:
        pass

    def set_reflux(self, reflux: float) -> None:
        pass

    def nudge(self, steps: int) -> None:
        pass

    def frozen_share(self, richness: float) -> float:
        """How much of the main species freezes out when it is `richness` of the stream."""
        if richness <= self.freeze_from:
            return 0.0
        return (richness - self.freeze_from) / (richness * (1 - self.freeze_from))

    def crystals(self, total: float, main: float, gpm: float = 0.0) -> tuple[float, float]:
        """(gallons of the main species that freeze, share of everything else trapped with them)
        when `main` of the `total` gallons is the main species."""
        richness = main / total if total > 0 else 0.0
        solid = main * self.frozen_share(richness)
        others = total - main
        if solid <= 0 or others <= 1e-12:
            return solid, 0.0
        clean = max(self.crystal_purity, (1 + richness) / 2)  # never a step backwards on a pure stream
        clean = richness + (clean - richness) * overload(self.rated_gpm, gpm)
        return solid, min(1.0, solid * (1 - clean) / clean / others)

    def split(self, stream: Stream, gpm: float = 0.0) -> tuple[Stream, Stream]:
        total, main = stream.total(), stream.dominant()
        solid, trapped = self.crystals(total, stream[main], gpm) if main else (0.0, 0.0)
        if solid <= 0:
            return Stream(), stream.copy()
        top = Stream({s: solid if s == main else v * trapped for s, v in stream.items()})
        return top, Stream({s: max(0.0, v - top[s]) for s, v in stream.items()})


SPLITTER_STEP = 0.05


@dataclass(eq=False)
class Splitter(Equipment):
    """Splits by volume: `ratio` to the top outlet, the rest to the bottom. Tunable 0-100%."""

    n_out: int = 2
    ratio: float = 0.5
    step: float = SPLITTER_STEP  # tuning resolution (a precision splitter has 1%)

    def set_ratio(self, ratio: float) -> None:
        self.ratio = round(round(min(1.0, max(0.0, ratio)) / self.step) * self.step, 4)

    def nudge(self, steps: int) -> None:
        self.set_ratio(self.ratio + steps * self.step)


@dataclass(eq=False)
class Mixer(Equipment):
    """Joins streams (two inlets; a manifold has three or four)."""

    n_in: int = 2
