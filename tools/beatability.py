"""Beatability check: play hundreds of runs "on rails" and prove every contract can be beaten.

A run on rails starts with the dealt hand and, at every store, buys only the offers flagged
NEEDED (the store's guarantee) and receives the free reactor. Before every contract the level
solver (content/solver.py) designs a plant from what the run owns, builds it as a real Network
with parts-bin pumps, splitters and mixers, tunes the splitters in 5% steps and runs the whole
contract through the real simulation. The contract counts as beaten only if every order is
delivered on spec.

A failure means the game dealt a run that can't be won even by buying everything the store
said you needed. Each failure is listed with its seed and level so it can be reproduced:

    python tools/beatability.py --runs 500                # report (uses every CPU core)
    python tools/beatability.py --seed 1234 --levels 8    # one run, contract by contract

The fast version runs in the test suite (tests/test_beatability.py); run this one after any
change to chemistry, contracts, equipment, archetypes, upgrades or the store.
"""

import argparse
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from goop_sim.content import solver
from goop_sim.content.store import fix_routes
from goop_sim.run.state import RunState

LEVELS = 8
DT = 10.0  # seconds per Network step for bulk checks (the game uses 2; results agree closely)


@dataclass
class Level:
    level: int
    ok: bool
    reason: str  # "" | "purity" (no design reaches spec) | "feed" (not enough feed) | "built" (the real run fell short)
    contract: str
    needed_bought: int  # NEEDED offers bought at the store before this contract
    feed_scale: float  # contract feed / rolled feed (top-ups by RunState.ensure_feed)
    plan_purity: list[float]
    real_purity: list[float]
    delivered: list[float]
    note: str = ""


@dataclass
class RunReport:
    seed: int
    chain: list[str]
    feed: dict
    levels: list[Level] = field(default_factory=list)

    @property
    def stuck_at(self) -> int | None:
        return next((lv.level for lv in self.levels if not lv.ok), None)


def feed_scale(contract) -> float:
    """How far the biggest raw feed was topped up over what make_contract rolled."""
    rolled = contract.rolled_feeds or contract.feeds
    return round(max(st.total() / max(1.0, rolled[s].total()) for s, st in contract.feeds.items()), 2)


def rails(seed: int, levels: int = LEVELS, dt: float = DT, stop_at_failure: bool = True) -> RunReport:
    run = RunState(seed)
    run.money = 10**9  # money isn't the question here
    report = RunReport(seed, [r.label for r in run.chem.chain], dict(run.chem.raws))
    bought = 0
    for level in range(1, levels + 1):
        contract = run.contract
        res = solver.verify(run.owned, run.chem, contract, dt=dt)
        plan = res.plan
        if res.ok:
            reason = ""
        elif plan.purity_unmet:
            reason = "purity"
        elif plan.unmet:
            reason = "feed"
        else:
            reason = "built"
        report.levels.append(
            Level(
                level,
                res.ok,
                reason,
                contract.summary,
                bought,
                feed_scale(contract),
                [round(p, 3) for p in plan.purities],
                [round(p, 3) for p in res.purities],
                [round(d) for d in res.delivered],
                res.note,
            )
        )
        if not res.ok and stop_at_failure:
            break
        run.complete_contract()
        routes = fix_routes(run.offers)  # where two cards do the same job, the seed picks one
        needed = routes[(seed + level) % len(routes)]
        for offer in needed:
            run.buy(offer)
        bought = len(needed)
        run.advance(run.grant)
    return report


def _rails_args(args):
    return rails(*args)


def run_many(
    runs: int, levels: int = LEVELS, dt: float = DT, seed0: int = 0, jobs: int | None = None
) -> list[RunReport]:
    seeds = [(s, levels, dt) for s in range(seed0, seed0 + runs)]
    if jobs == 1:
        return [rails(*a) for a in seeds]
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        return list(pool.map(_rails_args, seeds, chunksize=4))


def summary(reports: list[RunReport], levels: int = LEVELS) -> str:
    n = len(reports)
    lines = [f"{n} runs on rails (dealt hand + NEEDED offers only), contracts 1-{levels}"]
    stuck = Counter(r.stuck_at for r in reports if r.stuck_at)
    beaten = sum(1 for r in reports if r.stuck_at is None)
    lines.append(f"beat every contract: {beaten}/{n} ({beaten / n:.1%})")
    if stuck:
        lines.append("stuck at contract: " + ", ".join(f"#{lv}: {c}" for lv, c in sorted(stuck.items())))
    reasons = Counter(lv.reason for r in reports for lv in r.levels if not lv.ok)
    if reasons:
        lines.append("why: " + ", ".join(f"{k}: {v}" for k, v in reasons.most_common()))
    lines.append("")
    lines.append(
        "contract | runs reaching it | beaten | NEEDED bought before it (mean, max) | feed topped up (share, max x)"
    )
    for lv in range(1, levels + 1):
        rows = [r.levels[lv - 1] for r in reports if len(r.levels) >= lv]
        if not rows:
            continue
        ok = sum(x.ok for x in rows)
        needed = [x.needed_bought for x in rows]
        scale = [x.feed_scale for x in rows]
        topped = [s for s in scale if s > 1.01]
        lines.append(
            f"   #{lv:<4} | {len(rows):>16} | {ok / len(rows):>6.1%} | {sum(needed) / len(rows):>5.2f}, {max(needed)}"
            f"{'':>24} | {len(topped) / len(rows):>5.1%}, {max(scale):.1f}x"
        )
    fails = [r for r in reports if r.stuck_at]
    if fails:
        lines.append("")
        lines.append("failures (reproduce with --seed N):")
        for r in fails[:25]:
            lv = r.levels[-1]
            lines.append(
                f"  seed {r.seed} contract #{lv.level} [{lv.reason}] {lv.contract}  plan {lv.plan_purity} real {lv.real_purity} delivered {lv.delivered}  {lv.note}"
            )
    return "\n".join(lines)


def main() -> int:
    """Exit status: 0 when every run beat every contract, 1 when any run got stuck (the gate and
    the nightly rely on this)."""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs", type=int, default=300)
    ap.add_argument("--levels", type=int, default=LEVELS)
    ap.add_argument("--dt", type=float, default=DT)
    ap.add_argument("--seed0", type=int, default=0)
    ap.add_argument("--jobs", type=int, default=None)
    ap.add_argument("--seed", type=int, default=None, help="show one run contract by contract")
    args = ap.parse_args()
    if args.seed is not None:
        r = rails(args.seed, args.levels, args.dt, stop_at_failure=False)
        print(f"seed {r.seed}: feed {r.feed}, chain {r.chain}")
        for lv in r.levels:
            print(
                f"  #{lv.level} {'OK  ' if lv.ok else 'FAIL'} {lv.reason:6} {lv.contract}  NEEDED bought {lv.needed_bought}, "
                f"feed x{lv.feed_scale}  plan {lv.plan_purity} real {lv.real_purity} delivered {lv.delivered} {lv.note}"
            )
        return 0 if r.stuck_at is None else 1
    t0 = time.time()
    reports = run_many(args.runs, args.levels, args.dt, args.seed0, args.jobs)
    print(summary(reports, args.levels))
    print(f"\n({time.time() - t0:.0f}s)")
    return 0 if all(r.stuck_at is None for r in reports) else 1


if __name__ == "__main__":
    sys.exit(main())
