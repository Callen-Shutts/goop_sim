"""The tutorial mission: always on the title screen, never saved, and playable start to finish by
following its guidance with real (synthetic) mouse and keyboard events."""

import os

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402
import pytest  # noqa: E402

from goop_sim import settings  # noqa: E402
from goop_sim.game import Game  # noqa: E402
from goop_sim.run import saves  # noqa: E402
from goop_sim.run.tutorial import ORDER_GAL, STORE_MIN_MONEY, needed_offer, piped, tutorial_run, tutorial_store, unit  # noqa: E402
from goop_sim.scenes import play, store  # noqa: E402
from goop_sim.scenes.play import PlayScene  # noqa: E402
from goop_sim.scenes.store import StoreScene  # noqa: E402
from goop_sim.scenes.title import MAIN as TITLE_MAIN, TitleScene  # noqa: E402
from goop_sim.scenes.tutorial import Guide  # noqa: E402
from goop_sim.sim.equipment import Pump, Reactor, Separator  # noqa: E402
from goop_sim.sim.network import Port  # noqa: E402
from goop_sim.ui.geometry import port_pos  # noqa: E402


@pytest.fixture
def game():
    g = Game(fullscreen=False, title=True)
    pygame.display.set_mode(settings.MIN_SIZE)
    g.apply_size()
    yield g
    play.relayout(*settings.MIN_SIZE)
    store.relayout(*settings.MIN_SIZE)
    pygame.quit()


def mouse(g, kind, pos, button=1):
    g.handle_event(pygame.event.Event(kind, button=button, pos=tuple(round(v) for v in pos)))


def click(g, pos):
    mouse(g, pygame.MOUSEBUTTONDOWN, pos)
    mouse(g, pygame.MOUSEBUTTONUP, pos)


def key(g, k):
    g.handle_event(pygame.event.Event(pygame.KEYDOWN, key=k, mod=0, unicode=""))


def frame(g, dt=1 / 60):
    g.update(dt)
    g.draw()


def drag(g, start, end):
    mouse(g, pygame.MOUSEBUTTONDOWN, start)
    g.handle_event(pygame.event.Event(pygame.MOUSEMOTION, pos=tuple(end), rel=(0, 0), buttons=(1, 0, 0)))
    mouse(g, pygame.MOUSEBUTTONUP, end)


def start_tutorial(g) -> PlayScene:
    click(g, g.scene.button_rect([a for _l, a in TITLE_MAIN].index("tutorial")).center)
    assert isinstance(g.scene, PlayScene) and g.scene.run.tutorial and g.scene.guide is not None
    frame(g)
    return g.scene


def test_the_mission_is_beatable_as_the_guide_builds_it():
    run = tutorial_run()
    p, r, c = unit(run, Pump), unit(run, Reactor), unit(run, Separator)
    for eq, pos in ((p, (200, 300)), (r, (360, 300)), (c, (520, 300))):
        run.inventory.remove(eq)
        run.net.add(eq)
        eq.pos = pos
    run.feed.pos, run.product.pos, run.waste.pos = (70, 300), (800, 200), (800, 400)
    for a, b in ((Port(run.feed, "out"), Port(p, "in")), (Port(p, "out"), Port(r, "in")), (Port(r, "out"), Port(c, "in")),
                 (Port(c, "out", 0), Port(run.product, "in")), (Port(c, "out", 1), Port(run.waste, "in"))):
        assert run.net.connect(a, b)
    for _ in range(1000):
        run.net.step(2.0)
        if run.met:
            break
    assert run.met and not run.feed_empty
    assert run.offspec_total == 0 and run.spill_total == 0


def test_the_tutorial_is_the_same_every_time():
    a, b = tutorial_run(), tutorial_run()
    assert [e.name for e in a.inventory] == [e.name for e in b.inventory] == ["P101", "R101", "C101"]
    assert a.contract.summary == b.contract.summary
    assert a.money == 0 and a.restarts_left > 10


def test_tutorial_is_on_the_title_screen_and_lit_before_a_first_run(game):
    assert ("TUTORIAL", "tutorial") in TITLE_MAIN
    assert game.scene.latest is None
    frame(game)  # draws the TUTORIAL key lit; nothing to continue


def test_tutorial_is_never_saved_and_leaves_the_autosave_alone(game):
    game.new_run(77)
    game.to_title()
    before = saves.read_meta(saves.AUTOSAVE)
    assert before.ok and before.seed == 77
    scene = start_tutorial(game)
    assert scene.scene_record() is None
    assert game.save_to("slot1") == "Nothing to save."
    game.update(settings.AUTOSAVE_SECONDS + 1)  # the timed autosave skips it too
    game.to_title()
    assert isinstance(game.scene, TitleScene)
    assert saves.read_meta(saves.AUTOSAVE).seed == 77


def test_exit_tutorial_goes_back_to_the_title(game):
    scene = start_tutorial(game)
    click(game, scene.guide.exit_rect().center)
    assert isinstance(game.scene, TitleScene)


def test_play_the_tutorial_start_to_finish_by_following_it(game):
    scene = start_tutorial(game)
    guide, run = scene.guide, scene.run
    pump, reactor, column = guide.pump, guide.reactor, guide.column

    def title():
        frame(game)
        return guide.step.title

    # Click-through notes: NEXT, then Enter, then BACK and NEXT again.
    assert title() == "WELCOME"
    click(game, guide.next_rect().center)
    assert title() == "THE ORDER"
    key(game, pygame.K_RETURN)
    assert title() == "THE CHEMISTRY"
    click(game, guide.back_rect().center)
    assert title() == "THE ORDER"
    key(game, pygame.K_RETURN)
    key(game, pygame.K_RETURN)
    assert title() == "INLETS AND OUTLETS"
    key(game, pygame.K_RETURN)

    # Action steps wait for the action, and point at the card to drag.
    mid = (play.CANVAS_TOP + play.CANVAS_BOTTOM) // 2
    for eq, step, x in ((pump, "PLACE THE PUMP", 220), (reactor, "PLACE THE REACTOR", 380), (column, "PLACE THE COLUMN", 560)):
        assert title() == step
        key(game, pygame.K_RETURN)  # Enter doesn't skip an action
        assert title() == step
        card = guide.step.targets(guide)[0]
        assert card == scene.card_rect(run.inventory.index(eq))
        drag(game, card.center, (x, mid))
        assert eq in run.net.equipment
    assert title() == "PIPE FEED TO PUMP"

    def pipe(a, b):
        click(game, scene.to_screen(port_pos(a)))
        click(game, scene.to_screen(port_pos(b)))

    pipe(Port(run.feed, "out"), Port(pump, "in"))
    assert title() == "PIPE PUMP TO REACTOR"
    pipe(Port(pump, "out"), Port(reactor, "in"))
    assert title() == "PIPE REACTOR TO COLUMN"
    pipe(Port(reactor, "out"), Port(column, "in"))
    assert title() == "TOP TO PRODUCT"
    pipe(Port(column, "out", 1), Port(run.product, "in", 1))  # the wrong outlet doesn't count
    assert title() == "TOP TO PRODUCT"
    assert piped(run, column, run.product, 1)
    scene.net.disconnect(scene.net.pipe_at(Port(column, "out", 1)))
    pipe(Port(column, "out", 0), Port(run.product, "in"))
    assert piped(run, column, run.product, 0)
    assert title() == "BOTTOM TO WASTE"
    pipe(Port(column, "out", 1), Port(run.waste, "in"))
    assert title() == "SELECT THE PUMP"
    click(game, scene.to_screen(pump.pos))
    assert scene.selected is pump
    assert title() == "THE FACEPLATE"
    key(game, pygame.K_RETURN)
    assert title() == "THE PARTS BIN"
    assert guide.step.targets(guide) == [play.PARTS]
    key(game, pygame.K_RETURN)
    assert title() == "RUN THE PLANT"
    click(game, guide.step.targets(guide)[0].center)  # the RUN softkey it points at
    assert scene.running
    assert title() == "WATCH IT WORK"

    for _ in range(60 * 30):
        frame(game)
        if scene.result:
            break
    assert scene.result and scene.result["kind"] == "tutorial_done"
    assert run.contract.orders[0].delivered(run.product) >= ORDER_GAL
    assert scene.scene_record() is None
    money = run.money
    click(game, scene.continue_rect().center)  # GO TO STORE

    # The store, with its own notes.
    shop = game.scene
    assert isinstance(shop, StoreScene) and shop.guide is not None and shop.scene_record() is None
    guide = shop.guide
    assert run.money >= max(money + run.last_payout.total, STORE_MIN_MONEY) - 1
    assert {o.deal for o in run.offers} >= {"DEAL", "PRICEY"} and any(o.sale for o in run.offers)
    assert run.next_contract and run.grant and run.bonus and run.bonus_ready
    for step in ("PAYDAY", "THE NEXT CONTRACT", "EQUIPMENT CARDS"):
        assert title() == step
        click(game, guide.next_rect().center)
    assert title() == "NEEDED"
    needed = needed_offer(run)
    key(game, pygame.K_RETURN)  # Enter doesn't skip buying it
    assert title() == "NEEDED"
    click(game, shop.card_rect(0).center)  # another card first: refused in the tutorial
    assert not run.offers[0].sold
    click(game, guide.step.targets(guide)[0].center)  # the NEEDED card it points at
    assert needed.sold and needed.item in run.inventory
    assert title() == "DEALS AND MARKUPS"
    for step in ("DEALS AND MARKUPS", "UPGRADES", "LOCK AND REROLL"):
        assert title() == step
        key(game, pygame.K_RETURN)
    cash = run.money
    click(game, shop.reroll_rect().center)  # off in the tutorial
    click(game, shop.bonus_button().center)
    click(game, shop.bonus_button().center)  # and so are bonus contracts
    assert run.money == cash and game.scene is shop and not run.in_bonus
    for step in ("BONUS CONTRACT", "SELLING", "THAT IS THE LOOP"):
        assert title() == step
        key(game, pygame.K_RETURN)
    assert isinstance(game.scene, PlayScene) and not game.scene.run.tutorial and game.scene.guide is None


def test_selling_is_off_in_the_tutorial(game):
    scene = start_tutorial(game)
    scene.toggle_sell()
    assert not scene.sell_mode and len(scene.run.inventory) == 3


def test_tutorial_guide_note_avoids_what_it_points_at(game):
    scene = start_tutorial(game)
    guide = scene.guide
    for i in range(len(guide.steps)):
        guide.index = i
        frame(game)
        box = guide.box()
        assert box.right <= play.CANVAS_RIGHT and box.top >= play.CANVAS_TOP and box.bottom <= play.CANVAS_BOTTOM
        targets = [t for t in guide.step.targets(guide) if t.width < play.CANVAS_RIGHT // 2]
        assert not any(box.colliderect(t) for t in targets), guide.step.title


def test_tutorial_store_note_avoids_what_it_points_at_and_stays_on_screen(game):
    run = tutorial_run()
    tutorial_store(run)
    shop = StoreScene(game, run)
    shop.guide = Guide(shop)
    game.change_scene(shop)
    guide = shop.guide
    for i in range(len(guide.steps)):
        guide.index = i
        frame(game)
        box = guide.box()
        assert pygame.Rect(0, 0, store.W, store.H).contains(box), guide.step.title
        assert not any(box.colliderect(t) for t in guide.step.targets(guide)), guide.step.title


def test_tutorial_store_start_a_run_button_ends_the_tutorial(game):
    run = tutorial_run()
    tutorial_store(run)
    shop = StoreScene(game, run)
    game.change_scene(shop)
    click(game, shop.continue_rect().center)
    assert isinstance(game.scene, PlayScene) and not game.scene.run.tutorial


def launch():
    """A normal launch (no seed, no --new), as main.py makes it."""
    g = Game(fullscreen=False, title=None)
    pygame.display.set_mode(settings.MIN_SIZE)
    g.apply_size()
    return g


def test_the_first_launch_opens_the_tutorial_and_later_ones_the_title():
    g = launch()
    try:
        assert isinstance(g.scene, PlayScene) and g.scene.run.tutorial and g.scene.guide is not None
        frame(g)
        click(g, g.scene.guide.exit_rect().center)  # leaving early still counts as seen
        assert isinstance(g.scene, TitleScene)
    finally:
        pygame.quit()
    g = launch()
    try:
        assert isinstance(g.scene, TitleScene)
    finally:
        pygame.quit()


def test_a_player_with_saves_from_before_the_tutorial_starts_on_the_title():
    g = Game(fullscreen=False, seed=5)  # a run, autosaved; the tutorial never started
    pygame.quit()
    g = launch()
    try:
        assert isinstance(g.scene, TitleScene)
    finally:
        pygame.quit()
    play.relayout(*settings.MIN_SIZE)
    store.relayout(*settings.MIN_SIZE)


def test_a_seed_or_new_run_still_skips_straight_into_a_run():
    g = Game(fullscreen=False, seed=9)
    try:
        assert isinstance(g.scene, PlayScene) and not g.scene.run.tutorial
    finally:
        pygame.quit()
