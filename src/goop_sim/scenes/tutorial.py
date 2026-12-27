"""Click-through guidance for the tutorial (run/tutorial.py), drawn over the PlayScene during
the mission (`make_steps`) and over the StoreScene after it (`make_store_steps`).

Each step is a short note with what it points at (pulsing frames around inventory cards, units,
ports, the order, the legend or a softkey). A step that teaches an action waits for the player
to do it and moves on by itself; a step that only explains has a NEXT button (or Enter). Steps
already done (a unit placed early, say) are skipped. EXIT TUTORIAL goes back to the title screen;
the store's last step starts a real run.
"""

import math
from collections.abc import Callable
from dataclasses import dataclass

import pygame

from goop_sim.run.tutorial import needed_offer, piped, placed, unit
from goop_sim.scenes import play, store
from goop_sim.sim.equipment import Pump, Reactor, Separator
from goop_sim.sim.network import Port
from goop_sim.ui import theme, widgets
from goop_sim.ui.geometry import port_pos, rect_of

BOX_W = 410
PAD = 14
LINE = 17
BUTTON_H = 28
MARGIN = 12


@dataclass
class Step:
    title: str
    text: Callable[["Guide"], str]
    targets: Callable[["Guide"], list[pygame.Rect]]
    done: Callable[["Guide"], bool] | None = None  # None: a NEXT step


class Guide:
    """Steps over `scene`: the mission's over a PlayScene, the store's over a StoreScene."""

    def __init__(self, scene, steps: list[Step] | None = None):
        self.scene = scene
        self.in_store = isinstance(scene, store.StoreScene)
        self.index = 0
        self.t = 0.0
        self.mouse = (0, 0)
        self.steps = steps if steps is not None else (make_store_steps() if self.in_store else make_steps())

    # -- the run's pieces ---------------------------------------------------

    @property
    def run(self):
        return self.scene.run

    @property
    def pump(self):
        return unit(self.run, Pump)

    @property
    def reactor(self):
        return unit(self.run, Reactor)

    @property
    def column(self):
        return unit(self.run, Separator)

    # -- where things are on screen ----------------------------------------

    def where(self, eq) -> list[pygame.Rect]:
        """A unit's inventory card, or its outline on the canvas."""
        if eq in self.run.inventory:
            return [self.scene.card_rect(self.run.inventory.index(eq))]
        if eq in self.run.net.equipment and eq.pos is not None:
            r = rect_of(eq)
            x, y = self.scene.to_screen(r.topleft)
            z = self.scene.zoom
            return [pygame.Rect(round(x), round(y), round(r.width * z), round(r.height * z))]
        return []

    def port(self, eq, kind: str, index: int = 0) -> list[pygame.Rect]:
        """A port on the canvas, or the unit's card while it is still in the inventory."""
        if eq not in self.run.net.equipment or eq.pos is None:
            return self.where(eq)
        x, y = self.scene.to_screen(port_pos(Port(eq, kind, index)))
        rect = pygame.Rect(0, 0, 26, 26)
        rect.center = (round(x), round(y))
        return [rect]

    def header(self) -> list[pygame.Rect]:
        return [pygame.Rect(124, 4, 430, play.CANVAS_TOP - 8)]

    # -- progress -----------------------------------------------------------

    @property
    def step(self) -> Step | None:
        return self.steps[self.index] if self.index < len(self.steps) else None

    def advance(self) -> None:
        if self.in_store and self.index == len(self.steps) - 1:
            self.scene.game.new_run()  # the store's last step: START A RUN
            return
        self.index = min(len(self.steps), self.index + 1)

    def back(self) -> None:
        self.index = max(0, self.index - 1)
        while (
            self.index > 0 and self.steps[self.index].done is not None and self.steps[self.index].done(self)
        ):
            self.index -= 1  # back skips over actions already done

    def update(self, dt: float) -> None:
        self.t += dt
        while self.step is not None and self.step.done is not None and self.step.done(self):
            self.advance()

    # -- layout -------------------------------------------------------------

    def lines(self) -> list[str]:
        return widgets.wrap(self.scene.font, self.step.text(self), BOX_W - 2 * PAD)

    def box(self) -> pygame.Rect:
        """The note, on the canvas where it covers none of what it points at."""
        h = 40 + LINE * len(self.lines()) + 12 + BUTTON_H + PAD
        avoid = [r.inflate(16, 16) for r in self.step.targets(self)]
        if self.in_store:  # over the store's own panels, wherever the step isn't pointing
            right = store.W - BOX_W - MARGIN
            spots = [
                (right, store.SELL.y + 30),
                (store.GRID.x + 10, store.GRID.bottom - h - 10),
                (store.GRID.x + 10, store.GRID.y + 10),
                (right, store.SELL.bottom - h - 10),
                ((store.W - BOX_W) // 2, (store.H - h) // 2),
            ]
        else:
            top, bottom = play.CANVAS_TOP + MARGIN, play.CANVAS_BOTTOM - h - MARGIN
            mid = (play.CANVAS_RIGHT - BOX_W) // 2
            spots = [
                (mid, top),
                (play.CANVAS_RIGHT - BOX_W - MARGIN, bottom),
                (play.CANVAS_RIGHT - BOX_W - MARGIN, top),
                (MARGIN, top),
                (mid, bottom),
            ]
            avoid.append(self.scene.legend_rect())
        for x, y in spots:
            rect = pygame.Rect(x, y, BOX_W, h)
            if not any(rect.colliderect(a) for a in avoid):
                return rect
        return pygame.Rect(spots[-1][0], spots[-1][1], BOX_W, h)

    def next_rect(self) -> pygame.Rect:
        b = self.box()
        return pygame.Rect(b.right - PAD - 110, b.bottom - PAD - BUTTON_H, 110, BUTTON_H)

    def back_rect(self) -> pygame.Rect:
        r = self.next_rect()
        return pygame.Rect(r.x - 8 - 80, r.y, 80, BUTTON_H)

    def exit_rect(self) -> pygame.Rect:
        b = self.box()
        return pygame.Rect(b.x + PAD, b.bottom - PAD - BUTTON_H, 130, BUTTON_H)

    # -- input --------------------------------------------------------------

    def handle_event(self, event) -> bool:
        """True if the guide used the event (its buttons, Enter, a click on the note)."""
        if self.step is None:
            return False
        if event.type == pygame.MOUSEMOTION:
            self.mouse = event.pos
            return False
        if event.type == pygame.KEYDOWN and event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            if self.step.done is None:
                self.advance()
            return True  # never passed on: in the store Enter would leave for the next contract
        if event.type == pygame.MOUSEBUTTONDOWN and self.box().collidepoint(event.pos):
            if event.button == 1:
                if self.exit_rect().collidepoint(event.pos):
                    self.scene.game.to_title()
                elif self.step.done is None and self.next_rect().collidepoint(event.pos):
                    self.advance()
                elif self.index > 0 and self.back_rect().collidepoint(event.pos):
                    self.back()
            return True  # the note covers the canvas under it
        return False

    # -- drawing ------------------------------------------------------------

    def draw(self, surface) -> None:
        step = self.step
        if step is None:
            return
        scene = self.scene
        pulse = 0.5 + 0.5 * math.sin(self.t * 5)
        color = widgets.mix(theme.WARN, (255, 255, 255), 0.4 * pulse)
        targets = step.targets(self)
        for rect in targets:
            pygame.draw.rect(surface, color, rect.inflate(8 + 6 * pulse, 8 + 6 * pulse), 3, border_radius=6)
        box = self.box()
        if targets:  # a thin leader from the note to the first thing it points at
            aim = targets[0].center
            start = (
                min(max(aim[0], box.left), box.right),
                box.bottom if aim[1] > box.bottom else box.top if aim[1] < box.top else box.centery,
            )
            pygame.draw.line(surface, theme.WARN, start, aim, 1)
        shade = pygame.Surface(box.size, pygame.SRCALPHA)
        shade.fill((*theme.PANEL, 240))
        surface.blit(shade, box.topleft)
        pygame.draw.rect(surface, theme.WARN, box, 2)
        widgets.draw_text(
            surface,
            scene.font,
            (box.x + PAD, box.y + 16),
            f"TUTORIAL  {self.index + 1}/{len(self.steps)}",
            theme.MUTED,
            "midleft",
        )
        widgets.draw_text(
            surface, scene.mid, (box.right - PAD, box.y + 16), step.title, theme.WARN, "midright"
        )
        for i, line in enumerate(self.lines()):
            widgets.draw_text(
                surface, scene.font, (box.x + PAD, box.y + 36 + i * LINE), line, theme.TEXT, "topleft"
            )
        hot = theme.TAG_TEXT
        exit_rect = self.exit_rect()
        widgets.draw_button(
            surface,
            scene.font,
            exit_rect,
            "EXIT TUTORIAL",
            theme.KEY,
            edge=hot if exit_rect.collidepoint(self.mouse) else theme.KEY_EDGE,
        )
        if self.index > 0:
            back = self.back_rect()
            widgets.draw_button(
                surface,
                scene.font,
                back,
                "BACK",
                theme.KEY,
                edge=hot if back.collidepoint(self.mouse) else theme.KEY_EDGE,
            )
        nxt = self.next_rect()
        if step.done is None:
            last = self.index == len(self.steps) - 1
            label = "NEXT  [ENTER]" if not last else "START A RUN" if self.in_store else "FINISH"
            widgets.draw_button(
                surface,
                scene.font,
                nxt,
                label,
                theme.KEY_ACTIVE,
                edge=hot if nxt.collidepoint(self.mouse) else theme.KEY_EDGE,
            )
        else:
            dots = "." * (1 + int(self.t * 2) % 3)
            widgets.draw_text(
                surface, scene.font, (nxt.x + 18, nxt.centery), f"WAITING{dots}", theme.MUTED, "midleft"
            )


def make_steps() -> list[Step]:
    """The tutorial, in order. Texts and targets are looked up live (units move, cards shift)."""

    def order(g):
        o = g.run.contract.orders[0]
        return o

    return [
        Step(
            "WELCOME",
            lambda g: (
                "You run a small chemical plant. Each contract asks for a product at a purity; you build and tune "
                "a plant from your equipment cards to make it. This tutorial walks you through one easy contract."
            ),
            lambda g: [],
        ),
        Step(
            "THE ORDER",
            lambda g: (
                f"Up top is the order: {order(g).quantity_gal:,.0f} gallons of {order(g).species} at "
                f"{order(g).purity:.0%} or purer, delivered to PRODUCT. The bar fills as on-spec product arrives."
            ),
            lambda g: g.header(),
        ),
        Step(
            "THE CHEMISTRY",
            lambda g: (
                "REACTIONS lists what your reactors can do: A → B turns raw A into B. The ladder under it is the "
                "boiling order: B is lighter than A (alpha 3, an easy split), so a column can pull them apart."
            ),
            lambda g: [g.scene.legend_rect()],
        ),
        Step(
            "INLETS AND OUTLETS",
            lambda g: (
                "FEED A on the left supplies raw A. On the right, PRODUCT grades what arrives against the order "
                "(off-spec is rejected), and WASTE takes everything else. They are fixed; the rest is up to you."
            ),
            lambda g: g.where(g.run.feed) + g.where(g.run.product) + g.where(g.run.waste),
        ),
        Step(
            "PLACE THE PUMP",
            lambda g: (
                f"Your equipment cards are in the INVENTORY. Drag the pump {g.pump.name} onto the canvas, a little "
                "to the right of FEED A. Pumps draw liquid from a feed or tank and push it on."
            ),
            lambda g: g.where(g.pump),
            lambda g: placed(g.run, Pump),
        ),
        Step(
            "PLACE THE REACTOR",
            lambda g: (
                f"Now drag the reactor {g.reactor.name} out, to the right of the pump. It turns about 85% of the A "
                "flowing through it into B."
            ),
            lambda g: g.where(g.reactor),
            lambda g: placed(g.run, Reactor),
        ),
        Step(
            "PLACE THE COLUMN",
            lambda g: (
                f"Last card: the distillation column {g.column.name}. Put it right of the reactor. It boils the "
                "mix: light B leaves by the top outlet, heavier A by the bottom."
            ),
            lambda g: g.where(g.column),
            lambda g: placed(g.run, Separator),
        ),
        Step(
            "PIPE FEED TO PUMP",
            lambda g: (
                f"Click FEED A's outlet port (on its right side), then {g.pump.name}'s inlet port (its left side) "
                "to lay a pipe. Right-click a pipe to remove it; Esc drops a half-made one."
            ),
            lambda g: g.port(g.run.feed, "out") + g.port(g.pump, "in"),
            lambda g: piped(g.run, g.run.feed, g.pump),
        ),
        Step(
            "PIPE PUMP TO REACTOR",
            lambda g: f"Same again: {g.pump.name}'s outlet to {g.reactor.name}'s inlet.",
            lambda g: g.port(g.pump, "out") + g.port(g.reactor, "in"),
            lambda g: piped(g.run, g.pump, g.reactor),
        ),
        Step(
            "PIPE REACTOR TO COLUMN",
            lambda g: (
                f"Now {g.reactor.name}'s outlet to {g.column.name}'s inlet. Liquid that leaves a unit pushes on "
                "by itself, so one pump at the start is enough here."
            ),
            lambda g: g.port(g.reactor, "out") + g.port(g.column, "in"),
            lambda g: piped(g.run, g.reactor, g.column),
        ),
        Step(
            "TOP TO PRODUCT",
            lambda g: (
                f"{g.column.name}'s top outlet (the upper port on its right) carries the light B. Pipe it to "
                "either inlet of PRODUCT."
            ),
            lambda g: g.port(g.column, "out", 0) + g.where(g.run.product),
            lambda g: piped(g.run, g.column, g.run.product, 0),
        ),
        Step(
            "BOTTOM TO WASTE",
            lambda g: (
                "The bottom outlet (the lower port) carries leftover A. Pipe it to WASTE. An outlet left open "
                "spills, and spills cost money."
            ),
            lambda g: g.port(g.column, "out", 1) + g.where(g.run.waste),
            lambda g: piped(g.run, g.column, g.run.waste, 1),
        ),
        Step(
            "SELECT THE PUMP",
            lambda g: f"Click {g.pump.name} on the canvas to open its FACEPLATE in the side panel.",
            lambda g: g.where(g.pump),
            lambda g: g.scene.selected is g.pump,
        ),
        Step(
            "THE FACEPLATE",
            lambda g: (
                "The faceplate tunes the selected unit: here, the pump's flow setpoint (drag the slider, use "
                "the + and - keys, or roll the mouse wheel over the pump). A column's faceplate sets its cut and reflux. "
                "The mid setting is fine for this contract."
            ),
            lambda g: [play.FACEPLATE],
        ),
        Step(
            "THE PARTS BIN",
            lambda g: (
                "Short a unit mid-run? The PARTS BIN sells basic parts at fixed prices any time, even while "
                "the plant runs: click one and it lands in your inventory, ready to drag out. SELL turns spare cards "
                "back into cash. (The tutorial gives you no cash, so just note where it is.)"
            ),
            lambda g: [play.PARTS],
        ),
        Step(
            "RUN THE PLANT",
            lambda g: (
                "Press RUN (or SPACE). Liquid flows through the pipes in each species' color. Hover a pipe or unit "
                "to read what is in it."
            ),
            lambda g: [g.scene.key_rects["run"]] if "run" in g.scene.key_rects else [],
            lambda g: g.scene.running,
        ),
        Step(
            "WATCH IT WORK",
            lambda g: (
                "B reaches PRODUCT once the reactor has filled. Watch the order's bar fill; SPEED (F) runs time "
                "faster. Pause any time to change things: everything stays editable while it runs."
            ),
            lambda g: g.header(),
        ),
    ]


def make_store_steps() -> list[Step]:
    """The store after the tutorial contract: payout, the next contract, the cards, NEEDED, deals,
    upgrades, lock and reroll, the bonus contract, selling, and on to a real run."""

    def panel_payout(g):
        return [pygame.Rect(20, store.PANELS_Y, 400, store.PANELS_H)]

    def panel_next(g):
        return [pygame.Rect(440, store.PANELS_Y, store.W - 460, store.PANELS_H)]

    def cards(*indices):
        return lambda g: [g.scene.card_rect(i) for i in indices]

    def needed_index(g):
        offer = needed_offer(g.run)
        return g.run.offers.index(offer) if offer in g.run.offers else 1

    return [
        Step(
            "PAYDAY",
            lambda g: (
                "The contract paid out: base pay, plus a bonus for purity above the spec, minus fees for "
                "off-spec product, spills and the columns' steam. Your cash carries over from contract to contract."
            ),
            panel_payout,
        ),
        Step(
            "THE NEXT CONTRACT",
            lambda g: (
                f"Each contract is harder. This one wants {g.run.next_contract.summary}, made by a new "
                f"reaction, B → C; its reactor {g.run.grant[0].name} comes free. Your plant stays as you built it."
            ),
            panel_next,
        ),
        Step(
            "EQUIPMENT CARDS",
            lambda g: (
                "The top row sells equipment cards. Bars compare each card's stats with the best unit you own "
                "(green: better, red: worse). The frame color is its rarity: common, uncommon or rare."
            ),
            cards(0, 1, 2),
        ),
        Step(
            "NEEDED",
            lambda g: (
                "If your plant can't meet the next contract yet, the store always has a fix, marked NEEDED: "
                f"here a column with more stages for C. Click the card to buy it (${needed_offer(g.run).price:,})."
            ),
            lambda g: [g.scene.card_rect(needed_index(g))],
            lambda g: needed_offer(g.run) is not None and needed_offer(g.run).sold,
        ),
        Step(
            "DEALS AND MARKUPS",
            lambda g: (
                "Every card has its own price. PRICEY means well over what it is worth, DEAL well under. "
                "Common cards are often overpriced; rarer ones are better, and now and then a bargain."
            ),
            cards(0, 2),
        ),
        Step(
            "UPGRADES",
            lambda g: (
                "The bottom row improves a unit you already own instead of adding one: buy it, then pick "
                "the unit. One card in the store is always on SALE."
            ),
            cards(3, 4, 5),
        ),
        Step(
            "LOCK AND REROLL",
            lambda g: (
                "REROLL deals six new cards for a fee that grows each time. LOCK keeps one card through a "
                "reroll. (Rerolls are off in the tutorial.)"
            ),
            lambda g: [g.scene.lock_rect(2), g.scene.reroll_rect()],
        ),
        Step(
            "BONUS CONTRACT",
            lambda g: (
                "Optional: the contract you just did again, harder (stricter purity, a tight feed). It pays "
                "extra; failing all three tries costs the forfeit, not the run. It comes before the next contract."
            ),
            lambda g: [store.BONUS],
        ),
        Step(
            "SELLING",
            lambda g: (
                "Units in your inventory (not on the plant) are listed here and sell back for half: click "
                "one, then again to confirm. The column you just bought waits here until you place it."
            ),
            lambda g: [store.SELL],
        ),
        Step(
            "THAT IS THE LOOP",
            lambda g: (
                "Build, run, get paid, shop, repeat, until a contract beats you. A real run starts with a "
                "dealt hand and a random chemistry. Good luck!"
            ),
            lambda g: [g.scene.continue_rect()],
        ),
    ]
