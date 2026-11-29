"""Smoke test for tools/economy_sim.py so the balancing tool keeps working as the game changes."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import economy_sim as sim  # noqa: E402


def test_simulator_runs_every_policy_and_reports():
    results = sim.run_batch(2, 4)
    assert {r.policy for r in results} == set(sim.POLICIES)
    for r in results:
        assert 1 <= r.completed <= 4
        assert bool(r.failure) == (r.completed < 4)
    m = sim.metrics(results, survive_at=3)
    assert 0 <= m["fail_mix"] <= 1
    assert "FAILED BEFORE CONTRACT 3" in sim.report(results, 4, 3)


def test_params_round_trip():
    before = sim.current_params()
    sim.set_params({"BASE_PAY": 123, "RARE_PREMIUM": 2.5})
    assert sim.current_params()["BASE_PAY"] == 123 and sim.current_params()["RARE_PREMIUM"] == 2.5
    sim.set_params(before)
    assert sim.current_params() == before
