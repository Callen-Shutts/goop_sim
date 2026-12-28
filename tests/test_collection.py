"""The rare card collection (run/collection.py), its page, and winning a run at WIN_LEVEL."""

import copy
import random

import pygame
import pytest

from goop_sim import settings
from goop_sim.content.archetypes import ARCHETYPES, make
from goop_sim.content.equipment import Namer
from goop_sim.content.store import Offer
from goop_sim.content.upgrades import UPGRADE_TYPES, Upgrade
from goop_sim.game import Game
from goop_sim.run import collection, saves
from goop_sim.run.state import WIN_LEVEL, RunState
from goop_sim.run.tutorial import tutorial_run
from goop_sim.scenes import play, store
from goop_sim.scenes.collection import CARD_W, Fonts, short_blurb
from goop_sim.scenes.menu import MAIN as MENU_MAIN
from goop_sim.scenes.play import PlayScene
from goop_sim.scenes.store import StoreScene
from goop_sim.scenes.title import MAIN as TITLE_MAIN
from goop_sim.scenes.title import TitleScene
from goop_sim.scenes.win import WinScene


def rare_offer(run, key="pump.booster", rarity="rare"):
    """Put a card in the store and give the run the money for it."""
    if key in UPGRADE_TYPES:
        item = Upgrade(UPGRADE_TYPES[key], rarity)
    else:
        item = make(ARCHETYPES[key], random.Random(0), run.namer, run.chem, rarity, run.chem.chain[0])
    offer = Offer(item, "unit", 100)
    run.offers.append(offer)
    run.money += 1000
    return offer


# -- the file ------------------------------------------------------------------------


def test_the_catalogue_is_every_card_that_can_really_be_rare():
    cards = collection.rare_cards()
    keys = [c.key for c in cards]
    assert len(keys) == len(set(keys)) == 21
    assert "splitter.precision" not in keys and "upgrade.retray" in keys
    run = RunState(1)
    for card in cards:
        if not card.upgrade:
            unit = make(ARCHETYPES[card.key], random.Random(0), Namer(), run.chem, "rare", run.chem.chain[0])
            assert unit.rarity == "rare"


def test_only_bought_rares_are_collected_and_copies_are_counted():
    run = RunState(1)
    seen = rare_offer(run, "tank.storage")
    for _ in range(2):
        assert run.buy(rare_offer(run))
    assert run.buy(rare_offer(run, "pump.metering", "uncommon"))
    pump = next(eq for eq in run.owned if eq.trait == "pump.booster")
    assert run.buy(rare_offer(run, "upgrade.impeller"), pump)
    collection.record(run)
    assert collection.load().counts == {"pump.booster": 2, "upgrade.impeller": 1}
    assert not seen.sold


def test_reloading_and_buying_again_adds_nothing_but_another_run_does():
    run = RunState(1)
    rare_offer(run)
    before = copy.deepcopy(run)
    for state in (run, before):  # `before` is the save, reloaded
        state.buy(state.offers[-1])
        collection.record(state)
    assert collection.load().counts["pump.booster"] == 1
    again = RunState(1)  # the same seed typed again is a new run
    again.buy(rare_offer(again))
    assert collection.record(again).counts["pump.booster"] == 2


def test_an_older_save_brings_its_rares():
    run = RunState(5)
    run.buy(rare_offer(run))
    state = run.__getstate__()
    for name in ("run_id", "rares", "won", "win_seen"):
        del state[name]
    old = RunState.__new__(RunState)
    old.__setstate__(state)
    assert not old.won and old.run_id == "seed-5"
    assert collection.record(old).counts == {"pump.booster": 1}


def test_a_damaged_file_is_set_aside():
    collection.path().parent.mkdir(parents=True, exist_ok=True)
    for text in ("{oops", '{"runs": {"a": {"pump.booster": "many"}}}', '{"runs": {}, "rewards": []}', "[]"):
        collection.path().write_text(text, encoding="utf-8")
        assert not collection.load().counts
        assert collection.path().with_suffix(".damaged").read_text(encoding="utf-8") == text


def test_the_tutorial_never_counts():
    run = tutorial_run()
    run.rares["pump.booster"] = 1
    assert not collection.record(run).counts and not collection.path().exists()


def test_a_win_gives_one_missing_card_once():
    run = RunState(1)
    run.buy(rare_offer(run))
    saved = collection.record(run)
    choices = saved.win_choices(run)
    assert len(choices) == 3 and "pump.booster" not in [c.key for c in choices]
    assert choices == collection.load().win_choices(run)  # the same after a reload
    collection.reward(run, choices[0].key)
    after = collection.reward(run, choices[1].key)
    assert after.counts[choices[0].key] == 1 and after.counts[choices[1].key] == 0
    assert after.win_choices(run) == []


# -- the screens ---------------------------------------------------------------------


@pytest.fixture
def game():
    g = Game(fullscreen=False, title=True)
    pygame.display.set_mode(settings.MIN_SIZE)
    g.apply_size()
    yield g
    play.relayout(*settings.MIN_SIZE)
    store.relayout(*settings.MIN_SIZE)
    pygame.quit()


def click(g, rect):
    g.handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=rect.center))


def key(g, k):
    g.handle_event(pygame.event.Event(pygame.KEYDOWN, key=k, mod=0, unicode=""))


def test_the_collection_opens_from_the_title_and_the_pause_menu(game):
    title = game.scene
    row = [a for _l, a in TITLE_MAIN].index("collection")
    for leave in (lambda: key(game, pygame.K_ESCAPE), lambda: click(game, title.collection.back_rect())):
        click(game, title.button_rect(row))
        assert title.page == "collection"
        game.draw()
        leave()
        assert title.page == "main"
    game.new_run(3)
    game.open_menu()
    menu = game.overlay
    click(game, menu.button_rect([a for _l, a in MENU_MAIN].index("collection")))
    game.draw()
    assert menu.page == "collection"
    key(game, pygame.K_ESCAPE)
    assert menu.page == "main" and game.overlay is menu


def test_every_card_can_be_reached_in_the_smallest_window(game):
    game.scene.open_page("collection")
    page = game.scene.collection
    page.cards = page.cards * 3  # more than fit
    for _ in range(100):
        game.handle_event(pygame.event.Event(pygame.MOUSEWHEEL, y=-1, x=0))
    game.draw()
    assert page.scroll > 0 and page.view().contains(page.card_rect(len(page.cards) - 1))


def test_no_card_text_stops_halfway(game):
    font = Fonts().small
    for card in collection.rare_cards():
        text = " ".join(short_blurb(font, card.blurb, CARD_W - 18))
        assert text.endswith(".") and card.blurb.startswith(text)


def test_buying_a_rare_in_the_store_collects_it_and_clears_its_new_tag(game):
    run = RunState(3)
    run.level = 2
    run.deal_next()
    scene = StoreScene(game, run)
    game.change_scene(scene)
    offer = rare_offer(run)
    run.offers[:] = [offer, *run.offers[:5]]
    assert offer.key in scene.missing
    game.draw()
    scene.buy(offer)
    assert offer.key not in scene.missing and "New in your collection" in scene.flash
    assert collection.load().counts[offer.key] == 1
    up = rare_offer(run, "upgrade.impeller")
    scene.apply_upgrade(up, run.targets(up)[0])
    assert collection.load().counts[up.key] == 1


def finish_contract(game, level):
    """A run whose contract `level` has just been met, on its result box."""
    run = RunState(3)
    run.level = level
    scene = PlayScene(game, run)
    game.change_scene(scene)
    scene.show_result("met")
    run.settle_deal(wait=True)  # the store is stocked in the background
    return scene


def test_contract_10_wins_then_the_run_goes_on(game):
    scene = finish_contract(game, WIN_LEVEL)
    run = scene.run
    assert run.won and scene.scene_record() == {"scene": "win"}
    game.draw()
    scene.on_continue()
    win = game.scene
    assert isinstance(win, WinScene)
    game.draw()
    key(game, pygame.K_RETURN)
    assert game.scene is win and win.message  # the card first
    # Leaving without picking: CONTINUE comes back to the win screen.
    click(game, win.title_rect())
    assert isinstance(game.scene, TitleScene) and saves.newest().where == "WON"
    game.continue_run()
    win = game.scene
    assert isinstance(win, WinScene)
    picked = win.choices[1]
    click(game, win.card_rect(1))
    game.draw()
    assert collection.load().counts == {picked.key: 1}
    key(game, pygame.K_RETURN)
    assert isinstance(game.scene, StoreScene)
    game.scene.leave()
    assert game.scene.run.level == WIN_LEVEL + 1
    game.draw()
    game.scene.show_result("met")
    game.scene.run.settle_deal(wait=True)
    game.scene.on_continue()
    assert isinstance(game.scene, StoreScene)  # won once, not every contract


def test_earlier_contracts_do_not_win(game):
    scene = finish_contract(game, WIN_LEVEL - 1)
    assert not scene.run.won
    scene.on_continue()
    assert isinstance(game.scene, StoreScene)


def test_a_full_collection_still_gets_the_win_screen(game):
    run = RunState(3)
    run.rares.update(c.key for c in collection.rare_cards())
    win = WinScene(game, run)
    game.change_scene(win)
    game.draw()
    assert win.complete and not win.choices
    key(game, pygame.K_RETURN)
    assert isinstance(game.scene, StoreScene) and run.win_seen
