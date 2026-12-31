"""The interactive dashboard: keys, navigation, layouts, and leaving cleanly."""
from __future__ import annotations

import asyncio
import io
import os
import time
from types import SimpleNamespace

import pytest
from rich.console import Console

from hyperdata_terminal.dashboards import app as app_mod
from hyperdata_terminal.dashboards.app import TABS, DashboardApp
from hyperdata_terminal.dashboards.combined_dashboard import health_reason
from hyperdata_terminal.dashboards.keys import KeyReader, decode
from hyperdata_terminal.data_layer import hub as hub_mod
from hyperdata_terminal.data_layer.liquidation_feed import LiquidationEvent
from hyperdata_terminal.data_layer.market_data import AssetInfo
from hyperdata_terminal.data_layer.persistence import DataStore
from hyperdata_terminal.data_layer.position_scanner import TrackedPosition

EVIL = "[/bold]"      # raises MarkupError anywhere it is parsed as markup


def addr(i: int) -> str:
    return f"0x{i:040x}"


def position(i: int, symbol="BTC", size=1e6, liq=90.0, side="long", pnl=0.0) -> TrackedPosition:
    return TrackedPosition(
        address=addr(i), symbol=symbol, side=side, size_usd=size, entry_price=100.0, current_price=100.0,
        liq_price=liq, distance_pct=abs(100 - liq) if liq else float("inf"), leverage=5.0,
        unrealized_pnl=pnl, margin_used=1.0, scanned_at=time.time(),
    )


@pytest.fixture
def hub(tmp_path, monkeypatch):
    monkeypatch.setattr(hub_mod, "DataStore", lambda: DataStore(tmp_path / "t.db"))
    h = hub_mod.HyperDataHub()
    h.positions.positions = sorted(
        [position(i, "ETH" if i % 2 else "BTC", size=(i + 1) * 1e6, liq=99.0 - i) for i in range(60)]
        + [position(200, "kPEPE", size=5e5, liq=0.0), position(201, EVIL, size=4e5, liq=50.0)],
        key=lambda p: p.distance_pct)
    h.positions.market_prices = {"BTC": 100.0, "ETH": 100.0, "kPEPE": 0.004, EVIL: 100.0}
    for s in ("BTC", "ETH", "kPEPE", EVIL):
        h.market.assets[s] = AssetInfo(s, 100.0, 0.0001, 1e6, 1e6, 0.01, 100.0, 100.0)
    h.liquidations.events.append(LiquidationEvent(time.time(), "okx", EVIL, "long", 1000.0, 1.0, 1.0))
    yield h
    h.store.close()


def make(hub, width=120, height=40, **kw) -> DashboardApp:
    console = Console(width=width, height=height, file=io.StringIO(), force_terminal=True, color_system=None)
    return DashboardApp(hub, console=console, **kw)


def screen(app) -> str:
    app.console.file = io.StringIO()
    app.console.print(app.render(), end="")
    return app.console.file.getvalue()


def press(app, *keys) -> str:
    for k in keys:
        app.handle(k)
    return screen(app)


# ── Decoding keys ────────────────────────────────────────────────

@pytest.mark.parametrize("raw,keys,rest", [
    ("\x1b[A\x1b[B", ["up", "down"], ""), ("\x1bOA", ["up"], ""), ("\x1b[5~q", ["pageup", "q"], ""),
    ("\x1b", [], "\x1b"), ("\x1b[", [], "\x1b["), ("\x1b[1;5", [], "\x1b[1;5"),
    ("\x1b\x1b[A", ["esc", "up"], ""), ("\x1b[1;5C", [], ""), ("a\r\x7f", ["a", "enter", "backspace"], ""),
    ("\x1b[200~", [], ""), ("\x00\x01", [], ""),
])
def test_decode(raw, keys, rest):
    assert decode(raw) == (keys, rest)


async def test_escape_key_and_split_sequences():
    reader = KeyReader()
    reader._loop = asyncio.get_running_loop()
    reader.feed("\x1b")
    reader.feed("[A")                                     # rest of an arrow, late
    assert await reader.wait(0.2) == ["up"]
    reader.feed("\x1b")
    assert await reader.wait(0.5) == ["esc"]              # nothing followed
    assert await reader.wait(0.01) == []


@pytest.mark.skipif(os.name == "nt", reason="POSIX terminals")
async def test_reader_restores_the_terminal_even_after_an_error(monkeypatch):
    import pty
    import termios
    master, slave = pty.openpty()
    try:
        monkeypatch.setattr("sys.stdin", os.fdopen(slave, "r", closefd=False))
        before = termios.tcgetattr(slave)
        with pytest.raises(ZeroDivisionError):
            with KeyReader() as keys:
                assert keys.interactive and termios.tcgetattr(slave) != before
                os.write(master, b"\x1b[Bq")
                assert await keys.wait(1) == ["down", "q"]
                1 / 0
        after = termios.tcgetattr(slave)
        after[3] &= ~getattr(termios, "PENDIN", 0)            # set by the macOS kernel itself
        assert after == before
    finally:
        os.close(master)
        os.close(slave)


@pytest.mark.skipif(os.name == "nt", reason="POSIX terminals")
async def test_keys_work_again_after_the_shell_resumes_the_app(monkeypatch):
    import pty
    import signal
    import termios
    master, slave = pty.openpty()
    try:
        monkeypatch.setattr("sys.stdin", os.fdopen(slave, "r", closefd=False))
        cooked = termios.tcgetattr(slave)
        with KeyReader() as keys:
            termios.tcsetattr(slave, termios.TCSANOW, cooked)     # what a shell does on Ctrl+Z
            os.kill(os.getpid(), signal.SIGCONT)                  # and on `fg`
            await asyncio.sleep(0.05)
            os.write(master, b"q")
            assert await keys.wait(1) == ["q"]
    finally:
        os.close(master)
        os.close(slave)


async def test_a_terminal_that_cannot_be_polled_runs_without_keys(monkeypatch):
    import pty
    master, slave = pty.openpty()
    try:
        monkeypatch.setattr("sys.stdin", os.fdopen(slave, "r", closefd=False))

        def refuse(*a):
            raise OSError(22, "Invalid argument")

        monkeypatch.setattr(asyncio.get_running_loop(), "add_reader", refuse)
        with KeyReader() as keys:
            assert not keys.interactive
    finally:
        os.close(master)
        os.close(slave)


async def test_windows_accented_letter_does_not_block(monkeypatch):
    """"\\xe0" starts an arrow key on Windows but is also the letter à."""
    import sys
    typed = ["\xe0", "H", "\xe0"]

    def getwch():
        assert typed, "read with nothing pressed: this blocks on Windows"
        return typed.pop(0)

    # The third key is a lone à.
    monkeypatch.setitem(sys.modules, "msvcrt", SimpleNamespace(kbhit=lambda: bool(typed), getwch=getwch))
    reader = KeyReader()
    task = asyncio.create_task(reader._poll_windows())
    await asyncio.sleep(0.01)
    task.cancel()
    assert await reader.wait(0.1) == ["up", "à"]


async def test_reader_without_a_terminal_just_waits(monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO("q"))
    with KeyReader() as keys:
        assert not keys.interactive
        assert await keys.wait(0.01) == []


# ── Views ────────────────────────────────────────────────────────

@pytest.mark.parametrize("width,height", [(60, 12), (80, 24), (100, 30), (120, 40), (170, 50), (300, 90), (20, 5)])
def test_every_view_fits_every_size(hub, width, height):
    app = make(hub, width, height)
    for i in range(1, len(TABS) + 1):
        lines = press(app, str(i)).splitlines()
        assert len(lines) <= height and max(map(len, lines)) <= width, TABS[i - 1]
    press(app, "2", "enter")
    assert len(press(app, "?").splitlines()) <= height


def test_every_view_survives_an_empty_hub(tmp_path, monkeypatch):
    monkeypatch.setattr(hub_mod, "DataStore", lambda: DataStore(tmp_path / "t.db"))
    h = hub_mod.HyperDataHub()
    try:
        app = make(h)
        for i in range(1, len(TABS) + 1):
            assert press(app, str(i), "down", "enter", "right", "s", "esc", "G")
    finally:
        h.store.close()


def test_exchange_strings_are_shown_literally(hub):
    app = make(hub)
    for tab in ("2", "6", "7"):
        assert EVIL in press(app, tab, "G"), tab


def test_cursor_follows_the_position_when_the_table_reorders(hub):
    app = make(hub)
    press(app, "2", "down", "down")
    view = app.current
    chosen = view._shown[view._selected_index]
    assert chosen.size_usd == 58e6
    hub.positions.positions.append(position(500, size=9e9))   # a bigger whale appears on top
    screen(app)
    assert view._shown[view._selected_index] is chosen
    hub.positions.positions.remove(chosen)                    # and the selected one closes
    assert "▸" in screen(app)
    press(app, "enter")
    assert app.wallet is not None


def test_scrolling_keeps_the_cursor_on_screen(hub):
    app = make(hub, 100, 20)
    assert "▸" in press(app, "2", "pagedown", "pagedown")
    out = press(app, "end")
    assert "▸" in out and "of 62" in out
    assert "▸" in press(app, "home") and app.current._offset == 0


def test_wallet_page_shows_the_whole_account_and_goes_back(hub):
    hub.positions.positions.append(position(59, "SOL", size=2e6))
    app = make(hub)
    out = press(app, "2", "/", "E", "T", "H", "enter", "enter")
    assert addr(59) in out and "SOL" in out and "2 positions" in out
    out = press(app, "esc")
    assert app.wallet is None and "of 63" in out


def test_coin_filter(hub):
    app = make(hub)
    out = press(app, "2", "/", "e", "t")
    assert "coin: ET" in out and "of 30" in out               # filters while typing
    press(app, "q")                                           # a letter, not quit
    assert app.running and app.coin == "ETQ"
    assert "No ETQ here" in screen(app)
    press(app, "backspace", "backspace", "backspace", "p", "enter")
    assert "No P here" in screen(app)
    assert "of 62" in press(app, "esc")
    out = press(app, "/", "k", "p", "enter")                  # mixed-case names match
    assert "kPEPE" in out and "none" in out                   # and it has no liquidation price


def test_filter_from_the_overview_lands_where_it_shows(hub):
    app = make(hub)
    press(app, "/", "b", "enter")
    assert app.view == "whale"


def test_arrow_coin_on_the_heatmap_does_not_filter_other_views(hub):
    app = make(hub)
    assert "BTC" in press(app, "4")
    out = press(app, "right")
    assert app.chart_coin == "BTC" and "BTC $100" in out
    assert "ETH $100" in press(app, "right")
    assert "of 62" in press(app, "2")


def test_enter_on_a_coin_opens_its_heatmap(hub):
    app = make(hub)
    app.show("market")
    screen(app)
    row = app.current._shown[0]
    press(app, "enter")
    assert app.view == "heatmap" and app.chart_coin == row.symbol


def test_near_liquidation_lists_only_real_liquidation_prices(hub):
    hub.positions.positions.append(position(300, size=129.0, liq=99.9))   # dust: a real price, but noise
    app = make(hub, view="liq")
    out = screen(app)
    assert "of 61" in out and "kPEPE" not in out


def test_overview_tells_strong_bull_from_strong_bear(hub):
    from hyperdata_terminal.data_layer.orderflow_engine import Trade
    now = time.time()
    for i in range(60):
        hub.orderflow._process_trade(Trade(now - 60 + i, "BTC", "sell", 100.0, 1.0, 100.0), venue="hyperliquid")
    assert "strong bear" in screen(make(hub, 170, 50))
    assert "strong bear" in screen(make(hub, 100, 40))


def liquidation(symbol, size, ago=0.0):
    return LiquidationEvent(time.time() - ago, "okx", symbol, "long", size, 100.0, 1.0)


def test_liquidation_totals_follow_the_coin_filter(hub):
    hub.liquidations.events.extend([
        liquidation("BTC", 1500.0), liquidation("ETH", 9e6), liquidation("BTC", 500.0, ago=7200)])
    app = make(hub, view="stream", symbol="BTC")
    out = screen(app)
    assert "BTC only" in out and "$9.00M" not in out
    assert "1h $1.50K/" in out and "4h $2.00K/" in out and "Okx 2" in out
    assert "$9.00M" in press(app, "esc")


def test_the_footer_claims_a_filter_only_where_it_applies(hub):
    app = make(hub, view="whale", symbol="BTC")
    assert "BTC only" in screen(app)
    assert "BTC only" not in press(app, "1")                  # market-wide panels
    assert "BTC only" in press(app, "4")
    assert "BTC only" not in press(app, "right")              # arrows moved the chart to ETH
    assert "BTC only" in press(app, "2")


def test_cursor_moves_through_identical_liquidations(hub):
    twin = liquidation("BTC", 1000.0)
    hub.liquidations.events.clear()
    hub.liquidations.events.extend(
        LiquidationEvent(twin.timestamp, "okx", "BTC", "long", 1000.0, 100.0, 1.0) for _ in range(3))
    app = make(hub, view="stream")
    screen(app)
    for expected in (1, 2):
        press(app, "down")
        assert app.current._selected_index == expected


async def test_a_liquidation_with_an_impossible_time_is_refused(hub):
    before = len(hub.liquidations.events)
    for ts in (time.time() * 1000, 0.0, -5.0, float("nan"), float("inf")):
        await hub.liquidations.emit(LiquidationEvent(ts, "okx", "BTC", "long", 1.0, 1.0, 1.0))
    assert len(hub.liquidations.events) == before


def test_help_shows_a_failing_check_on_a_small_terminal(hub):
    checks = [{"category": "x", "name": f"fine_{i}", "status": "pass", "detail": ""} for i in range(12)]
    checks.append({"category": "x", "name": "broken_one", "status": "fail", "detail": ""})
    hub.health._result = {"overall": "fail", "checks": checks}
    assert "broken_one" in press(make(hub, 80, 24), "?")


def test_an_incomplete_whale_list_is_announced(hub):
    app = make(hub)
    assert "still downloading" in screen(app)
    assert "still downloading" in press(app, "2")
    hub.whale_index._failed = True
    hub.positions.last_scan_at = 1.0                              # stale: both notes must show
    out = press(app, "1")
    assert "unavailable" in out and "STALE" in out
    hub.whale_index.updated_at = time.time()
    assert "still downloading" not in screen(app) + press(app, "1")


def test_sorting(hub):
    hub.positions.positions[5].unrealized_pnl = 9e6
    hub.positions.positions[6].unrealized_pnl = -9e6
    app = make(hub, view="whale")
    screen(app)
    press(app, "s")
    assert app.current._shown[0].unrealized_pnl == 9e6
    press(app, "s")
    assert app.current._shown[0].unrealized_pnl == -9e6


def test_quit_help_and_tabs(hub):
    app = make(hub)
    assert "DATA CHECKS" in press(app, "?")
    press(app, "x")
    assert not app.help and app.running
    press(app, "tab")
    assert app.view == "whale"
    press(app, "shift+tab", "shift+tab")
    assert app.view == "market"
    press(app, "q")
    assert not app.running


@pytest.mark.parametrize("key", ["²", "٣", "0", "8", "é", "€"])
def test_odd_digits_and_letters_are_ignored(hub, key):
    """str.isdigit() accepts "²", an unshifted key on French keyboards."""
    app = make(hub)
    assert decode(key) == ([key], "")
    press(app, key)
    assert app.view == "all" and app.running


def test_overview_totals_leave_out_the_dust_its_table_leaves_out(hub):
    hub.positions.positions = [position(1, size=129.0, liq=99.9), position(2, size=5e6, liq=80.0)]
    assert "$129" not in screen(make(hub))


def test_header_says_what_is_missing():
    warn = {"category": "xref", "name": "btc_long_short_ratio", "status": "warn", "detail": ""}
    feed = {"category": "freshness", "name": "order_flow_binance", "status": "warn", "detail": ""}
    dead = {"category": "freshness", "name": "orderbook", "status": "fail", "detail": ""}
    assert health_reason(None) == "" == health_reason({"checks": []})
    assert health_reason({"checks": [warn, feed]}) == "no Binance trades, 1 more (?)"
    assert health_reason({"checks": [warn, feed, dead]}).startswith("order book frozen")


def test_dashboards_never_start_a_scan_of_their_own(hub):
    async def boom():
        raise AssertionError("a view called scan()")
    hub.positions.scan = boom
    app = make(hub)
    for i in range(1, len(TABS) + 1):
        press(app, str(i))


# ── The loop ─────────────────────────────────────────────────────

class ScriptedKeys:
    interactive = True

    def __init__(self, *batches):
        self.batches = list(batches)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.closed = True

    async def wait(self, timeout):
        if not self.batches:
            await asyncio.Event().wait()
        return self.batches.pop(0)


async def test_run_stops_on_q(hub, monkeypatch):
    keys = ScriptedKeys(["2"], [], ["q"])
    monkeypatch.setattr(app_mod, "KeyReader", lambda: keys)
    app = make(hub)
    await asyncio.wait_for(app.run(), 5)
    assert app.view == "whale" and keys.closed


async def test_cancel_and_errors_leave_the_full_screen(hub, monkeypatch):
    app = make(hub)
    monkeypatch.setattr(app_mod, "KeyReader", lambda: ScriptedKeys())
    task = asyncio.create_task(app.run())
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert app.console.file.getvalue().rstrip().endswith("\x1b[?25h") or "\x1b[?1049l" in app.console.file.getvalue()


@pytest.mark.parametrize("ending", ["quit", "cancel"])
async def test_run_dashboard_always_stops_the_hub(monkeypatch, ending):
    from hyperdata_terminal import terminal
    calls = []

    class Hub:
        def __init__(self, **kw):
            pass

        async def start(self):
            calls.append("start")

        async def stop(self):
            if os.name != "nt":
                import signal
                os.kill(os.getpid(), signal.SIGTERM)          # an impatient second `kill`
            await asyncio.sleep(0.05)
            calls.append("stop")

    async def run(self):
        if ending == "cancel":
            raise asyncio.CancelledError

    monkeypatch.setattr(terminal, "HyperDataHub", Hub)
    monkeypatch.setattr(terminal, "DashboardApp", lambda *a: SimpleNamespace(run=lambda: run(None)))
    await terminal.run_dashboard("whale", boot=False)
    assert calls == ["start", "stop"]


@pytest.mark.parametrize("interrupted", [False, True])
async def test_boot_animates_while_connecting_and_never_leaves_a_start_behind(monkeypatch, interrupted):
    from hyperdata_terminal.dashboards import boot
    events = []

    class Hub:
        async def start(self):
            try:
                await asyncio.sleep(0.05)
                events.append("connected")
            except asyncio.CancelledError:
                events.append("start cancelled")
                raise

    async def animate(*a):
        events.append("animating")
        await asyncio.sleep(0)
        if interrupted:
            raise asyncio.CancelledError

    monkeypatch.setattr(boot, "_animate", animate)
    if interrupted:
        with pytest.raises(asyncio.CancelledError):
            await boot.print_boot_sequence(None, "LIVE", [], Hub())
        assert events == ["animating", "start cancelled"]
    else:
        await boot.print_boot_sequence(None, "LIVE", [], Hub())
        assert events == ["animating", "connected"]


@pytest.mark.skipif(os.name == "nt", reason="POSIX terminals")
@pytest.mark.parametrize("ending", ["q", "kill"])
def test_the_real_program_in_a_real_terminal(tmp_path, ending):
    """Draws, redraws on a key, and leaves the terminal as it found it."""
    import fcntl
    import pty
    import select
    import signal
    import struct
    import subprocess
    import sys
    import termios

    script = (
        "import asyncio, hyperdata_terminal.terminal as t\n"
        "from hyperdata_terminal.data_layer.hub import HyperDataHub\n"
        "t.HyperDataHub = lambda demo, api_port: HyperDataHub(demo=True)\n"    # offline data
        "asyncio.run(t.run_dashboard('whale', boot=False))\n"
    )
    master, slave = pty.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 110, 0, 0))
    before = termios.tcgetattr(slave)
    env = {**os.environ, "TERM": "xterm-256color", "HYPERDATA_DATA_DIR": str(tmp_path)}
    env.pop("COLUMNS", None)
    env.pop("LINES", None)
    proc = subprocess.Popen([sys.executable, "-c", script], stdin=slave, stdout=slave, stderr=slave, env=env)
    out = b""

    def read_until(text: bytes, seconds: float = 20) -> None:
        nonlocal out
        end = time.time() + seconds
        while text not in out:
            assert time.time() < end, (text, out[-1500:])
            if select.select([master], [], [], 0.2)[0]:
                out += os.read(master, 65536)

    try:
        read_until(b"WALLET")
        out = b""
        read_until(b"HYPERDATA")                              # redraws without a key press
        os.write(master, b"7")
        read_until(b"OPEN INT")
        if ending == "q":
            os.write(master, b"q")
        else:
            proc.send_signal(signal.SIGTERM)
        read_until(b"HyperData stopped.")
        assert proc.wait(15) == 0
        assert b"\x1b[?1049l" in out and b"\x1b[?25h" in out and b"Traceback" not in out
        after = termios.tcgetattr(slave)
        after[3] &= ~getattr(termios, "PENDIN", 0)
        assert after == before
    finally:
        proc.kill()
        os.close(master)
        os.close(slave)
