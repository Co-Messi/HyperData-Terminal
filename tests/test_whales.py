"""The whale list, the scan priorities built on it, and what a dashboard may do."""
from __future__ import annotations

import asyncio
import json
import time
from unittest.mock import AsyncMock

import pytest

from hyperdata_terminal.data_layer import position_scanner as ps
from hyperdata_terminal.data_layer import whale_index as wi
from hyperdata_terminal.data_layer.position_scanner import PositionScanner, TrackedPosition


def addr(i: int) -> str:
    return f"0x{i:040x}"


def leaderboard(rows: list[tuple[str, float, float]]) -> bytes:
    """Same shape and key order as Hyperliquid's file."""
    def perf(pnl):
        return {"pnl": str(pnl), "roi": "0.01", "vlm": "5.0"}
    return json.dumps({"leaderboardRows": [
        {"ethAddress": a, "accountValue": "1000.5",
         "windowPerformances": [["day", perf(d)], ["week", perf(w)], ["month", perf(0)], ["allTime", perf(0)]],
         "prize": 0, "displayName": 'x "week" y' if i % 2 else None}
        for i, (a, d, w) in enumerate(rows)
    ]}, separators=(",", ":")).encode()


def position(address: str, size: float, liq: float = 50.0) -> TrackedPosition:
    return TrackedPosition(
        address=address, symbol="BTC", side="long", size_usd=size, entry_price=100.0, current_price=100.0,
        liq_price=liq, distance_pct=50.0, leverage=5.0, unrealized_pnl=0.0, margin_used=1.0,
    )


# ── Leaderboard file ─────────────────────────────────────────────

@pytest.mark.parametrize("chunk", [1, 7, 113, 5000, 10**9])
def test_scan_reads_every_row_whatever_the_chunk_size(chunk):
    rows = [(addr(i), i * 1.5, -i * 2.0) for i in range(60)]
    raw = leaderboard(rows)
    scan = wi.LeaderboardScan()
    for i in range(0, len(raw), chunk):
        scan.feed(raw[i:i + chunk])
    assert scan.rows == rows


def test_scan_does_not_hoard_the_file():
    scan = wi.LeaderboardScan()
    for _ in range(50):
        scan.feed(b"x" * 100_000)
    assert len(scan._buffer) <= 2 * wi._TAIL_BYTES


def test_selection_takes_losses_too_dedupes_and_caps():
    rows = [(addr(i), float(i), 0.0) for i in range(1, 2000)]
    rows.append((addr(9999), 0.0, -1e9))         # biggest loss of the week
    picked = wi.select_whales(rows)
    assert addr(9999) in picked[:2] and addr(1999) in picked[:2]
    assert len(picked) == len(set(picked)) <= wi.MAX_WHALES


class _Resp:
    def __init__(self, body):
        self.content = self
        self._body = body

    def raise_for_status(self):
        pass

    async def iter_chunked(self, n):
        for i in range(0, len(self._body), n):
            yield self._body[i:i + n]

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class _Session:
    closed = True

    def __init__(self, body):
        self._body = body

    def get(self, url, **kw):
        return _Resp(self._body)


async def test_refresh_caches_and_a_restart_loads_it(tmp_path):
    got = []
    index = wi.WhaleIndex(got.append, tmp_path / "w.json")
    index._session = _Session(leaderboard([(addr(i), float(i), 0.0) for i in range(1, 1500)]))
    await index.refresh()
    assert got[-1] and got[-1] == index.addresses

    again = []
    restarted = wi.WhaleIndex(again.append, tmp_path / "w.json")
    restarted._load_cache()
    assert again == [index.addresses]
    assert restarted.age_seconds() < 60


async def test_a_broken_file_keeps_the_previous_list(tmp_path):
    index = wi.WhaleIndex(lambda a: None, tmp_path / "w.json")
    index._apply([addr(1)], time.time())
    index._session = _Session(b'{"rows": "format changed"}')
    with pytest.raises(ValueError):
        await index.refresh()
    assert index.addresses == [addr(1)]


@pytest.mark.parametrize("content", ["not json", "[]", '{"addresses": ["junk"], "updated_at": 1}', '{"addresses": 3}'])
def test_an_unreadable_cache_is_ignored(tmp_path, content):
    path = tmp_path / "w.json"
    path.write_text(content)
    index = wi.WhaleIndex(lambda a: None, path)
    index._load_cache()
    assert index.addresses == [] and index.age_seconds() == float("inf")


async def test_start_does_not_wait_for_the_download(tmp_path, monkeypatch):
    index = wi.WhaleIndex(lambda a: None, tmp_path / "w.json")
    monkeypatch.setattr(index, "refresh", AsyncMock(side_effect=asyncio.Event().wait))
    await asyncio.wait_for(index.start(), 1)
    await asyncio.wait_for(index.stop(), 1)


async def test_failures_back_off_to_once_a_day(tmp_path, monkeypatch):
    index = wi.WhaleIndex(lambda a: None, tmp_path / "w.json")
    waits = []

    async def sleep(seconds):
        waits.append(seconds)
        if len(waits) == 9:
            raise asyncio.CancelledError

    monkeypatch.setattr(index, "refresh", AsyncMock(side_effect=ValueError("format changed")))
    monkeypatch.setattr(wi.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        await index._run()
    assert waits[:3] == [900, 1800, 3600] and waits[-1] == wi.REFRESH_SECONDS


# ── Scan order ───────────────────────────────────────────────────

@pytest.fixture
def scanner(monkeypatch):
    s = PositionScanner()
    s.discovered_addresses = {addr(10_000 + i) for i in range(500)}
    s._last_discovery = time.time()
    monkeypatch.setattr(s, "update_prices", AsyncMock())
    monkeypatch.setattr(ps.asyncio, "sleep", AsyncMock())
    s.asked = []

    async def fetch(a):
        s.asked.append(a)
        return []

    monkeypatch.setattr(s, "get_positions_for_address", fetch)
    return s


async def test_whales_are_scanned_before_anyone_else(scanner):
    whales = [addr(i) for i in range(200)]
    scanner.set_whales(whales)
    await scanner.scan()
    assert scanner.asked == whales[:150]
    await scanner.scan()
    assert scanner.asked[150:200] == whales[150:]
    assert len(scanner.asked) == 300                       # the budget never grows
    assert all(a not in whales for a in scanner.asked[210:])


async def test_largest_positions_refresh_every_cycle_and_every_whale_gets_a_turn(scanner):
    whales = [addr(i) for i in range(150)]
    scanner.set_whales(whales)
    await scanner.scan()
    big = whales[100:110]
    for a in big:
        scanner._position_cache[a] = [position(a, 1e8)]
    seen = set()
    for _ in range(4):
        scanner.asked.clear()
        for a in big:
            scanner._position_cache[a] = [position(a, 1e8)]
        await scanner.scan()
        assert set(big) <= set(scanner.asked)
        assert len(scanner.asked) == 150
        assert sum(a in whales for a in scanner.asked) == ps.WHALE_SCAN_SLOTS
        seen |= set(scanner.asked)
    assert set(whales) <= seen


async def test_trade_wallets_all_get_a_turn_beside_a_full_whale_list(scanner):
    scanner.set_whales([addr(i) for i in range(wi.MAX_WHALES)])
    cycles = 0
    while not scanner.last_full_pass_at:
        await scanner.scan()
        cycles += 1
    assert scanner.discovered_addresses <= set(scanner.asked)
    per_cycle = ps.scan_cycle_seconds_worst_case()
    assert cycles * per_cycle <= ps.full_pass_seconds_worst_case(tracked=500)


async def test_whales_survive_the_store_prune(scanner, monkeypatch):
    whale = addr(1)
    scanner.set_whales([whale])
    scanner._position_cache[whale] = [position(whale, 1e7)]
    monkeypatch.setattr(ps.address_store, "get_all_addresses", lambda: set())
    await scanner.resync_addresses()
    assert whale in scanner._position_cache
    scanner.set_whales([])
    scanner._forget_untracked()
    assert whale not in scanner._position_cache


async def test_positions_are_published_during_the_first_cycle(scanner, monkeypatch):
    whales = [addr(i) for i in range(30)]
    scanner.set_whales(whales)
    seen_mid_cycle = []

    async def fetch(a):
        seen_mid_cycle.append(len(scanner.positions))
        return [position(a, 1e6)]

    monkeypatch.setattr(scanner, "get_positions_for_address", fetch)
    await scanner.scan()
    assert seen_mid_cycle[10] == 10


async def test_overlapping_scans_take_turns(scanner):
    """Two scans at once shared one session: whichever ended first pulled it
    out from under the other, and the request weight doubled."""
    running = {"n": 0, "max": 0}

    async def fetch(a):
        running["n"] += 1
        running["max"] = max(running["max"], running["n"])
        assert scanner._session is not None
        for _ in range(3):
            await asyncio.wait([asyncio.ensure_future(asyncio.to_thread(int))])
        running["n"] -= 1
        return []

    scanner.discovered_addresses = {addr(1), addr(2)}
    scanner.get_positions_for_address = fetch
    await asyncio.gather(scanner.scan(), scanner.scan())
    assert running["max"] == 2                             # one scan's batch, not two


# ── Order book badge ─────────────────────────────────────────────

def test_a_normal_quiet_spell_is_not_stale():
    from hyperdata_terminal.data_layer.orderbook import OrderBookEngine
    engine = OrderBookEngine(symbols=["BTC"])
    engine.last_message_at = 1000.0
    assert not engine.is_stale(1000.0 + 20)                # healthy feed pauses ~18s
    assert engine.is_stale(1000.0 + 60)


# ── JSON surfaces ────────────────────────────────────────────────

def test_no_liquidation_price_is_null_in_both_apis():
    from hyperdata_terminal.api_server import _serialize_position
    from hyperdata_terminal.mcp_server import HubTools
    p = position(addr(1), 1e6, liq=0.0)
    p.distance_pct = float("inf")
    rest, mcp = _serialize_position(p), HubTools._position(p)
    assert rest["liq_price"] is None and rest["distance_pct"] is None
    assert mcp["liquidation_price"] is None and mcp["distance_to_liquidation_pct"] is None
    assert _serialize_position(position(addr(1), 1e6))["liq_price"] == 50.0
