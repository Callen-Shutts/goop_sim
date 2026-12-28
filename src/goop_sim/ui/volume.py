"""The music volume control on the title screen and in the pause menu: a MUSIC key that mutes, and
ten segments to click."""

import pygame

from goop_sim.music import MAX_VOLUME
from goop_sim.ui import theme, widgets

LABEL_W, SEGMENT_W, SEGMENT_GAP, HEIGHT = 92, 16, 4, 26
WIDTH = LABEL_W + 8 + MAX_VOLUME * (SEGMENT_W + SEGMENT_GAP) - SEGMENT_GAP


def mute_rect(topleft) -> pygame.Rect:
    return pygame.Rect(*topleft, LABEL_W, HEIGHT)


def segment_rect(topleft, volume: int) -> pygame.Rect:
    """The segment that sets `volume` (1 to MAX_VOLUME)."""
    x = topleft[0] + LABEL_W + 8 + (volume - 1) * (SEGMENT_W + SEGMENT_GAP)
    return pygame.Rect(x, topleft[1], SEGMENT_W, HEIGHT)


def click(game, topleft, pos) -> bool:
    """True if the click was on the control."""
    if mute_rect(topleft).collidepoint(pos):
        game.toggle_music()
        return True
    for volume in range(1, MAX_VOLUME + 1):
        if segment_rect(topleft, volume).inflate(SEGMENT_GAP, 0).collidepoint(pos):
            game.set_music_volume(volume)
            return True
    return False


def draw(surface, font, game, topleft, mouse) -> None:
    volume = game.music.volume
    rect = mute_rect(topleft)
    edge = theme.TAG_TEXT if rect.collidepoint(mouse) else theme.KEY_EDGE
    widgets.draw_button(
        surface,
        font,
        rect,
        "MUSIC [M]" if volume else "MUSIC OFF",
        theme.KEY,
        theme.TEXT if volume else theme.MUTED,
        edge,
    )
    for v in range(1, MAX_VOLUME + 1):
        rect = segment_rect(topleft, v)
        pygame.draw.rect(surface, theme.KEY_ACTIVE if v <= volume else theme.VALUE_BOX, rect)
        pygame.draw.rect(surface, theme.TAG_TEXT if rect.collidepoint(mouse) else theme.VALUE_EDGE, rect, 1)
