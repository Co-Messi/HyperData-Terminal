from __future__ import annotations

import asyncio
import logging
import math
import time
import time as _time  # wall-clock stamps (time.monotonic is used for rate limiting)
from dataclasses import dataclass, field

import aiohttp

from hyperdata_terminal.data_layer import address_store
from hyperdata_terminal.data_layer.whale_index import MAX_WHALES

logger = logging.getLogger(__name__)

API_URL = "https://api.hyperliquid.xyz/info"

RATE_LIMIT_PER_SEC = 10

# Per-cycle address budget (H4). scan() used to walk EVERY tracked address
# at 10 req/s, so cycle time grew linearly with the store — 50k addresses
# was an 83-minute cycle behind a 15s scan_interval, and nothing reported
# it. Now each cycle scans at most this many addresses (15 batches of
# RATE_LIMIT_PER_SEC), round-robin across cycles, and serves the rest from a
# per-address cache whose distance-to-liquidation is recomputed from fresh
# prices every cycle. Every position carries the time it was actually
# scanned.
SCAN_ADDRESS_BUDGET = 150

# Part of that budget kept for the whale list (whale_index.py); the rest goes
# to wallets found in recent trades. Until every whale has been looked at once
# whales take the whole budget, so the largest positions show up first. After
# that the WHALE_HOT_SLOTS wallets with the largest known positions are
# re-fetched every cycle and the others oldest first.
WHALE_SCAN_SLOTS = 60
WHALE_HOT_SLOTS = 20
# A wallet known to hold a position this large stays on the whale list when a
# refresh no longer ranks it: PnL ranks who moved, and a big position can have
# a quiet day. At most WHALE_KEEP_MAX of them, inside MAX_WHALES.
WHALE_KEEP_USD = 5_000_000.0
WHALE_KEEP_MAX = 100

# Seconds the hub sleeps between scan() cycles (HyperDataHub's default
# scan_interval). Lives here because the staleness threshold below is
# derived from it; a hub configured with a LONGER interval is told at
# construction that the threshold no longer holds.
SCAN_INTERVAL_SECONDS = 15.0

# Sleep between batches of RATE_LIMIT_PER_SEC concurrent requests.
BATCH_SLEEP_SECONDS = 1.0

# Wall-clock allowance per batch for the exchange round-trip itself.
# clearinghouseState answers ~0.3s per batch of 10 concurrent requests when
# healthy; 1s absorbs a slow region without a healthy scanner ever reading
# as stale. (A request that actually hangs is bounded by HTTP_TIMEOUT and
# leaves the address's cached entry — and its older scanned_at — in place,
# so a broken endpoint still surfaces as staleness, not as a slow cycle.)
BATCH_LATENCY_ALLOWANCE_SECONDS = 1.0

# Allowance per cycle for the allMids refresh that precedes the batches.
CYCLE_OVERHEAD_ALLOWANCE_SECONDS = 1.0

# Address discovery: every DISCOVERY_INTERVAL_SECONDS scan() pulls recent
# trades on DISCOVERY_SYMBOLS and adds up to DISCOVERY_LIMIT new addresses.
DISCOVERY_INTERVAL_SECONDS = 1800.0
DISCOVERY_LIMIT = 100
DISCOVERY_SYMBOLS = ("BTC", "ETH", "SOL", "DOGE", "ARB", "SUI", "WIF", "PEPE")

# The in-memory tracked set is re-synced from the store right after the hub
# prunes the table (address_store.MAX_TRACKED_ADDRESSES, hourly). Between
# prunes only discovery can grow it, so this is the most addresses a full
# round-robin pass can ever have to cover. Before the re-sync existed the
# set was loaded once and only ever grew — prune() trimmed the TABLE, the
# scanner never noticed, and full-pass time was unbounded.
ADDRESS_PRUNE_INTERVAL_SECONDS = 3600.0
MAX_TRACKED_ADDRESSES_IN_MEMORY = address_store.MAX_TRACKED_ADDRESSES + (
    int(ADDRESS_PRUNE_INTERVAL_SECONDS // DISCOVERY_INTERVAL_SECONDS) + 1
) * DISCOVERY_LIMIT

# Safety factor between the worst-case healthy full pass and "stale".
STALE_MARGIN_FACTOR = 1.5


def scan_cycle_seconds_worst_case(
    budget: int = SCAN_ADDRESS_BUDGET, scan_interval: float = SCAN_INTERVAL_SECONDS,
) -> float:
    """Wall-clock seconds one hub scan cycle takes when every request is
    answered within its latency allowance: the batches, the sleeps between
    them, the price refresh and the hub's idle interval."""
    batches = -(-budget // RATE_LIMIT_PER_SEC)
    return (
        batches * BATCH_LATENCY_ALLOWANCE_SECONDS
        + max(0, batches - 1) * BATCH_SLEEP_SECONDS
        + CYCLE_OVERHEAD_ALLOWANCE_SECONDS
        + scan_interval
    )


def full_pass_seconds_worst_case(
    tracked: int = MAX_TRACKED_ADDRESSES_IN_MEMORY,
    budget: int = SCAN_ADDRESS_BUDGET,
    scan_interval: float = SCAN_INTERVAL_SECONDS,
) -> float:
    """Longest a healthy scanner can take to re-fetch EVERY tracked address
    once: the cycles a round-robin pass over `tracked` needs with the slots
    whales leave over, the cycles a new whale list may claim whole, and one
    discovery run (a pass of this length always contains at most one). A full
    whale rotation is shorter than this, so it covers whales too."""
    cycles = -(-tracked // (budget - WHALE_SCAN_SLOTS)) + -(-MAX_WHALES // budget)
    discovery = len(DISCOVERY_SYMBOLS) * BATCH_LATENCY_ALLOWANCE_SECONDS
    return cycles * scan_cycle_seconds_worst_case(budget, scan_interval) + discovery


# A position whose last real scan is older than this — or a scanner whose
# last cycle finished longer ago than this — is stale: its size/entry/liq
# may have changed and its distance is being extrapolated from cached
# state. DERIVED from the worst-case healthy full pass with a safety margin,
# never hand-tuned: the previous hardcoded 600s was 20s above the
# zero-latency pass time, so any real install read "stale" forever.
# tests/test_review_fixes.py::TestB1StalenessBudget pins the relationship.
POSITION_STALE_AFTER_SECONDS = float(math.ceil(full_pass_seconds_worst_case() * STALE_MARGIN_FACTOR))

# Explicit deadline on every request so a hung endpoint fails the scan cycle
# instead of blocking the hub's position-scan loop indefinitely. Split
# connect/read so a slow handshake can't consume the entire budget.
HTTP_TIMEOUT = aiohttp.ClientTimeout(total=10, connect=3, sock_connect=3, sock_read=5)


@dataclass
class TrackedPosition:
    address: str
    symbol: str
    side: str
    size_usd: float
    entry_price: float
    current_price: float
    liq_price: float       # 0.0 = the exchange reports none (see has_liq_price)
    distance_pct: float    # percent from price to liq_price; inf when there is none
    leverage: float
    unrealized_pnl: float
    margin_used: float
    # Wall-clock time this position was last fetched from the exchange.
    # current_price/distance_pct may be newer (recomputed from fresh mids);
    # size, entry, liq price and PnL are as of this moment.
    scanned_at: float = 0.0

    @property
    def has_liq_price(self) -> bool:
        """False for a position with enough margin that no price liquidates it."""
        return self.liq_price > 0


@dataclass
class PositionScanner:
    positions: list[TrackedPosition] = field(default_factory=list)
    discovered_addresses: set[str] = field(default_factory=set)
    market_prices: dict[str, float] = field(default_factory=dict)
    # Hyperliquid's largest accounts, best first. Kept apart from
    # discovered_addresses: that set follows the store and its retention cap,
    # and a whale that has not traded lately must not be pruned with it.
    whale_addresses: list[str] = field(default_factory=list)
    scan_budget: int = SCAN_ADDRESS_BUDGET
    # End of the last completed scan() cycle (0 = never).
    last_scan_at: float = 0.0
    # When the round-robin cursor last wrapped (0 = never). Every address
    # that was tracked for the WHOLE rotation has been visited since the
    # previous wrap; one added or removed mid-rotation shifts the sorted
    # order under the cursor, so it may have been skipped or visited twice.
    # Per-position freshness is scanned_at, not this stamp.
    last_full_pass_at: float = 0.0

    _request_times: list[float] = field(default_factory=list, repr=False)
    _session: aiohttp.ClientSession | None = field(default=None, repr=False)
    # address -> positions from its last successful scan (possibly []).
    _position_cache: dict[str, list[TrackedPosition]] = field(default_factory=dict, repr=False)
    _scan_cursor: int = field(default=0, repr=False)
    # whale address -> when it was last requested, successfully or not.
    _whale_requested_at: dict[str, float] = field(default_factory=dict, repr=False)
    _whales_changed: bool = field(default=False, repr=False)
    _scan_lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)

    def __post_init__(self):
        self._load_discovered_addresses()

    # ── Core scan ────────────────────────────────────────────────

    async def scan(self) -> list[TrackedPosition]:
        """One bounded scan cycle.

        Refreshes prices, runs discovery when due, fetches positions for the
        addresses _next_addresses() picks, and rebuilds self.positions from
        the whole cache with distance_pct recomputed against the fresh mids.
        Cycle time is bounded by the budget, not by the size of the store.

        The hub's scan loop is the only caller in the app. Everything else
        reads self.positions: a second concurrent scan would double the
        request weight, so overlapping calls wait for each other.
        """
        async with self._scan_lock, aiohttp.ClientSession() as session:
            self._session = session
            try:
                try:
                    await self.update_prices()
                except Exception as exc:
                    logger.warning("[scanner] update_prices failed: %r", exc)

                # Discover new addresses: always on first run, then every
                # DISCOVERY_INTERVAL_SECONDS.
                should_rediscover = (
                    not self.discovered_addresses
                    or (_time.time() - getattr(self, '_last_discovery', 0)) > DISCOVERY_INTERVAL_SECONDS
                )
                if should_rediscover:
                    await self.discover_addresses()
                    self._last_discovery = _time.time()

                self._forget_untracked()
                pass_start = self._scan_cursor
                self._whales_changed = False
                addresses, wrapped = self._next_addresses(self.scan_budget)
                left = self.scan_budget
                while addresses:
                    if self._whales_changed:
                        # The list arrived mid-cycle (first start: the download
                        # takes seconds). Spend the rest of this cycle on it, and
                        # start the interrupted round-robin slice over next time.
                        self._whales_changed = False
                        self._scan_cursor = pass_start
                        addresses, wrapped = self._next_addresses(left)[0], False
                    batch, addresses = addresses[:RATE_LIMIT_PER_SEC], addresses[RATE_LIMIT_PER_SEC:]
                    left -= len(batch)
                    # Marked when sent, not when picked: a pick can still be
                    # dropped above, and must then keep its place in the queue.
                    listed = set(self.whale_addresses)
                    sent_at = _time.time()
                    self._whale_requested_at.update((a, sent_at) for a in batch if a in listed)
                    results = await asyncio.gather(
                        *[self.get_positions_for_address(addr) for addr in batch],
                        return_exceptions=True,
                    )
                    fetched_at = _time.time()
                    for addr, result in zip(batch, results):
                        if isinstance(result, list):
                            for p in result:
                                p.scanned_at = fetched_at
                            self._position_cache[addr] = result
                        # A failed request keeps the previous cached entry
                        # (still carrying its older scanned_at) rather than
                        # silently reading as "no positions".

                    # Publish as we go: a first scan shows whales within a
                    # second or two instead of after the whole cycle.
                    self.positions = self._assemble_positions()
                    if addresses:
                        await asyncio.sleep(BATCH_SLEEP_SECONDS)

                self.positions = self._assemble_positions()
                self.last_scan_at = _time.time()
                if wrapped:
                    self.last_full_pass_at = self.last_scan_at
                return self.positions
            finally:
                self._session = None

    # ── Which addresses to scan ──────────────────────────────────

    def set_whales(self, addresses: list[str]) -> list[str]:
        """Replace the whale list, keeping the largest known holders whether the
        new list ranks them high, low or not at all. WhaleIndex calls this on
        every refresh. Returns the resulting list."""
        size = {a: max((p.size_usd for p in ps), default=0.0) for a, ps in self._position_cache.items()}
        holders = sorted((a for a in size if size[a] >= WHALE_KEEP_USD), key=lambda a: -size[a])[:WHALE_KEEP_MAX]
        ranked = set(addresses)
        unranked = [a for a in holders if a not in ranked]
        # Cut the new list from its end, stepping over the holders in it.
        surplus = len(addresses) + len(unranked) - MAX_WHALES
        protected, cut = set(holders), set()
        for a in reversed(addresses):
            if len(cut) >= surplus:
                break
            if a not in protected:
                cut.add(a)
        self.whale_addresses = [a for a in addresses if a not in cut] + unranked
        self._whales_changed = True
        listed = set(self.whale_addresses)
        self._whale_requested_at = {a: t for a, t in self._whale_requested_at.items() if a in listed}
        return self.whale_addresses

    @property
    def tracked_count(self) -> int:
        """Distinct wallets tracked: the whale list plus trade discovery."""
        return len(self.discovered_addresses.union(self.whale_addresses))

    def _forget_untracked(self) -> None:
        """Drop cached positions of addresses that are no longer tracked."""
        tracked = self.discovered_addresses.union(self.whale_addresses)
        for addr in [a for a in self._position_cache if a not in tracked]:
            del self._position_cache[addr]

    def _next_whales(self, budget: int) -> list[str]:
        requested = self._whale_requested_at
        never = [a for a in self.whale_addresses if a not in requested]
        picks = never[:budget]
        room = min(WHALE_SCAN_SLOTS, budget) - len(picks)
        if room > 0:
            chosen = set(picks)
            known = [a for a in self.whale_addresses if a not in chosen]
            largest = {a: max((p.size_usd for p in self._position_cache.get(a, ())), default=0.0) for a in known}
            hot = sorted(known, key=lambda a: -largest[a])[:min(WHALE_HOT_SLOTS, room)]
            chosen.update(hot)
            rest = sorted((a for a in known if a not in chosen), key=lambda a: requested[a])
            picks += hot + rest[:room - len(hot)]
        return picks

    def _next_addresses(self, budget: int) -> tuple[list[str], bool]:
        """Up to `budget` addresses for this cycle, and whether they complete a round-robin
        pass over the wallets found in trades."""
        picks = self._next_whales(budget)
        others = sorted(self.discovered_addresses.difference(self.whale_addresses))
        n = len(others)
        take = min(budget - len(picks), n)
        if take <= 0:
            return picks, False
        start = self._scan_cursor % n
        picks += [others[(start + i) % n] for i in range(take)]
        self._scan_cursor = (start + take) % n
        return picks, start + take >= n

    def _assemble_positions(self) -> list[TrackedPosition]:
        """Every cached position, distance re-derived from the freshest mids."""
        out: list[TrackedPosition] = []
        for plist in self._position_cache.values():
            for p in plist:
                price = self.market_prices.get(p.symbol, 0.0)
                if price > 0:
                    p.current_price = price
                    if p.has_liq_price:
                        p.distance_pct = abs(price - p.liq_price) / price * 100
                out.append(p)
        return sorted(out, key=lambda p: p.distance_pct)

    # ── Freshness ────────────────────────────────────────────────

    def scan_age_seconds(self, now: float | None = None) -> float:
        """Seconds since the last completed cycle (inf if none yet)."""
        if self.last_scan_at <= 0:
            return float("inf")
        return (now if now is not None else time.time()) - self.last_scan_at

    def oldest_position_age_seconds(self, now: float | None = None) -> float:
        """Age of the least recently scanned position on display (0 if none)."""
        if not self.positions:
            return 0.0
        now = now if now is not None else time.time()
        return max(0.0, now - min(p.scanned_at for p in self.positions))

    def is_stale(self, now: float | None = None) -> bool:
        """True when a cycle has run but the data on display is too old to
        trust: the scanner has not completed a cycle within
        POSITION_STALE_AFTER_SECONDS, or some displayed position has not been
        re-fetched within it. Never stale before the first cycle (that is
        'starting', not 'stale')."""
        if self.last_scan_at <= 0:
            return False
        return (self.scan_age_seconds(now) > POSITION_STALE_AFTER_SECONDS
                or self.oldest_position_age_seconds(now) > POSITION_STALE_AFTER_SECONDS)

    @staticmethod
    def as_of(positions: list[TrackedPosition]) -> float | None:
        """Oldest scanned_at among the given positions — the honest 'as of'
        for a response built from them. None when empty or unknown."""
        stamps = [p.scanned_at for p in positions if p.scanned_at > 0]
        return min(stamps) if stamps else None

    def freshness(self, now: float | None = None) -> dict:
        now = now if now is not None else time.time()
        age = self.scan_age_seconds(now)
        return {
            "last_scan_at": self.last_scan_at or None,
            "scan_age_seconds": None if age == float("inf") else round(age, 1),
            "oldest_position_age_seconds": round(self.oldest_position_age_seconds(now), 1),
            "last_full_pass_at": self.last_full_pass_at or None,
            "tracked_addresses": self.tracked_count,
            "whale_addresses": len(self.whale_addresses),
            "whales_scanned": sum(1 for a in self.whale_addresses if a in self._position_cache),
            "scan_budget_per_cycle": self.scan_budget,
            "stale_after_seconds": POSITION_STALE_AFTER_SECONDS,
            "full_pass_worst_case_seconds": full_pass_seconds_worst_case(),
            "stale": self.is_stale(now),
        }

    # ── Address discovery ────────────────────────────────────────

    async def discover_addresses(self, limit: int = DISCOVERY_LIMIT) -> set[str]:
        """Discover active trader addresses from recent trades on popular markets."""
        new_addresses: set[str] = set()

        for symbol in DISCOVERY_SYMBOLS:
            if len(new_addresses) >= limit:
                break
            try:
                data = await self._post({
                    "type": "recentTrades",
                    "coin": symbol,
                })
                if isinstance(data, list):
                    for trade in data:
                        # Validate at the boundary: exchange payloads are
                        # untrusted, and a junk identifier persisted here gets
                        # re-scanned (one API call per cycle) forever.
                        candidates: list[object] = []
                        for side_key in ("buyer", "seller", "users"):
                            if side_key in trade and isinstance(trade[side_key], str):
                                candidates.append(trade[side_key])
                        if "users" in trade and isinstance(trade["users"], list):
                            candidates.extend(trade["users"])
                        for addr in candidates:
                            if address_store.is_valid_address(addr):
                                new_addresses.add(address_store.normalize_address(addr))
                        if len(new_addresses) >= limit:
                            break
            except Exception:
                continue

        self.discovered_addresses.update(new_addresses)
        # Persist only what this cycle found — the store is an upsert per
        # row, so re-writing the whole known set every 30 minutes was O(N)
        # event-loop work for nothing.
        if new_addresses:
            address_store.add_addresses(new_addresses, source="position_scanner")
        return self.discovered_addresses

    # ── Per-address positions ────────────────────────────────────

    async def get_positions_for_address(self, address: str) -> list[TrackedPosition]:
        """Get all open positions for a single address with liquidation data."""
        await self._rate_limit()

        data = await self._post({
            "type": "clearinghouseState",
            "user": address,
        })

        if not data or "assetPositions" not in data:
            return []

        positions: list[TrackedPosition] = []
        margin_summary = data.get("marginSummary", {})
        total_margin_used = float(margin_summary.get("totalMarginUsed", 0))

        for asset_pos in data["assetPositions"]:
            pos = asset_pos.get("position", {})
            coin = pos.get("coin", "")
            szi = float(pos.get("szi", 0))

            if szi == 0:
                continue

            side = "long" if szi > 0 else "short"
            entry_price = float(pos.get("entryPx", 0))
            position_value = float(pos.get("positionValue", 0))
            unrealized_pnl = float(pos.get("unrealizedPnl", 0))

            leverage_info = pos.get("leverage", {})
            leverage_value = float(leverage_info.get("value", 1)) if isinstance(leverage_info, dict) else 1.0

            current_price = self.market_prices.get(coin, entry_price)

            # No liquidationPx means the account holds enough margin that no
            # price liquidates this position. Never derive one from the
            # leverage setting: that put 20x-labelled but fully backed
            # positions at the top of every "closest to liquidation" list.
            liq_price = float(pos.get("liquidationPx") or 0.0)
            if liq_price > 0 and current_price > 0:
                distance_pct = abs(current_price - liq_price) / current_price * 100
            else:
                liq_price = max(liq_price, 0.0)
                distance_pct = float("inf")

            num_positions = max(len(data["assetPositions"]), 1)
            margin_used = total_margin_used / num_positions

            positions.append(TrackedPosition(
                address=address,
                symbol=coin,
                side=side,
                size_usd=position_value,
                entry_price=entry_price,
                current_price=current_price,
                liq_price=liq_price,
                distance_pct=distance_pct,
                leverage=leverage_value,
                unrealized_pnl=unrealized_pnl,
                margin_used=margin_used,
            ))

        return positions

    # ── Filtering / query helpers ────────────────────────────────

    def get_danger_zone(self, threshold_pct: float = 2.0) -> list[TrackedPosition]:
        """Get all positions within threshold% of liquidation."""
        return [p for p in self.positions if p.distance_pct <= threshold_pct]

    def get_closest_longs(self, n: int = 3) -> list[TrackedPosition]:
        """Get N long positions closest to liquidation."""
        longs = [p for p in self.positions if p.side == "long"]
        return sorted(longs, key=lambda p: p.distance_pct)[:n]

    def get_closest_shorts(self, n: int = 3) -> list[TrackedPosition]:
        """Get N short positions closest to liquidation."""
        shorts = [p for p in self.positions if p.side == "short"]
        return sorted(shorts, key=lambda p: p.distance_pct)[:n]

    def get_zone_summary(self) -> dict:
        """Return summary of positions grouped by distance-to-liquidation zones."""
        zones = {
            "within_1pct": {"count": 0, "total_value": 0.0},
            "within_2pct": {"count": 0, "total_value": 0.0},
            "within_5pct": {"count": 0, "total_value": 0.0},
        }
        for p in self.positions:
            if p.distance_pct <= 1.0:
                zones["within_1pct"]["count"] += 1
                zones["within_1pct"]["total_value"] += p.size_usd
            if p.distance_pct <= 2.0:
                zones["within_2pct"]["count"] += 1
                zones["within_2pct"]["total_value"] += p.size_usd
            if p.distance_pct <= 5.0:
                zones["within_5pct"]["count"] += 1
                zones["within_5pct"]["total_value"] += p.size_usd
        return zones

    # ── Price updates ────────────────────────────────────────────

    async def update_prices(self):
        """Fetch latest mid prices for all assets."""
        data = await self._post({"type": "allMids"})
        if isinstance(data, dict):
            self.market_prices = {k: float(v) for k, v in data.items()}

    # ── Rate limiter ─────────────────────────────────────────────

    async def _rate_limit(self):
        now = time.monotonic()
        self._request_times = [t for t in self._request_times if now - t < 1.0]
        if len(self._request_times) >= RATE_LIMIT_PER_SEC:
            sleep_time = 1.0 - (now - self._request_times[0])
            if sleep_time > 0:
                await asyncio.sleep(sleep_time)
        self._request_times.append(time.monotonic())

    # ── HTTP helper ──────────────────────────────────────────────

    async def _post(self, payload: dict) -> dict | list | None:
        if self._session is None:
            raise RuntimeError("No active aiohttp session — use scan() or create one manually")
        async with self._session.post(
            API_URL,
            json=payload,
            headers={"Content-Type": "application/json"},
            timeout=HTTP_TIMEOUT,
        ) as resp:
            resp.raise_for_status()
            return await resp.json()

    # ── Address persistence (SQLite-backed) ──────────────────────

    def _load_discovered_addresses(self):
        """Load addresses from the SQLite store.

        Propagates a read failure: an unreadable store must fail loudly at
        construction, not be mistaken for "no addresses yet".
        """
        self.discovered_addresses = address_store.get_all_addresses()

    async def resync_addresses(self) -> int:
        """Make the in-memory tracked set match the store again.

        The set is loaded once at construction and grows with discovery;
        address_store.prune() trims the TABLE, so without this the scanner
        kept scanning pruned addresses forever and full-pass time was
        unbounded (B1). The hub calls this right after each prune. The read
        runs off the event loop; anything discovered while it ran is kept
        (it is in the store too). Returns how many addresses were dropped.
        """
        before = set(self.discovered_addresses)
        in_store = await asyncio.to_thread(address_store.get_all_addresses)
        discovered_meanwhile = self.discovered_addresses - before
        self.discovered_addresses = in_store | discovered_meanwhile
        dropped = len(before - self.discovered_addresses)
        # scan() also does this each cycle; do it now so the very next
        # freshness() reflects the pruned set.
        self._forget_untracked()
        return dropped

    def add_addresses(self, addresses: list[str]):
        """Manually add addresses to track (validated + normalized)."""
        valid = [
            address_store.normalize_address(a)
            for a in addresses if address_store.is_valid_address(a)
        ]
        self.discovered_addresses.update(valid)
        address_store.add_addresses(valid, source="position_scanner_manual")
