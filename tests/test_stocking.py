"""Stocking the store in the background: the game keeps running, and nothing is lost or half-saved."""

import pickle
import threading

import pygame
import pytest

from goop_sim.game import Game
from goop_sim.run.state import WIN_LEVEL, RunState
from goop_sim.scenes.play import PlayScene
from goop_sim.scenes.store import StoreScene
from goop_sim.scenes.win import WinScene


@pytest.fixture
def game():
    g = Game(seed=3, title=False)
    yield g
    pygame.quit()


@pytest.fixture
def held(monkeypatch):
    """Stocking and rerolling wait until the test calls `held.set()`."""
    gate = threading.Event()
    for name in ("deal_next", "_restock"):
        real = getattr(RunState, name)

        def slow(self, real=real):
            assert gate.wait(30)
            real(self)

        monkeypatch.setattr(RunState, name, slow)
    yield gate
    gate.set()


def test_the_payout_shows_at_once_and_the_store_opens_when_it_is_stocked(game, held):
    scene, run = game.scene, game.run_state
    scene.show_result("met")
    assert run.dealing and run.last_payout is not None
    game.draw()
    scene.on_continue()  # GO TO STORE before it is ready
    game.update(0.02)
    assert isinstance(game.scene, PlayScene)
    held.set()
    run._deal_job["done"].wait(30)
    game.update(0.02)
    assert isinstance(game.scene, StoreScene) and len(run.offers) == 6


def test_the_win_screen_waits_for_the_store_too(game, held):
    scene, run = game.scene, game.run_state
    run.level = WIN_LEVEL
    scene.show_result("met")
    scene.on_continue()
    game.update(0.02)
    assert run.won and run.dealing and isinstance(game.scene, PlayScene)
    held.set()
    run._deal_job["done"].wait(30)
    game.update(0.02)
    assert isinstance(game.scene, WinScene) and len(run.offers) == 6


def test_a_background_deal_is_the_same_deal():
    a, b = RunState(5), RunState(5)
    a.complete_contract()
    b.complete_contract(wait=False)
    b.settle_deal(wait=True)
    assert a.next_contract.summary == b.next_contract.summary
    assert [(o.title, o.price, o.needed) for o in a.offers] == [
        (o.title, o.price, o.needed) for o in b.offers
    ]


def test_rerolling_locks_the_store_until_the_new_cards_are_in(game, held):
    held.set()
    run = game.run_state
    run.complete_contract()
    game.change_scene(StoreScene(game, run))
    shop, old, run.money = game.scene, run.offers, 10_000
    held.clear()
    shop.on_click(shop.reroll_rect().center)
    assert shop.restocking and run.dealing and run.money == 10_000 - 50
    shop.on_click(shop.price_rect(0).center)
    shop.on_click(shop.reroll_rect().center)
    shop.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN, mod=0))
    game.update(0.02)
    game.draw()
    assert game.scene is shop and run.money == 10_000 - 50 and run.offers is old
    held.set()
    run._deal_job["done"].wait(30)
    game.update(0.02)
    assert not shop.restocking and run.offers is not old


def test_saving_waits_for_the_store():
    run = RunState(5)
    run.complete_contract(wait=False)
    loaded = pickle.loads(pickle.dumps(run))
    assert len(loaded.offers) == 6 and not loaded.dealing


def test_the_timed_autosave_does_not_wait(game, held, monkeypatch):
    game.scene.show_result("met")
    calls = []
    monkeypatch.setattr(game, "autosave", lambda: calls.append(1))
    game.since_autosave = 10_000
    game.update(0.02)
    assert not calls
    held.set()
    game.run_state._deal_job["done"].wait(30)
    game.update(0.02)
    assert calls


def test_an_error_while_stocking_is_not_swallowed(monkeypatch):
    run = RunState(5)

    def broken():
        raise ValueError("no cards")

    monkeypatch.setattr(run, "deal_next", broken)
    run.complete_contract(wait=False)
    with pytest.raises(ValueError, match="no cards"):
        run.settle_deal(wait=True)
