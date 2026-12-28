"""Title screen, pause menu, saving and loading, driven headlessly with synthetic events."""

import os

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame
import pytest

from goop_sim import settings
from goop_sim.game import Game
from goop_sim.run import saves
from goop_sim.scenes import play, store
from goop_sim.scenes.menu import MAIN as MENU_MAIN
from goop_sim.scenes.menu import PauseMenu
from goop_sim.scenes.play import PlayScene
from goop_sim.scenes.store import StoreScene
from goop_sim.scenes.title import MAIN as TITLE_MAIN
from goop_sim.scenes.title import TitleScene


@pytest.fixture
def game():
    g = Game(fullscreen=False, title=True)
    pygame.display.set_mode(settings.MIN_SIZE)
    g.apply_size()  # 1280x720 at scale 1: layout and window pixels are the same
    yield g
    play.relayout(*settings.MIN_SIZE)
    store.relayout(*settings.MIN_SIZE)
    pygame.quit()


def click(g, pos):
    """Click at a layout position (converted to window pixels when the UI is scaled)."""
    if g.frame is not None:
        sx = g.window.get_width() / g.frame.get_width()
        sy = g.window.get_height() / g.frame.get_height()
        pos = (round(pos[0] * sx + sx / 2), round(pos[1] * sy + sy / 2))
    g.handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=tuple(pos)))
    g.handle_event(pygame.event.Event(pygame.MOUSEBUTTONUP, button=1, pos=tuple(pos)))


def key(g, k, unicode=""):
    g.handle_event(pygame.event.Event(pygame.KEYDOWN, key=k, mod=0, unicode=unicode))


def frame(g, dt=1 / 60):
    g.update(dt)
    g.draw()


def title_button(g, action):
    return g.scene.button_rect([a for _l, a in TITLE_MAIN].index(action)).center


def menu_button(g, action):
    return g.overlay.button_rect([a for _l, a in MENU_MAIN].index(action)).center


def new_game(g, seed="1234"):
    click(g, title_button(g, "new"))
    assert g.scene.page == "new"
    g.scene.seed_text = ""
    for ch in seed:
        key(g, getattr(pygame, f"K_{ch}"), ch)
    click(g, g.scene.start_rect().center)
    assert isinstance(g.scene, PlayScene)
    return g.scene


def test_starts_on_the_title_screen_with_nothing_to_continue(game):
    assert isinstance(game.scene, TitleScene)
    assert game.scene.latest is None
    frame(game)
    click(game, title_button(game, "continue"))
    assert isinstance(game.scene, TitleScene) and "No saved run" in game.scene.message


def test_new_game_uses_the_typed_seed_and_autosaves(game):
    scene = new_game(game, "4321")
    assert scene.run.seed == 4321
    info = saves.read_meta(saves.AUTOSAVE)
    assert info.ok and info.seed == 4321 and info.level == 1 and info.scene == "play"
    frame(game)


def test_esc_cancels_first_then_opens_the_menu_which_pauses_the_plant(game):
    scene = new_game(game)
    scene.selected = scene.run.feed
    key(game, pygame.K_ESCAPE)
    assert game.overlay is None and scene.selected is None  # something to cancel: no menu
    key(game, pygame.K_ESCAPE)
    assert isinstance(game.overlay, PauseMenu)
    scene.running = True
    t = scene.t
    frame(game, 0.5)
    assert scene.t == t  # the scene doesn't update under the menu
    key(game, pygame.K_ESCAPE)
    assert game.overlay is None
    frame(game, 0.1)
    assert scene.t > t


def test_save_to_slot_then_load_it_from_the_title_screen(game):
    scene = new_game(game, "77")
    scene.zoom, scene.speed = 0.8, 4
    scene.run.money = 4242
    cam = list(scene.cam)
    key(game, pygame.K_ESCAPE)
    click(game, menu_button(game, "save"))
    slots = game.overlay.slots
    row = slots.row_rect(game.overlay.slots_origin(), 1)  # SLOT 2
    click(game, slots.action_rect(row).center)
    assert saves.read_meta("slot2").ok and saves.read_meta("slot2").money == 4242
    frame(game)
    click(game, slots.action_rect(row).center)  # a used slot asks before overwriting
    assert slots.armed == ("save", "slot2")
    key(game, pygame.K_ESCAPE)  # back to the menu's main page
    assert game.overlay.page == "main"
    click(game, menu_button(game, "title"))
    assert isinstance(game.scene, TitleScene) and game.overlay is None
    assert game.scene.latest is not None  # the autosave from going to the menu
    click(game, title_button(game, "load"))
    load = game.scene.slots
    frame(game)
    click(game, load.action_rect(load.row_rect(game.scene.slots_origin(), 2)).center)  # rows: AUTO, 1, 2, 3
    loaded = game.scene
    assert isinstance(loaded, PlayScene) and loaded is not scene
    assert loaded.run.seed == 77 and loaded.run.money == 4242
    assert (loaded.zoom, loaded.speed, loaded.running) == (0.8, 4, False)
    assert loaded.cam == cam
    frame(game)


def test_continue_loads_the_newest_save(game):
    new_game(game, "5")
    game.scene.run.money = 1
    game.to_title()
    click(game, title_button(game, "continue"))
    assert isinstance(game.scene, PlayScene) and game.scene.run.money == 1


def test_a_paid_contract_saves_as_the_store_and_loads_there(game):
    scene = new_game(game, "3")
    scene.show_result("met")  # pays the contract
    money = scene.run.money
    assert scene.scene_record() == {"scene": "store"}
    game.quit()  # quitting autosaves
    assert not game.running
    assert saves.read_meta(saves.AUTOSAVE).scene == "store"
    assert game.load_slot(saves.AUTOSAVE) is None
    assert isinstance(game.scene, StoreScene) and game.scene.run.money == money  # not paid twice
    frame(game)
    key(game, pygame.K_ESCAPE)
    assert isinstance(game.overlay, PauseMenu)
    frame(game)


def test_store_purchases_autosave(game):
    new_game(game, "3")
    game.scene.show_result("met")
    game.run_state.settle_deal(wait=True)
    game.scene.on_continue()
    shop = game.scene
    assert isinstance(shop, StoreScene)
    shop.run.money = 10**6
    shop.run.settle_feed(wait=True)
    click(game, shop.reroll_rect().center)
    shop.run.settle_deal(wait=True)
    frame(game)  # the new cards go up, and are saved
    loaded, _ = saves.load(saves.AUTOSAVE)
    assert loaded.reroll_cost == shop.run.reroll_cost
    assert [o.title for o in loaded.offers] == [o.title for o in shop.run.offers]
    loaded.settle_feed(wait=True)


def test_run_over_deletes_the_autosave_and_offers_the_main_menu(game):
    scene = new_game(game, "9")
    scene.run.restarts_left = 0
    scene.show_result("dry")
    assert scene.result["title"] == "RUN OVER" and scene.result["alt"] == "MAIN MENU"
    assert scene.scene_record() is None
    assert saves.read_meta(saves.AUTOSAVE).status == "empty"
    frame(game)
    click(game, scene.alt_rect().center)
    assert isinstance(game.scene, TitleScene)
    assert saves.read_meta(saves.AUTOSAVE).status == "empty"  # going to the title didn't save a dead run


def test_loading_from_the_pause_menu_asks_first(game):
    new_game(game, "11")
    game.save_to("slot1")
    game.scene.run.money = 5
    key(game, pygame.K_ESCAPE)
    click(game, menu_button(game, "load"))
    slots = game.overlay.slots
    target = slots.action_rect(slots.row_rect(game.overlay.slots_origin(), 1)).center  # SLOT 1
    click(game, target)
    assert game.overlay is not None and slots.armed == ("load", "slot1")
    click(game, target)
    assert game.overlay is None and game.scene.run.money != 5


def test_delete_takes_two_clicks(game):
    new_game(game, "12")
    game.save_to("slot3")
    game.to_title()
    click(game, title_button(game, "load"))
    slots = game.scene.slots
    row = slots.row_rect(game.scene.slots_origin(), 3)
    click(game, slots.delete_rect(row).center)
    assert saves.read_meta("slot3").ok
    click(game, slots.delete_rect(row).center)
    assert saves.read_meta("slot3").status == "empty"


def test_screens_draw_at_other_sizes(game):
    for size in ((1920, 1080), (1280, 1024)):
        pygame.display.set_mode(size)
        game.apply_size()
        game.to_title()
        frame(game)
        click(game, title_button(game, "load"))
        frame(game)
        key(game, pygame.K_ESCAPE)
        new_game(game)
        key(game, pygame.K_ESCAPE)
        frame(game)
        click(game, menu_button(game, "save"))
        frame(game)
        game.overlay = None
