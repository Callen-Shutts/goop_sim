"""The plant that builds itself on the title screen."""

import os

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402
import pytest  # noqa: E402

from goop_sim.sim.equipment import Mixer, Outlet  # noqa: E402
from goop_sim.ui import title_plant  # noqa: E402
from goop_sim.ui.title_plant import TitlePlant  # noqa: E402


@pytest.fixture
def plant():
    pygame.init()
    pygame.display.set_mode((1280, 720))
    yield TitlePlant()
    pygame.quit()


def test_it_grows_for_ten_to_fifteen_seconds_then_stays(plant):
    assert 10 <= title_plant.DURATION <= 15
    sizes = []
    while not plant.finished:
        plant.update(0.5)
        plant.draw(pygame.display.get_surface(), pygame.Rect(500, 30, 760, 630))
        sizes.append(len(plant.net.equipment))
    assert sizes == sorted(sizes) and sizes[0] < 5
    assert set(plant.units) == set(title_plant.UNITS)  # everything got built
    final = list(plant.net.equipment), list(plant.net.pipes)
    plant.update(60)
    assert (plant.net.equipment, plant.net.pipes) == final


def test_the_finished_plant_is_fully_piped(plant):
    plant.update(title_plant.DURATION)
    out = {p.out for p in plant.net.pipes}
    into = {p.into for p in plant.net.pipes}
    for eq in plant.net.equipment:
        assert sum(p.equipment is eq for p in out) == eq.n_out, eq.name
        want = eq.n_in if isinstance(eq, Mixer) else min(1, eq.n_in)
        assert sum(p.equipment is eq for p in into) >= want, eq.name
    assert sum(isinstance(eq, Outlet) for eq in plant.net.equipment) == 4
