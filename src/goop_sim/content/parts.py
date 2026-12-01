"""The parts bin: basic, standard units you can buy at any time during a contract, at fixed prices,
so a missing splitter or pump never leaves you stuck. The store between contracts is for the
real unit operations and upgrades."""

from collections.abc import Callable
from dataclasses import dataclass

from goop_sim.sim.equipment import Mixer, Pump, Separator, Splitter, Tank


@dataclass(frozen=True)
class Part:
    key: str
    title: str
    blurb: str
    price: int
    build: Callable  # (namer, chem=None) -> Equipment


def _flash_drum(namer, chem=None):
    props = chem.props if chem is not None else None
    return Separator(namer("C"), props=props, stages=FLASH_STAGES, rated_gpm=600, trait="column.flash")


FLASH_STAGES = 3

PARTS = [
    Part(
        "splitter",
        "Splitter",
        "Splits a stream two ways (5% steps).",
        60,
        lambda n, chem=None: Splitter(n("SP"), trait="splitter.standard"),
    ),
    Part(
        "mixer",
        "Mixer",
        "Joins two streams.",
        40,
        lambda n, chem=None: Mixer(n("MX"), trait="mixer.standard"),
    ),
    Part(
        "pump",
        "Pump",
        "20-200 GPM. Pulls from a feed or tank.",
        150,
        lambda n, chem=None: Pump(n("P"), min_gpm=20, max_gpm=200, trait="pump.standard"),
    ),
    Part(
        "tank",
        "Tank",
        "2,000 gal, level-controlled. Buffer for a recycle.",
        120,
        lambda n, chem=None: Tank(n("TK"), capacity_gal=2000, trait="tank.standard"),
    ),
    Part("flash", "Flash drum", "3 stages, 600 GPM. Rough cuts of easy splits only.", 180, _flash_drum),
]
PART = {p.key: p for p in PARTS}
