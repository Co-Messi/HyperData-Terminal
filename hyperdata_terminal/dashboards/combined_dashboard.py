"""The "All" view: as many panels as the terminal has room for."""
from __future__ import annotations

from rich.layout import Layout

from hyperdata_terminal.dashboards.hub_panels import (
    HubCVD,
    HubHLP,
    HubLiqStream,
    HubLiqWatch,
    HubMarket,
    HubMarketIntel,
    HubSmartMoney,
    HubWhales,
)
from hyperdata_terminal.dashboards.liquidation_heatmap import LiquidationHeatmapDashboard

# Three columns need about 50 characters each before their tables wrap.
WIDE_COLUMNS, WIDE_LINES = 156, 42
MEDIUM_COLUMNS = 100

# Short wording for the checks people actually hit; anything else shows its name.
_CHECK_REASONS = {
    "order_flow": "no trades arriving",
    "order_flow_binance": "no Binance trades",
    "order_flow_hyperliquid": "Hyperliquid trades interrupted",
    "orderbook": "order book frozen",
    "position_scanner": "position scan behind",
    "market_data": "prices not refreshing",
    "deribit_iv": "no Deribit data",
    "btc_price": "BTC price not confirmed",
    "btc_long_short_ratio": "long/short not cross-checked",
    "funding_symbols": "no Binance or Bybit funding",
}


def health_badge(result: dict | None, demo: bool = False) -> tuple[str, str]:
    """Map the data-health monitor's overall verdict to a header badge.

    The terminal never claims live when a feed is frozen (STALE), disagrees
    with reference data (DRIFT), or is only partially fed, for example with
    one order-flow venue silent (PARTIAL).
    """
    if demo:
        return "DEMO", "bold magenta"
    if result is None:
        return "… STARTING", "bold yellow"
    return {
        "ok":    ("✓ LIVE", "bold bright_green"),
        "warn":  ("⚠ PARTIAL", "bold yellow"),
        "stale": ("⚠ STALE", "bold bright_red"),
        "drift": ("⚠ DRIFT", "bold yellow"),
        "fail":  ("⚠ DEGRADED", "bold bright_red"),
    }.get(result.get("overall"), ("? UNKNOWN", "bold yellow"))


def health_reason(result: dict | None) -> str:
    """Why the badge is not LIVE: the worst check, and how many more."""
    checks = (result or {}).get("checks", [])
    bad = [c for s in ("fail", "warn") for c in checks if c["status"] == s]
    if not bad:
        return ""
    reason = _CHECK_REASONS.get(bad[0]["name"], bad[0]["name"].replace("_", " "))
    # Lead with a silent feed over a check that merely could not be verified.
    if bad[0]["status"] == "warn":
        feeds = [c for c in bad if c["category"] == "freshness"]
        if feeds:
            reason = _CHECK_REASONS.get(feeds[0]["name"], feeds[0]["name"].replace("_", " "))
    return f"{reason}, {len(bad) - 1} more (?)" if len(bad) > 1 else reason


class CombinedDashboard:
    """Panels over one hub. The most important ones survive on a small screen."""

    hints = ""
    filters_by_coin = charts_one_coin = False

    def __init__(self, hub) -> None:
        self.whales = HubWhales(hub)
        self.liq_watch = HubLiqWatch(hub)
        self.liq_stream = HubLiqStream(hub)
        self.heatmap = LiquidationHeatmapDashboard(scanner=hub.positions)
        self.cvd = HubCVD(hub)
        self.hlp = HubHLP(hub)
        self.market = HubMarket(hub)
        self.market_intel = HubMarketIntel(hub)
        self.smart_money = HubSmartMoney(hub)

    def handle(self, key: str) -> bool:
        return False

    def columns(self, width: int, height: int) -> list[list[tuple[object, int]]]:
        """Panels per column, each with its share of the height."""
        if width >= WIDE_COLUMNS and height >= WIDE_LINES:
            return [
                [(self.whales, 4), (self.liq_watch, 3), (self.heatmap, 3)],
                [(self.cvd, 4), (self.liq_stream, 3), (self.hlp, 4)],
                [(self.market, 4), (self.market_intel, 4), (self.smart_money, 4)],
            ]
        if width >= MEDIUM_COLUMNS:
            left = [(self.whales, 1), (self.liq_watch, 1)]
            right = [(self.market, 1), (self.cvd, 1)]
            if height >= 36:
                left.append((self.heatmap, 1))
                right.append((self.liq_stream, 1))
            return [left, right]
        return [[(self.whales, 1), (self.liq_watch, 1)] if height >= 16 else [(self.whales, 1)]]

    def render(self, width: int, height: int) -> Layout:
        body = Layout()
        columns = []
        for panels in self.columns(width, height):
            column = Layout()
            column.split_column(*(Layout(panel.build_compact(), ratio=ratio) for panel, ratio in panels))
            columns.append(column)
        body.split_row(*columns)
        return body
