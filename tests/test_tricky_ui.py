"""The crystalliser, the membrane and product traits on screen."""

import random

import pygame
import pytest

from goop_sim.content.archetypes import ARCHETYPES, make
from goop_sim.content.equipment import Namer
from goop_sim.content.store import fix_routes
from goop_sim.game import Game
from goop_sim.scenes import play
from goop_sim.scenes.play import PlayScene
from goop_sim.scenes.store import StoreScene
from goop_sim.sim.equipment import OPENINGS
from goop_sim.sim.network import Pipe, Port
from goop_sim.ui import widgets

UNITS = ("column.sharp", "decanter.standard", "crystalliser.standard", "membrane.standard")


@pytest.fixture
def game():
    g = Game(seed=12, title=False)
    yield g
    pygame.quit()


def drawn_text(monkeypatch, draw) -> str:
    """Everything `draw` writes on the screen."""
    seen = []
    real = widgets.draw_text

    def spy(surface, font, pos, text, *args, **kwargs):
        seen.append(text)
        return real(surface, font, pos, text, *args, **kwargs)

    monkeypatch.setattr(widgets, "draw_text", spy)
    draw()
    monkeypatch.undo()
    return "\n".join(seen)


def place(game, key):
    chem = game.scene.run.chem
    unit = make(ARCHETYPES[key], random.Random(1), Namer(), chem, "uncommon", chem.chain[-1])
    unit.pos = (560, 300)
    game.scene.net.add(unit)
    game.scene.selected = unit
    return unit


@pytest.mark.parametrize("key", UNITS)
def test_every_separator_has_a_faceplate_that_fits_and_a_description(game, key):
    unit = place(game, key)
    game.draw()
    assert widgets.describe(unit) and widgets.card_stat(unit)
    title = widgets.KIND_TITLES[ARCHETYPES[key].kind]
    assert ARCHETYPES[key].title.upper() in "\n".join(widgets.details(unit)).upper()
    assert title in "\n".join(widgets._details(unit))
    for i, name in enumerate(widgets.outlet_names(unit)):
        assert name in widgets.pipe_details(Pipe(Port(unit, "out", i), Port(unit, "in")), 1.0, True)[0]


def test_the_opening_slider_and_keys_set_the_membrane(game):
    unit = place(game, "membrane.standard")
    game.draw()
    sliders = [(rect, drag) for rect, _press, drag in game.scene.controls if drag is not None]
    (bar, drag) = next((r, d) for r, d in sliders if play.FACEPLATE.contains(r.inflate(-20, 0)))
    drag((bar.right, bar.centery))
    assert unit.opening == len(OPENINGS) - 1
    drag((bar.left, bar.centery))
    assert unit.opening == 0


def test_the_legend_names_the_traits_of_known_products(game, monkeypatch):
    scene = game.scene
    props = scene.run.chem.props
    tricky = [*props.boils_with, *props.heat_sensitive]
    scene.run.level = len(scene.run.chem.chain)
    assert isinstance(scene, PlayScene)
    text = drawn_text(monkeypatch, game.draw)
    for species in tricky:
        assert widgets.trait_note(props, species) in text
    assert "MOLECULE SIZE" in text


def test_the_store_says_either_card_will_do(game, monkeypatch):
    for seed in range(1, 60):
        game.new_run(seed)
        run = game.run_state
        run.complete_contract()
        if len(fix_routes(run.offers)) > 1:
            break
    game.change_scene(StoreScene(game, run))
    text = drawn_text(monkeypatch, game.draw)
    assert text.count("EITHER ONE: ") == 2
    assert "EITHER NEEDED CARD" in text or "ONE OF THE PAIR" in text
    run.money = 10_000
    run.buy(next(o for o in run.offers if o.choice))
    assert "EITHER" not in drawn_text(monkeypatch, game.draw)
