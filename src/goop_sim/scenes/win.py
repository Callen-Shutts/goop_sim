"""The win screen: contract WIN_LEVEL is met. Pick a rare card for the collection, then keep going
(endless) or go back to the title screen."""

import pygame

from goop_sim.run import collection
from goop_sim.run.state import WIN_LEVEL
from goop_sim.scenes.base import Scene
from goop_sim.scenes.collection import CARD_H, CARD_W, GAP, Fonts, draw_rare_card
from goop_sim.ui import theme, widgets


class WinScene(Scene):
    mood = "store"

    def __init__(self, game, run):
        super().__init__(game)
        self.run = run
        run.settle_deal(wait=True)  # MAIN MENU saves the run, store and all
        self.fonts = Fonts()
        saved = collection.record(run)
        self.choices = saved.win_choices(run)
        self.complete = not saved.missing()
        self.picked = next(
            (c for c in collection.rare_cards() if c.key == saved.rewards.get(run.run_id)), None
        )
        self.mouse = (0, 0)
        self.message = ""

    def scene_record(self) -> dict:
        return {"scene": "win"}

    def cancel(self) -> bool:
        return False

    # -- layout -------------------------------------------------------------

    def card_rect(self, i: int) -> pygame.Rect:
        w, h = self.game.layout_size
        n = len(self.shown())
        left = (w - n * CARD_W - (n - 1) * GAP) // 2
        return pygame.Rect(left + i * (CARD_W + GAP), h // 2 - 30, CARD_W, CARD_H)

    def title_rect(self) -> pygame.Rect:
        w, h = self.game.layout_size
        return pygame.Rect(w // 2 - 270, h - 100, 260, 46)

    def keep_rect(self) -> pygame.Rect:
        w, h = self.game.layout_size
        return pygame.Rect(w // 2 + 10, h - 100, 260, 46)

    def shown(self) -> list:
        return [self.picked] if self.picked else self.choices

    # -- input --------------------------------------------------------------

    def handle_event(self, event) -> None:
        if event.type == pygame.MOUSEMOTION:
            self.mouse = event.pos
        elif event.type == pygame.KEYDOWN and event.key == pygame.K_RETURN:
            self.keep_going()
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            if self.keep_rect().collidepoint(event.pos):
                self.keep_going()
            elif self.title_rect().collidepoint(event.pos):
                self.game.to_title()  # CONTINUE comes back here
            elif not self.picked:
                for i, card in enumerate(self.choices):
                    if self.card_rect(i).collidepoint(event.pos):
                        collection.reward(self.run, card.key)
                        self.picked = card
                        self.message = ""

    def keep_going(self) -> None:
        from goop_sim.scenes.store import StoreScene

        if self.choices and not self.picked:
            self.message = "Pick a card first."
            return
        self.run.win_seen = True
        self.game.change_scene(StoreScene(self.game, self.run))

    # -- drawing ------------------------------------------------------------

    def draw(self, surface) -> None:
        run, fonts = self.run, self.fonts
        w, h = self.game.layout_size
        surface.fill(theme.BACKGROUND)
        top = h // 2 - 230
        widgets.draw_text(surface, fonts.big, (w // 2, top), "YOU WIN", theme.OK)
        lines = [
            f"You completed contract {WIN_LEVEL} with a plant of {sum(not eq.fixed for eq in run.net.equipment)} units.",
            f"MONEY EARNED ${run.earned:,}   ·   CASH ${run.money:,}   ·   SEED {run.seed}",
        ]
        for i, line in enumerate(lines):
            widgets.draw_text(surface, fonts.font, (w // 2, top + 44 + i * 24), line, theme.TEXT)
        if self.picked:
            prompt = f"{self.picked.title} is in your collection."
        elif self.choices:
            prompt = "Pick a rare card you're missing. It goes in your collection, not in this run."
        else:
            prompt = "You have every rare card." if self.complete else ""
        widgets.draw_text(surface, fonts.mid, (w // 2, h // 2 - 70), prompt, theme.RARITY["rare"])
        for i, card in enumerate(self.shown()):
            rect = self.card_rect(i)
            footer = "COLLECTED" if self.picked else "PICK"
            draw_rare_card(surface, fonts, rect, card, footer=footer)
            if not self.picked and rect.collidepoint(self.mouse):
                pygame.draw.rect(surface, theme.SELECT, rect, 2, border_radius=10)
        if self.message:
            widgets.draw_text(surface, fonts.font, (w // 2, h - 124), self.message, theme.WARN)
        widgets.draw_button(surface, fonts.mid, self.title_rect(), "MAIN MENU", theme.KEY)
        ready = self.picked or not self.choices
        fill = theme.KEY_ACTIVE if ready else theme.KEY_DISABLED
        widgets.draw_button(surface, fonts.mid, self.keep_rect(), "KEEP GOING  [ENTER]", fill)
