"""Cornerstone: every level the game deals can be beaten.

Runs whole runs "on rails" (the dealt hand, plus only the store's NEEDED offers and the free
reactor) and, before every contract, has the level solver design a plant from what the run owns,
build it as a real Network out of parts-bin pumps, splitters and mixers, tune it in 5% steps and
run the whole contract through the real simulation. Every contract must be met.

If this fails, the game dealt something unwinnable: a contract no design can reach, a store
whose NEEDED offers don't fix the plant, or too little feed. The message names the seed and
contract; reproduce with `python tools/beatability.py --seed N`.

The default is a quick sample spread over many CPU cores. Set GOOP_BEAT_RUNS (and optionally
GOOP_BEAT_LEVELS) for the full check, e.g. GOOP_BEAT_RUNS=300 before a release, or run
`python tools/beatability.py --runs 500` for the report.
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import beatability  # noqa: E402

RUNS = int(os.environ.get("GOOP_BEAT_RUNS", "16"))
LEVELS = int(os.environ.get("GOOP_BEAT_LEVELS", "6"))
SEED0 = int(os.environ.get("GOOP_BEAT_SEED0", "1000"))  # away from the seeds the tool's default report uses


def test_every_dealt_contract_is_beatable_on_rails():
    reports = beatability.run_many(RUNS, LEVELS, beatability.DT, SEED0)
    failures = [r for r in reports if r.stuck_at]
    assert not failures, "\n" + beatability.summary(reports, LEVELS)


def test_one_run_in_detail_reports_every_contract():
    r = beatability.rails(SEED0 + 7, 3, beatability.DT, stop_at_failure=False)
    assert [lv.level for lv in r.levels] == [1, 2, 3]
    for lv in r.levels:
        assert lv.ok, lv
        assert all(d > 0 for d in lv.delivered)
        assert lv.feed_scale >= 1.0


def test_feed_sizing_settles_between_near_equal_designs():
    """Seed 200's contract 3 has two designs that draw A and B in different ratios; each sizing
    round used to prefer the other one and leave it short of feed."""
    r = beatability.rails(200, 3, beatability.DT)
    assert r.stuck_at is None, r.levels[-1]
