"""The store's bonus contract: the contract just completed, harder, optional, played before the
next one. Winning pays; failing (out of feed with no restarts left) costs money, not the run."""

import os

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402

from goop_sim.content import solver  # noqa: E402
from goop_sim.run import saves  # noqa: E402
from goop_sim.run.contract import BONUS_FORFEIT, BONUS_PAY, MAX_BONUS_PURITY, make_bonus  # noqa: E402
from goop_sim.run.state import RunState  # noqa: E402
from goop_sim.sim.stream import Stream  # noqa: E402


def paid_run(seed):
    run = RunState(seed=seed)
    for outlet, order in zip(run.products, run.contract.orders):
        outlet.take_in(Stream({order.species: order.quantity_gal}))
    run.complete_contract()
    return run


def deliver(run):
    for outlet, order in zip(run.products, run.contract.orders):
        outlet.take_in(Stream({order.species: order.quantity_gal}))


def test_bonus_repeats_the_contract_harder():
    import random

    for seed in range(10):
        run = RunState(seed=seed)
        done = run.contract
        bonus = make_bonus(done, random.Random(seed))
        assert bonus.bonus and bonus.level == done.level
        assert [o.species for o in bonus.orders] == [o.species for o in done.orders]  # same outlets
        for new, old in zip(bonus.orders, done.orders):
            assert new.purity >= min(MAX_BONUS_PURITY, old.purity + 0.05) - 1e-9
            assert new.quantity_gal >= old.quantity_gal - 100
        assert bonus.base_pay == round(done.base_pay * BONUS_PAY, -1)
        assert bonus.forfeit == round(bonus.base_pay * BONUS_FORFEIT, -1) > 0
        assert done.forfeit == 0  # a regular contract can't be forfeited: failing it ends the run


def test_bonus_feed_is_tight_but_enough_for_the_plant_you_own():
    sized = 0
    for seed in range(8):
        run = paid_run(seed)
        done = run.contract
        run.settle_bonus(wait=True)
        if run.bonus is None:
            continue  # the plant can't make a harder version: no bonus
        sized += 1
        bonus = run.bonus
        assert run.bonus_ready and not run.bonus_pending
        assert bonus.feed_total < done.feed_total  # a smaller allowance than the regular contract
        # the level solver's plant, built from what you own, meets it on that feed
        supplied = {s: st.total() for s, st in bonus.feeds.items()}
        assert solver.measure_feed(run.owned, run.chem, bonus, supplied) is not None
    assert sized >= 5


def test_playing_and_winning_the_bonus_pays_and_keeps_the_store():
    run = paid_run(3)
    offers, nxt, level = list(run.offers), run.next_contract, run.level
    assert run.accept_bonus()
    assert run.in_bonus and run.contract is run.bonus and run.level == level
    assert run.offers == offers and run.next_contract is nxt  # the store waits
    assert not run.accept_bonus()  # once
    money = run.money
    deliver(run)
    assert run.met
    pay = run.complete_bonus()
    assert run.money == money + pay.total and pay.total > 0
    assert run.bonus_result == "won" and not run.in_bonus
    assert not run.accept_bonus()
    run.advance(run.next_grant())
    assert run.level == level + 1 and run.contract is nxt and run.bonus is None


def test_failing_the_bonus_costs_the_forfeit_not_the_run():
    run = paid_run(3)
    assert run.accept_bonus()
    forfeit = run.bonus.forfeit
    run.money = 10_000
    assert run.fail_bonus() == forfeit
    assert run.money == 10_000 - forfeit and run.bonus_result == "failed" and not run.in_bonus
    poor = paid_run(4)
    assert poor.accept_bonus()
    poor.money = 50
    assert poor.fail_bonus() == 50 and poor.money == 0  # never below $0


def test_a_save_in_the_middle_of_a_bonus_loads_back_into_it():
    run = paid_run(5)
    assert run.accept_bonus()
    saves.write("slot1", run, {"scene": "play"})
    loaded, record = saves.load("slot1")
    assert loaded.in_bonus and loaded.contract.bonus and record["scene"] == "play"
    assert loaded.contract is loaded.bonus


# -- UI -------------------------------------------------------------------------------


def _game():
    from goop_sim import settings
    from goop_sim.game import Game

    g = Game(fullscreen=False, title=False)
    pygame.display.set_mode(settings.MIN_SIZE)
    g.apply_size()
    return g


def _click(g, pos):
    g.handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=tuple(pos)))
    g.handle_event(pygame.event.Event(pygame.MOUSEBUTTONUP, button=1, pos=tuple(pos)))


def test_store_bonus_card_starts_it_and_a_failed_bonus_returns_to_the_store():
    from goop_sim.scenes import play, store
    from goop_sim.scenes.play import PlayScene
    from goop_sim.scenes.store import StoreScene

    g = _game()
    try:
        run = paid_run(3)
        g.change_scene(StoreScene(g, run))
        run.settle_bonus(wait=True)
        g.update(1 / 60)
        g.draw()
        button = g.scene.bonus_button().center
        _click(g, button)
        assert isinstance(g.scene, StoreScene) and g.scene.bonus_armed  # first click arms
        _click(g, button)
        assert isinstance(g.scene, PlayScene) and run.in_bonus
        g.draw()
        run.restarts_left = 0
        money = run.money
        g.scene.show_result("dry")
        assert g.scene.result["kind"] == "bonus_failed" and run.bonus_result == "failed"
        assert run.money == money - min(money, run.bonus.forfeit)
        assert g.scene.scene_record() == {"scene": "store"}
        g.draw()
        g.scene.on_continue()
        assert isinstance(g.scene, StoreScene)
        g.draw()
        _click(g, g.scene.bonus_button().center)  # played: nothing happens
        assert isinstance(g.scene, StoreScene)
    finally:
        play.relayout(1280, 720)
        store.relayout(1280, 720)
        pygame.quit()
