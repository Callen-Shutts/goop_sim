"""Monte Carlo of the run economy: thousands of runs with simple player policies.

Uses the real game code for everything except the plant itself: RunState (chemistry,
contracts, outlets), the real store (stock, NEEDED guarantee, prices, rerolls, sell-back), the
parts bin and the real payout. The plant is abstracted by the level solver (content/solver.py):
a contract can be met only if the owned equipment can reach every order's purity in the
solver's design; the delivered purity is that design's purity minus a skill-based shortfall, and
off-spec/spill gallons are random by skill.

A run FAILS when it reaches a contract its plant can't meet (no fix bought: usually couldn't
afford it) or can't pay for the basic parts it needs. "Out of money" in the report = those.

Usage:
    python tools/economy_sim.py                      # current constants, 1500 runs per policy
    python tools/economy_sim.py --runs 3000 --set BASE_PAY=400 PURITY_BONUS=0.75
"""

import argparse
import random
import statistics
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import goop_sim.content.equipment as equipment_mod
import goop_sim.content.store as store_mod
import goop_sim.content.upgrades as upgrades_mod
import goop_sim.run.contract as contract_mod
import goop_sim.run.state as state_mod
from goop_sim.content import solver
from goop_sim.content.parts import PART
from goop_sim.content.store import fix_routes
from goop_sim.run.contract import settle
from goop_sim.run.state import RunState
from goop_sim.sim.equipment import REFLUX_DEFAULT, Mixer, Pump, Reactor, Separator, Splitter, Tank

TUNABLE = {
    "BASE_PAY": contract_mod,
    "PAY_PER_LEVEL": contract_mod,
    "PURITY_BONUS": contract_mod,
    "PAY_PER_EXTRA_ORDER": contract_mod,
    "OFFSPEC_FEE": contract_mod,
    "SPILL_FEE": contract_mod,
    "PAY_FLOOR": contract_mod,
    "START_MONEY": state_mod,
    "REROLL_COST": state_mod,
    "PRICE_GROWTH": store_mod,
    "PRICE_SCALE": upgrades_mod,
}


PREMIUMS = {"UNCOMMON_PREMIUM": "uncommon", "RARE_PREMIUM": "rare"}  # entries of RARITY_PREMIUM


def set_params(params: dict) -> None:
    for name, value in params.items():
        if name in PREMIUMS:
            equipment_mod.RARITY_PREMIUM[PREMIUMS[name]] = value
        else:
            setattr(TUNABLE[name], name, value)


def current_params() -> dict:
    out = {name: getattr(mod, name) for name, mod in TUNABLE.items()}
    out.update({name: equipment_mod.RARITY_PREMIUM[r] for name, r in PREMIUMS.items()})
    return out


# -- player skill ---------------------------------------------------------------------


@dataclass(frozen=True)
class Skill:
    shortfall: float  # delivered purity falls short of the plant's estimate by up to this
    offspec: tuple[float, float]  # off-spec gallons as a share of the contract's gallons
    spill: tuple[float, float]  # spilled gallons as a share


GOOD = Skill(0.04, (0.02, 0.15), (0.0, 0.05))
AVERAGE = Skill(0.08, (0.05, 0.30), (0.0, 0.12))

# Basic parts the plant needs as it grows (probability each is needed). Old parts on the plant
# are reused, so only growth costs parts: a new reaction, a new product outlet.
NEW_REACTION_PARTS = {"pump": 0.7, "splitter": 0.3, "tank": 0.15}  # + a mixer if it has two reactants
NEW_OUTLET_PARTS = {"splitter": 0.6, "pump": 0.3}
STEADY_PARTS = {"splitter": 0.15, "mixer": 0.1}  # past the chain: the odd tweak
_PART_CLASS = {"mixer": Mixer, "pump": Pump, "splitter": Splitter, "tank": Tank}


# -- policies -------------------------------------------------------------------------


class SimRun(RunState):
    """A RunState without feed sizing: ensure_feed runs the real plant to measure feed, and
    money doesn't depend on feed, so the economy sim skips it (for this class only)."""

    def ensure_feed(self, contract, owned, cancel=None) -> None:
        pass

    def schedule_feed(self) -> None:
        pass


def _future(run):
    return run.owned + run.grant


def meets(owned, chem, contract) -> tuple[bool, list[float], float]:
    """Can `owned` reach every order's purity (level solver), the purities its design gets, and
    a rough steam duty: every distillation column in the design processes about what its
    reactor makes for the contract."""
    plan = solver.solve(owned, chem, contract)
    steam = 0.0
    for t in plan.trains.values():
        made = sum(
            o.quantity_gal / max(p, 1e-6)
            for o, p in zip(contract.orders, plan.purities)
            if o.species == t.product
        )
        made = max(made, 500.0)  # intermediates feed later reactions
        flow = 1.5 * made  # the reactor's outflow carries more than the product it yields
        steam += sum(
            (cfg[1] + 1) / (REFLUX_DEFAULT + 1) * flow
            for col, cfg in zip(t.columns, t.configs)
            if col.distills
        )
    return not plan.purity_unmet, plan.purities, steam


def _can_meet_next(run) -> bool:
    return solver.first_unmet(_future(run), run.chem, run.next_contract) is None


def _buy(run, offer) -> bool:
    if offer.sold or offer.price > run.money:
        return False
    if offer.is_upgrade:
        targets = run.targets(offer)
        if not targets:
            return False
        return run.buy(offer, _best_target(run, offer, targets))
    return run.buy(offer)


def _best_target(run, offer, targets):
    """Prefer units the next contract actually uses (reactors for its reactions, columns that separate)."""
    wanted = {o.species for o in run.next_contract.orders}

    def score(eq):
        if isinstance(eq, Reactor):
            return 2 if next(iter(eq.reaction.products)) in wanted else 0
        if isinstance(eq, Separator):
            return 1
        return 0

    return max(targets, key=score)


def _sell_spares(run, need: int) -> None:
    """Sell inventory units, least useful first, until `need` money is on hand."""
    spares = sorted(run.inventory, key=run.sell_price)
    for eq in spares:
        if run.money >= need:
            return
        if isinstance(eq, (Reactor, Separator)):
            continue  # keep reactors (needed for their reaction) and columns/decanters (separation is the hard part)
        run.sell(eq)


PARTS_RESERVE = 200  # what a careful player keeps back for the parts the next contract needs


def _fix_need(run, rng, max_rerolls: int, sell: bool, reserve: int = 0) -> None:
    """Buy the NEEDED offers (reroll / sell spares to afford them, keeping `reserve` for parts)."""
    for _ in range(max_rerolls + 3):
        if _can_meet_next(run):
            return
        needed = next((o for o in run.offers if o.needed and not o.sold), None)
        if needed is None:
            return
        if needed.price + reserve > run.money and sell:
            _sell_spares(run, needed.price + reserve)
        if _buy(run, needed):
            continue
        if run.reroll_cost <= run.money - needed.price * 0.5:  # a reroll might roll a cheaper fix
            run.reroll()
        else:
            return


def _value(run, offer) -> float:
    """Rough payout gain from an offer for the next contract (purity bonus it would add)."""
    orders = run.next_contract.orders
    base = run.next_contract.base_pay
    before = meets(_future(run), run.chem, run.next_contract)[1]
    if offer.is_upgrade:
        targets = run.targets(offer)
        if not targets:
            return 0.0
        return 60.0 if any(isinstance(t, (Reactor, Separator)) for t in targets) else 20.0
    after = meets([*_future(run), offer.item], run.chem, run.next_contract)[1]
    gain = 0.0
    for o, b, a in zip(orders, before, after):
        head = max(1e-9, 1 - o.purity)
        gain += (
            base
            * contract_mod.PURITY_BONUS
            * max(0.0, min(1, (a - o.purity) / head) - min(1, max(0, (b - o.purity) / head)))
            / len(orders)
        )
    return gain


def smart(run, rng):
    _fix_need(run, rng, max_rerolls=2, sell=True, reserve=PARTS_RESERVE)
    reserve = 250 + 120 * run.level
    for offer in sorted(run.offers, key=lambda o: -_value(run, o)):
        if offer.sold or offer.needed:
            continue
        if run.money - offer.price >= reserve and _value(run, offer) > offer.price * 0.4:
            _buy(run, offer)


def impulsive(run, rng):
    """Shops on impulse: usually notices the NEEDED flag and buys that first (it is loud in the
    store), then buys whatever catches the eye with what's left; rerolls for fun."""
    if rng.random() < 0.75:
        _fix_need(run, rng, max_rerolls=0, sell=False)
    if rng.random() < 0.3 and run.money > run.reroll_cost + 200:
        run.reroll()
    for offer in rng.sample(run.offers, len(run.offers)):
        if rng.random() < 0.6:
            _buy(run, offer)
    _fix_need(run, rng, max_rerolls=0, sell=False)


def frugal(run, rng):
    _fix_need(run, rng, max_rerolls=1, sell=True, reserve=PARTS_RESERVE // 2)


# The store's bonus contract (the last one again, harder): (chance the player takes it when
# they can stand to lose the forfeit, chance they beat it). Guesses, like the player mix.
BONUS_PLAY = {"smart": (0.8, 0.75), "impulsive": (0.7, 0.45), "frugal": (0.3, 0.55)}


def play_bonus(run, rng, policy: str, result) -> None:
    """Maybe play the bonus contract: a win pays its base pay plus a modest purity bonus, a loss
    costs the forfeit."""
    bonus = run.bonus
    if bonus is None:
        return
    take, win = BONUS_PLAY[policy]
    cautious = policy != "impulsive"
    if rng.random() >= take or (cautious and run.money < 2 * bonus.forfeit):
        return
    if rng.random() < win:
        pay = round(
            bonus.base_pay * (1 + contract_mod.PURITY_BONUS * rng.uniform(0.1, 0.5)) - rng.uniform(0, 60)
        )
        run.money += pay
        result.bonus.append(pay)
    else:
        cost = min(run.money, bonus.forfeit)
        run.money -= cost
        result.bonus.append(-cost)


POLICIES = {"smart": (smart, GOOD), "impulsive": (impulsive, AVERAGE), "frugal": (frugal, AVERAGE)}
MIX = {"smart": 0.4, "impulsive": 0.3, "frugal": 0.3}  # assumed share of players


# -- one run --------------------------------------------------------------------------


@dataclass
class RunResult:
    policy: str
    completed: int = 0
    failure: str = ""  # "" = survived the horizon
    money: list = field(default_factory=list)  # cash after each store visit
    owned: list = field(default_factory=list)  # units owned after each store visit
    payouts: list = field(default_factory=list)
    could_buy_all: list = field(default_factory=list)  # at first sight of each store
    needed: list = field(default_factory=list)  # a NEEDED offer was in the store
    needed_unaffordable: list = field(default_factory=list)  # ...and cost more than cash on hand
    needed_price: list = field(default_factory=list)  # total price of NEEDED offers (0 if none)
    parts_spent: int = 0
    bonus: list = field(default_factory=list)  # each bonus contract played: + pay or - forfeit


def _part_needs(run, rng, new_outlets: int) -> list[str]:
    needs = []
    level = run.level
    if level <= len(run.chem.chain):
        reaction = run.chem.chain[level - 1]
        if len(reaction.reactants) > 1:
            needs.append("mixer")
        needs += [k for k, p in NEW_REACTION_PARTS.items() if rng.random() < p]
    else:
        needs += [k for k, p in STEADY_PARTS.items() if rng.random() < p]
    for _ in range(new_outlets):
        needs += [k for k, p in NEW_OUTLET_PARTS.items() if rng.random() < p]
    return needs


def _parts(run, rng, result, new_outlets: int) -> bool:
    for kind in _part_needs(run, rng, new_outlets):
        spare = next((eq for eq in run.inventory if type(eq) is _PART_CLASS[kind]), None)
        if spare is not None:
            run.inventory.remove(spare)  # placed on the plant
            spare.pos = (0, 0)
            run.net.add(spare)
            continue
        if PART[kind].price > run.money:
            _sell_spares(run, PART[kind].price)  # the parts panel can sell inventory units mid-contract
        if run.buy_part(kind) is None:
            return False
        result.parts_spent += PART[kind].price
        eq = run.inventory.pop()
        eq.pos = (0, 0)
        run.net.add(eq)
    return True


def simulate(seed: int, policy: str, horizon: int) -> RunResult:
    shop, skill = POLICIES[policy]
    rng = random.Random(seed * 7919 + hash(policy) % 1000)
    run = SimRun(seed=seed)
    result = RunResult(policy)
    outlets_before = 1
    for level in range(1, horizon + 1):
        orders = run.contract.orders
        ok, estimate, steam = meets(run.owned, run.chem, run.contract)
        if not ok:
            result.failure = "can't meet spec (no fix bought)"
            return result
        if level > 1 and not _parts(run, rng, result, len(orders) - outlets_before):
            result.failure = "can't afford parts"
            return result
        # Play the contract: units go on the plant, delivered purity a bit under the estimate.
        for eq in list(run.inventory):
            run.inventory.remove(eq)
            eq.pos = (0, 0)
            run.net.add(eq)
        purities = [
            max(o.purity, min(0.995, p - rng.uniform(0, skill.shortfall))) for o, p in zip(orders, estimate)
        ]
        gallons = sum(o.quantity_gal for o in orders)
        offspec = gallons * rng.uniform(*skill.offspec)
        spill = gallons * rng.uniform(*skill.spill)
        pay = settle(run.contract, purities, offspec, spill, steam * rng.uniform(1.0, 1.6))
        run.money += pay.total
        run.earned += pay.total
        result.payouts.append(pay.total)
        result.completed = level
        outlets_before = len(orders)
        if level == horizon:
            break
        # Store (same steps as RunState.complete_contract).
        run.last_payout = pay
        run.reroll_cost = state_mod.REROLL_COST
        run.deal_next()
        result.could_buy_all.append(sum(o.price for o in run.offers) <= run.money)
        need_total = min(sum(o.price for o in route) for route in fix_routes(run.offers))
        result.needed.append(need_total > 0)
        result.needed_unaffordable.append(need_total > run.money)
        result.needed_price.append(need_total)
        # Units on the plant can be sold only once back in the inventory: let players do that for spares.
        for eq in [e for e in run.net.equipment if not e.fixed and isinstance(e, (Splitter, Mixer, Tank))]:
            run.net.remove(eq)
            eq.pos = None
            run.inventory.append(eq)
        play_bonus(run, rng, policy, result)  # the bonus is played before shopping is done...
        shop(run, rng)  # ... and the store waits for it
        result.money.append(run.money)
        result.owned.append(len(run.owned) + len(run.grant))
        run.advance(run.grant)
    return result


# -- report ---------------------------------------------------------------------------


def report(results: list[RunResult], horizon: int, survive_at: int) -> str:
    lines = []
    by = {p: [r for r in results if r.policy == p] for p in POLICIES}

    def fail_by(rs, n):
        return sum(1 for r in rs if r.failure and r.completed < n) / max(1, len(rs))

    mixed = sum(MIX[p] * fail_by(by[p], survive_at) for p in POLICIES)
    lines.append(
        f"FAILED BEFORE CONTRACT {survive_at} (weighted mix {', '.join(f'{p} {int(MIX[p] * 100)}%' for p in MIX)}): {mixed:.1%}"
    )
    lines.append("")
    lines.append(
        f"{'policy':10s} {'runs':>5s} {'fail<' + str(survive_at):>8s} {'fail<' + str(horizon + 1):>8s} {'avg done':>8s}  reasons"
    )
    for p, rs in by.items():
        reasons = Counter(r.failure for r in rs if r.failure)
        lines.append(
            f"{p:10s} {len(rs):5d} {fail_by(rs, survive_at):8.1%} {fail_by(rs, horizon + 1):8.1%} "
            f"{statistics.mean(r.completed for r in rs):8.2f}  {dict(reasons)}"
        )
    lines.append("")
    lines.append(
        "per store visit (before contract n):  cash after shopping (median) | units owned (mean) | could buy all 6 | NEEDED offer | NEEDED > cash"
    )
    for n in range(2, horizon + 1):
        i = n - 2
        rows = [r for r in results if len(r.money) > i]
        if not rows:
            continue
        cash = statistics.median(r.money[i] for r in rows)
        owned = statistics.mean(r.owned[i] for r in rows)
        all3 = statistics.mean(r.could_buy_all[i] for r in rows)
        need = statistics.mean(r.needed[i] for r in rows)
        short = statistics.mean(r.needed_unaffordable[i] for r in rows)
        lines.append(
            f"  contract {n}: ${cash:>6,.0f} | {owned:5.1f} | {all3:6.1%} | {need:6.1%} | {short:6.1%}"
        )
    lines.append("")
    lines.append(
        "mean price of NEEDED offers when there is one: "
        + "  ".join(
            f"#{n} ${statistics.mean(x for r in results if len(r.needed_price) > n - 2 for x in [r.needed_price[n - 2]] if x) if any(len(r.needed_price) > n - 2 and r.needed_price[n - 2] for r in results) else 0:,.0f}"
            for n in range(2, horizon + 1)
        )
    )
    pays = [statistics.mean(r.payouts[i] for r in results if len(r.payouts) > i) for i in range(horizon)]
    lines.append("")
    lines.append("mean payout by contract: " + "  ".join(f"#{i + 1} ${p:,.0f}" for i, p in enumerate(pays)))
    lines.append("")
    for p, rs in by.items():
        played = [x for r in rs for x in r.bonus]
        if played:
            won = [x for x in played if x > 0]
            lines.append(
                f"bonus contracts, {p}: played at {len(played) / max(1, sum(len(r.money) for r in rs)):.0%} of stores, "
                f"won {len(won) / len(played):.0%}, net ${statistics.mean(played):+,.0f} per bonus played"
            )
    return "\n".join(lines)


def metrics(results: list[RunResult], survive_at: int = 6) -> dict:
    by = {p: [r for r in results if r.policy == p] for p in POLICIES}

    def fail_by(rs, n):
        return sum(1 for r in rs if r.failure and r.completed < n) / max(1, len(rs))

    out = {f"fail_{p}": fail_by(rs, survive_at) for p, rs in by.items()}
    out["fail_mix"] = sum(MIX[p] * out[f"fail_{p}"] for p in POLICIES)
    out["buy_all"] = statistics.mean(x for r in results for x in r.could_buy_all) if results else 0
    cash = {n: [r.money[n - 2] for r in results if len(r.money) > n - 2] for n in range(2, 9)}
    out["cash"] = {n: statistics.median(v) for n, v in cash.items() if v}
    owned = {n: [r.owned[n - 2] for r in results if len(r.owned) > n - 2] for n in range(2, 9)}
    out["owned"] = {n: statistics.mean(v) for n, v in owned.items() if v}
    return out


def _simulate_args(args):
    return simulate(*args)


def run_batch(
    runs: int, horizon: int, params: dict | None = None, seed0: int = 0, jobs: int | None = None
) -> list[RunResult]:
    """`runs` runs per policy. Spread over every CPU core unless `jobs` is 1 (each run plays the
    real store, whose NEEDED guarantee runs the level solver)."""
    if params:
        set_params(params)
    work = [(seed0 + k, policy, horizon) for policy in POLICIES for k in range(runs)]
    if jobs == 1 or len(work) <= 8:
        return [simulate(*w) for w in work]
    from concurrent.futures import ProcessPoolExecutor

    with ProcessPoolExecutor(max_workers=jobs, initializer=set_params, initargs=(current_params(),)) as pool:
        return list(pool.map(_simulate_args, work, chunksize=4))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs", type=int, default=1500, help="runs per policy")
    ap.add_argument("--horizon", type=int, default=8, help="contracts per run")
    ap.add_argument("--survive", type=int, default=6, help="report failures before this contract")
    ap.add_argument("--set", nargs="*", default=[], help="NAME=value overrides, e.g. BASE_PAY=400")
    args = ap.parse_args(argv)
    params = {}
    for item in args.set:
        name, value = item.split("=")
        params[name] = float(value) if "." in value else int(value)
    results = run_batch(args.runs, args.horizon, params)
    print("params:", current_params())
    print(report(results, args.horizon, args.survive))


if __name__ == "__main__":
    main()
