from dataclasses import dataclass, field

from goop_sim.sim.chemistry import Reaction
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

    def reset(self) -> None:
        """Clear anything the process left behind (contents, readings)."""


@dataclass(eq=False)
class Feed(Equipment):
    """Fixed raw-material supply, restocked at the start of every attempt."""

    n_in: int = 0
    fixed: bool = True
    stock: Stream = field(default_factory=Stream)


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

    @property
    def volume_gal(self) -> float:
        return self.content.total()

    @property
    def free_gal(self) -> float:
        return max(0.0, self.capacity_gal - self.volume_gal)

    def reset(self) -> None:
        self.content = Stream()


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

    def steady_out(self, inflow: Stream, gpm: float = 0.0) -> Stream:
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
        species = set(inflow) | set(nu_m) | set(nu_s)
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
                    rr = (alpha + beta * gamma) / (1 - beta * delta) if abs(1 - beta * delta) > 1e-12 else alpha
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
            out = {sp: max(0.0, inflow.get(sp, 0.0) + nu_m.get(sp, 0.0) * r + nu_s.get(sp, 0.0) * s_ext) for sp in species}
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
            for reaction, x in ((self.reaction, self.effective_conversion(gpm)), (self.side, self.side_conversion)):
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


@dataclass(eq=False)
class Separator(Equipment):
    """Sends `top[species]` of each species to the top outlet (0), the rest to the bottom outlet (1).

    Above `rated_gpm` the column floods and every split smears toward 50/50.
    """

    n_out: int = 2
    top: dict[str, float] = field(default_factory=dict)
    rated_gpm: float = 10_000
    load_gpm: float = 0.0

    def effective_top(self, gpm: float) -> dict[str, float]:
        k = overload(self.rated_gpm, gpm)
        return {s: 0.5 + (f - 0.5) * k for s, f in self.top.items()}

    def split(self, stream: Stream, gpm: float = 0.0) -> tuple[Stream, Stream]:
        fractions = self.effective_top(gpm)
        top = Stream({s: v * fractions.get(s, 0.5) for s, v in stream.items()})
        bottom = Stream({s: v - top[s] for s, v in stream.items()})
        return top, bottom

    def reset(self) -> None:
        self.load_gpm = 0.0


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
    """Joins streams (two inlets; a manifold has three)."""

    n_in: int = 2
