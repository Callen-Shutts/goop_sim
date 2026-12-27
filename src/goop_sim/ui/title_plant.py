"""The plant that builds itself on the title screen: one feed and a reactor grow, a beat at a time,
into a whole works, which then stays. It is only a drawing (nothing is simulated), made of the real
equipment and the real pipe routing."""

import itertools

import pygame

from goop_sim.sim.equipment import Decanter, Feed, Mixer, Outlet, Pump, Reactor, Separator, Splitter, Tank
from goop_sim.sim.network import Network, Port
from goop_sim.ui import theme, widgets
from goop_sim.ui.geometry import rect_of, route_pipes

BEAT = 60 / 116  # seconds; "Cold Start" plays at 116 bpm, so units land on its beats
SIZE = (1400, 900)  # the drawing's own size, scaled to fit the screen
PIPE_GROWS, PIPE_FILLS, UNIT_POPS = 0.3, 0.5, 0.28  # seconds

BLUE, GREEN, ORANGE, MAGENTA, CYAN, YELLOW, _WHITE = theme.PALETTE
BROWN = theme.WASTE_COLOR
AB, CX, DE = widgets.mix(BLUE, GREEN, 0.5), widgets.mix(MAGENTA, ORANGE, 0.5), widgets.mix(CYAN, YELLOW, 0.5)

UNITS = {  # name: (class, center)
    "FEED A": (Feed, (70, 120)),
    "FEED B": (Feed, (70, 300)),
    "FEED X": (Feed, (70, 600)),
    "FEED Y": (Feed, (70, 780)),
    "P101": (Pump, (190, 120)),
    "P102": (Pump, (190, 300)),
    "P103": (Pump, (830, 210)),
    "P104": (Pump, (190, 600)),
    "P105": (Pump, (190, 780)),
    "P106": (Pump, (790, 675)),
    "P107": (Pump, (830, 420)),
    "MX101": (Mixer, (290, 210)),
    "MX102": (Mixer, (920, 220)),
    "MX103": (Mixer, (330, 720)),
    "MX104": (Mixer, (880, 655)),
    "R101": (Reactor, (400, 210)),
    "R102": (Reactor, (1030, 220)),
    "R103": (Reactor, (430, 720)),
    "C101": (Separator, (540, 210)),
    "C102": (Separator, (1160, 200)),
    "C103": (Separator, (980, 655)),
    "C104": (Separator, (1130, 750)),
    "D101": (Decanter, (560, 720)),
    "TK101": (Tank, (710, 210)),
    "TK102": (Tank, (690, 645)),
    "SP101": (Splitter, (280, 600)),
    "PRODUCT 1": (Outlet, (1320, 150)),
    "PRODUCT 2": (Outlet, (1320, 560)),
    "PRODUCT 3": (Outlet, (1320, 690)),
    "WASTE": (Outlet, (1320, 820)),
}

# One step a beat: what appears, then the pipes to run as (from, port, to, port, color). A new pipe
# replaces whatever was on its ports.
STEPS = (
    (("FEED A", "PRODUCT 1"), (("FEED A", 0, "PRODUCT 1", 0, BLUE),)),
    (("R101",), (("FEED A", 0, "R101", 0, BLUE), ("R101", 0, "PRODUCT 1", 0, MAGENTA))),
    (("P101",), (("FEED A", 0, "P101", 0, BLUE), ("P101", 0, "R101", 0, BLUE))),
    (
        ("C101", "WASTE"),
        (
            ("R101", 0, "C101", 0, MAGENTA),
            ("C101", 1, "PRODUCT 1", 0, MAGENTA),
            ("C101", 0, "WASTE", 0, BLUE),
        ),
    ),
    (("FEED B", "P102"), (("FEED B", 0, "P102", 0, GREEN),)),
    (
        ("MX101",),
        (("P101", 0, "MX101", 0, BLUE), ("P102", 0, "MX101", 1, GREEN), ("MX101", 0, "R101", 0, AB)),
    ),
    ((), (("C101", 0, "MX101", 2, AB),)),
    (("TK101",), (("C101", 1, "TK101", 0, MAGENTA), ("TK101", 0, "PRODUCT 1", 0, MAGENTA))),
    (("R102",), (("TK101", 0, "R102", 0, MAGENTA), ("R102", 0, "PRODUCT 1", 0, CYAN))),
    (("P103",), (("TK101", 0, "P103", 0, MAGENTA), ("P103", 0, "R102", 0, MAGENTA))),
    (("FEED X", "P104"), (("FEED X", 0, "P104", 0, ORANGE),)),
    (
        ("P107", "MX102"),
        (
            ("P103", 0, "MX102", 0, MAGENTA),
            ("P104", 0, "P107", 0, ORANGE),
            ("P107", 0, "MX102", 1, ORANGE),
            ("MX102", 0, "R102", 0, CX),
        ),
    ),
    (
        ("C102",),
        (("R102", 0, "C102", 0, DE), ("C102", 0, "PRODUCT 1", 0, CYAN), ("C102", 1, "WASTE", 0, YELLOW)),
    ),
    (
        ("C103", "PRODUCT 2"),
        (("C102", 1, "C103", 0, YELLOW), ("C103", 0, "PRODUCT 2", 0, YELLOW), ("C103", 1, "WASTE", 0, BROWN)),
    ),
    (("SP101",), (("P104", 0, "SP101", 0, ORANGE), ("SP101", 0, "P107", 0, ORANGE))),
    (("R103",), (("SP101", 1, "R103", 0, ORANGE),)),
    (("D101",), (("R103", 0, "D101", 0, YELLOW), ("D101", 1, "WASTE", 1, BROWN))),
    (("TK102",), (("D101", 0, "TK102", 0, YELLOW),)),
    (
        ("MX104",),
        (("C102", 1, "MX104", 0, YELLOW), ("TK102", 0, "MX104", 1, YELLOW), ("MX104", 0, "C103", 0, YELLOW)),
    ),
    (("P106",), (("TK102", 0, "P106", 0, YELLOW), ("P106", 0, "MX104", 1, YELLOW))),
    (("C104",), (("C103", 1, "C104", 0, BROWN), ("C104", 1, "WASTE", 0, BROWN))),
    (("PRODUCT 3",), (("C104", 0, "PRODUCT 3", 0, GREEN),)),
    (("FEED Y", "P105"), (("FEED Y", 0, "P105", 0, GREEN),)),
    (
        ("MX103",),
        (
            ("SP101", 1, "MX103", 0, ORANGE),
            ("P105", 0, "MX103", 1, GREEN),
            ("MX103", 0, "R103", 0, widgets.mix(ORANGE, GREEN, 0.5)),
        ),
    ),
)
DURATION = (len(STEPS) - 1) * BEAT + PIPE_GROWS + PIPE_FILLS


def _ease(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return 1 - (1 - x) ** 3


class TitlePlant:
    def __init__(self):
        self.t = 0.0
        self.net = Network()
        self.units = {}
        self.born = {}  # unit or pipe -> when it appeared
        self.color = {}  # pipe -> what it carries
        self.done = 0  # steps built
        self.routes = {}
        self.font = pygame.font.SysFont("consolas", 18, bold=True)
        self.canvas = pygame.Surface(SIZE)
        self.update(0.0)

    @property
    def finished(self) -> bool:
        return self.t >= DURATION

    def update(self, dt: float) -> None:
        self.t += dt
        while self.done < len(STEPS) and self.t >= self.done * BEAT:
            self._build(*STEPS[self.done], at=self.done * BEAT)
            self.done += 1

    def _build(self, names, pipes, at: float) -> None:
        for name in names:
            cls, pos = UNITS[name]
            eq = cls(name, pos=pos)
            if name == "MX101":
                eq.n_in = 3
            if cls is Tank:
                eq.level_control = False  # no setpoint marker on the glass
            self.net.add(eq)
            self.units[name] = eq
            self.born[eq] = at
        for a, i, b, j, color in pipes:
            out, into = Port(self.units[a], "out", i), Port(self.units[b], "in", j)
            for port in (out, into):
                old = self.net.pipe_at(port)
                if old:
                    self.net.disconnect(old)
            pipe = self.net.connect(out, into)
            self.born[pipe] = at
            self.color[pipe] = color
        self.routes = route_pipes(self.net.pipes, self.net.equipment)

    # -- drawing ------------------------------------------------------------

    def draw(self, surface, area: pygame.Rect) -> None:
        """The plant so far, as large as fits in `area`."""
        canvas = self.canvas
        canvas.fill(theme.BACKGROUND)
        for pipe, (path, _hops) in self.routes.items():
            self._draw_pipe(canvas, pipe, path)
        for pipe, (_path, hops) in self.routes.items():
            if self.t - self.born[pipe] >= PIPE_GROWS + PIPE_FILLS:
                for arc in hops:
                    widgets.draw_hop(canvas, arc, self.color[pipe])
        for name, eq in self.units.items():
            self._draw_unit(canvas, name, eq)
        scale = min(1.0, area.width / SIZE[0], area.height / SIZE[1])
        size = (round(SIZE[0] * scale), round(SIZE[1] * scale))
        picture = canvas if scale == 1 else pygame.transform.smoothscale(canvas, size)
        surface.blit(
            picture, picture.get_rect(center=area.center), special_flags=pygame.BLEND_RGB_MAX
        )  # keeps the dot grid

    def _draw_pipe(self, canvas, pipe, path) -> None:
        age = self.t - self.born[pipe]
        if age < PIPE_GROWS:
            lengths = [pygame.Vector2(a).distance_to(b) for a, b in itertools.pairwise(path)]
            path = widgets.part_of(path, lengths, sum(lengths), 0.0, _ease(age / PIPE_GROWS))
            if len(path) < 2:
                return
        full = max(0.0, min(1.0, (age - PIPE_GROWS) / PIPE_FILLS))
        widgets.draw_pipe(canvas, path, [(0.0, full, self.color[pipe])] if full else [], 300, self.t)

    def _draw_unit(self, canvas, name, eq) -> None:
        age = self.t - self.born[eq]
        rect = rect_of(eq)
        if age < UNIT_POPS:
            grow = 0.5 + 0.5 * _ease(age / UNIT_POPS)
            rect = rect.scale_by(grow, grow)
        widgets.draw_body(canvas, eq, rect)
        if isinstance(eq, Tank):  # fills up over a few seconds
            inset = max(2, rect.width // 10)
            glass = rect.inflate(-2 * inset, -2 * inset)
            h = round(glass.height * 0.7 * _ease((age - 0.5) / 4))
            pygame.draw.rect(
                canvas, MAGENTA if name == "TK101" else YELLOW, (glass.x, glass.bottom - h, glass.width, h)
            )
        if isinstance(eq, (Feed, Outlet)):
            widgets.draw_text(
                canvas, self.font, (rect.centerx - 6, rect.centery), name.rstrip(" 123"), theme.TEXT
            )
        elif isinstance(eq, Mixer):  # pipes come in above it
            widgets.draw_text(canvas, self.font, (rect.centerx, rect.bottom + 13), name, theme.TAG_TEXT)
        else:
            widgets.draw_text(canvas, self.font, (rect.centerx, rect.y - 13), name, theme.TAG_TEXT)
        if age < 2 * UNIT_POPS:  # a ring of light as it lands
            k = age / (2 * UNIT_POPS)
            ring = rect_of(eq).inflate(10 + 34 * k, 10 + 34 * k)
            pygame.draw.rect(
                canvas, widgets.mix(theme.TAG_TEXT, theme.BACKGROUND, k), ring, 3, border_radius=10
            )
