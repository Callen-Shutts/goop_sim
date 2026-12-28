"""One roguelike run: the chemistry, the plant that persists between contracts, money and progression."""

import copy
import random
import threading
import uuid
from collections import Counter

from goop_sim.content import solver
from goop_sim.content.equipment import Namer, level_grant, price_of, starting_hand
from goop_sim.content.parts import PART
from goop_sim.content.store import (
    Offer,
    backstop_kit,
    fix_routes,
    fixing_item,
    reroll_offers,
    sell_price,
    stock_store,
)
from goop_sim.content.upgrades import Upgrade
from goop_sim.run.contract import FEED_GAL, Contract, Payout, feed_name, make_bonus, make_contract, settle
from goop_sim.sim.chemistry import generate_chemistry
from goop_sim.sim.equipment import Equipment, Feed, Outlet
from goop_sim.sim.network import Network
from goop_sim.sim.stream import Stream

RESTARTS = 2  # per contract: restock the feed and empty the plant
START_MONEY = 325
WIN_LEVEL = 10  # meeting this contract wins the run; it can go on after that
REROLL_COST = 50
REROLL_STEP = 25  # each reroll in the same store costs this much more
FEED_HEADROOM = 1.15  # a contract's feed covers the solver's measured need by this much
MIN_ORDER_GAL = 20  # orders too costly for any feed top-up shrink, but not below this
EASE_ROUNDS = 4  # tries, each with every purity lower by EASE_PURITY, before giving up on sizing the feed
EASE_PURITY = 0.04
FEED_TOPUP_MAX = 10.0  # the feed for a contract can be raised up to this many times its rolled size
FEED_ROUNDS = (
    4  # sizing rounds: each confirms its feed by measuring with it (a capped, short feed shrinks the orders)
)
BONUS_HEADROOM = 1.25  # a bonus contract's feed: what the solver's plant needs, plus this much
MIN_BONUS_FEED = 300  # gallons, for each raw feed a bonus contract uses


class RunState:
    """The plant runs live; a contract is met as soon as enough on-spec product has arrived.

    Running out of feed without meeting it costs a restart; with none left the run is over.
    Off-spec product and spills are tallied across restarts and charged at payout.
    """

    def __init__(self, seed: int | None = None):
        self._setup(seed)
        self._deal_first()

    def _setup(self, seed: int | None, chem=None, deal: bool = True) -> None:
        """Everything a run starts with but its first contract: the chemistry (rolled unless
        given), an empty plant with its WASTE outlet, the dealt hand (unless `deal` is False),
        money and store state. The tutorial (run/tutorial.py) builds its run from this too."""
        # A new run's seed is meant to be unpredictable; everything after it comes from self.rng.
        self.seed = seed if seed is not None else random.randrange(2**31)  # noqa: TID251
        self.rng = random.Random(self.seed)
        self.chem = chem if chem is not None else generate_chemistry(self.rng)
        # Which run this is, for the collection: the seed can be typed again, the id can't.
        self.run_id = uuid.uuid4().hex
        self.rares: Counter = Counter()  # rare cards bought, by archetype or upgrade key
        self.won = False  # contract WIN_LEVEL is met
        self.win_seen = False  # ... and the win screen has been left for the store
        self.tutorial = False  # the guided tutorial run: never saved, ends back at the title screen
        self.namer = Namer()
        self.net = Network()
        self.feeds: dict[
            str, Feed
        ] = {}  # inlet name -> fixture: FEED A, FEED B, BUY C ... (added as contracts bring them)
        self.products: list[Outlet] = []  # one PRODUCT outlet per order; more are added as contracts grow
        self.waste = Outlet("WASTE", n_in=3)
        self.net.add(self.waste)
        self.inventory: list[Equipment] = starting_hand(self.rng, self.chem, self.namer) if deal else []
        self.money = START_MONEY
        self.earned = 0
        self.level = 1
        self.last_payout: Payout | None = None
        self.offers: list[Offer] = []
        self.reroll_cost = REROLL_COST
        self.next_contract: Contract | None = None  # rolled when a contract is paid, shown in the store
        self.grant: list[Equipment] = []  # free units for the next contract, known at payout
        self._feed_job: dict | None = None  # background feed sizing for next_contract (see schedule_feed)
        self.kit: list[Equipment] = []  # the store's backstops for the next contract (see store.backstop_kit)
        # The store's optional bonus contract (contract.make_bonus): offered, sized in the
        # background (schedule_bonus), maybe played (in_bonus), then won or failed.
        self.bonus: Contract | None = None
        self.bonus_ready = False
        self.bonus_result: str | None = None  # "won" or "failed" once played
        self.bonus_payout: Payout | None = None
        self.in_bonus = False
        self._bonus_job: dict | None = None
        self._deal_job: dict | None = None  # the store being stocked in the background (see _deal)

    def _deal_first(self) -> None:
        """Roll contract 1 and make sure the dealt hand can beat it, then start it."""
        first = make_contract(self.level, self.chem, self.rng)
        # No store before contract 1: if the dealt hand can't reach its purity, deal what can
        # (more stages, a decanter, a better reactor); failing that, ask only for what it reaches.
        for _ in range(3):
            unmet = solver.first_unmet(self.owned, self.chem, first)
            if unmet is None:
                break
            self.inventory.append(
                fixing_item(self.rng, self.chem, self.namer, 1, unmet, self.owned, first)[0]
            )
        solver.cap_purities(first, self.owned, self.chem)
        # The dealt columns start set up the way the solver would run them for contract 1.
        for train in solver.solve(self.owned, self.chem, first).trains.values():
            for col, config in zip(train.columns, train.configs):
                col.configure(config)
        self.ensure_feed(first, self.owned)
        self.start_contract(first)

    # -- saving -----------------------------------------------------------

    def __getstate__(self) -> dict:
        """Pickle everything but the background feed-sizing job (a thread); resume() restarts it. A
        store still being stocked is waited for: half a store can't be saved."""
        self.settle_deal(wait=True)
        state = dict(self.__dict__)
        state["_feed_job"] = None
        state["_bonus_job"] = None
        return state

    def __setstate__(self, state: dict) -> None:
        self.__dict__.update(state)
        for key, value in (
            ("bonus", None),
            ("bonus_ready", False),
            ("bonus_result", None),
            ("bonus_payout", None),
            ("in_bonus", False),
            ("_bonus_job", None),
            ("_deal_job", None),
            ("tutorial", False),
            ("won", False),
            ("win_seen", False),
        ):
            self.__dict__.setdefault(key, value)
        if "run_id" not in self.__dict__:  # a save from before the collection
            self.run_id = f"seed-{self.seed}"
            self.rares = self._rares_owned()
        # Saves from before reactions kept volume made 1 product per extent (2A + 3C -> D). Fix
        # the chain in place: reactors share these Reaction objects, so they are fixed too.
        for reaction in self.chem.chain:
            if len(reaction.products) == 1:
                product = next(iter(reaction.products))
                reaction.products[product] = sum(reaction.reactants.values())

    def _rares_owned(self) -> Counter:
        """Rare units still owned. Rare upgrades can't be told apart once applied."""
        return Counter(eq.trait for eq in self.owned if eq.rarity == "rare")

    def resume(self) -> None:
        """After loading: size the next contract's feed again if it wasn't finished when saved
        (a sized contract has its rolled feeds set)."""
        if self.next_contract is not None and self.next_contract.rolled_feeds is None:
            self.schedule_feed()
        if self.bonus is not None and not self.bonus_ready and not self.in_bonus:
            self.schedule_bonus()

    # -- contract ---------------------------------------------------------

    @property
    def product(self) -> Outlet:
        """The first PRODUCT outlet (the level's main order)."""
        return self.products[0]

    @property
    def feed(self) -> Feed:
        """FEED A, the first raw material's inlet."""
        return self.feeds[feed_name("A")]

    def inlet(self, name: str) -> Feed:
        """The inlet fixture `name`, added to the plant the first time a contract needs it."""
        if name not in self.feeds:
            self.feeds[name] = Feed(name)
            self.net.add(self.feeds[name])
        return self.feeds[name]

    def start_contract(self, contract: Contract) -> None:
        self.contract = contract
        for s in contract.feeds:
            self.inlet(feed_name(s))
        if contract.bought:
            self.inlet(contract.bought.name)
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
        self.carried_steam = 0.0
        self.carried_bought = 0.0
        self.reset_plant()

    def reset_plant(self) -> None:
        """Restock every inlet, empty tanks and outlets. Layout and settings are kept. An inlet
        this contract doesn't supply (a raw material it doesn't use, a BUY offer from an earlier
        contract) stays empty."""
        for eq in self.net.equipment + self.inventory:
            eq.reset()
        c = self.contract
        for fixture in self.feeds.values():
            fixture.restock(None)
        for s, stock in c.feeds.items():
            self.feeds[feed_name(s)].restock(stock)
        if c.bought:
            self.feeds[c.bought.name].restock(c.bought.stream, c.bought.price)
        self.net.clear_spills()
        self.net.clear_flow()
        for pipe in self.net.pipes:
            pipe.empty()

    def ensure_feed(
        self,
        contract: Contract,
        owned: list[Equipment],
        cancel: threading.Event | None = None,
        keep: bool = False,
    ) -> None:
        """Beatability guarantee for quantity: if `owned` can reach the contract's purities but
        the level solver's built plant, run in the real simulation, needs more feed than the
        contract has (with FEED_HEADROOM to spare), give it more. Feed is free; only purity is
        the player's problem. Up to FEED_TOPUP_MAX times the rolled feed; if even that isn't
        enough (deep products can cost ~1,000 gal of feed per gallon), the orders shrink until it
        is (pay doesn't depend on quantity). Safe to call again (after a reroll); with `keep`, the
        feed an earlier call gave is only ever added to.

        Purity is re-checked against `owned` (the plant on rails) with the final feed: the solver's
        search can land on a worse design for a hair's change in feed composition (rounding the
        feed to whole gallons), and an order out of reach is lowered to what is reachable."""
        if not contract.rolled_feeds:
            contract.rolled_feeds = {s: Stream(st) for s, st in contract.feeds.items()}
        solver.cap_purities(contract, owned, self.chem)
        rolled = contract.rolled_feeds
        caps = {s: FEED_TOPUP_MAX * st.total() / FEED_HEADROOM for s, st in rolled.items()}

        def cancelled():
            return cancel is not None and cancel.is_set()

        scale = dict.fromkeys(rolled, 1.0)
        if keep:
            scale = {s: contract.feeds[s].total() / st.total() for s, st in rolled.items()}
        for _round in range(FEED_ROUNDS):
            need = self._workable_need(contract, owned, caps, cancel)
            if need is None or cancelled():
                return
            # Each raw feed on its own: a plant draws them in its own ratio, not the rolled one.
            # Never less than an earlier round gave: two near-equal designs with different ratios
            # could otherwise swap places every round, each short of the feed sized for the other.
            scale = {
                s: max(scale[s], min(FEED_TOPUP_MAX, FEED_HEADROOM * need.get(s, 0.0) / st.total()))
                for s, st in rolled.items()
            }
            contract.feeds = {
                s: Stream({k: round(v * scale[s]) for k, v in st.items()}) for s, st in rolled.items()
            }
            # Confirm with the feed as it will be (rounded) and the purities as they will be: a
            # lowered purity or a hair's change in composition can mean a different design.
            lowered = solver.cap_purities(contract, owned, self.chem)
            supplied = {s: st.total() for s, st in contract.feeds.items()}
            check = solver.measure_feed(owned, self.chem, contract, supplied, cancel=cancel)
            if lowered or check is None:
                continue
            short = [s for s, v in check.items() if v * FEED_HEADROOM > supplied[s] * 1.0001 + 1]
            if not short:
                return  # enough of every feed
            capped = [s for s in short if scale.get(s, 0.0) >= FEED_TOPUP_MAX]
            if capped:
                # A feed already at the top-up limit is still short (measure_feed extrapolates
                # past what it was given): ask for less instead.
                shrink = 0.95 * min(supplied[s] / (check[s] * FEED_HEADROOM) for s in capped)
                if all(o.quantity_gal <= MIN_ORDER_GAL for o in contract.orders):
                    return
                for o in contract.orders:
                    o.quantity_gal = max(MIN_ORDER_GAL, round(o.quantity_gal * shrink, -1))

    def _workable_need(self, contract, owned, caps, cancel) -> Stream | None:
        """What `owned` draws of each raw feed for the contract, made easier until that fits in
        `caps`: smaller orders first. If even the smallest don't fit, filling the reactors is what
        costs so much (a spec only a wasteful design reaches), so the original orders come back at a
        lower purity, which opens up thriftier designs. None if nothing helps."""
        asked = [o.quantity_gal for o in contract.orders]
        for _ease in range(EASE_ROUNDS):
            need = solver.measure_feed(owned, self.chem, contract, caps, cancel=cancel)
            for _ in range(4):
                if need is not None or (cancel is not None and cancel.is_set()):
                    return need
                estimate = solver.feed_required(owned, self.chem, contract)
                if estimate is None:
                    return None  # purity is out of reach: the store's NEEDED offers are for that
                if all(o.quantity_gal <= MIN_ORDER_GAL for o in contract.orders):
                    break
                shrink = min([0.8] + [0.8 * caps[s] / v for s, v in estimate.items() if v > 0])
                for o in contract.orders:
                    o.quantity_gal = max(MIN_ORDER_GAL, round(o.quantity_gal * shrink, -1))
                need = solver.measure_feed(owned, self.chem, contract, caps, cancel=cancel)
            if need is not None:
                return need
            for o, quantity in zip(contract.orders, asked):
                o.quantity_gal = quantity
                o.purity = max(solver.MIN_PURITY, round(o.purity - EASE_PURITY, 2))
        return None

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
        job = {
            "for": self.next_contract,
            "work": work,
            "done": threading.Event(),
            "cancel": threading.Event(),
        }
        plants = self.rails()

        def compute():
            try:
                # Enough feed whichever way you fix the plant: each size only adds to the last.
                for i, owned in enumerate(plants):
                    asked = [(o.quantity_gal, o.purity) for o in work.orders]
                    self.ensure_feed(work, owned, cancel=job["cancel"], keep=i > 0)
                    if i > 0 and asked != [(o.quantity_gal, o.purity) for o in work.orders]:
                        # Easier orders can mean another design, so the first plant is checked again.
                        self.ensure_feed(work, plants[0], cancel=job["cancel"], keep=True)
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
        target.feeds, target.rolled_feeds = work.feeds, work.rolled_feeds
        for order, done in zip(target.orders, work.orders):
            order.quantity_gal = done.quantity_gal
            order.purity = done.purity

    def rails(self) -> list[list[Equipment]]:
        """What the plant can have for the next contract if you buy only the NEEDED offers: one
        list, or one per card where two of them do the same job."""
        base = self.owned + self.grant
        return [base + [o.item for o in route] for route in fix_routes(self.offers)]

    @property
    def offspec_total(self) -> float:
        return self.carried_offspec + sum(o.rejected_gal for o in self.products)

    @property
    def spill_total(self) -> float:
        return self.carried_spill + self.net.spilled_gal

    @property
    def steam_total(self) -> float:
        return self.carried_steam + self.net.steam

    @property
    def bought_total(self) -> float:
        """Dollars of bought feed drawn this contract (all attempts)."""
        return self.carried_bought + sum(f.price * f.drawn_gal for f in self.feeds.values())

    @property
    def met(self) -> bool:
        return self.contract.check(self.products)

    @property
    def feed_empty(self) -> bool:
        """A raw material this contract supplies has run out."""
        return any(self.feeds[feed_name(s)].stock.total() < 1.0 for s in self.contract.feeds)

    def restart(self) -> bool:
        if self.restarts_left <= 0:
            return False
        self.restarts_left -= 1
        self.carried_offspec = self.offspec_total
        self.carried_spill = self.spill_total
        self.carried_steam = self.steam_total
        self.carried_bought = self.bought_total
        self.reset_plant()
        return True

    def preview_payout(self) -> Payout:
        purities = [o.accepted_purity for o in self.products[: len(self.contract.orders)]]
        return settle(
            self.contract, purities, self.offspec_total, self.spill_total, self.steam_total, self.bought_total
        )

    def _bank(self) -> Payout:
        """Add the payout to the cash. Bought feed can cost more than the contract pays (it is
        charged on every attempt), but the balance never goes below $0, like a bonus forfeit."""
        payout = self.preview_payout()
        change = max(-self.money, payout.total)
        self.money += change
        self.earned += change
        return payout

    def complete_contract(self, wait: bool = True) -> Payout:
        """Pay out the met contract and stock the store. Call once per contract. Without `wait` the
        store is stocked in the background: see `dealing`."""
        payout = self._bank()
        self.last_payout = payout
        self.won = self.won or self.level >= WIN_LEVEL
        self.reroll_cost = REROLL_COST
        self._deal(self.deal_next, wait)
        return payout

    def _deal(self, stock, wait: bool) -> None:
        """Run `stock` (it fills the store), in a background thread unless `wait`: with a big plant
        it can take many seconds. Until settle_deal says it is done, leave the run alone."""
        if wait:
            stock()
            return
        job: dict = {"done": threading.Event(), "error": None}

        def work():
            try:
                stock()
            except Exception as exc:  # raised again by settle_deal, on the caller's thread
                job["error"] = exc
            finally:
                job["done"].set()

        self._deal_job = job
        threading.Thread(target=work, daemon=True).start()

    @property
    def dealing(self) -> bool:
        """The store is still being stocked in the background."""
        return self._deal_job is not None and not self._deal_job["done"].is_set()

    def settle_deal(self, wait: bool = False) -> bool:
        """True once a store stocked in the background is ready (at once if none is)."""
        job = self._deal_job
        if job is None:
            return True
        if wait:
            job["done"].wait()
        if not job["done"].is_set():
            return False
        self._deal_job = None
        if job["error"] is not None:
            raise job["error"]
        return True

    def deal_next(self) -> None:
        """Roll the next contract, its free units and the store. Orders the plant couldn't reach
        even with the store's backstops are lowered to what it can (separation has physical
        limits), so buying the NEEDED offers is always enough."""
        self.next_contract = make_contract(self.level + 1, self.chem, self.rng, min_orders=len(self.products))
        self.grant = level_grant(self.rng, self.chem, self.namer, self.level + 1)
        self.kit = backstop_kit(
            self.rng, self.chem, self.next_contract, self.owned + self.grant, self.level + 1
        )
        solver.cap_purities(self.next_contract, self.owned + self.grant + self.kit, self.chem)
        self.offers = stock_store(
            self.rng,
            self.chem,
            self.namer,
            self.level + 1,
            self.next_contract,
            self.owned + self.grant,
            self.kit,
        )
        self.schedule_feed()
        self.bonus = make_bonus(self.contract, self.rng)
        self.bonus_ready = False
        self.bonus_result = None
        self.bonus_payout = None
        if self._bonus_job:
            self._bonus_job["cancel"].set()
            self._bonus_job = None

    # -- bonus contract -------------------------------------------------------

    def size_bonus(
        self, bonus: Contract, owned: list[Equipment], cancel: threading.Event | None = None
    ) -> bool:
        """Set a bonus contract's feed: what the level solver's plant built from `owned` really
        draws to meet it, plus BONUS_HEADROOM (regular contracts get far more). Purities the plant
        can't reach are lowered to what it can. False if the plant can't make it at all."""
        solver.cap_purities(bonus, owned, self.chem)
        caps = {s: FEED_TOPUP_MAX * max(FEED_GAL, st.total()) for s, st in bonus.feeds.items()}
        need = solver.measure_feed(owned, self.chem, bonus, caps, cancel=cancel)
        if need is None:
            return False
        feeds = {}
        for s, st in bonus.feeds.items():
            gal = BONUS_HEADROOM * need.get(s, 0.0)
            if gal < 1.0:
                continue  # the plant doesn't draw this raw material: none supplied
            total = st.total()
            gal = max(MIN_BONUS_FEED, round(gal, -1))
            feeds[s] = Stream({k: round(v / total * gal) for k, v in st.items()})
        bonus.feeds = feeds
        bonus.rolled_feeds = {s: Stream(st) for s, st in feeds.items()}
        return bool(feeds)

    def schedule_bonus(self) -> None:
        """Size the bonus contract in a background thread (the store calls this when it opens;
        settle_bonus applies the result). Simulations that never play bonuses don't pay for it."""
        if self.bonus is None or self.bonus_ready or self.in_bonus or self._bonus_job:
            return
        work = copy.deepcopy(self.bonus)
        job = {
            "for": self.bonus,
            "work": work,
            "done": threading.Event(),
            "cancel": threading.Event(),
            "ok": False,
        }
        owned = list(self.owned)

        def compute():
            try:
                job["ok"] = self.size_bonus(work, owned, cancel=job["cancel"])
            finally:
                job["done"].set()

        job["thread"] = threading.Thread(target=compute, daemon=True)
        self._bonus_job = job
        job["thread"].start()

    @property
    def bonus_pending(self) -> bool:
        return self.bonus is not None and not self.bonus_ready

    def settle_bonus(self, wait: bool = False) -> None:
        """Apply a finished bonus sizing (with `wait`, start and finish it first). A bonus the
        plant can't make is withdrawn."""
        if self.bonus is not None and not self.bonus_ready and not self._bonus_job and wait:
            self.schedule_bonus()
        job = self._bonus_job
        if not job:
            return
        if wait:
            job["done"].wait()
        if not job["done"].is_set():
            return
        self._bonus_job = None
        if job["cancel"].is_set() or job["for"] is not self.bonus:
            return
        if not job["ok"]:
            self.bonus = None
            return
        work = job["work"]
        self.bonus.feeds, self.bonus.rolled_feeds = work.feeds, work.rolled_feeds
        for order, done in zip(self.bonus.orders, work.orders):
            order.quantity_gal, order.purity = done.quantity_gal, done.purity
        self.bonus_ready = True

    def accept_bonus(self) -> bool:
        """Play the bonus contract now, with the plant as it is. The store stays as it was."""
        if self.bonus is None or self.bonus_result or self.in_bonus:
            return False
        self.settle_bonus(wait=True)
        if self.bonus is None:
            return False
        self.in_bonus = True
        self.start_contract(self.bonus)
        return True

    def complete_bonus(self) -> Payout:
        """Pay out the met bonus contract; back to the store."""
        payout = self._bank()
        self.bonus_payout = payout
        self.bonus_result = "won"
        self.in_bonus = False
        return payout

    def fail_bonus(self) -> int:
        """Out of feed with no restarts left on the bonus contract: pay the forfeit (never below
        $0) and go back to the store. Returns what it cost."""
        cost = min(self.money, self.bonus.forfeit) if self.bonus else 0
        self.money -= cost
        self.bonus_result = "failed"
        self.in_bonus = False
        return cost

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
            if offer.choice:  # the other card did the same job: it is just another card now
                for o in self.offers:
                    if o.choice and o is not offer:
                        o.needed, o.choice = "", False
                offer.choice = False
        if offer.rarity == "rare":
            self.rares[offer.key] += 1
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

    def reroll(self, wait: bool = True) -> bool:
        """New stock in every slot except the locked one. Costs more each time per visit. Without
        `wait` the new cards are found in the background: see `dealing`."""
        if self.reroll_cost > self.money:
            return False
        self.money -= self.reroll_cost
        self.reroll_cost += REROLL_STEP
        self._deal(self._restock, wait)
        return True

    def _restock(self) -> None:
        self.offers = reroll_offers(
            self.offers,
            self.rng,
            self.chem,
            self.namer,
            self.level + 1,
            self.next_contract,
            self.owned + self.grant,
            self.kit,
        )
        self.schedule_feed()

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
        eq = part.build(self.namer, self.chem)
        eq.discount = price_of(eq) - part.price
        self.inventory.append(eq)
        return eq

    def advance(self, grant: list[Equipment]) -> None:
        """Move to the next contract, keeping the plant and adding the free equipment."""
        self.settle_feed(wait=True)
        self.inventory.extend(grant)
        self.offers = []
        self.grant = []
        if self._bonus_job:
            self._bonus_job["cancel"].set()
            self._bonus_job = None
        self.bonus, self.bonus_ready, self.bonus_result, self.bonus_payout = None, False, None, None
        self.level += 1
        contract = self.next_contract or make_contract(
            self.level, self.chem, self.rng, min_orders=len(self.products)
        )
        self.next_contract = None
        self.start_contract(contract)
