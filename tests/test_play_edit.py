"""Editing the plant in the play scene, driven headlessly with synthetic events."""

import os

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame
import pytest

from goop_sim import settings
from goop_sim.content.parts import PART
from goop_sim.game import Game
from goop_sim.scenes import play, store
from goop_sim.sim.equipment import Pump, Separator, Tank
from goop_sim.sim.network import Port
from goop_sim.sim.stream import Stream
from goop_sim.ui.geometry import route_pipes


@pytest.fixture
def scene():
    g = Game(seed=21, fullscreen=False)
    pygame.display.set_mode(settings.MIN_SIZE)
    g.apply_size()  # scale 1: layout and window pixels are the same
    yield g.scene
    play.relayout(*settings.MIN_SIZE)
    store.relayout(*settings.MIN_SIZE)
    pygame.quit()


def mouse(g, kind, pos):
    attrs = {"pos": tuple(round(v) for v in pos)}
    if kind == pygame.MOUSEMOTION:
        attrs.update(rel=(0, 0), buttons=(1, 0, 0))
    else:
        attrs["button"] = 1
    g.handle_event(pygame.event.Event(kind, **attrs))


def drag(g, start, end):
    mouse(g, pygame.MOUSEBUTTONDOWN, start)
    mouse(g, pygame.MOUSEMOTION, ((start[0] + end[0]) / 2, (start[1] + end[1]) / 2))
    mouse(g, pygame.MOUSEMOTION, end)
    g.draw()  # the pipe it will be cut into lights up
    mouse(g, pygame.MOUSEBUTTONUP, end)


def line(scene):
    """FEED piped straight to PRODUCT along one horizontal run; returns the pipe and a point on it."""
    run = scene.run
    run.feed.pos, run.product.pos = (200, 300), (900, 300)
    pipe = scene.net.connect(Port(run.feed, "out"), Port(run.product, "in", 0))
    path, _ = route_pipes([pipe], scene.net.equipment)[pipe]
    (x1, y1), (x2, _y2) = path[0], path[1]
    scene.cam, scene.zoom = [0, 0], 1.0
    return pipe, ((x1 + x2) / 2, y1)


def test_dropping_a_unit_on_a_pipe_cuts_it_into_the_line(scene):
    g, run = scene.game, scene.run
    pipe, on_pipe = line(scene)
    pump = next(eq for eq in run.inventory if isinstance(eq, Pump))
    card = scene.card_rect(run.inventory.index(pump)).center
    drag(g, card, scene.to_screen(on_pipe))
    assert pump in scene.net.equipment and pipe not in scene.net.pipes
    assert scene.net.pipe_at(Port(pump, "in")).out.equipment is run.feed
    assert scene.net.pipe_at(Port(pump, "out")).into.equipment is run.product
    scene.undo()  # one undo step puts the line back and the pump in the inventory
    assert pipe in scene.net.pipes and pump in run.inventory


def test_dropping_a_placed_unit_with_pipes_does_not_cut_in(scene):
    g, run = scene.game, scene.run
    pipe, on_pipe = line(scene)
    pump = next(eq for eq in run.inventory if isinstance(eq, Pump))
    run.inventory.remove(pump)
    pump.pos = (500, 600)
    scene.net.add(pump)
    scene.net.connect(Port(pump, "out"), Port(run.waste, "in", 0))
    drag(g, scene.to_screen(pump.pos), scene.to_screen(on_pipe))
    assert pipe in scene.net.pipes and scene.net.pipe_at(Port(pump, "in")) is None


def test_tank_faceplate_runs_the_level_controller(scene):
    from goop_sim.sim.equipment import Tank

    g, run = scene.game, scene.run
    tank = Tank("TK9", capacity_gal=2000, pos=(400, 300))
    pump = next(eq for eq in run.inventory if isinstance(eq, Pump))
    run.inventory.remove(pump)
    pump.pos = (550, 300)
    scene.net.add(tank)
    scene.net.add(pump)
    scene.net.connect(Port(tank, "out"), Port(pump, "in"))
    scene.selected = tank
    g.draw()
    assert any(drag is not None for _r, _c, drag in scene.controls)  # level setpoint slider
    scene.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_UP, mod=0, unicode=""))
    assert tank.level_sp == pytest.approx(0.15)  # arrows nudge the level setpoint (default 10%)
    g.draw()
    toggle = (play.FACEPLATE.x + 10 + 52, play.FACEPLATE.y + 28 + 14)  # the LIC AUTO / OFF key
    mouse(g, pygame.MOUSEBUTTONDOWN, toggle)
    mouse(g, pygame.MOUSEBUTTONUP, toggle)
    assert not tank.level_control
    scene.selected = pump
    g.draw()
    assert any(drag is not None for _r, _c, drag in scene.controls)  # pump setpoint slider back
    tank.level_control = True
    g.draw()
    assert not any(drag is not None for _r, _c, drag in scene.controls)  # pump run by the LIC: no slider


def test_column_faceplate_moves_the_cut_and_sets_reflux(scene):
    g, run = scene.game, scene.run
    col = next(eq for eq in run.inventory if isinstance(eq, Separator))
    run.inventory.remove(col)
    col.pos = (500, 300)
    scene.net.add(col)
    col.set_cut(1)
    col.set_reflux(2.0)
    scene.selected = col
    g.draw()
    heavier = (play.FACEPLATE.right - 10 - 17, play.FACEPLATE.y + 28 + 14)  # the ">" key
    mouse(g, pygame.MOUSEBUTTONDOWN, heavier)
    mouse(g, pygame.MOUSEBUTTONUP, heavier)
    assert col.cut == 2
    scene.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_UP, mod=0, unicode=""))
    assert col.cut == 1  # up arrow: one place lighter
    g.draw()
    sliders = [rect for rect, _click, drag in scene.controls if drag is not None]
    assert sliders  # the reflux slider
    bar = sliders[-1]
    mouse(g, pygame.MOUSEBUTTONDOWN, (bar.right - 2, bar.centery))
    mouse(g, pygame.MOUSEBUTTONUP, (bar.right - 2, bar.centery))
    assert col.reflux == 4.0
    g.draw()  # header shows steam, legend shows the ladder


def test_undo_after_selling_or_buying_keeps_money_and_units_straight(scene):
    run = scene.run
    pump = next(eq for eq in run.inventory if isinstance(eq, Pump))
    other = next(eq for eq in run.inventory if not isinstance(eq, Pump))
    scene.history.record()
    run.inventory.remove(pump)
    pump.pos = (400, 300)
    scene.net.add(pump)
    scene.sell(other)
    scene.buy_part(PART["mixer"])
    mixer, money = run.inventory[-1], run.money
    scene.undo()
    assert pump in run.inventory and mixer in run.inventory and other not in run.owned
    assert run.money == money


def batch(scene, gal=5_000):
    """FEED A -> pump -> tank (LIC off) -> stopped pump -> PRODUCT, with the feed already on spec
    but the order far bigger than it; every other raw feed is left full."""
    run = scene.run
    order = run.contract.orders[0]
    run.feed.restock(Stream({order.species: gal}))
    fill = Pump("P1", min_gpm=20, max_gpm=600, setpoint_gpm=600, pos=(300, 300))
    tank = Tank("T1", capacity_gal=20_000, level_control=False, pos=(450, 300))
    drain = Pump("P2", min_gpm=20, max_gpm=600, setpoint_gpm=600, running=False, pos=(600, 300))
    for eq in (fill, tank, drain):
        scene.net.add(eq)
    for a, b in ((run.feed, fill), (fill, tank), (tank, drain), (drain, run.product)):
        assert scene.net.connect(Port(a, "out"), Port(b, "in"))
    order.quantity_gal = 10 * gal
    scene.toggle_run()
    return tank, drain


def play_until_dry(scene):
    for _ in range(3_000):
        scene.update(1 / 60)
        if scene.run.feed_empty:
            return
    raise AssertionError("the feed never ran dry")


def test_a_batch_left_in_a_tank_can_still_be_delivered_after_the_feed_runs_dry(scene):
    _tank, drain = batch(scene)
    play_until_dry(scene)  # longer than DRY_END, with nothing delivered yet
    assert scene.result is None
    for _ in range(int(60 * play.IDLE_END) + 30):  # idle, but the tank holds a batch
        scene.update(1 / 60)
    assert scene.result is None
    drain.toggle()
    delivered = 0.0
    while scene.result is None:
        scene.update(1 / 60)
        delivered = scene.run.product.accepted.total()
    assert delivered > 4_900  # it only ended once the tank was empty


def test_out_of_feed_still_ends_an_abandoned_batch(scene):
    batch(scene)
    play_until_dry(scene)
    for _ in range(int(60 * play.DRY_END) + 5):
        scene.update(1 / 60)
    assert scene.result and scene.result["kind"] == "dry"


def test_a_long_frame_does_not_fast_forward_the_plant(scene):
    batch(scene)
    scene.speed = play.SPEEDS[-1]
    stock = scene.run.feed.stock.total()
    scene.game.update(5.0)  # the window was dragged, or the PC stalled
    most = 600 / 60 * settings.MAX_FRAME_S * play.SIM_SPEED * scene.speed
    assert 0 < stock - scene.run.feed.stock.total() <= most + 1e-6
