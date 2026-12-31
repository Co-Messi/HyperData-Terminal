"""The interactive terminal: one screen, number keys to switch views.

Drawing and data are separate. The hub's own loops fetch everything; the app
only reads the hub's state, once a second and again on every key press, so a
key never waits for the network.
"""
from __future__ import annotations

from datetime import datetime, timezone

from rich.console import Console
from rich.layout import Layout
from rich.live import Live
from rich.text import Text

from hyperdata_terminal.dashboards.combined_dashboard import CombinedDashboard, health_badge, health_reason
from hyperdata_terminal.dashboards.keys import KeyReader
from hyperdata_terminal.dashboards.views import (
    FlowView,
    HeatmapView,
    LiquidationsView,
    MarketView,
    NearLiquidationView,
    WalletView,
    WhalesView,
    help_text,
)

REFRESH_SECONDS = 1.0
MAX_COIN_LENGTH = 12

# (view key as used on the command line, tab label). Order = number keys.
TABS = (
    ("all", "All"), ("whale", "Whales"), ("liq", "Near liq"), ("heatmap", "Heatmap"),
    ("cvd", "Flow"), ("stream", "Liqs"), ("market", "Market"),
)
_TAB_KEYS = {str(i): view for i, (view, _) in enumerate(TABS, 1)}


class DashboardApp:
    def __init__(self, hub, view: str = "all", symbol: str | None = None, console: Console | None = None) -> None:
        self.hub = hub
        self.console = console or Console()
        self.coin = symbol or ""     # typed filter: every view shows only this coin
        self.focus = ""              # coin picked for the heatmap and order flow only
        self.typing = False
        self.help = False
        self.wallet: WalletView | None = None
        self.running = True
        self.views = {
            "all": CombinedDashboard(hub), "whale": WhalesView(self), "liq": NearLiquidationView(self),
            "heatmap": HeatmapView(self), "cvd": FlowView(self), "stream": LiquidationsView(self),
            "market": MarketView(self),
        }
        self.view = view if view in self.views else "all"

    # ── Navigation (views call these) ────────────────────────────

    @property
    def current(self):
        return self.wallet or self.views[self.view]

    def show(self, view: str, coin: str | None = None) -> None:
        self.view = view
        self.wallet = None
        if coin is not None:
            self.focus = coin

    @property
    def chart_coin(self) -> str:
        """The coin a one-coin view should draw ("" = its default)."""
        return self.focus or self.coin

    def open_wallet(self, address: str) -> None:
        self.wallet = WalletView(self, address)
        # A wallet page is about the whole account, not the coin that led there.
        self.coin = ""

    def cycle_coin(self, coins: list[str], step: int, default: str = "") -> None:
        if not coins:
            return
        upper = [c.upper() for c in coins]
        current = (self.chart_coin or default).upper()
        if current in upper:
            self.focus = coins[(upper.index(current) + step) % len(coins)]
        else:
            self.focus = coins[0 if step > 0 else -1]

    # ── Keys ─────────────────────────────────────────────────────

    def handle(self, key: str) -> None:
        if self.typing:
            self._type(key)
        elif self.help:
            self.help = False
            if key == "q":
                self.running = False
        elif key == "?":
            self.help = True
        elif key == "/":
            self.typing, self.coin, self.focus = True, "", ""
            if self.view == "all" and not self.wallet:
                self.view = "whale"    # the panels are market-wide: go where a filter shows
        elif key in _TAB_KEYS:
            self.show(_TAB_KEYS[key])
        elif key in ("tab", "shift+tab"):
            keys = [k for k, _ in TABS]
            self.show(keys[(keys.index(self.view) + (1 if key == "tab" else -1)) % len(keys)])
        elif key == "esc":
            if self.wallet:
                self.wallet = None
            else:
                self.coin = self.focus = ""
        elif key == "q":
            self.running = False
        else:
            self.current.handle(key)

    def _type(self, key: str) -> None:
        if key == "enter":
            self.typing = False
        elif key == "esc":
            self.typing, self.coin = False, ""
        elif key == "backspace":
            self.coin = self.coin[:-1]
        elif key == "ctrl+u":
            self.coin = ""
        elif len(key) == 1 and key.isalnum() and len(self.coin) < MAX_COIN_LENGTH:
            self.coin += key.upper()

    # ── Drawing ──────────────────────────────────────────────────

    def _header(self, width: int) -> Text:
        result = self.hub.health.latest()
        badge, style = health_badge(result, demo=self.hub.demo)
        line = Text(" HYPERDATA ", style="bold bright_cyan")
        line.append(f" {badge}", style=style)
        reason = health_reason(result)
        if reason:
            line.append(f" {reason}", style="yellow")
        price = self.hub.get_btc_price()
        if price:
            line.append(f"  BTC ${price:,.0f}", style="bold")
        if width >= 120:
            line.append(f"  {self.hub.positions.tracked_count:,} wallets, "
                        f"{len(self.hub.positions.positions):,} positions", style="dim")
        if width >= 100:
            line.append(datetime.now(timezone.utc).strftime("  %H:%M:%S UTC"), style="dim")
        return line

    def _tabs(self) -> Text:
        line = Text(" ")
        for i, (key, label) in enumerate(TABS, 1):
            active = key == self.view and not self.wallet
            line.append(f" {i} {label} ", style="bold black on bright_cyan" if active else "white")
        if self.wallet:
            line.append(" Wallet ", style="bold black on bright_cyan")
        return line

    def _footer(self) -> Text:
        if self.typing:
            line = Text(" coin: ", style="bold bright_yellow")
            line.append(f"{self.coin}█", style="bold")
            line.append("   enter keep  esc cancel", style="dim")
            return line
        line = Text(" ")
        # Only where it is true: not on the market-wide overview, and not on a
        # chart that the arrow keys moved to another coin.
        if self.coin and self.current.filters_by_coin and not (self.current.charts_one_coin and self.focus):
            line.append(f"{self.coin} only", style="bold bright_yellow")
            line.append(" (esc clears)  ", style="dim")
        # The keys that always work come first: a narrow terminal cuts the end.
        hints = ["? help", "esc back" if self.wallet else "q quit", "/ coin", self.current.hints]
        line.append("  ".join(h for h in hints if h), style="dim")
        return line

    def render(self) -> Layout:
        width, height = self.console.size
        for line in (lines := [self._header(width), self._tabs(), self._footer()]):
            line.no_wrap, line.overflow = True, "ellipsis"
        header, tabs, footer = lines
        body_height = max(1, height - 3)
        if self.help:
            body = help_text((self.hub.health.latest() or {}).get("checks", []))
        else:
            body = self.current.render(width, body_height)
        layout = Layout()
        layout.split_column(
            Layout(header, name="header", size=1), Layout(tabs, name="tabs", size=1),
            Layout(body, name="body", ratio=1), Layout(footer, name="footer", size=1),
        )
        return layout

    # ── Loop ─────────────────────────────────────────────────────

    async def run(self) -> None:
        """Draw until the user quits. Ctrl+C cancels this coroutine; both the
        screen and the terminal settings are restored either way."""
        with KeyReader() as keys, Live(self.render(), console=self.console, screen=True, auto_refresh=False) as live:
            while self.running:
                for key in await keys.wait(REFRESH_SECONDS):
                    self.handle(key)
                live.update(self.render(), refresh=True)
