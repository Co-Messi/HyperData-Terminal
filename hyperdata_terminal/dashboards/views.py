"""The full-screen views behind the number keys, and the wallet page.

Coin names and wallet strings come from exchange payloads: they are always
wrapped in Text so Rich never parses them as markup.
"""
from __future__ import annotations

import time
from collections import Counter
from datetime import datetime, timezone

from rich.console import Group, RenderableType
from rich.text import Text

from hyperdata_terminal.config.settings import MIN_POSITION_SIZE_USD
from hyperdata_terminal.dashboards.cvd_dashboard import CVDDashboard
from hyperdata_terminal.dashboards.liquidation_heatmap import LiquidationHeatmapDashboard
from hyperdata_terminal.dashboards.liquidation_stream import EXCHANGE_COLORS
from hyperdata_terminal.dashboards.table_view import Column, Sort, TableView
from hyperdata_terminal.dashboards.zones import compute_zone_breakdown
from hyperdata_terminal.utils.helpers import format_distance_pct, format_pct, format_price, format_usd

WHALE_MIN_USD = 100_000
EXPLORER = "https://app.hyperliquid.xyz/explorer/address/"


def signed_usd(value: float) -> Text:
    return Text(f"{'+' if value >= 0 else ''}{format_usd(value)}", style="green" if value >= 0 else "red")


def side_text(side: str) -> Text:
    return Text(side.upper(), style="bold green" if side == "long" else "bold red")


def short_address(address: str) -> str:
    return f"{address[:6]}…{address[-4:]}" if len(address) > 12 else address


def _size(p) -> Text:
    style = "bold bright_yellow" if p.size_usd >= 10e6 else "bright_white"
    return Text(format_usd(p.size_usd), style=style)


def _distance(p) -> Text:
    if not p.has_liq_price:
        return Text("none", style="dim")
    d = p.distance_pct
    return Text(format_distance_pct(d), style="bold bright_red" if d < 2 else "yellow" if d < 5 else "white")


def _liq_price(p) -> Text:
    return Text(format_price(p.liq_price)) if p.has_liq_price else Text("none", style="dim")


COIN = Column("COIN", lambda r: Text(r.symbol, style="bold bright_white"), 6, "left")
SIDE = Column("SIDE", lambda p: side_text(p.side), 5, "left")
SIZE = Column("SIZE", _size, 9)
PNL = Column("PNL", lambda p: signed_usd(p.unrealized_pnl), 9)
DISTANCE = Column("TO LIQ", _distance, 7)
LIQ_PRICE = Column("LIQ PRICE", _liq_price, 11, min_terminal=90)
ENTRY = Column("ENTRY", lambda p: Text(format_price(p.entry_price)), 11, min_terminal=100)
LEVERAGE = Column("LEV", lambda p: Text(f"{p.leverage:.0f}x", style="dim"), 4)
WALLET = Column("WALLET", lambda p: Text(short_address(p.address), style="cyan"), 11, "left", min_terminal=76)

BY_SIZE = Sort("size", lambda p: p.size_usd)
BY_DISTANCE = Sort("closest to liquidation", lambda p: p.distance_pct, descending=False)
BY_PNL = Sort("biggest profit", lambda p: p.unrealized_pnl)
BY_LOSS = Sort("biggest loss", lambda p: p.unrealized_pnl, descending=False)


class PositionsView(TableView):
    enter_hint = "wallet"

    def row_id(self, row):
        return row.address, row.symbol

    def open(self, row) -> None:
        self.app.open_wallet(row.address)


def _long_short_line(positions: list) -> Text:
    longs = [p.size_usd for p in positions if p.side == "long"]
    shorts = [p.size_usd for p in positions if p.side != "long"]
    line = Text("  ")
    line.append(f"{len(positions):,} position{'' if len(positions) == 1 else 's'}  ", style="bright_white")
    line.append(f"long {format_usd(sum(longs))} ({len(longs):,})", style="green")
    line.append("  ")
    line.append(f"short {format_usd(sum(shorts))} ({len(shorts):,})", style="red")
    line.append("  net PnL ", style="dim")
    line.append_text(signed_usd(sum(p.unrealized_pnl for p in positions)))
    return line


class WhalesView(PositionsView):
    title = "Largest open positions among tracked Hyperliquid wallets"
    columns = (SIDE, COIN, SIZE, PNL, ENTRY, LIQ_PRICE, DISTANCE, LEVERAGE, WALLET)
    sorts = (BY_SIZE, BY_PNL, BY_LOSS, BY_DISTANCE)
    empty = "Scanning Hyperliquid's largest accounts. The first ones show within seconds."

    def rows(self) -> list:
        return self.hub.get_whale_positions(min_size_usd=WHALE_MIN_USD)

    def summary(self, rows, width):
        if not rows:
            return None
        line = _long_short_line(rows)
        if self.hub.whale_index.notice and not self.hub.demo:
            line.append(f"\n  {self.hub.whale_index.notice.capitalize()}: "
                        "some of the largest positions may be missing", style="yellow")
        return line


class NearLiquidationView(PositionsView):
    title = "Tracked positions closest to liquidation"
    columns = (SIDE, COIN, SIZE, DISTANCE, LIQ_PRICE, PNL, ENTRY, LEVERAGE, WALLET)
    sorts = (BY_DISTANCE, BY_SIZE, BY_LOSS)
    empty = "Scanning positions. This takes a few seconds after start."

    def rows(self) -> list:
        return [p for p in self.hub.positions.positions
                if p.has_liq_price and p.size_usd >= MIN_POSITION_SIZE_USD]

    def summary(self, rows, width):
        if not rows:
            return None
        line = Text("  ")
        for zone in compute_zone_breakdown(rows):
            line.append(f"within {zone['threshold']:g}%: " if width >= 110 else f"{zone['label']} ", style="dim")
            line.append(format_usd(zone["long_value"]), style="green")
            line.append(" / ", style="dim")
            line.append(format_usd(zone["short_value"]), style="red")
            line.append("   ")
        line.append("(long / short)", style="dim")
        if width >= 120:
            line.append(f"   {format_usd(MIN_POSITION_SIZE_USD)} and up", style="dim")
        return line


class MarketView(TableView):
    title = "Hyperliquid perps"
    enter_hint = "heatmap"
    empty = "Loading prices."
    columns = (
        COIN,
        Column("PRICE", lambda a: Text(format_price(a.price), style="bright_white"), 11),
        Column("24H", lambda a: Text(format_pct(a.price_change_24h_pct),
                                     style="green" if a.price_change_24h_pct >= 0 else "red"), 8),
        Column("VOLUME 24H", lambda a: Text(format_usd(a.volume_24h)), 10),
        Column("OPEN INT", lambda a: Text(format_usd(a.open_interest)), 9),
        Column("FUNDING/YR", lambda a: Text(f"{a.funding_rate * 8760 * 100:+.1f}%",
                                            style="green" if a.funding_rate >= 0 else "red"), 10),
        Column("FUNDING/H", lambda a: Text(f"{a.funding_rate * 100:+.4f}%", style="dim"), 9, min_terminal=90),
        Column("PREMIUM", lambda a: Text(f"{a.premium_pct:+.2f}%",
                                         style="bold yellow" if abs(a.premium_pct) > 0.5 else "dim"),
               8, min_terminal=100),
    )
    sorts = (
        Sort("volume", lambda a: a.volume_24h),
        Sort("biggest move", lambda a: abs(a.price_change_24h_pct)),
        Sort("most extreme funding", lambda a: abs(a.funding_rate)),
        Sort("open interest", lambda a: a.open_interest),
    )

    def rows(self) -> list:
        return list(self.hub.market.assets.values())

    def row_id(self, row):
        return row.symbol

    def summary(self, rows, width):
        if not rows:
            return None
        up = sum(a.price_change_24h_pct >= 0 for a in rows)
        line = Text(f"  {len(rows)} coins  ", style="bright_white")
        line.append(f"{up} up", style="green")
        line.append(" / ", style="dim")
        line.append(f"{len(rows) - up} down", style="red")
        line.append(f"  volume {format_usd(sum(a.volume_24h for a in rows))}"
                    f"  open interest {format_usd(sum(a.open_interest for a in rows))}", style="dim")
        return line

    def open(self, row) -> None:
        self.app.show("heatmap", coin=row.symbol)


class LiquidationsView(TableView):
    title = "Liquidations across Hyperliquid, Binance, Bybit and OKX, last 24 hours"
    enter_hint = "heatmap"
    empty = "No confirmed liquidations since start. In a calm market the first can take a minute."
    columns = (
        Column("TIME", lambda e: Text(datetime.fromtimestamp(e.timestamp, tz=timezone.utc).strftime("%H:%M:%S"),
                                      style="dim"), 8, "left"),
        Column("EXCHANGE", lambda e: Text(e.exchange.capitalize(), style=EXCHANGE_COLORS.get(e.exchange, "white")),
               11, "left"),
        COIN, SIDE,
        Column("SIZE", lambda e: Text(format_usd(e.size_usd), style="bold bright_white") if e.confirmed
               else Text(f"~{format_usd(e.size_usd)}", style="dim yellow"), 10),
        Column("PRICE", lambda e: Text(format_price(e.price)), 11),
    )
    sorts = (Sort("newest", lambda e: e.timestamp), Sort("largest", lambda e: e.size_usd))

    def __init__(self, app) -> None:
        super().__init__(app)
        self.with_prints = False

    @property
    def hints(self) -> str:
        return f"{super().hints}  e {'hide' if self.with_prints else 'show'} large prints"

    def handle(self, key: str) -> bool:
        if key == "e":
            self.with_prints = not self.with_prints
            self.reset_cursor()
            return True
        return super().handle(key)

    def rows(self) -> list:
        return self.hub.liquidations.get_recent(minutes=1440, include_estimated=self.with_prints)

    def row_id(self, row):
        # Two fills of one liquidation can match in every field.
        return id(row)

    def summary(self, rows, width):
        line = Text("  ")
        # From the rows on screen, so the totals always match the coin filter.
        confirmed = [e for e in rows if e.confirmed]
        now = time.time()
        for label, minutes in (("10m", 10), ("1h", 60), ("4h", 240), ("24h", 1440)):
            recent = [e for e in confirmed if e.timestamp >= now - minutes * 60]
            line.append(f"{label} ", style="bold")
            line.append(format_usd(sum(e.size_usd for e in recent if e.side == "long")), style="green")
            line.append("/", style="dim")
            line.append(format_usd(sum(e.size_usd for e in recent if e.side != "long")), style="red")
            line.append("   ")
        line.append("\n  ")
        for ex, count in Counter(e.exchange for e in confirmed).most_common():
            line.append(f"{ex.capitalize()} {count:,}   ", style=EXCHANGE_COLORS.get(ex, "white"))
        if self.with_prints:
            line.append("\n  ~ = large Hyperliquid trade, usually not a liquidation, not in totals",
                        style="yellow")
        return line


class HeatmapView:
    title = "Where tracked positions get liquidated: longs below the price, shorts above"
    hints = "←→ coin"
    filters_by_coin = charts_one_coin = True

    def __init__(self, app) -> None:
        self.app = app
        self.dash = LiquidationHeatmapDashboard(scanner=app.hub.positions)

    def handle(self, key: str) -> bool:
        if key not in ("left", "right"):
            return False
        self.app.cycle_coin(self.dash.coins(), 1 if key == "right" else -1)
        return True

    def render(self, width: int, height: int) -> RenderableType:
        return self.dash.render(width, height, self.app.chart_coin)


class FlowView:
    title = "Order flow: buy against sell aggression"
    hints = "←→ coin"
    filters_by_coin = charts_one_coin = True

    def __init__(self, app) -> None:
        self.app = app
        self.engine = app.hub.orderflow

    def handle(self, key: str) -> bool:
        if key not in ("left", "right"):
            return False
        self.app.cycle_coin([s for s in self.engine.buckets if self.engine.recent_trades.get(s)] or ["BTC"],
                            1 if key == "right" else -1, default="BTC")
        return True

    def render(self, width: int, height: int) -> RenderableType:
        coin = self.app.chart_coin.upper() or "BTC"
        if coin not in self.engine.buckets:
            return Text(f"\n  Order flow is not streamed for {coin}. Use ←→ for the coins that are.", style="yellow")
        dash = CVDDashboard(engine=self.engine, symbol=coin)
        asset = self.app.hub.market.assets.get(coin)
        if asset:
            dash.set_price(asset.price, asset.price_change_24h_pct)
        return dash.render(height)


class WalletView(PositionsView):
    """Everything known about one wallet."""

    title = "Wallet"
    columns = (SIDE, COIN, SIZE, PNL, ENTRY, LIQ_PRICE, DISTANCE, LEVERAGE)
    sorts = (BY_SIZE, BY_PNL, BY_LOSS, BY_DISTANCE)
    empty = "No open positions at the last scan."
    enter_hint = "heatmap"

    def __init__(self, app, address: str) -> None:
        super().__init__(app)
        self.address = address

    def rows(self) -> list:
        return [p for p in self.hub.positions.positions if p.address == self.address]

    def open(self, row) -> None:
        self.app.show("heatmap", coin=row.symbol)

    def summary(self, rows, width):
        line = Text("  ")
        line.append(self.address, style=f"bold cyan link {EXPLORER}{self.address}")
        profile = self.hub.smart_money.wallets.get(self.address)
        if profile is not None and profile.last_analyzed > 0 and profile.total_trades:
            line.append(f"\n  account {format_usd(profile.account_value)}   win rate {profile.win_rate:.0%} over "
                        f"{profile.total_trades} recent trades   realized ", style="dim")
            line.append_text(signed_usd(profile.total_realized_pnl))
        if rows:
            line.append("\n")
            line.append_text(_long_short_line(rows))
            as_of = self.hub.positions.as_of(rows)
            if as_of:
                line.append(f"   scanned {max(0, time.time() - as_of):.0f}s ago", style="dim")
        return line


def help_text(checks: list[dict]) -> Group:
    keys = Text("\n  KEYS\n", style="bold bright_white")
    for key, what in (
        ("1-7, tab", "switch view"),
        ("↑ ↓, page up/down, home, end", "move through a table"),
        ("enter", "open the wallet, or the coin's heatmap"),
        ("← →", "previous or next coin (heatmap, order flow)"),
        ("/", "show one coin only, in every view"),
        ("s", "change the sort order"),
        ("e", "liquidations: show Hyperliquid large prints"),
        ("esc", "go back, or clear the coin"),
        ("q", "quit"),
    ):
        keys.append(f"  {key:<30}", style="cyan")
        keys.append(f"{what}\n", style="white")
    health = Text("\n  DATA CHECKS\n", style="bold bright_white")
    if not checks:
        health.append("  The first check runs about 15 seconds after start.\n", style="dim")
    style = {"pass": "green", "warn": "yellow", "fail": "bold red"}
    # Problems first: a small terminal cuts the end of the list.
    order = {"fail": 0, "warn": 1}
    for c in sorted(checks, key=lambda c: order.get(c["status"], 2)):
        health.append(f"  {c['status']:<5}", style=style.get(c["status"], "white"))
        health.append(f"{c['name']:<24}", style="white")
        health.append(f"{c['detail']}\n", style="dim")
    return Group(keys, health)
