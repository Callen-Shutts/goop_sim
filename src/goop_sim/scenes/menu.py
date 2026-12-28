"""The pause menu: Esc (with nothing to cancel) or the MENU softkey, over the plant or the store.

The Game draws it on top of the scene, gives it every event, and doesn't update the scene while
it is open, so the plant stops.
"""

import pygame

from goop_sim.scenes.collection import CollectionPage
from goop_sim.scenes.slots import ROW_W, SlotList
from goop_sim.ui import theme, volume, widgets

BUTTON_W, BUTTON_H, BUTTON_GAP = 300, 44, 10
MAIN = (
    ("RESUME", "resume"),
    ("SAVE TO SLOT", "save"),
    ("LOAD", "load"),
    ("COLLECTION", "collection"),
    ("MAIN MENU", "title"),
    ("QUIT TO DESKTOP", "quit"),
)


class PauseMenu:
    def __init__(self, game):
        self.game = game
        self.font = pygame.font.SysFont("consolas", 13)
        self.mid = pygame.font.SysFont("consolas", 15, bold=True)
        self.big = pygame.font.SysFont("consolas", 26, bold=True)
        self.page = "main"  # "main", "save", "load" or "collection"
        self.slots: SlotList | None = None
        self.collection: CollectionPage | None = None
        self.mouse = (0, 0)

    # -- layout -------------------------------------------------------------

    def size(self) -> tuple[int, int]:
        return self.game.layout_size

    def box(self) -> pygame.Rect:
        w, h = self.size()
        if self.page == "main":
            rect = pygame.Rect(
                0, 0, BUTTON_W + 80, 90 + len(MAIN) * (BUTTON_H + BUTTON_GAP) + 20 + volume.HEIGHT
            )
        else:
            rect = pygame.Rect(0, 0, ROW_W + 60, 90 + self.slots.height() + 110)
        rect.center = (w // 2, h // 2)
        return rect

    def button_rect(self, i: int) -> pygame.Rect:
        box = self.box()
        return pygame.Rect(
            box.centerx - BUTTON_W // 2, box.y + 70 + i * (BUTTON_H + BUTTON_GAP), BUTTON_W, BUTTON_H
        )

    def volume_pos(self) -> tuple[int, int]:
        box = self.box()
        return box.centerx - volume.WIDTH // 2, box.bottom - volume.HEIGHT - 24

    def slots_origin(self) -> tuple[int, int]:
        box = self.box()
        return box.x + 30, box.y + 66

    def back_rect(self) -> pygame.Rect:
        box = self.box()
        return pygame.Rect(box.centerx - 80, box.bottom - 56, 160, 40)

    def on_resize(self) -> None:
        pass

    # -- input --------------------------------------------------------------

    def open_page(self, page: str) -> None:
        self.page = page
        if page == "collection":
            self.collection = CollectionPage(self.game, lambda: self.open_page("main"))
        elif page == "save":
            self.slots = SlotList("save", on_save=self.game.save_to)
        elif page == "load":
            self.slots = SlotList("load", on_load=self.game.load_slot, confirm_load=True)
        else:
            self.slots = None

    def escape(self) -> None:
        """Esc: back out of a slot page, or close the menu."""
        if self.page != "main":
            self.open_page("main")
        else:
            self.close()

    def close(self) -> None:
        if self.game.overlay is self:
            self.game.overlay = None

    def act(self, action: str) -> None:
        if action == "resume":
            self.close()
        elif action in ("save", "load", "collection"):
            self.open_page(action)
        elif action == "title":
            self.game.to_title()
        elif action == "quit":
            self.game.quit()

    def handle_event(self, event) -> None:
        if self.page == "collection":
            self.collection.handle_event(event)
        elif event.type == pygame.MOUSEMOTION:
            self.mouse = event.pos
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            if self.page == "main":
                for i, (_label, action) in enumerate(MAIN):
                    if self.button_rect(i).collidepoint(event.pos):
                        self.act(action)
                        return
                if not volume.click(self.game, self.volume_pos(), event.pos) and not self.box().collidepoint(
                    event.pos
                ):
                    self.close()
            elif self.back_rect().collidepoint(event.pos):
                self.open_page("main")
            else:
                self.slots.click(self.slots_origin(), event.pos)
        elif event.type == pygame.KEYDOWN and event.key == pygame.K_RETURN and self.page == "main":
            self.close()

    def update(self, dt: float) -> None:
        pass

    # -- drawing ------------------------------------------------------------

    def draw(self, surface) -> None:
        if self.page == "collection":
            self.collection.draw(surface)
            return
        shade = pygame.Surface(surface.get_size(), pygame.SRCALPHA)
        shade.fill(theme.OVERLAY_SHADE)
        surface.blit(shade, (0, 0))
        box = self.box()
        pygame.draw.rect(surface, theme.PANEL, box)
        pygame.draw.rect(surface, theme.TAG_TEXT, box, 2)
        title = {"main": "PAUSED", "save": "SAVE TO SLOT", "load": "LOAD"}[self.page]
        widgets.draw_text(surface, self.big, (box.centerx, box.y + 32), title, theme.TAG_TEXT)
        if self.page == "main":
            for i, (label, _action) in enumerate(MAIN):
                rect = self.button_rect(i)
                fill = theme.KEY_ACTIVE if i == 0 else theme.KEY
                edge = theme.TAG_TEXT if rect.collidepoint(self.mouse) else theme.KEY_EDGE
                widgets.draw_button(surface, self.mid, rect, label, fill, edge=edge)
            volume.draw(surface, self.font, self.game, self.volume_pos(), self.mouse)
        else:
            self.slots.draw(surface, (self.font, self.mid), self.slots_origin(), self.mouse)
            widgets.draw_button(surface, self.mid, self.back_rect(), "BACK  [ESC]", theme.KEY)
