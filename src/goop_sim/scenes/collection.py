"""The COLLECTION page (title screen and pause menu) and the card drawing it shares with the win
screen."""

import pygame

from goop_sim.run import collection
from goop_sim.sim.equipment import (
    Crystalliser,
    Decanter,
    Membrane,
    Mixer,
    Pump,
    Reactor,
    Separator,
    Splitter,
    Tank,
)
from goop_sim.ui import theme, widgets

CARD_W, CARD_H, GAP = 162, 186, 10
MARGIN, TOP, BOTTOM = 40, 78, 64
SCROLL_STEP = 60
RARE = theme.RARITY["rare"]

# One unit per kind to draw as a card's art.
_ART = {
    "pump": Pump("P"),
    "tank": Tank("T"),
    "reactor": Reactor("R"),
    "column": Separator("C"),
    "decanter": Decanter("D"),
    "crystalliser": Crystalliser("CR"),
    "membrane": Membrane("MB"),
    "splitter": Splitter("S"),
    "mixer": Mixer("M", n_in=4),
}


class Fonts:
    def __init__(self):
        self.small = pygame.font.SysFont("consolas", 11)
        self.font = pygame.font.SysFont("consolas", 13)
        self.mid = pygame.font.SysFont("consolas", 15, bold=True)
        self.big = pygame.font.SysFont("consolas", 26, bold=True)


BLURB_LINES = 3


def short_blurb(font, blurb: str, width: int) -> list[str]:
    """The card's words, wrapped. The store has the room for all of them: here the last sentences
    go, rather than stop halfway."""
    lines = widgets.wrap(font, blurb, width)
    while len(lines) > BLURB_LINES and ". " in blurb:
        blurb = blurb.rsplit(". ", 1)[0] + "."
        lines = widgets.wrap(font, blurb, width)
    return lines[:BLURB_LINES]


def draw_rare_card(surface, fonts, rect, card, found=True, footer="", hot=False) -> None:
    """A card of the collection. One not found yet keeps its kind and a dim picture as a hint."""
    color = RARE if found else theme.CARD_EDGE
    widgets.draw_card_frame(surface, rect, color, hot=found or hot)
    pad = 9
    inner = rect.width - 2 * pad
    title = card.title.upper() if found else "? ? ?"
    font = fonts.mid if fonts.mid.size(title)[0] <= inner else fonts.font
    font = font if font.size(title)[0] <= inner else fonts.small
    widgets.draw_text(
        surface,
        font,
        (rect.x + pad, rect.y + 17),
        widgets.fit_text(font, title, inner),
        color if found else theme.MUTED,
        "midleft",
    )
    art = pygame.Rect(rect.x + pad, rect.y + 30, inner, 66)
    widgets.draw_card_art(surface, art, _ART[card.kind], color)
    if not found:
        veil = pygame.Surface(art.size)
        veil.fill(theme.BACKGROUND)
        veil.set_alpha(205)
        surface.blit(veil, art)
    kind = "UPGRADE" if card.upgrade else widgets.KIND_TITLES[card.kind]
    y = art.bottom + 5
    widgets.draw_text(surface, fonts.small, (rect.x + pad, y), kind, theme.MUTED, "topleft")
    if found:
        for line in short_blurb(fonts.small, card.blurb, inner):
            y += 14
            widgets.draw_text(surface, fonts.small, (rect.x + pad, y), line, theme.TEXT, "topleft")
    widgets.draw_text(
        surface,
        fonts.mid if found else fonts.small,
        (rect.x + pad, rect.bottom - 16),
        footer,
        theme.UPGRADED if found else theme.MUTED,
        "midleft",
    )


class CollectionPage:
    """Every rare card, how many different ones are collected and how many copies of each. Fills
    the screen; the owner calls `handle_event` and `draw`, and closes it when `on_back` is called."""

    def __init__(self, game, on_back):
        self.game = game
        self.on_back = on_back
        self.fonts = Fonts()
        self.cards = collection.rare_cards()
        self.counts = collection.load().counts
        self.scroll = 0
        self.mouse = (0, 0)

    def view(self) -> pygame.Rect:
        w, h = self.game.layout_size
        return pygame.Rect(MARGIN, TOP, w - 2 * MARGIN, h - TOP - BOTTOM)

    def cols(self) -> int:
        return max(1, (self.view().width + GAP) // (CARD_W + GAP))

    def card_rect(self, i: int) -> pygame.Rect:
        view, cols = self.view(), self.cols()
        left = view.x + (view.width - cols * (CARD_W + GAP) + GAP) // 2
        row, col = divmod(i, cols)
        return pygame.Rect(
            left + col * (CARD_W + GAP), view.y + row * (CARD_H + GAP) - self.scroll, CARD_W, CARD_H
        )

    def max_scroll(self) -> int:
        rows = -(-len(self.cards) // self.cols())
        return max(0, rows * (CARD_H + GAP) - GAP - self.view().height)

    def back_rect(self) -> pygame.Rect:
        return pygame.Rect(MARGIN, self.game.layout_size[1] - 52, 170, 40)

    def handle_event(self, event) -> None:
        if event.type == pygame.MOUSEMOTION:
            self.mouse = event.pos
        elif event.type == pygame.MOUSEWHEEL:
            self.scroll = max(0, min(self.max_scroll(), self.scroll - event.y * SCROLL_STEP))
        elif (
            event.type == pygame.MOUSEBUTTONDOWN
            and event.button == 1
            and self.back_rect().collidepoint(event.pos)
        ):
            self.on_back()

    def draw(self, surface) -> None:
        self.scroll = min(self.scroll, self.max_scroll())  # the window may have grown
        fonts, view = self.fonts, self.view()
        surface.fill(theme.BACKGROUND)
        surface.set_clip(view)
        for i, card in enumerate(self.cards):
            n = self.counts[card.key]
            draw_rare_card(
                surface, fonts, self.card_rect(i), card, found=n > 0, footer=f"x{n}" if n else "NOT FOUND YET"
            )
        surface.set_clip(None)
        found = sum(1 for c in self.cards if self.counts[c.key])
        widgets.draw_text(surface, fonts.big, (MARGIN, 30), "COLLECTION", theme.TAG_TEXT, "midleft")
        w_mid = view.centerx
        text = f"{found} / {len(self.cards)} RARE CARDS"
        widgets.draw_text(surface, fonts.mid, (view.right, 30), text, RARE, "midright")
        widgets.draw_bar(surface, pygame.Rect(view.x, 54, view.width, 10), found / len(self.cards), RARE)
        back = self.back_rect()
        edge = theme.TAG_TEXT if back.collidepoint(self.mouse) else theme.KEY_EDGE
        widgets.draw_button(surface, fonts.mid, back, "BACK  [ESC]", theme.KEY, edge=edge)
        if self.max_scroll():
            widgets.draw_text(surface, fonts.font, (w_mid, 30), "SCROLL FOR MORE", theme.WARN)
        hint = "Buy a rare card in the store to collect it. Winning a run gives you one you're missing."
        widgets.draw_text(surface, fonts.font, (view.right, back.centery), hint, theme.MUTED, "midright")
