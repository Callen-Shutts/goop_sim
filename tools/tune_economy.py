"""Grid search over economy constants with tools/economy_sim.py, scored against design targets.

Targets (from playtesting feedback): about 20% of runs (10-30%) run out of money before contract
6, careful players rarely, impulsive buyers often; you can rarely afford the whole store; cash
does not pile up.

    python tools/tune_economy.py --runs 150
"""

import argparse
import itertools
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import economy_sim as sim  # noqa: E402

GRID = {
    "BASE_PAY": [500, 600, 700],
    "PAY_PER_LEVEL": [0, 50],
    "PURITY_BONUS": [0.5, 0.75],
    "PRICE_GROWTH": [0.2, 0.3],
    "START_MONEY": [300, 450],
    "RARE_PREMIUM": [1.35, 1.8],
    "UNCOMMON_PREMIUM": [1.15, 1.4],
}


def loss(m: dict) -> float:
    cash6 = m["cash"].get(6, 0)
    return (
        10 * (m["fail_mix"] - 0.20) ** 2
        + 20 * max(0.0, m["fail_smart"] - 0.10) ** 2
        + 10 * max(0.0, 0.30 - m["fail_impulsive"]) ** 2
        + 10 * max(0.0, m["fail_frugal"] - 0.25) ** 2
        + 5 * max(0.0, m["buy_all"] - 0.30) ** 2
        + 2 * max(0.0, cash6 / 2500 - 1) ** 2
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=150)
    ap.add_argument("--top", type=int, default=8)
    args = ap.parse_args()
    base = sim.current_params()
    scored = []
    keys = list(GRID)
    for values in itertools.product(*GRID.values()):
        params = dict(base, **dict(zip(keys, values)))
        m = sim.metrics(sim.run_batch(args.runs, 8, params))
        scored.append((loss(m), params, m))
    sim.set_params(base)
    scored.sort(key=lambda t: t[0])
    for lo, params, m in scored[: args.top]:
        knobs = " ".join(f"{k}={params[k]}" for k in keys)
        print(
            f"loss {lo:.4f} | {knobs} | fail mix {m['fail_mix']:.1%} smart {m['fail_smart']:.1%} "
            f"impulsive {m['fail_impulsive']:.1%} frugal {m['fail_frugal']:.1%} | buy-all {m['buy_all']:.1%} | "
            f"cash c3 ${m['cash'].get(3, 0):,.0f} c6 ${m['cash'].get(6, 0):,.0f} c8 ${m['cash'].get(8, 0):,.0f}"
        )


if __name__ == "__main__":
    main()
