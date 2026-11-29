import math
from contextlib import contextmanager

import pygame

from goop_sim import settings
from goop_sim.run.history import History
from goop_sim.run.state import RunState
from goop_sim.scenes.base import Scene
from goop_sim.sim.equipment import Outlet, Pump, Reactor, Splitter
from goop_sim.sim.network import Port
from goop_sim.sim.stream import Stream
from goop_sim.ui import theme, widgets
from goop_sim.content.parts import PARTS as PART_LIST
from goop_sim.ui.layout import bounds, tidy
from goop_sim.ui.geometry import (
    GRID,
    PORT_RADIUS,
    all_ports,
    dist_to_segment,
    pipe_points,
    port_pos,
    rect_of,
    route_pipes,
    snap,
)

CANVAS_TOP = theme.TOOLBAR_HEIGHT
CLICK_SLOP = 4
SIM_SPEED = 60.0  # simulated seconds per real second at 1x
SPEEDS = (1, 4, 16)
MAX_SUBSTEP = 2.0  # simulated seconds per Network.step
IDLE_END = 1.5  # real seconds with no flow and no feed before "out of feed"
ZOOMS = (0.4, 0.5, 0.67, 0.8, 1.0, 1.25, 1.5, 2.0)
PAN_STEP = 120  # screen px per WASD / arrow key press

# Screen layout, recomputed from the window size by relayout() (the Game calls it on resize).
W = H = CANVAS_RIGHT = CANVAS_BOTTOM = CANVAS_W = CANVAS_H = 0
FACEPLATE = PARTS = INVENTORY = pygame.Rect(0, 0, 0, 0)


def relayout(width: int, height: int) -> None:
    """Lay the play screen out for a `width` x `height` drawing surface: the canvas takes all
    the room left of the side panel and between the header and the softkeys."""
    global W, H, CANVAS_RIGHT, CANVAS_BOTTOM, CANVAS_W, CANVAS_H, FACEPLATE, PARTS, INVENTORY
    W, H = width, height
    CANVAS_RIGHT = W - theme.PANEL_WIDTH
    CANVAS_BOTTOM = H - theme.BOTTOM_BAR
    CANVAS_W, CANVAS_H = CANVAS_RIGHT, CANVAS_BOTTOM - CANVAS_TOP
    FACEPLATE = pygame.Rect(CANVAS_RIGHT + 8, CANVAS_BOTTOM - theme.FACEPLATE_HEIGHT - 8, theme.PANEL_WIDTH - 16, theme.FACEPLATE_HEIGHT)
    PARTS = pygame.Rect(CANVAS_RIGHT + 8, FACEPLATE.top - 74, theme.PANEL_WIDTH - 16, 66)
    INVENTORY = pygame.Rect(CANVAS_RIGHT + 8, CANVAS_TOP + 28, theme.PANEL_WIDTH - 16, PARTS.top - CANVAS_TOP - 36)


relayout(*settings.MIN_SIZE)


_ARROWS = (pygame.K_UP, pygame.K_DOWN, pygame.K_LEFT, pygame.K_RIGHT)
_PAN_KEYS = {
    pygame.K_w: (0, -1), pygame.K_s: (0, 1), pygame.K_a: (-1, 0), pygame.K_d: (1, 0),
    pygame.K_UP: (0, -1), pygame.K_DOWN: (0, 1), pygame.K_LEFT: (-1, 0), pygame.K_RIGHT: (1, 0),
}

_PART_ICONS = {p.key: p.build(lambda prefix: prefix) for p in PART_LIST}  # one unit per part, for icons


class PlayScene(Scene):
    """Build and operate the plant live.

    Everything stays editable. RUN starts the flow; tune pumps and splitters (faceplate, mouse
    wheel, arrow keys) and watch the colors until PRODUCT reads on-spec. The contract completes
    as soon as enough on-spec product has arrived; running dry offers a restart.
    """

    def __init__(self, game, run: RunState):
        super().__init__(game)
        self.run = run
        self.font = pygame.font.SysFont("consolas", 13)
        self.mid = pygame.font.SysFont("consolas", 15, bold=True)
        self.big = pygame.font.SysFont("consolas", 26, bold=True)
        self.running = False
        self.speed = SPEEDS[0]
        self.result = None  # {"kind", "title", "lines", "button"}
        self.pending = None  # Port clicked first while piping
        self.drag = None  # {"eq", "offset", "start", "moved", "from_inventory", "pos"}
        self.slider = None  # callback(x) while dragging a faceplate slider
        self.selected = None
        self.mouse = (0, 0)
        self.idle = 0.0
        self.t = 0.0
        self.scroll = 0
        self.controls = []  # (rect, on_click, on_drag) rebuilt every draw
        self.history = History(run)  # undo/redo of layout edits (Ctrl+Z / Ctrl+Y)
        theme.set_species(run.chem.species, run.chem.waste)
        # Camera: the canvas shows world coordinates; at zoom 1 with cam (0, CANVAS_TOP) world and
        # screen coincide. Everything placed lives in world coordinates.
        self.zoom = 1.0
        self.cam = [0, CANVAS_TOP]  # world point at the canvas's top-left corner
        self.pan = None  # {"start", "cam", "moved"} while dragging the view
        self.sell_mode = False  # parts row SELL toggle: clicking an inventory card sells it
        self.toast = ("", True, 0.0)  # (message, ok, time left) shown over the inventory
        self.grid = self._make_grid()
        self._view = None
        self.place_fixtures()
        self.fit_view(max_zoom=1.0, only_if_needed=True)

    @property
    def net(self):
        return self.run.net

    def on_resize(self) -> None:
        """The window changed size (relayout already ran): rebuild what depends on the canvas size."""
        self.grid = self._make_grid()
        self._view = None
        self.scroll = 0

    def place_fixtures(self):
        mid = (CANVAS_TOP + CANVAS_BOTTOM) // 2
        spots = {self.run.feed: (70, mid), self.run.waste: (CANVAS_RIGHT - 80, mid + 150)}
        for outlet, dy in zip(self.run.products, (-230, -110, 10)):  # PRODUCT, PRODUCT 2, PRODUCT 3, top to bottom
            spots[outlet] = (CANVAS_RIGHT - 80, mid + dy)
        for eq, pos in spots.items():
            if eq.pos is None:
                eq.pos = snap(pos)

    def _make_grid(self):
        """Dot grid big enough to cover the view at the smallest zoom, plus one cell to scroll."""
        w, h = math.ceil(CANVAS_W / ZOOMS[0]) + GRID, math.ceil(CANVAS_H / ZOOMS[0]) + GRID
        surf = pygame.Surface((w, h))
        surf.fill(theme.BACKGROUND)
        dot = pygame.Surface((GRID, GRID))
        dot.fill(theme.BACKGROUND)
        dot.set_at((0, 0), theme.GRID_DOT)
        for x in range(0, w, GRID):
            for y in range(0, h, GRID):
                surf.blit(dot, (x, y))
        return surf

    # -- camera ------------------------------------------------------------

    def view_size(self) -> tuple[int, int]:
        return math.ceil(CANVAS_W / self.zoom), math.ceil(CANVAS_H / self.zoom)

    def to_world(self, pos) -> tuple[float, float]:
        return self.cam[0] + pos[0] / self.zoom, self.cam[1] + (pos[1] - CANVAS_TOP) / self.zoom

    def to_screen(self, pos) -> tuple[float, float]:
        return (pos[0] - self.cam[0]) * self.zoom, CANVAS_TOP + (pos[1] - self.cam[1]) * self.zoom

    @property
    def wmouse(self) -> tuple[float, float]:
        return self.to_world(self.mouse)

    def set_cam(self, x, y):
        """Move the view, keeping some of the plant in sight."""
        vw, vh = self.view_size()
        b = bounds(self.net) or (0, CANVAS_TOP, CANVAS_W, CANVAS_BOTTOM)
        x = min(max(x, b[0] - vw * 0.75), b[2] - vw * 0.25)
        y = min(max(y, b[1] - vh * 0.75), b[3] - vh * 0.25)
        self.cam = [round(x), round(y)]

    def pan_by(self, dx, dy):
        """Pan by a screen-pixel amount."""
        self.set_cam(self.cam[0] + dx / self.zoom, self.cam[1] + dy / self.zoom)

    def zoom_at(self, screen_pos, steps: int):
        """Step the zoom, keeping the world point under `screen_pos` where it is."""
        i = min(range(len(ZOOMS)), key=lambda k: abs(ZOOMS[k] - self.zoom))
        new = ZOOMS[max(0, min(len(ZOOMS) - 1, i + steps))]
        if new == self.zoom:
            return
        wx, wy = self.to_world(screen_pos)
        self.zoom = new
        self.set_cam(wx - screen_pos[0] / new, wy - (screen_pos[1] - CANVAS_TOP) / new)

    def fit_view(self, max_zoom=1.0, only_if_needed=False):
        """Zoom and scroll so the whole plant is in view (H / FIT)."""
        b = bounds(self.net)
        if b is None:
            return
        bw, bh = b[2] - b[0], b[3] - b[1]
        if only_if_needed:
            vw, vh = self.view_size()
            if b[0] >= self.cam[0] and b[1] >= self.cam[1] and b[2] <= self.cam[0] + vw and b[3] <= self.cam[1] + vh:
                return
        fits = [z for z in ZOOMS if z <= max_zoom and bw * z <= CANVAS_W and bh * z <= CANVAS_H]
        self.zoom = fits[-1] if fits else ZOOMS[0]
        vw, vh = self.view_size()
        self.cam = [round((b[0] + b[2]) / 2 - vw / 2), round((b[1] + b[3]) / 2 - vh / 2)]

    @contextmanager
    def world_space(self):
        """While drawing the view, shift every placed unit by -cam so drawing code that works in
        absolute positions lands in view-surface pixels."""
        dx, dy = -self.cam[0], -self.cam[1]
        saved = [(eq, eq.pos) for eq in self.net.equipment if eq.pos is not None]
        for eq, pos in saved:
            eq.pos = (pos[0] + dx, pos[1] + dy)
        try:
            yield dx, dy
        finally:
            for eq, pos in saved:
                eq.pos = pos

    # -- hit testing -----------------------------------------------------

    def card_rect(self, index: int) -> pygame.Rect:
        y = INVENTORY.y + index * (theme.CARD_HEIGHT + theme.CARD_GAP) - self.scroll
        return pygame.Rect(INVENTORY.x, y, INVENTORY.width, theme.CARD_HEIGHT)

    def max_scroll(self) -> int:
        content = len(self.run.inventory) * (theme.CARD_HEIGHT + theme.CARD_GAP)
        return max(0, content - INVENTORY.height)

    def card_at(self, pos):
        if not INVENTORY.collidepoint(pos):
            return None
        for i, item in enumerate(self.run.inventory):
            if self.card_rect(i).collidepoint(pos):
                return item
        return None

    def in_canvas(self, pos) -> bool:
        return pos[0] < CANVAS_RIGHT and CANVAS_TOP <= pos[1] < CANVAS_BOTTOM

    def port_at(self, pos):
        for eq in self.net.equipment:
            for port in all_ports(eq):
                if pygame.Vector2(port_pos(port)).distance_to(pos) <= max(PORT_RADIUS + 3, 8 / self.zoom):
                    return port
        return None

    def equipment_at(self, pos):
        for eq in reversed(self.net.equipment):
            if rect_of(eq).inflate(6, 6).collidepoint(pos):
                return eq
        return None

    def pipe_at(self, pos):
        """Hit-test against the drawn routes (lanes and jumps included)."""
        for pipe, (path, _hops) in route_pipes(self.net.pipes, self.net.equipment).items():
            if any(dist_to_segment(pos, a, b) <= max(6, 6 / self.zoom) for a, b in zip(path, path[1:])):
                return pipe
        return None

    def hovered_pipe(self):
        """Pipe under the mouse, unless the mouse is on equipment, a port, or busy dragging/piping."""
        if self.result or self.drag or self.slider or self.pending or self.pan or not self.in_canvas(self.mouse):
            return None
        w = self.wmouse
        if self.equipment_at(w) or self.port_at(w):
            return None
        return self.pipe_at(w)

    def result_rect(self) -> pygame.Rect:
        rect = pygame.Rect(0, 0, 480, 250)
        rect.center = (CANVAS_RIGHT // 2, (CANVAS_TOP + CANVAS_BOTTOM) // 2)
        return rect

    def continue_rect(self) -> pygame.Rect:
        box = self.result_rect()
        return pygame.Rect(box.centerx - 140, box.bottom - 58, 280, 40)

    # -- actions -----------------------------------------------------------

    def toggle_run(self):
        self.running = not self.running
        self.idle = 0.0

    def cycle_speed(self):
        self.speed = SPEEDS[(SPEEDS.index(self.speed) + 1) % len(SPEEDS)]

    def restart(self):
        if self.run.restart():
            self.running = False
            self.result = None

    def return_to_inventory(self, eq, record=True):
        """Take a placed unit off the canvas: its pipes go, its contents are lost, settings are kept."""
        if eq is None or eq.fixed or eq not in self.net.equipment:
            return
        if record:
            self.history.record()
        for pipe in [p for p in self.net.pipes if eq in (p.out.equipment, p.into.equipment)]:
            pipe.empty()  # its contents are lost with the unit
        if self.pending and self.pending.equipment is eq:
            self.pending = None
        self.net.remove(eq)
        eq.pos = None
        eq.reset()
        self.run.inventory.append(eq)
        if self.selected is eq:
            self.selected = None

    def undo(self):
        if self.history.undo():
            self._after_history()

    def redo(self):
        if self.history.redo():
            self._after_history()

    def _after_history(self):
        self.pending = None
        self.drag = None
        if self.selected is not None and self.selected not in self.net.equipment:
            self.selected = None
        self.scroll = min(self.scroll, self.max_scroll())

    def legend_rect(self) -> pygame.Rect:
        height = 48 + 18 * len(self.run.chem.known(self.run.level))
        width = max(240, 20 + 35 * len(theme.SPECIES) + 40)  # one chip per species, "W WASTE" is wider
        return pygame.Rect(10, CANVAS_BOTTOM - height - 10, width, height)

    def tidy_up(self):
        """Auto-arrange the plant into left-to-right columns (one undo step)."""
        if self.drag:
            return
        moves = tidy(self.net, origin=self.run.feed.pos)
        if any(eq.pos != p for eq, p in moves.items()):
            self.history.record()
            for eq, p in moves.items():
                eq.pos = p
        self.fit_view(max_zoom=1.0)

    def say(self, text: str, ok: bool = True) -> None:
        self.toast = (text, ok, 3.0)

    def buy_part(self, part) -> None:
        eq = self.run.buy_part(part.key)
        if eq is None:
            self.say(f"Need ${part.price} for a {part.title.lower()}.", ok=False)
            return
        self.sell_mode = False
        self.scroll = self.max_scroll()  # show the new card
        self.say(f"Bought {eq.name} {part.title.lower()} for ${part.price}.")

    def toggle_sell(self) -> None:
        self.sell_mode = not self.sell_mode
        if self.sell_mode:
            self.say("Sell mode: click an inventory card to sell it for 50%.")

    def sell(self, eq) -> None:
        price = self.run.sell_price(eq)
        if self.run.sell(eq):
            self.say(f"Sold {eq.name} for ${price:,}.")
            self.scroll = min(self.scroll, self.max_scroll())
            if not self.run.inventory:
                self.sell_mode = False

    def nudge(self, eq, steps):
        if isinstance(eq, (Pump, Splitter)):
            eq.nudge(steps)

    def show_result(self, kind):
        run, c = self.run, self.run.contract
        if kind == "met":
            pay = run.complete_contract()
            title, button = f"CONTRACT {run.level} COMPLETE", "GO TO STORE"
            lines = [
                "BASE PAY".ljust(32) + f"${pay.base:>7,.0f}",
                f"PURITY BONUS ({pay.avg_purity:.1%} avg)".ljust(32) + f"+${pay.purity_bonus:>6,.0f}",
                f"OFF-SPEC FEE ({run.offspec_total:,.0f} GAL)".ljust(32) + f"-${pay.offspec_fee:>6,.0f}",
                f"SPILL FEE ({run.spill_total:,.0f} GAL)".ljust(32) + f"-${pay.spill_fee:>6,.0f}",
                "PAID".ljust(32) + f"${pay.total:>7,}",
            ]
            self.result = {"kind": kind, "title": title, "lines": lines, "button": button}
            self.running = False
            return
        lines = [
            f"ON-SPEC {o.species} (>={o.purity:.0%})  {o.delivered(out):,.0f} / {o.quantity_gal:,.0f} GAL"
            for o, out in zip(c.orders, run.products)
        ] + [
            f"OFF-SPEC REJECTED  {run.offspec_total:,.0f} GAL",
            f"SPILLED            {run.spill_total:,.0f} GAL",
        ]
        if run.restarts_left > 0:
            title, button = "OUT OF FEED", f"RESTART CONTRACT ({run.restarts_left} LEFT)"
            lines.append("Restart restocks feed and empties the plant.")
        else:
            title, button = "RUN OVER", "START A NEW RUN"
            lines.append(f"You reached contract {run.level}.")
        self.result = {"kind": kind, "title": title, "lines": lines, "button": button}
        self.running = False

    def on_continue(self):
        if self.result["kind"] == "met":
            from goop_sim.scenes.store import StoreScene

            self.game.change_scene(StoreScene(self.game, self.run))
        elif self.run.restarts_left > 0:
            self.restart()
        else:
            self.game.new_run()

    # -- input -------------------------------------------------------------

    def handle_event(self, event):
        if event.type == pygame.MOUSEMOTION:
            self.mouse = event.pos
            self.on_motion(event.pos)
        elif event.type == pygame.MOUSEBUTTONDOWN:
            if self.result:
                if event.button == 1 and self.continue_rect().collidepoint(event.pos):
                    self.on_continue()
            elif event.button == 1:
                self.on_left_down(event.pos)
            elif event.button == 2 and self.in_canvas(event.pos):
                self.pan = {"start": event.pos, "cam": list(self.cam), "moved": False}
            elif event.button == 3:
                self.on_right_down(event.pos)
        elif event.type == pygame.MOUSEBUTTONUP and event.button in (1, 2):
            if self.pan:
                self.pan = None
            elif event.button == 1:
                self.on_left_up(event.pos)
        elif event.type == pygame.MOUSEWHEEL and not self.result:
            if INVENTORY.collidepoint(self.mouse):
                self.scroll = max(0, min(self.max_scroll(), self.scroll - event.y * 30))
            elif self.in_canvas(self.mouse):
                eq = self.equipment_at(self.wmouse)
                if isinstance(eq, (Pump, Splitter)):
                    self.nudge(eq, event.y)  # wheel over a pump or splitter tunes it
                elif event.y:
                    self.zoom_at(self.mouse, 1 if event.y > 0 else -1)
            elif FACEPLATE.collidepoint(self.mouse):
                self.nudge(self.selected, event.y)
        elif event.type == pygame.KEYDOWN:
            ctrl = event.mod & pygame.KMOD_CTRL
            shift = event.mod & pygame.KMOD_SHIFT
            if self.result:
                if event.key == pygame.K_RETURN:
                    self.on_continue()
            elif ctrl and event.key == pygame.K_z:
                self.redo() if shift else self.undo()
            elif ctrl and event.key == pygame.K_y:
                self.redo()
            elif event.key == pygame.K_ESCAPE:
                self.pending = None
                self.selected = None
                self.sell_mode = False
            elif event.key == pygame.K_SPACE:
                self.toggle_run()
            elif event.key == pygame.K_f:
                self.cycle_speed()
            elif event.key == pygame.K_t:
                self.tidy_up()
            elif event.key in (pygame.K_h, pygame.K_HOME):
                self.fit_view(max_zoom=1.0)
            elif event.key in (pygame.K_EQUALS, pygame.K_PLUS, pygame.K_KP_PLUS):
                self.zoom_at((CANVAS_W / 2, CANVAS_TOP + CANVAS_H / 2), 1)
            elif event.key in (pygame.K_MINUS, pygame.K_KP_MINUS):
                self.zoom_at((CANVAS_W / 2, CANVAS_TOP + CANVAS_H / 2), -1)
            elif event.key in (pygame.K_DELETE, pygame.K_BACKSPACE):
                target = self.selected
                if target is None and self.in_canvas(self.mouse):
                    target = self.equipment_at(self.wmouse)
                self.return_to_inventory(target)
            elif event.key in _PAN_KEYS and not (event.key in _ARROWS and isinstance(self.selected, (Pump, Splitter))):
                dx, dy = _PAN_KEYS[event.key]
                self.pan_by(dx * PAN_STEP, dy * PAN_STEP)
            elif event.key in (pygame.K_UP, pygame.K_RIGHT):
                self.nudge(self.selected, 1)  # arrows tune the selected pump/splitter
            elif event.key in (pygame.K_DOWN, pygame.K_LEFT):
                self.nudge(self.selected, -1)

    def on_left_down(self, pos):
        for rect, on_click, on_drag in self.controls:
            if rect.collidepoint(pos):
                on_click(pos)
                self.slider = on_drag
                return
        if self.in_canvas(pos):
            screen, pos = pos, self.to_world(pos)
            port = self.port_at(pos)
            if port:
                if self.pending is None:
                    if not self.net.pipe_at(port):
                        self.pending = port
                else:
                    before = self.history.snapshot()
                    if self.net.connect(self.pending, port):
                        self.history.push(before)
                    self.pending = None
                return
            self.pending = None
            eq = self.equipment_at(pos)
            if eq is None:
                self.selected = None
                self.pan = {"start": screen, "cam": list(self.cam), "moved": False}  # drag empty space to pan
            elif eq.fixed:
                self.selected = eq
            else:
                self.drag = {
                    "eq": eq,
                    "offset": (eq.pos[0] - pos[0], eq.pos[1] - pos[1]),
                    "start": screen,
                    "moved": False,
                    "from_inventory": False,
                    "before": self.history.snapshot(),  # undo point, kept only if the drag changes something
                }
            return
        item = self.card_at(pos)
        if item and self.sell_mode:
            self.sell(item)
            return
        if item:
            self.drag = {
                "eq": item,
                "offset": (0, 0),
                "start": pos,
                "moved": False,
                "from_inventory": True,
                "pos": pos,
                "before": self.history.snapshot(),
            }

    def on_right_down(self, pos):
        if self.pending:
            self.pending = None
            return
        if not self.in_canvas(pos):
            return
        pos = self.to_world(pos)
        eq = self.equipment_at(pos)
        if eq:
            self.return_to_inventory(eq)
            return
        pipe = self.pipe_at(pos)
        if pipe:
            self.history.record()
            self.net.disconnect(pipe)
            pipe.empty()

    def on_motion(self, pos):
        if self.slider:
            self.slider(pos)
            return
        if self.pan:
            p = self.pan
            if pygame.Vector2(pos).distance_to(p["start"]) > CLICK_SLOP:
                p["moved"] = True
            self.cam = list(p["cam"])
            self.pan_by(p["start"][0] - pos[0], p["start"][1] - pos[1])
            return
        d = self.drag
        if not d:
            return
        if pygame.Vector2(pos).distance_to(d["start"]) > CLICK_SLOP:
            d["moved"] = True
        if not d["moved"]:
            return
        if d["from_inventory"]:
            d["pos"] = pos  # screen position; drawn and dropped in world coordinates
        else:
            w = self.to_world(pos)
            d["eq"].pos = (w[0] + d["offset"][0], w[1] + d["offset"][1])

    def on_left_up(self, pos):
        self.slider = None
        d = self.drag
        if not d:
            return
        self.drag = None
        eq = d["eq"]
        if not d["moved"]:
            if not d["from_inventory"]:
                self.selected = eq
            return
        if not self.in_canvas(pos):
            if not d["from_inventory"]:
                self.history.push(d["before"])  # undo puts it back where the drag started
                self.return_to_inventory(eq, record=False)
            return
        w = self.to_world(pos)
        target = snap((w[0] + d["offset"][0], w[1] + d["offset"][1]))
        if d["from_inventory"] or target != dict(d["before"][0]).get(eq):
            self.history.push(d["before"])
        if d["from_inventory"]:
            self.run.inventory.remove(eq)
            self.net.add(eq)
            self.scroll = min(self.scroll, self.max_scroll())
        eq.pos = target
        self.selected = eq

    # -- loop --------------------------------------------------------------

    def update(self, dt):
        self.t += dt
        text, ok, left = self.toast
        if left > 0:
            self.toast = (text, ok, left - dt)
        if self.result or not self.running:
            return
        sim_dt = dt * SIM_SPEED * self.speed
        steps = max(1, math.ceil(sim_dt / MAX_SUBSTEP))
        moved = 0.0
        for _ in range(steps):
            self.net.step(sim_dt / steps)
            moved += self.net.moved_gal
            if self.run.met:
                self.show_result("met")
                return
        self.idle = 0.0 if moved > 1e-6 else self.idle + dt
        if self.run.feed_empty and self.idle >= IDLE_END:
            self.show_result("dry")

    # -- drawing -----------------------------------------------------------

    def pipe_color(self, pipe):
        """Overall color of what a pipe holds (or last carried, for a pipe with no holdup)."""
        held = Stream()
        for slug in pipe.slugs:
            held.add(slug)
        return widgets.blend(held) or widgets.blend(pipe.carried)

    def draw(self, surface):
        self.controls = []
        surface.fill(theme.BACKGROUND)
        net = self.net
        hovered = self.hovered_pipe()
        hover_eq = self.equipment_at(self.wmouse) if self.in_canvas(self.mouse) else None

        # The canvas: world drawn into a view surface, then scaled to the canvas area.
        vw, vh = self.view_size()
        if self._view is None or self._view.get_size() != (vw, vh):
            self._view = pygame.Surface((vw, vh))
        view = self._view
        view.blit(self.grid, (-(self.cam[0] % GRID), -(self.cam[1] % GRID)))
        with self.world_space() as (dx, dy):
            self.draw_world(view, hovered, dx, dy)
        if self.zoom == 1.0:
            surface.blit(view, (0, CANVAS_TOP), pygame.Rect(0, 0, CANVAS_W, CANVAS_H))
        else:
            scaled = pygame.transform.smoothscale(view, (round(vw * self.zoom), round(vh * self.zoom)))
            surface.blit(scaled, (0, CANVAS_TOP), pygame.Rect(0, 0, CANVAS_W, CANVAS_H))
        self.draw_legend(surface)

        self.draw_panel(surface)
        self.draw_header(surface)
        self.draw_softkeys(surface)

        d = self.drag
        if d and d["moved"] and d["from_inventory"] and not self.in_canvas(d["pos"]):
            widgets.draw_equipment(surface, self.font, d["eq"], pos=d["pos"], ports=False)

        if self.result:
            self.draw_result(surface)
        elif not self.drag and not self.slider and not self.pan:
            part = self.part_at(self.mouse)
            if part is not None:
                widgets.draw_tooltip(surface, self.font, self.mouse, [f"{part.title.upper()}  ${part.price}", part.blurb, "Click to buy; it goes to the inventory."])
                return
            hover = hover_eq if self.in_canvas(self.mouse) else (None if self.sell_mode else self.card_at(self.mouse))
            if hover and hover is not self.selected:
                lines = widgets.details(hover)
                spilled = net.spilled_by(hover) if hover in net.equipment else 0.0
                if spilled > 0.5:
                    lines = [*lines, f"SPILLED HERE {spilled:,.0f} GAL"]
                widgets.draw_tooltip(surface, self.font, self.mouse, lines)
            elif hovered:
                lines = widgets.pipe_details(hovered, net.last_dt, self.running)
                widgets.draw_tooltip(surface, self.font, self.mouse, lines)

    def draw_world(self, surface, hovered, dx, dy):
        """Pipes, units, alarms and the pipe being drawn, in view-surface pixels (units already
        shifted by (dx, dy) = -cam)."""
        net = self.net
        routes = route_pipes(net.pipes, net.equipment)
        colors = {pipe: self.pipe_color(pipe) for pipe in net.pipes}
        flowing = self.running and net.last_dt > 0
        for pipe, (path, _hops) in routes.items():
            gpm = pipe.carried.total() * 60 / net.last_dt if flowing else 0.0
            widgets.draw_pipe(surface, path, widgets.pipe_fill(pipe), gpm, self.t, pipe is hovered)
        for pipe, (_path, hops) in routes.items():  # jumps go on top of the pipes they cross
            for arc in hops:
                widgets.draw_hop(surface, arc, colors[pipe], pipe is hovered)
        for eq in net.equipment:
            hot = self.pending if self.pending and self.pending.equipment is eq else None
            spec = eq.spec if isinstance(eq, Outlet) else None
            widgets.draw_equipment(surface, self.font, eq, highlight=hot, selected=eq is self.selected, spec=spec)
        self.draw_spills(surface)
        wx, wy = self.wmouse
        if self.pending:
            pygame.draw.line(surface, theme.PORT_HOT, port_pos(self.pending), (wx + dx, wy + dy), 2)
        d = self.drag
        if d and d["moved"] and d["from_inventory"] and self.in_canvas(d["pos"]):
            gx, gy = self.to_world(d["pos"])
            widgets.draw_equipment(surface, self.font, d["eq"], pos=(gx + dx, gy + dy), ports=False)

    def draw_spills(self, surface):
        """Alarm wherever liquid spilled last step: a red drip and readout at an open outlet, a
        flashing red frame and readout on a full tank, stopped pump or tank-less loop."""
        net = self.net
        if net.last_dt <= 0:
            return
        flash = int(self.t * 3) % 2 == 0
        for key, stream in net.spills.items():
            gpm = stream.total() * 60 / net.last_dt
            if isinstance(key, Port):
                if key.equipment not in net.equipment or net.pipe_at(key):
                    continue  # piped up since
                x, y = port_pos(key)
                color = widgets.blend(stream) or theme.ALARM
                for i in range(4):  # drops falling from the open outlet into a puddle
                    k = (self.t * 1.4 + i / 4) % 1.0
                    pygame.draw.circle(surface, color, (x + 4 + 6 * k, y + 6 + 34 * k * k), 4.5 - 1.5 * k)
                puddle = pygame.Rect(0, 0, 30 + 4 * math.sin(self.t * 4), 8)
                puddle.center = (x + 10, y + 42)
                pygame.draw.ellipse(surface, color, puddle)
                pygame.draw.ellipse(surface, theme.ALARM, puddle, 1)
                pygame.draw.circle(surface, theme.ALARM, (x, y), PORT_RADIUS + 3, 2)
                widgets.draw_value_box(surface, self.font, (x + 58, y + 8), f"SPILL {gpm:,.0f} GPM", theme.ALARM, theme.ALARM)
            else:
                if key not in net.equipment:
                    continue
                rect = rect_of(key)
                if flash:
                    pygame.draw.rect(surface, theme.ALARM, rect.inflate(12, 12), 2)
                # Below the unit's readouts, or above its tag when that would run off the canvas.
                y = rect.bottom + 54
                widgets.draw_value_box(surface, self.font, (rect.centerx, y), f"SPILL {gpm:,.0f} GPM", theme.ALARM, theme.ALARM)
                widgets.draw_text(surface, self.font, (rect.centerx, y + 18), net.spill_reason(key), theme.ALARM)

    def draw_header(self, surface):
        run, c = self.run, self.run.contract
        pygame.draw.rect(surface, theme.PANEL, (0, 0, W, CANVAS_TOP))
        pygame.draw.line(surface, theme.PANEL_EDGE, (0, CANVAS_TOP - 1), (W, CANVAS_TOP - 1))
        widgets.draw_text(surface, self.mid, (14, CANVAS_TOP // 2), f"CONTRACT {run.level}", theme.TAG_TEXT, "midleft")
        # One block per order: product and purity spec, progress bar, gallons on-spec so far.
        x = 130
        width = 250 if len(c.orders) > 1 else 420
        for order, outlet in zip(c.orders, run.products):
            color = theme.SPECIES.get(order.species, theme.OK)
            label = widgets.draw_text(surface, self.mid, (x, CANVAS_TOP // 2), f"{order.species} {order.purity:.0%}+", color, "midleft")
            done = order.delivered(outlet)
            bar = pygame.Rect(label.right + 8, 13, width - (label.width + 8) - 92, 14)
            widgets.draw_bar(surface, bar, done / order.quantity_gal, color)
            text = theme.OK if done >= order.quantity_gal else theme.VALUE_TEXT
            widgets.draw_text(surface, self.font, (bar.right + 6, bar.centery), f"{done:,.0f}/{order.quantity_gal:,.0f}", text, "midleft")
            x += width
        rej, spill = run.offspec_total, run.spill_total
        cash = widgets.draw_text(surface, self.mid, (W - 14, CANVAS_TOP // 2), f"${run.money:,}", theme.WARN, "midright")
        est = run.preview_payout().total
        waste = f"OFF-SPEC {rej:,.0f}  SPILL {spill:,.0f}  EST PAY ${est:,}"
        color = theme.ALARM if rej > 0.5 or spill > 0.5 else theme.TEXT
        widgets.draw_text(surface, self.font, (cash.left - 18, CANVAS_TOP // 2), waste, color, "midright")

    def draw_panel(self, surface):
        pygame.draw.rect(surface, theme.PANEL, (CANVAS_RIGHT, CANVAS_TOP, theme.PANEL_WIDTH, CANVAS_BOTTOM - CANVAS_TOP))
        pygame.draw.line(surface, theme.PANEL_EDGE, (CANVAS_RIGHT, CANVAS_TOP), (CANVAS_RIGHT, CANVAS_BOTTOM))
        widgets.draw_text(surface, self.mid, (CANVAS_RIGHT + 12, CANVAS_TOP + 14), "INVENTORY", theme.TAG_TEXT, "midleft")
        if self.max_scroll():
            widgets.draw_text(surface, self.font, (W - 12, CANVAS_TOP + 14), "wheel to scroll", theme.MUTED, "midright")
        surface.set_clip(INVENTORY)
        for i, item in enumerate(self.run.inventory):
            if self.drag and self.drag["eq"] is item and self.drag["moved"]:
                continue
            rect = self.card_rect(i)
            widgets.draw_card(surface, self.font, rect, item)
            if self.sell_mode:
                veil = pygame.Surface(rect.size, pygame.SRCALPHA)
                veil.fill((90, 10, 10, 150) if rect.collidepoint(self.mouse) else (40, 0, 0, 110))
                surface.blit(veil, rect.topleft)
                widgets.draw_text(surface, self.mid, (rect.right - 10, rect.centery), f"SELL ${self.run.sell_price(item):,}", theme.ALARM, "midright")
        surface.set_clip(None)
        if not self.run.inventory:
            widgets.draw_text(surface, self.font, INVENTORY.center, "(all equipment placed)", theme.MUTED)
        text, ok, left = self.toast
        if left > 0:  # notice from the parts bin / sell mode, over the bottom of the inventory
            lines = widgets.wrap(self.font, text, INVENTORY.width - 16)[:2]
            box = pygame.Rect(INVENTORY.x, INVENTORY.bottom - 10 - 16 * len(lines), INVENTORY.width, 10 + 16 * len(lines))
            pygame.draw.rect(surface, theme.VALUE_BOX, box)
            pygame.draw.rect(surface, theme.OK if ok else theme.ALARM, box, 1)
            for k, line in enumerate(lines):
                widgets.draw_text(surface, self.font, (box.x + 8, box.y + 5 + 16 * k), line, theme.OK if ok else theme.ALARM, "topleft")
        self.draw_parts(surface)
        self.draw_faceplate(surface)

    def part_rect(self, i: int) -> pygame.Rect:
        w = (PARTS.width - 8 - 4 * 4) // 5
        return pygame.Rect(PARTS.x + 4 + i * (w + 4), PARTS.y + 20, w, PARTS.height - 24)

    def part_at(self, pos):
        for i, part in enumerate(PART_LIST):
            if self.part_rect(i).collidepoint(pos):
                return part
        return None

    def draw_parts(self, surface):
        """Parts bin: basic units at fixed prices any time, and a SELL toggle for the inventory."""
        widgets.draw_frame(surface, self.font, PARTS, "PARTS BIN")
        for i, part in enumerate(PART_LIST):
            r = self.part_rect(i)
            can = part.price <= self.run.money
            hot = r.collidepoint(self.mouse)
            pygame.draw.rect(surface, theme.CARD, r)
            pygame.draw.rect(surface, theme.TAG_TEXT if hot and can else theme.CARD_EDGE, r, 1)
            icon = pygame.Rect(r.x + 4, r.y + 3, r.width - 8, r.height - 20)
            widgets.draw_icon(surface, _PART_ICONS[part.key], icon)
            widgets.draw_text(surface, self.font, (r.centerx, r.bottom - 8), f"${part.price}", theme.WARN if can else theme.MUTED)
            self.controls.append((r, lambda _p, part=part: self.buy_part(part), None))
        sell = self.part_rect(len(PART_LIST))
        widgets.draw_button(surface, self.font, sell, "SELL", theme.KEY_DANGER if self.sell_mode else theme.KEY)
        self.controls.append((sell, lambda _p: self.toggle_sell(), None))

    def draw_faceplate(self, surface):
        rect, eq = FACEPLATE, self.selected
        widgets.draw_frame(surface, self.font, rect, f"FACEPLATE  {eq.name}" if eq else "FACEPLATE")
        x, y, w = rect.x + 10, rect.y + 28, rect.width - 20
        if eq is not None and not eq.fixed:
            # small "return to inventory" key in the title strip
            back = pygame.Rect(rect.right - 92, rect.y + 2, 88, 16)
            widgets.draw_button(surface, self.font, back, "TO INV [DEL]", theme.KEY_DANGER)
            self.controls.append((back, lambda _p, e=eq: self.return_to_inventory(e), None))
        if eq is None:
            for i, line in enumerate(["Click a unit to inspect", "and tune it here.", "", "Wheel over a pump or", "splitter to adjust it."]):
                widgets.draw_text(surface, self.font, (x, y + 4 + i * 18), line, theme.MUTED, "topleft")
            return
        if isinstance(eq, Pump):
            btn = pygame.Rect(x, y, 104, 28)
            fill, label = (theme.KEY_ACTIVE, "RUNNING") if eq.running else (theme.KEY_DANGER, "STOPPED")
            widgets.draw_button(surface, self.font, btn, label, fill)
            self.controls.append((btn, lambda _p, p=eq: p.toggle(), None))
            widgets.draw_value_box(surface, self.font, (btn.right + 52, btn.centery), f"PV {eq.flow_gpm:4.0f}")
            self._slider(
                surface,
                y + 42,
                f"SETPOINT {eq.setpoint_gpm:.0f} GPM",
                (eq.setpoint_gpm - eq.min_gpm) / max(1e-9, eq.max_gpm - eq.min_gpm),
                f"{eq.min_gpm:.0f}",
                f"{eq.max_gpm:.0f}",
                lambda f, p=eq: p.set_setpoint(round((p.min_gpm + f * (p.max_gpm - p.min_gpm)) / 5) * 5),
                eq,
                f"STEP {eq.step_gpm:.0f}",
            )
        elif isinstance(eq, Splitter):
            widgets.draw_text(surface, self.font, (x, y + 6), "Share of flow to TOP outlet", theme.MUTED, "topleft")
            self._slider(
                surface,
                y + 42,
                f"TOP {eq.ratio:.0%}  /  BTM {1 - eq.ratio:.0%}",
                eq.ratio,
                "0%",
                "100%",
                lambda f, s=eq: s.set_ratio(f),
                eq,
                "STEP 5%",
            )
        else:
            for i, line in enumerate(widgets.details(eq)[1:9]):
                widgets.draw_text(surface, self.font, (x, y + i * 18), line, theme.TEXT, "topleft")

    def _slider(self, surface, y, label, fraction, lo, hi, set_fraction, eq, step_text):
        x, w = FACEPLATE.x + 10, FACEPLATE.width - 20
        widgets.draw_text(surface, self.mid, (x, y), label, theme.VALUE_TEXT, "topleft")
        bar = pygame.Rect(x, y + 24, w, 18)
        widgets.draw_bar(surface, bar, fraction, theme.TAG_TEXT)
        knob = pygame.Rect(0, 0, 6, 24)
        knob.center = (bar.x + round(bar.width * fraction), bar.centery)
        pygame.draw.rect(surface, theme.TEXT, knob)
        widgets.draw_text(surface, self.font, (x, bar.bottom + 4), lo, theme.MUTED, "topleft")
        widgets.draw_text(surface, self.font, (x + w, bar.bottom + 4), hi, theme.MUTED, "topright")

        def drag(pos, bar=bar):
            set_fraction(max(0.0, min(1.0, (pos[0] - bar.x) / bar.width)))

        self.controls.append((bar.inflate(0, 10), drag, drag))
        minus = pygame.Rect(x, bar.bottom + 26, 56, 30)
        plus = pygame.Rect(x + w - 56, bar.bottom + 26, 56, 30)
        widgets.draw_button(surface, self.mid, minus, "-")
        widgets.draw_button(surface, self.mid, plus, "+")
        widgets.draw_text(surface, self.font, (x + w // 2, minus.centery), step_text, theme.MUTED)
        self.controls.append((minus, lambda _p: eq.nudge(-1), None))
        self.controls.append((plus, lambda _p: eq.nudge(1), None))

    def draw_softkeys(self, surface):
        top = CANVAS_BOTTOM
        pygame.draw.rect(surface, theme.PANEL, (0, top, W, H - top))
        pygame.draw.line(surface, theme.PANEL_EDGE, (0, top), (W, top))
        x = 8
        keys = [
            ("PAUSE  [SPACE]" if self.running else "RUN  [SPACE]", self.toggle_run, theme.KEY_ACTIVE if self.running else theme.KEY, 160),
            (f"SPEED {self.speed}x  [F]", self.cycle_speed, theme.KEY, 130),
            (
                f"RESTART ({self.run.restarts_left})",
                self.restart,
                theme.KEY if self.run.restarts_left else theme.KEY_DISABLED,
                140,
            ),
            ("UNDO ^Z", self.undo, theme.KEY if self.history.undo_stack else theme.KEY_DISABLED, 80),
            ("REDO ^Y", self.redo, theme.KEY if self.history.redo_stack else theme.KEY_DISABLED, 80),
            ("TIDY  [T]", self.tidy_up, theme.KEY, 90),
            ("FIT  [H]", lambda: self.fit_view(max_zoom=1.0), theme.KEY, 80),
        ]
        for label, action, fill, width in keys:
            rect = pygame.Rect(x, top + 6, width, H - top - 12)
            widgets.draw_button(surface, self.font, rect, label, fill)
            self.controls.append((rect, lambda _p, a=action: a(), None))
            x += width + 8
        state = "RUNNING" if self.running else "PAUSED"
        img = widgets.draw_text(surface, self.font, (x + 8, top + 14), state, theme.OK if self.running else theme.MUTED, "midleft")
        widgets.draw_text(surface, self.font, (img.right + 14, top + 14), f"ZOOM {self.zoom:.0%}", theme.TAG_TEXT, "midleft")
        hint = "Wheel zoom | drag/WASD pan | Del: to inventory"
        widgets.draw_text(surface, self.font, (x + 8, top + 33), hint, theme.MUTED, "midleft")

    def draw_legend(self, surface):
        reactions = self.run.chem.known(self.run.level)
        rect = self.legend_rect()
        widgets.draw_frame(surface, self.font, rect, "REACTIONS")
        for i, reaction in enumerate(reactions):
            widgets.draw_text(surface, self.font, (rect.x + 10, rect.y + 26 + i * 18), reaction.label, theme.TEXT, "topleft")
        x = rect.x + 10
        for species, color in theme.SPECIES.items():
            chip = pygame.Rect(x, rect.bottom - 20, 12, 12)
            pygame.draw.rect(surface, color, chip)
            label = f"{species} WASTE" if species == self.run.chem.waste else species
            widgets.draw_text(surface, self.font, (chip.right + 4, chip.centery), label, theme.TEXT, "midleft")
            x += 35

    def draw_result(self, surface):
        shade = pygame.Surface(surface.get_size(), pygame.SRCALPHA)
        shade.fill(theme.OVERLAY_SHADE)
        surface.blit(shade, (0, 0))
        box = self.result_rect()
        good = self.result["kind"] == "met"
        pygame.draw.rect(surface, theme.PANEL, box)
        pygame.draw.rect(surface, theme.OK if good else theme.ALARM, box, 2)
        widgets.draw_text(surface, self.big, (box.centerx, box.y + 32), self.result["title"], theme.OK if good else theme.ALARM)
        y = box.y + 70
        for line in self.result["lines"]:
            widgets.draw_text(surface, self.font, (box.x + 40, y), line, theme.TEXT, "topleft")
            y += 20
        widgets.draw_button(surface, self.mid, self.continue_rect(), self.result["button"], theme.KEY_ACTIVE if good else theme.KEY)
