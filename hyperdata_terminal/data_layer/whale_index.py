"""Which wallets are Hyperliquid's whales.

The position scanner can only show positions of wallets it knows about. Wallets
found in recent trades are whoever happened to trade in the last few seconds,
so the largest positions, which often sit untouched for days, were missing.

Hyperliquid publishes a leaderboard file with every ranked account. This module
downloads it once a day, picks the accounts most likely to hold large
positions, and caches the resulting address list so a restart has it at once.

The file is about 40 MB of JSON, so it is scanned as it streams in instead of
being held and parsed whole. It is an undocumented endpoint: any failure is
logged and leaves the last cached list (or trade discovery alone) in charge.
"""
from __future__ import annotations

import asyncio
import heapq
import json
import logging
import math
import time
from pathlib import Path

import aiohttp

from hyperdata_terminal.data_layer import address_store
from hyperdata_terminal.paths import DATA_DIR

logger = logging.getLogger(__name__)

LEADERBOARD_URL = "https://stats-data.hyperliquid.xyz/Mainnet/leaderboard"
CACHE_PATH = DATA_DIR / "whale_wallets.json"

REFRESH_SECONDS = 24 * 3600.0
# After a failure: 15 minutes, doubling up to a day. A changed format or a line
# too slow for the timeout fails only after most of the 40 MB has been spent,
# so a fixed short retry would burn gigabytes a day.
RETRY_SECONDS = 15 * 60.0
# On a start with an outdated list, the first scan gets this long before the
# refresh: the scanner keeps known large holders across a refresh, and right
# after a start it does not know any yet. Not worth waiting for a very old list.
SCAN_FIRST_SECONDS = 180.0
VERY_OLD_SECONDS = 3 * 24 * 3600.0

# Accounts are ranked by the size of their PnL, gain or loss, over the last day
# and week, because a large position moves PnL whatever the account's balance.
# Measured on 978 wallets (2026-12-31): these two rankings held the owners of
# all 20 of the largest positions, 98 of the largest 100 and 95% of the dollar
# value, with 387 wallets. As many wallets by account value and weekly PnL
# (200 each) held 84 of the largest 100.
TOP_PER_RANKING = 300
# Bounds the scanner's work; the two rankings overlap by about a third.
MAX_WHALES = 400

# A healthy file has tens of thousands of rows. Far fewer means the format
# changed or the download was cut short: keep the previous list.
MIN_ROWS = 1_000

# Generous total (40 MB on a slow line), short enough on silence to give up.
FETCH_TIMEOUT = aiohttp.ClientTimeout(total=1200, connect=10, sock_read=30)

# On the very first run the list is used while it downloads, from this many
# bytes on and again at every doubling. The file has the largest accounts near
# the top: its first 1 MB held 14 of the 20 largest positions (2026-12-31).
FIRST_USE_BYTES = 512 * 1024

_MARKER = b'"ethAddress"'
# Longer than any real row. Text without a row boundary is dropped beyond this,
# so an unexpected format costs neither memory nor time.
_MAX_ROW_BYTES = 64 * 1024
_decoder = json.JSONDecoder()


def _parse_row(raw: bytes) -> tuple[str, float, float] | None:
    """One leaderboard row (the text after its "ethAddress" key), or None."""
    try:
        row, _ = _decoder.raw_decode('{"ethAddress"' + raw.decode(errors="replace"))
        windows = dict(row["windowPerformances"])
        parsed = (row["ethAddress"], float(windows["day"]["pnl"]), float(windows["week"]["pnl"]))
    except (ValueError, KeyError, TypeError, RecursionError):
        return None
    if not address_store.is_valid_address(parsed[0]) or not all(map(math.isfinite, parsed[1:])):
        return None
    return address_store.normalize_address(parsed[0]), parsed[1], parsed[2]


class LeaderboardScan:
    """Pull (address, daily PnL, weekly PnL) out of the file in chunks.

    The text is cut at each row's first key and every row is parsed on its own,
    so a row that is missing something is skipped without touching the next.
    """

    def __init__(self) -> None:
        self.rows: list[tuple[str, float, float]] = []
        self._buffer = b""
        self._in_row = False      # the buffer starts right after a marker

    def feed(self, chunk: bytes) -> None:
        *complete, self._buffer = (self._buffer + chunk).split(_MARKER)
        for raw in complete:
            self._take(raw)
            self._in_row = True
        if len(self._buffer) > _MAX_ROW_BYTES:
            # Keep enough to recognise a marker cut in half by the next chunk.
            self._buffer, self._in_row = self._buffer[-len(_MARKER):], False

    def finish(self) -> None:
        """The last row has no marker after it."""
        self._take(self._buffer)
        self._buffer, self._in_row = b"", False

    def _take(self, raw: bytes) -> None:
        if self._in_row and len(raw) <= _MAX_ROW_BYTES:
            row = _parse_row(raw)
            if row is not None:
                self.rows.append(row)


def select_whales(rows: list[tuple[str, float, float]]) -> list[str]:
    """Addresses to track, biggest PnL first, no duplicates."""
    day = heapq.nlargest(TOP_PER_RANKING, rows, key=lambda r: abs(r[1]))
    week = heapq.nlargest(TOP_PER_RANKING, rows, key=lambda r: abs(r[2]))
    # Alternate so the cap trims both rankings equally.
    merged = (row[0] for pair in zip(day, week) for row in pair)
    return list(dict.fromkeys(merged))[:MAX_WHALES]


class WhaleIndex:
    """The cached whale list and the loop that keeps it fresh."""

    def __init__(self, on_update, cache_path: Path | None = None) -> None:
        # Called with the new address list; returns the list actually tracked.
        self._on_update = on_update
        self._cache_path = cache_path or CACHE_PATH
        self.addresses: list[str] = []
        self.updated_at: float = 0.0
        self._failed = False          # the last download attempt did not finish
        self._partial_rows = 0        # rows behind the partial list in use
        self._task: asyncio.Task | None = None
        self._session: aiohttp.ClientSession | None = None

    async def start(self) -> None:
        self._load_cache()
        self._session = aiohttp.ClientSession()
        self._task = asyncio.create_task(self._run(), name="whale-index")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        if self._session and not self._session.closed:
            await self._session.close()

    @property
    def complete(self) -> bool:
        """False until a whole list has been downloaded or loaded once."""
        return self.updated_at > 0

    @property
    def notice(self) -> str:
        """What a user should know about the list; "" when it is whole."""
        if self.complete:
            return ""
        return "whale list unavailable, will retry" if self._failed else "whale list still downloading"

    def age_seconds(self, now: float | None = None) -> float:
        """Seconds since the list was downloaded (inf if there is none)."""
        if self.updated_at <= 0:
            return float("inf")
        return max(0.0, (now if now is not None else time.time()) - self.updated_at)

    async def _run(self) -> None:
        retry = RETRY_SECONDS
        if self.age_seconds() < VERY_OLD_SECONDS:
            await asyncio.sleep(max(SCAN_FIRST_SECONDS, REFRESH_SECONDS - self.age_seconds()))
        while True:
            wait = REFRESH_SECONDS - self.age_seconds()
            if wait > 0:
                await asyncio.sleep(wait)
            self._failed = False
            try:
                await self.refresh()
                retry = RETRY_SECONDS
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._failed = True
                logger.warning("[whales] leaderboard refresh failed (%r); keeping %d wallets, retrying in %.0f min",
                               exc, len(self.addresses), retry / 60)
                await asyncio.sleep(retry)
                retry = min(retry * 2, REFRESH_SECONDS)

    async def refresh(self) -> list[str]:
        """Download the leaderboard and replace the list. Raises on failure."""
        scan = LeaderboardScan()
        received, use_at = 0, FIRST_USE_BYTES
        async with self._session.get(LEADERBOARD_URL, timeout=FETCH_TIMEOUT) as resp:
            resp.raise_for_status()
            async for chunk in resp.content.iter_chunked(1 << 18):
                scan.feed(chunk)
                received += len(chunk)
                if not self.complete and received >= use_at:
                    use_at *= 2
                    if len(scan.rows) > self._partial_rows:   # a retry starts over: never shrink
                        self._partial_rows = len(scan.rows)
                        self.addresses = self._on_update(select_whales(scan.rows))
        scan.finish()
        if len(scan.rows) < MIN_ROWS:
            raise ValueError(f"only {len(scan.rows)} leaderboard rows recognised")
        self._apply(select_whales(scan.rows), time.time())
        await asyncio.to_thread(self._save_cache)
        logger.info("[whales] tracking %d wallets picked from %d leaderboard accounts",
                    len(self.addresses), len(scan.rows))
        return self.addresses

    def _apply(self, addresses: list[str], updated_at: float) -> None:
        self.addresses = self._on_update(addresses)
        self.updated_at = updated_at

    # ── Disk cache ───────────────────────────────────────────────

    def _load_cache(self) -> None:
        try:
            data = json.loads(self._cache_path.read_text())
            addresses = [address_store.normalize_address(a) for a in data["addresses"]
                         if address_store.is_valid_address(a)]
            updated_at = min(float(data["updated_at"]), time.time())
        except FileNotFoundError:
            return
        except Exception as exc:
            logger.warning("[whales] ignoring unreadable cache %s: %r", self._cache_path, exc)
            return
        if addresses:
            self._apply(addresses[:MAX_WHALES], updated_at)

    def _save_cache(self) -> None:
        try:
            self._cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._cache_path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"updated_at": self.updated_at, "addresses": self.addresses}))
            tmp.replace(self._cache_path)
        except OSError as exc:
            logger.warning("[whales] could not cache the wallet list: %r", exc)
