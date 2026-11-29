"""One roguelike run: the chemistry, the plant that persists between contracts, money and progression."""

import copy
import random
import threading

from goop_sim.content.equipment import Namer, level_grant, starting_hand
from goop_sim.content.parts import PART
from goop_sim.content import solver
from goop_sim.content.store import Offer, fixing_column, reroll_offers, sell_price, stock_store
from goop_sim.content.upgrades import Upgrade
from goop_sim.run.contract import Contract, Payout, make_contract, settle
from goop_sim.sim.chemistry import generate_chemistry
from goop_sim.sim.equipment import Equipment, Feed, Outlet
from goop_sim.sim.network import Network
from goop_sim.sim.stream import Stream

RESTARTS = 2  # per contract: restock the feed and empty the plant
START_MONEY = 325
REROLL_COST = 50
REROLL_STEP = 25  # each reroll in the same store costs this much more
FEED_HEADROOM = 1.15  # a contract's feed covers the solver's measured need by this much
MIN_ORDER_GAL = 20  # orders too costly for any feed top-up shrink, but not below this
FEED_TOPUP_MAX = 10.0  # the feed for a contract can be raised up to this many times its rolled size


class RunState:
    """The plant runs live; a contract is met as soon as enough on-spec product has arrived.

    Running out of feed without meeting it costs a restart; with none left the run is over.
    Off-spec product and spills are tallied across restarts and charged at payout.
    """

    def __init__(self, seed: int | None = None):
        self.seed = seed if seed is not None else random.randrange(2**31)
        self.rng = random.Random(self.seed)
        self.chem = generate_chemistry(self.rng)
        self.namer = Namer()
        self.net = Network()
        self.feed = Feed("FEED")
        self.products: list[Outlet] = []  # one PRODUCT outlet per order; more are added as contracts grow
        self.waste = Outlet("WASTE", n_in=3)
        for fixture in (self.feed, self.waste):
            self.net.add(fixture)
        self.inventory: list[Equipment] = starting_hand(self.rng, self.chem, self.namer)
        self.money = START_MONEY
        self.earned = 0
        self.level = 1
        self.last_payout: Payout | None = None
        self.offers: list[Offer] = []
        self.reroll_cost = REROLL_COST
        self.next_contract: Contract | None = None  # rolled when a contract is paid, shown in the store
        self.grant: list[Equipment] = []  # free units for the next contract, known at payout
        self._feed_job: dict | None = None  # background feed sizing for next_contract (see schedule_feed)
        first = make_contract(self.level, self.chem, self.rng)
        # No store before contract 1: if the dealt hand can't reach its purity, deal a column that can.
        for _ in range(3):
            unmet = solver.first_unmet(self.owned, self.chem, first)
            if unmet is None:
                break
            self.inventory.append(fixing_column(self.rng, self.chem, self.namer, 1, unmet, self.owned, first))
        self.ensure_feed(first, self.owned)
        self.start_contract(first)

    # -- contract ---------------------------------------------------------

    @property
    def product(self) -> Outlet:
        """The first PRODUCT outlet (the level's main order)."""
        return self.products[0]

    def start_contract(self, contract: Contract) -> None:
        self.contract = contract
        while len(self.products) < len(contract.orders):
            n = len(self.products) + 1
            outlet = Outlet("PRODUCT" if n == 1 else f"PRODUCT {n}")
            self.products.append(outlet)
            self.net.add(outlet)
        for outlet, order in zip(self.products, contract.orders):
            outlet.spec = order.spec
        for outlet in self.products[len(contract.orders) :]:
            outlet.spec = None  # not used by this contract
        self.restarts_left = RESTARTS
        self.carried_offspec = 0.0
        self.carried_spill = 0.0
        self.reset_plant()

    def reset_plant(self) -> None:
        """Restock the feed, empty tanks and outlets. Layout and settings are kept."""
        for eq in self.net.equipment + self.inventory:
            eq.reset()
        self.feed.stock = self.contract.feed.copy()
        self.net.clear_spills()
        self.net.clear_flow()
        for pipe in self.net.pipes:
            pipe.empty()

    def ensure_feed(self, contract: Contract, owned: list[Equipment], cancel: threading.Event | None = None) -> None:
        """Beatability guarantee for quantity: if `owned` can reach the contract's purities but
        the level solver's built plant, run in the real simulation, needs more feed than the
        contract has (with FEED_HEADROOM to spare), give it more. Feed is free; only purity is
        the player's problem. Up to FEED_TOPUP_MAX times the rolled feed; if even that isn't
        enough (deep products can cost ~1,000 gal of feed per gallon), the orders shrink until it
        is (pay doesn't depend on quantity). Safe to call again (after a reroll)."""
        if not contract.rolled_feed:
            contract.rolled_feed = Stream(contract.feed)
        rolled = contract.rolled_feed
        cap = FEED_TOPUP_MAX * rolled.total()
        need = solver.measure_feed(owned, self.chem, contract, cap / FEED_HEADROOM, cancel=cancel)
        for _ in range(4):
            if need < float("inf") or (cancel and cancel.is_set()):
                break
            estimate = solver.feed_required(owned, self.chem, contract)
            if estimate == float("inf") or all(o.quantity_gal <= MIN_ORDER_GAL for o in contract.orders):
                return  # purity is out of reach: the store's NEEDED offers are for that
            shrink = min(0.8, 0.8 * cap / FEED_HEADROOM / estimate)
            for o in contract.orders:
                o.quantity_gal = max(MIN_ORDER_GAL, round(o.quantity_gal * shrink, -1))
            need = solver.measure_feed(owned, self.chem, contract, cap / FEED_HEADROOM, cancel=cancel)
        if need == float("inf"):
            return
        scale = max(1.0, min(FEED_TOPUP_MAX, FEED_HEADROOM * need / rolled.total()))
        contract.feed = Stream({k: round(v * scale) for k, v in rolled.items()})

    def schedule_feed(self) -> None:
        """Size the next contract's feed (ensure_feed) in a background thread, so opening the
        store or rerolling doesn't freeze the game. It works on a copy of the contract; the result
        is applied by settle_feed (the store polls it; advance waits for it). A newer request
        supersedes an older one."""
        if self.next_contract is None:
            return
        if self._feed_job:
            self._feed_job["cancel"].set()
        work = copy.deepcopy(self.next_contract)  # orders and feed only; units are read, not copied
        job = {"for": self.next_contract, "work": work, "done": threading.Event(), "cancel": threading.Event()}
        owned = list(self.rails())

        def compute():
            try:
                self.ensure_feed(work, owned, cancel=job["cancel"])
            finally:
                job["done"].set()

        job["thread"] = threading.Thread(target=compute, daemon=True)
        self._feed_job = job
        job["thread"].start()

    @property
    def feed_pending(self) -> bool:
        """The next contract's feed is still being sized."""
        return bool(self._feed_job) and not self._feed_job["done"].is_set()

    def settle_feed(self, wait: bool = False) -> None:
        """Apply a finished background feed sizing to the next contract (with `wait`, finish it first)."""
        job = self._feed_job
        if not job:
            return
        if wait:
            job["done"].wait()
        if not job["done"].is_set():
            return
        self._feed_job = None
        if job["cancel"].is_set() or job["for"] is not self.next_contract:
            return
        target, work = job["for"], job["work"]
        target.feed, target.rolled_feed = work.feed, work.rolled_feed
        for order, done in zip(target.orders, work.orders):
            order.quantity_gal = done.quantity_gal

    def rails(self) -> list[Equipment]:
        """What the plant will have for the next contract if you buy only the NEEDED offers."""
        return self.owned + self.grant + [o.item for o in self.offers if o.needed and not o.is_upgrade]

    @property
    def offspec_total(self) -> float:
        return self.carried_offspec + sum(o.rejected_gal for o in self.products)

    @property
    def spill_total(self) -> float:
        return self.carried_spill + self.net.spilled_gal

    @property
    def met(self) -> bool:
        return self.contract.check(self.products)

    @property
    def feed_empty(self) -> bool:
        return self.feed.stock.total() < 1.0

    def restart(self) -> bool:
        if self.restarts_left <= 0:
            return False
        self.restarts_left -= 1
        self.carried_offspec = self.offspec_total
        self.carried_spill = self.spill_total
        self.reset_plant()
        return True

    def preview_payout(self) -> Payout:
        purities = [o.accepted_purity for o in self.products[: len(self.contract.orders)]]
        return settle(self.contract, purities, self.offspec_total, self.spill_total)

    def complete_contract(self) -> Payout:
        """Pay out the met contract and stock the store. Call once per contract."""
        payout = self.preview_payout()
        self.money += payout.total
        self.earned += payout.total
        self.last_payout = payout
        self.reroll_cost = REROLL_COST
        self.next_contract = make_contract(self.level + 1, self.chem, self.rng, min_orders=len(self.products))
        self.grant = level_grant(self.rng, self.chem, self.namer, self.level + 1)
        self.offers = stock_store(self.rng, self.chem, self.namer, self.level + 1, self.next_contract, self.owned + self.grant)
        self.schedule_feed()
        return payout

    # -- store ------------------------------------------------------------

    @property
    def owned(self) -> list[Equipment]:
        """Every unit the player has: on the plant (not FEED/PRODUCT/WASTE) or in the inventory."""
        return [eq for eq in self.net.equipment if not eq.fixed] + list(self.inventory)

    def targets(self, offer: Offer) -> list[Equipment]:
        """Owned units (and the free units arriving with the next contract) an upgrade fits."""
        return [eq for eq in self.owned + self.grant if offer.item.fits(eq)] if offer.is_upgrade else []

    def buy(self, offer: Offer, target: Equipment | None = None) -> bool:
        """Buy an offer. A unit goes to the inventory; an upgrade is applied to `target`, which
        must be an owned unit it fits."""
        if offer not in self.offers or offer.sold or offer.price > self.money:
            return False
        if isinstance(offer.item, Upgrade):
            if target is None or target not in self.targets(offer):
                return False
            offer.item.apply(target)
        else:
            self.inventory.append(offer.item)
        self.money -= offer.price
        offer.sold = True
        offer.locked = False
        return True

    def toggle_lock(self, offer: Offer) -> None:
        """Lock an offer so the next reroll keeps it. One lock at a time."""
        if offer.sold or offer not in self.offers:
            return
        was = offer.locked
        for o in self.offers:
            o.locked = False
        offer.locked = not was

    def reroll(self) -> bool:
        """New stock in every slot except the locked one. Costs more each time per visit."""
        if self.reroll_cost > self.money:
            return False
        self.money -= self.reroll_cost
        self.reroll_cost += REROLL_STEP
        self.offers = reroll_offers(self.offers, self.rng, self.chem, self.namer, self.level + 1, self.next_contract, self.owned + self.grant)
        self.schedule_feed()
        return True

    def sell_price(self, eq: Equipment) -> int:
        return sell_price(eq)

    def sell(self, eq: Equipment) -> bool:
        """Sell a unit from the inventory (not one on the plant) for half its price."""
        if eq not in self.inventory:
            return False
        self.inventory.remove(eq)
        self.money += sell_price(eq)
        return True

    def next_grant(self) -> list[Equipment]:
        """The free units for the next contract (rolled at payout)."""
        return self.grant

    def buy_part(self, key: str) -> Equipment | None:
        """Buy a basic part from the parts bin at its fixed price; it goes to the inventory."""
        part = PART[key]
        if part.price > self.money:
            return None
        self.money -= part.price
        eq = part.build(self.namer)
        self.inventory.append(eq)
        return eq

    def advance(self, grant: list[Equipment]) -> None:
        """Move to the next contract, keeping the plant and adding the free equipment."""
        self.settle_feed(wait=True)
        self.inventory.extend(grant)
        self.offers = []
        self.grant = []
        self.level += 1
        contract = self.next_contract or make_contract(self.level, self.chem, self.rng, min_orders=len(self.products))
        self.next_contract = None
        self.start_contract(contract)
