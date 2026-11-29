"""The parts bin: basic, standard units you can buy at any time during a contract, at fixed prices,
so a missing splitter or pump never leaves you stuck. The store between contracts is for the
real unit operations and upgrades."""

from dataclasses import dataclass
from typing import Callable

from goop_sim.content.equipment import Namer
from goop_sim.sim.equipment import Equipment, Mixer, Pump, Splitter, Tank


@dataclass(frozen=True)
class Part:
    key: str
    title: str
    blurb: str
    price: int
    build: Callable[[Namer], Equipment]


PARTS = [
    Part("splitter", "Splitter", "Splits a stream two ways (5% steps).", 60, lambda n: Splitter(n("SP"), trait="splitter.standard")),
    Part("mixer", "Mixer", "Joins two streams.", 40, lambda n: Mixer(n("MX"), trait="mixer.standard")),
    Part("pump", "Pump", "20-200 GPM. Pulls from a feed or tank.", 150, lambda n: Pump(n("P"), min_gpm=20, max_gpm=200, trait="pump.standard")),
    Part("tank", "Tank", "2,000 gal. Buffer for a recycle.", 120, lambda n: Tank(n("TK"), capacity_gal=2000, trait="tank.standard")),
]
PART = {p.key: p for p in PARTS}
