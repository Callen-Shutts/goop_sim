"""Window size and UI scale: the screens lay out for whatever size the window is (headless)."""

import os

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402
import pytest  # noqa: E402

from goop_sim import settings  # noqa: E402
from goop_sim.game import Game, auto_scale, layout_for  # noqa: E402
from goop_sim.scenes import play, store  # noqa: E402

SIZES = [(1280, 720), (1920, 1080), (2560, 1080), (1280, 1024), (1600, 900)]


@pytest.fixture
def game():
    g = Game(seed=3, fullscreen=False)
    yield g
    play.relayout(*settings.MIN_SIZE)
    store.relayout(*settings.MIN_SIZE)
    pygame.quit()


def resize(g: Game, size):
    pygame.display.set_mode(size)
    g.apply_size()


def test_layout_is_the_window_divided_by_the_ui_scale_but_never_below_the_minimum():
    assert layout_for((1920, 1080)) == ((1536, 864), 1.25)  # 1080p: readable text, more room than 1280x720
    assert layout_for((2560, 1080)) == ((2048, 864), 1.25)  # ultrawide: wider canvas, no letterbox
    assert layout_for((3840, 2160)) == ((1536, 864), 2.5)  # 4K: same look as 1080p
    assert layout_for((1920, 1080), 1.0) == ((1920, 1080), 1.0)  # native pixels on request
    assert layout_for((1920, 1080), 1.5) == ((1280, 720), 1.5)  # bigger UI on request
    (w, h), s = layout_for((1024, 600))  # too small: drawn at the minimum and scaled down
    assert w >= settings.MIN_SIZE[0] and h >= settings.MIN_SIZE[1] and s < 1
    (w, h), s = layout_for((1920, 1080), 3.0)  # a scale that would squeeze the layout is capped
    assert w >= settings.MIN_SIZE[0] and h >= settings.MIN_SIZE[1]


def test_auto_scale_keeps_text_readable_at_any_resolution():
    assert auto_scale(720) == auto_scale(900) == 1.0
    assert auto_scale(1080) == 1.25 and auto_scale(1440) == 1.75 and auto_scale(2160) == 2.5


def test_play_screen_uses_the_whole_window(game):
    for size in SIZES:
        resize(game, size)
        w, h = game.layout_size
        assert (play.W, play.H) == (w, h)
        assert play.CANVAS_RIGHT == w - play.theme.PANEL_WIDTH  # canvas fills all but the side panel
        assert play.FACEPLATE.bottom <= play.CANVAS_BOTTOM and play.INVENTORY.top > play.CANVAS_TOP
        game.scene.draw(game.frame or game.window)
        game.present()
        assert game.scene._view is not None and game.scene._view.get_width() >= play.CANVAS_W  # view covers the canvas


def test_store_lays_out_and_draws_at_any_size(game):
    run = game.run_state
    run.money = 10_000
    run.complete_contract()
    game.change_scene(store.StoreScene(game, run))
    for size in SIZES:
        resize(game, size)
        w, h = game.layout_size
        scene = game.scene
        cards = [scene.card_rect(i) for i in range(6)]
        assert cards[0].left >= 0 and store.SELL.right <= w
        assert cards[3].top >= cards[0].bottom  # upgrades under the equipment row
        assert cards[2].right <= store.BONUS.left and store.BONUS.right <= store.SELL.left  # side by side
        for rect in cards + [store.BONUS, store.SELL]:
            assert rect.top >= store.PANELS_Y + store.PANELS_H and rect.bottom <= scene.reroll_rect().top
        scene.draw(game.frame or game.window)
        game.present()
    run.settle_feed(wait=True)


def test_ui_scale_maps_mouse_positions_to_the_layout(game):
    resize(game, (2560, 1440))
    game.user_scale = 2.0
    game.apply_size()
    assert game.layout_size == (1280, 720) and game.frame is not None
    ev = game.to_layout(pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=(400, 200), button=1))
    assert ev.pos == (200, 100)
    ev = game.to_layout(pygame.event.Event(pygame.MOUSEMOTION, pos=(10, 10), rel=(4, 2), buttons=(0, 0, 0)))
    assert ev.pos == (5, 5) and ev.rel == (2, 1)
    game.change_ui_scale(0)  # back to automatic
    assert game.user_scale is None and game.scale == 1.75


def test_ctrl_plus_and_minus_change_the_ui_scale(game):
    resize(game, (1920, 1080))
    key = lambda k: pygame.event.Event(pygame.KEYDOWN, key=k, mod=pygame.KMOD_LCTRL, unicode="")  # noqa: E731
    assert game.scale == 1.25  # automatic on 1080p
    assert game.handle_key(key(pygame.K_EQUALS))
    assert game.scale == 1.5 and game.layout_size == (1280, 720)
    assert game.handle_key(key(pygame.K_MINUS))
    assert game.handle_key(key(pygame.K_MINUS))
    assert game.scale == 1.0 and game.frame is None
    assert not game.handle_key(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_EQUALS, mod=0, unicode="="))  # plain + still zooms the canvas
