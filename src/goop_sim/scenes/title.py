"""The title screen: CONTINUE, NEW GAME (with an optional seed), TUTORIAL, COLLECTION, LOAD, QUIT."""

import random

import pygame

from goop_sim import version
from goop_sim.run import saves
from goop_sim.scenes.base import Scene
from goop_sim.scenes.collection import CollectionPage
from goop_sim.scenes.slots import ROW_W, SlotList
from goop_sim.ui import theme, volume, widgets
from goop_sim.ui.title_plant import TitlePlant

BUTTON_W, BUTTON_H, BUTTON_GAP = 400, 50, 12
MARGIN = 40  # the menu stands on the left, the plant fills the rest
MAIN = (
    ("CONTINUE", "continue"),
    ("NEW GAME", "new"),
    ("TUTORIAL", "tutorial"),
    ("COLLECTION", "collection"),
    ("LOAD", "load"),
    ("QUIT", "quit"),
)
MAX_SEED = 2**31 - 1


class TitleScene(Scene):
    mood = "title"

    def __init__(self, game):
        super().__init__(game)
        self.font = pygame.font.SysFont("consolas", 13)
        self.mid = pygame.font.SysFont("consolas", 15, bold=True)
        self.big = pygame.font.SysFont("consolas", 26, bold=True)
        self.huge = pygame.font.SysFont("consolas", 64, bold=True)
        self.page = "main"  # "main", "new", "load" or "collection"
        self.mouse = (0, 0)
        self.t = 0.0
        self.plant = TitlePlant()
        self.message = ""
        self.slots: SlotList | None = None
        self.collection: CollectionPage | None = None
        self.seed_text = ""
        self.refresh()

    def refresh(self) -> None:
        self.latest = saves.newest()
        self.autosave = saves.read_meta(saves.AUTOSAVE)

    # -- layout -------------------------------------------------------------

    @property
    def size(self) -> tuple[int, int]:
        return self.game.layout_size

    def menu_top(self) -> int:
        return self.size[1] // 2 - 70

    def button_rect(self, i: int) -> pygame.Rect:
        return pygame.Rect(MARGIN, self.menu_top() + i * (BUTTON_H + BUTTON_GAP), BUTTON_W, BUTTON_H)

    def slots_origin(self) -> tuple[int, int]:
        return self.size[0] // 2 - ROW_W // 2, self.menu_top() - 20

    def back_rect(self) -> pygame.Rect:
        w, h = self.size
        return pygame.Rect(w // 2 - 90, min(h - 70, self.menu_top() + 340), 180, 44)

    def volume_pos(self) -> tuple[int, int]:
        return 12, self.size[1] - volume.HEIGHT - 10

    def seed_rect(self) -> pygame.Rect:
        w, _h = self.size
        return pygame.Rect(w // 2 - 170, self.menu_top() + 30, 220, 44)

    def random_rect(self) -> pygame.Rect:
        r = self.seed_rect()
        return pygame.Rect(r.right + 10, r.y, 110, r.height)

    def start_rect(self) -> pygame.Rect:
        w, _h = self.size
        return pygame.Rect(w // 2 + 10, self.menu_top() + 150, 200, 48)

    def new_back_rect(self) -> pygame.Rect:
        w, _h = self.size
        return pygame.Rect(w // 2 - 210, self.menu_top() + 150, 200, 48)

    # -- actions ------------------------------------------------------------

    def open_page(self, page: str) -> None:
        self.page = page
        self.message = ""
        if page == "load":
            self.slots = SlotList("load", on_load=self.game.load_slot)
        elif page == "collection":
            self.collection = CollectionPage(self.game, lambda: self.open_page("main"))
        elif page == "new":
            self.seed_text = str(random.randrange(MAX_SEED))  # noqa: TID251 - a fresh seed, meant to be unpredictable
        else:
            self.refresh()

    def act(self, action: str) -> None:
        if action == "continue":
            if self.latest is None:
                self.message = "No saved run to continue."
                return
            error = self.game.continue_run()
            if error:
                self.message = error
                self.refresh()
        elif action in ("new", "load", "collection"):
            self.open_page(action)
        elif action == "tutorial":
            self.game.start_tutorial()
        elif action == "quit":
            self.game.quit()

    def start(self) -> None:
        seed = int(self.seed_text) if self.seed_text else None
        self.game.new_run(seed)

    # -- input --------------------------------------------------------------

    def handle_event(self, event) -> None:
        if self.page == "collection" and event.type != pygame.KEYDOWN:
            self.collection.handle_event(event)
        elif event.type == pygame.MOUSEMOTION:
            self.mouse = event.pos
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            self.on_click(event.pos)
        elif event.type == pygame.KEYDOWN:
            if event.key == pygame.K_ESCAPE:
                if self.page != "main":
                    self.open_page("main")
            elif self.page == "new":
                if event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                    self.start()
                elif event.key == pygame.K_BACKSPACE:
                    self.seed_text = self.seed_text[:-1]
                elif event.unicode.isdigit() and len(self.seed_text) < 10:
                    text = (self.seed_text + event.unicode).lstrip("0") or "0"
                    if int(text) <= MAX_SEED:
                        self.seed_text = text
            elif self.page == "main" and event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                self.act("continue" if self.latest else "new")

    def on_click(self, pos) -> None:
        if volume.click(self.game, self.volume_pos(), pos):
            return
        if self.page == "main":
            for i, (_label, action) in enumerate(MAIN):
                if self.button_rect(i).collidepoint(pos):
                    self.act(action)
                    return
        elif self.page == "new":
            if self.random_rect().collidepoint(pos):
                self.seed_text = str(random.randrange(MAX_SEED))  # noqa: TID251 - a fresh seed, meant to be unpredictable
            elif self.start_rect().collidepoint(pos):
                self.start()
            elif self.new_back_rect().collidepoint(pos):
                self.open_page("main")
        elif self.page == "load":
            if self.back_rect().collidepoint(pos):
                self.open_page("main")
            else:
                self.slots.click(self.slots_origin(), pos)

    def update(self, dt: float) -> None:
        self.t += dt
        self.plant.update(dt)

    # -- drawing ------------------------------------------------------------

    def draw(self, surface) -> None:
        if self.page == "collection":
            self.collection.draw(surface)
            return
        w, h = self.size
        surface.fill(theme.BACKGROUND)
        for x in range(0, w, 20):  # the plant canvas's dot grid
            for y in range(0, h, 20):
                surface.set_at((x, y), theme.GRID_DOT)
        if self.page == "main":
            self.draw_banner(surface)
        else:
            widgets.draw_text(
                surface, self.huge, (w // 2, max(50, self.menu_top() - 200)), "GOOP SIM", theme.TAG_TEXT
            )
        if self.page == "main":
            self.draw_main(surface)
        elif self.page == "new":
            self.draw_new(surface)
        else:
            self.draw_load(surface)
        hint = "F11 FULLSCREEN  ·  CTRL +/- UI SCALE  ·  CTRL+Q QUIT"
        widgets.draw_text(surface, self.font, (w // 2, h - 20), hint, theme.MUTED)
        volume.draw(surface, self.font, self.game, self.volume_pos(), self.mouse)
        widgets.draw_text(surface, self.font, (w - 12, h - 20), version.label(), theme.MUTED, "midright")

    def draw_banner(self, surface) -> None:
        w, h = self.size
        x, top = self.button_rect(0).centerx, self.menu_top()
        widgets.draw_text(surface, self.huge, (x, top - 130), "GOOP SIM", theme.TAG_TEXT)
        widgets.draw_text(surface, self.mid, (x, top - 80), "A CHEMICAL ENGINEERING ROGUELIKE", theme.MUTED)
        left = self.button_rect(0).right + 40
        self.plant.draw(surface, pygame.Rect(left, 30, w - left - 24, h - 90))

    def draw_main(self, surface) -> None:
        for i, (label, action) in enumerate(MAIN):
            rect = self.button_rect(i)
            usable = action != "continue" or self.latest is not None
            hover = rect.collidepoint(self.mouse) and usable
            # The lit key is the likely next step: CONTINUE with a save, TUTORIAL before a first run.
            lit = action == ("continue" if self.latest else "tutorial")
            fill = theme.KEY_ACTIVE if lit and usable else theme.KEY if usable else theme.KEY_DISABLED
            text = label
            if action == "tutorial":
                text = "TUTORIAL  ·  LEARN THE BASICS" if self.latest is None else label
            if action == "continue" and self.latest:
                text = f"CONTINUE  ·  {self.latest.summary}"
            widgets.draw_button(
                surface,
                self.mid,
                rect,
                text,
                fill,
                theme.TEXT if usable else theme.MUTED,
                theme.TAG_TEXT if hover else theme.KEY_EDGE,
            )
        if self.latest:
            sub = f"{self.latest.label}  ·  SEED {self.latest.seed}  ·  {saves.age_text(self.latest.saved_at).upper()}"
            r = self.button_rect(0)
            widgets.draw_text(surface, self.font, (r.centerx, r.y - 12), sub, theme.MUTED)
        if self.message:
            r = self.button_rect(len(MAIN) - 1)
            widgets.draw_text(surface, self.font, (r.centerx, r.bottom + 22), self.message, theme.WARN)

    def draw_new(self, surface) -> None:
        w, _h = self.size
        top = self.menu_top()
        widgets.draw_text(surface, self.big, (w // 2, top - 10), "NEW GAME", theme.TAG_TEXT)
        seed = self.seed_rect()
        widgets.draw_text(surface, self.mid, (seed.x - 12, seed.centery), "SEED", theme.TAG_TEXT, "midright")
        pygame.draw.rect(surface, theme.VALUE_BOX, seed)
        pygame.draw.rect(surface, theme.VALUE_EDGE, seed, 1)
        caret = "_" if int(self.t * 2) % 2 == 0 else " "
        widgets.draw_text(
            surface,
            self.big,
            (seed.x + 12, seed.centery),
            (self.seed_text or "RANDOM") + caret,
            theme.VALUE_TEXT,
            "midleft",
        )
        widgets.draw_button(surface, self.mid, self.random_rect(), "RANDOM", theme.KEY)
        widgets.draw_text(
            surface,
            self.font,
            (w // 2, top + 96),
            "Type a seed to replay a run's chemistry and dealt equipment, or leave it random.",
            theme.MUTED,
        )
        if self.autosave.ok:
            warn = (
                f"Starting a new run replaces the autosave ({self.autosave.summary}). Manual slots are kept."
            )
            widgets.draw_text(surface, self.font, (w // 2, top + 118), warn, theme.WARN)
        widgets.draw_button(surface, self.mid, self.new_back_rect(), "BACK  [ESC]", theme.KEY)
        widgets.draw_button(surface, self.mid, self.start_rect(), "START  [ENTER]", theme.KEY_ACTIVE)

    def draw_load(self, surface) -> None:
        w, _h = self.size
        x, y = self.slots_origin()
        widgets.draw_text(surface, self.big, (w // 2, y - 30), "LOAD", theme.TAG_TEXT)
        self.slots.draw(surface, (self.font, self.mid), (x, y), self.mouse)
        widgets.draw_button(surface, self.mid, self.back_rect(), "BACK  [ESC]", theme.KEY)
