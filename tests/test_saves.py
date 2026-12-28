import pickle
from pathlib import Path

import pytest

from goop_sim import prefs
from goop_sim.run import saves
from goop_sim.run.state import RunState
from goop_sim.sim.equipment import Membrane, Pump, Reactor
from goop_sim.sim.network import Port


def wired(seed=1) -> RunState:
    """A run with FEED -> pump -> reactor -> PRODUCT on the plant, pipes with real holdup."""
    run = RunState(seed=seed)
    pump = next(eq for eq in run.inventory if isinstance(eq, Pump))
    reactor = next(eq for eq in run.inventory if isinstance(eq, Reactor))
    run.feed.pos, run.product.pos = (60, 300), (700, 300)
    for eq, pos in ((pump, (200, 300)), (reactor, (420, 300))):
        run.inventory.remove(eq)
        eq.pos = pos
        run.net.add(eq)
    run.net.connect(Port(run.feed, "out"), Port(pump, "in"))
    run.net.connect(Port(pump, "out"), Port(reactor, "in"))
    run.net.connect(Port(reactor, "out"), Port(run.product, "in"))
    pump.setpoint_gpm = pump.max_gpm
    pump.running = True
    return run


def step(run, n=40, dt=2.0):
    for _ in range(n):
        run.net.step(dt)


def fingerprint(run) -> tuple:
    return (
        round(run.feed.stock.total(), 6),
        tuple(round(v, 6) for v in sorted(run.product.received.values())),
        round(run.product.rejected_gal, 6),
        round(run.net.spilled_gal, 6),
        run.money,
        run.rng.random(),
    )


def test_mid_contract_save_resumes_exactly():
    run = wired()
    step(run, 15)
    assert any(p.fill > 0 for p in run.net.pipes)  # liquid in transit when saved
    saves.write("slot1", run, {"scene": "play", "cam": [10, 40], "zoom": 0.8, "speed": 4, "running": True})
    loaded, scene = saves.load("slot1")
    assert scene == {"scene": "play", "cam": [10, 40], "zoom": 0.8, "speed": 4, "running": True}
    step(run)
    step(loaded)
    assert fingerprint(run) == fingerprint(loaded)


def test_loaded_run_keeps_object_identity():
    run = wired()
    loaded, _ = saves.load(saves.write("slot2", run).slot)
    units = set(map(id, loaded.net.equipment))
    for pipe in loaded.net.pipes:
        assert id(pipe.out.equipment) in units and id(pipe.into.equipment) in units
    assert loaded.feed in loaded.net.equipment and loaded.product in loaded.net.equipment
    assert loaded.products[0] is loaded.product


def test_store_state_round_trips_and_still_works():
    run = RunState(seed=3)
    run.money = 10**6
    run.complete_contract()
    run.toggle_lock(run.offers[1])
    run.reroll()
    saves.write(saves.AUTOSAVE, run, {"scene": "store"})
    loaded, scene = saves.load(saves.AUTOSAVE)
    assert scene["scene"] == "store"
    assert [o.title for o in loaded.offers] == [o.title for o in run.offers]
    assert [o.locked for o in loaded.offers] == [o.locked for o in run.offers]
    assert loaded.reroll_cost == run.reroll_cost and loaded.money == run.money
    for offer in loaded.offers:  # buying works, and upgrade targets are the loaded units
        targets = loaded.targets(offer)
        assert loaded.buy(offer, targets[0] if targets else None) or (offer.is_upgrade and not targets)
        if targets:
            assert any(targets[0] is eq for eq in loaded.owned + loaded.grant)
    loaded.advance(loaded.grant)  # the next contract's feed is sized (again, if needed) and starts
    assert loaded.level == 2 and loaded.contract.feed_total > 0


def test_unfinished_feed_sizing_restarts_after_load():
    run = RunState(seed=5)
    run.complete_contract()  # starts sizing in the background; save without waiting
    saves.write("slot3", run, {"scene": "store"})
    run.settle_feed(wait=True)
    loaded, _ = saves.load("slot3")
    if loaded.next_contract.rolled_feeds is None:
        assert loaded._feed_job is not None
    loaded.settle_feed(wait=True)
    assert loaded.next_contract.rolled_feeds is not None


def test_pickled_state_drops_the_thread():
    run = RunState(seed=5)
    run.complete_contract()
    assert run._feed_job is not None
    assert pickle.loads(pickle.dumps(run))._feed_job is None or run.next_contract.rolled_feeds is None
    run.settle_feed(wait=True)


def test_slot_summaries_and_newest():
    assert [i.status for i in saves.list_slots()] == ["empty"] * 4
    assert saves.newest() is None
    run = wired()
    saves.write("slot2", run, {"scene": "play"})
    run.money = 999
    info = saves.write(saves.AUTOSAVE, run, {"scene": "store"})
    assert saves.newest().slot == saves.AUTOSAVE
    meta = saves.read_meta(saves.AUTOSAVE)
    assert meta.ok and meta.money == 999 and meta.level == 1 and meta.seed == run.seed
    assert meta.summary == "CONTRACT 1 · STORE · $999"
    assert meta.saved_at == info.saved_at
    saves.delete(saves.AUTOSAVE)
    assert saves.newest().slot == "slot2"
    assert saves.read_meta(saves.AUTOSAVE).summary == "EMPTY"


def test_other_versions_and_damaged_files_never_crash(monkeypatch):
    run = wired()
    saves.write("slot1", run)
    version = saves.SAVE_VERSION
    monkeypatch.setattr(saves, "SAVE_VERSION", version + 1)
    assert saves.read_meta("slot1").status == "incompatible"
    with pytest.raises(saves.SaveError):
        saves.load("slot1")
    monkeypatch.setattr(saves, "SAVE_VERSION", version)  # not undo(): that would drop GOOP_DATA_DIR too
    saves.path_of("slot2").write_bytes(b"not a save at all")
    assert saves.read_meta("slot2").status == "damaged"
    with pytest.raises(saves.SaveError):
        saves.load("slot2")
    with pytest.raises(saves.SaveError):
        saves.load("slot3")  # empty
    assert saves.newest().slot == "slot1"


def test_a_failed_write_keeps_the_old_save(monkeypatch):
    run = wired()
    saves.write("slot1", run)
    before = saves.path_of("slot1").read_bytes()

    def boom(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr(saves.os, "replace", boom)
    with pytest.raises(OSError, match="disk full"):
        saves.write("slot1", run)
    assert saves.path_of("slot1").read_bytes() == before


def test_age_text():
    assert saves.age_text(1000, now=1030) == "just now"
    assert saves.age_text(1000, now=1000 + 5 * 60) == "5 min ago"
    assert saves.age_text(0, now=3 * 3600) == "3 h ago"
    assert saves.age_text(0, now=2 * 86400) == "2 days ago"


def test_prefs_round_trip_and_bad_file():
    assert prefs.load() == prefs.DEFAULTS
    prefs.save(ui_scale=1.5)
    prefs.save(fullscreen=False)
    prefs.save(tutorial_seen=True)
    prefs.save(music_volume=3)
    assert prefs.load() == {"ui_scale": 1.5, "fullscreen": False, "tutorial_seen": True, "music_volume": 3}
    prefs.save(ui_scale=None)
    assert prefs.load()["ui_scale"] is None
    prefs.path().write_text("{broken", encoding="utf-8")
    assert prefs.load() == prefs.DEFAULTS


def test_old_saves_get_volume_keeping_reactions():
    run = wired(3)
    for reaction in run.chem.chain:  # how chains were rolled before reactions kept volume
        reaction.products = {next(iter(reaction.products)): 1}
    run.chem.chain[0].reactants = {"A": 2}
    saves.write("slot1", run, {"scene": "store"})
    loaded, _ = saves.load("slot1")
    for reaction in loaded.chem.chain:
        assert sum(reaction.products.values()) == sum(reaction.reactants.values())
    reactor = next(eq for eq in loaded.net.equipment if isinstance(eq, Reactor))
    assert reactor.reaction is loaded.chem.chain[0]  # the plant's reactors share the fixed reactions
    assert reactor.reaction.products == {next(iter(reactor.reaction.products)): 2}


def test_a_save_from_before_traits_still_loads_and_plays_on():
    """tests/fixtures/run-save-v3.bin: seed 7 in the store after contract 1, written by 0.2.0a5."""
    target = saves.path_of("slot1")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes((Path(__file__).parent / "fixtures" / "run-save-v3.bin").read_bytes())
    assert saves.read_meta("slot1").ok
    run, scene = saves.load("slot1")
    assert scene["scene"] == "store" and run.seed == 7
    props = run.chem.props
    assert not props.size and not props.boils_with and not props.heat_sensitive
    run.money = 100_000
    for _ in range(2):  # its stores never sell a membrane: there are no sizes to sort by
        run.reroll()
        assert not any(isinstance(o.item, Membrane) for o in run.offers)
    level = run.level
    run.advance(run.grant)
    run.complete_contract()
    assert run.level == level + 1 and run.next_contract is not None
