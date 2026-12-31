"""
Liquidation Heatmap Dashboard — text-based visualization of liquidation risk by price level.

Shows where liquidations are concentrated across price levels for BTC (and other assets).
Like Coinglass's liquidation heatmap, but in your terminal.

"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from rich import box
from rich.console import Group, RenderableType
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from hyperdata_terminal.data_layer.position_scanner import PositionScanner, TrackedPosition
from hyperdata_terminal.utils.helpers import format_price

# Block characters for heatmap intensity (low → high)
BLOCKS = " ░▒▓█"
LONG_STYLE = "bright_red"
SHORT_STYLE = "bright_green"
CURRENT_STYLE = "bold bright_yellow"
LABEL_WIDTH = 8      # "$112.3M "


@dataclass
class PriceBucket:
    """A price level bucket aggregating liquidation risk."""
    price_low: float
    price_high: float
    mid: float
    long_usd: float = 0.0     # USD of long positions liquidated if price drops here
    short_usd: float = 0.0    # USD of short positions liquidated if price rises here
    long_count: int = 0
    short_count: int = 0

    @property
    def total_usd(self) -> float:
        return self.long_usd + self.short_usd


def compute_heatmap_buckets(
    positions: list[TrackedPosition],
    current_price: float,
    symbol: str = "BTC",
    n_buckets: int = 40,
    range_pct: float = 15.0,
) -> list[PriceBucket]:
    """Compute liquidation heatmap buckets around current price.

    Args:
        positions: All tracked positions.
        current_price: Current market price.
        symbol: Filter to this symbol.
        n_buckets: Number of price level rows.
        range_pct: Percentage above and below current price to show.

    Returns:
        List of PriceBucket sorted from highest to lowest price.
    """
    if current_price <= 0:
        return []

    # Filter to symbol
    sym_positions = [p for p in positions if p.symbol.upper() == symbol.upper()]
    if not sym_positions:
        return []

    # Price range
    price_low = current_price * (1 - range_pct / 100)
    price_high = current_price * (1 + range_pct / 100)
    bucket_size = (price_high - price_low) / n_buckets

    # Create buckets
    buckets = []
    for i in range(n_buckets):
        lo = price_low + i * bucket_size
        hi = lo + bucket_size
        buckets.append(PriceBucket(
            price_low=lo,
            price_high=hi,
            mid=(lo + hi) / 2,
        ))

    # Assign positions to buckets based on their liquidation price
    for pos in sym_positions:
        liq = pos.liq_price
        if not pos.has_liq_price or liq < price_low or liq > price_high:
            continue

        idx = int((liq - price_low) / bucket_size)
        idx = max(0, min(idx, n_buckets - 1))

        if pos.side.lower() == "long":
            buckets[idx].long_usd += pos.size_usd
            buckets[idx].long_count += 1
        else:
            buckets[idx].short_usd += pos.size_usd
            buckets[idx].short_count += 1

    # Return sorted highest price first (top of screen = high prices)
    return list(reversed(buckets))


def _intensity_char(value: float, max_value: float) -> str:
    """Map a value to a block character based on intensity."""
    if max_value <= 0 or value <= 0:
        return BLOCKS[0]
    ratio = min(value / max_value, 1.0)
    idx = int(ratio * (len(BLOCKS) - 1))
    return BLOCKS[idx]


def _format_usd(value: float) -> str:
    """Format USD value compactly."""
    if value >= 1_000_000:
        return f"${value / 1_000_000:.1f}M"
    if value >= 1_000:
        return f"${value / 1_000:.0f}K"
    return f"${value:.0f}"


def _format_level(price: float, reference: float) -> str:
    if reference > 1000:
        return f"${price:,.0f}"
    if reference > 10:
        return f"${price:,.1f}"
    return format_price(price)


class LiquidationHeatmapDashboard:
    """Liquidation heatmap per coin, for the full-screen view and one panel."""

    # Shown first, whatever is tracked on other coins.
    PRIORITY_ASSETS = ("BTC", "ETH", "SOL")
    RANGE_PCT = 12.0

    def __init__(self, scanner: PositionScanner) -> None:
        self.scanner = scanner

    def coins(self) -> list[str]:
        """Coins worth a heatmap: the priority ones, then by tracked USD."""
        prices = self.scanner.market_prices
        size: dict[str, float] = defaultdict(float)
        for p in self.scanner.positions:
            if p.has_liq_price:
                size[p.symbol] += p.size_usd
        first = [a for a in self.PRIORITY_ASSETS if prices.get(a, 0) > 0]
        rest = sorted((c for c in size if c not in first and prices.get(c, 0) > 0), key=lambda c: -size[c])
        return first + rest

    def _build_asset_heatmap(self, symbol: str, current_price: float, n_buckets: int, bar_width: int = 18) -> Table | None:
        """Build a heatmap table for a single asset."""
        buckets = compute_heatmap_buckets(
            self.scanner.positions, current_price,
            symbol=symbol, n_buckets=n_buckets, range_pct=self.RANGE_PCT,
        )
        if not buckets or current_price <= 0:
            return None

        max_long = max((b.long_usd for b in buckets), default=1)
        max_short = max((b.short_usd for b in buckets), default=1)
        max_val = max(max_long, max_short, 1)

        total_long = sum(b.long_usd for b in buckets)
        total_short = sum(b.short_usd for b in buckets)
        long_count = sum(b.long_count for b in buckets)
        short_count = sum(b.short_count for b in buckets)

        # Header with asset name and stats
        header = Text()
        header.append(f"  {symbol} ", style="bold bright_white")
        header.append(_format_level(current_price, current_price), style=CURRENT_STYLE)
        header.append("  │  ", style="dim")
        header.append(f"longs {_format_usd(total_long)} ({long_count})", style=LONG_STYLE)
        header.append("  ", style="dim")
        header.append(f"shorts {_format_usd(total_short)} ({short_count})", style=SHORT_STYLE)
        peak = max(buckets, key=lambda b: b.total_usd)
        if peak.total_usd > 0:
            header.append("  │  ", style="dim")
            header.append(f"biggest: {_format_usd(peak.total_usd)} at {_format_level(peak.mid, current_price)} "
                          f"({(peak.mid / current_price - 1) * 100:+.1f}%)", style="bold")

        table = Table(
            box=None, show_header=False, padding=(0, 1), expand=True,
            title=header, title_style="",
        )
        table.add_column("Price", justify="right", width=11)
        table.add_column("Longs ↓", justify="right", width=bar_width + LABEL_WIDTH)
        table.add_column("", justify="center", width=2)
        table.add_column("Shorts ↑", justify="left", width=bar_width + LABEL_WIDTH)

        for bucket in buckets:
            is_current = bucket.price_low <= current_price < bucket.price_high
            price_style = CURRENT_STYLE if is_current else "dim"

            price_str = _format_level(bucket.mid, current_price)

            # Long bar
            long_text = Text()
            if bucket.long_usd > 0:
                n = max(1, int(bucket.long_usd / max_val * bar_width))
                long_text.append(f"{_format_usd(bucket.long_usd)} ", style="dim red")
                long_text.append("█" * n, style=LONG_STYLE)

            marker = Text("◄►", style=CURRENT_STYLE) if is_current else Text("│", style="dim")

            # Short bar
            short_text = Text()
            if bucket.short_usd > 0:
                n = max(1, int(bucket.short_usd / max_val * bar_width))
                short_text.append("█" * n, style=SHORT_STYLE)
                short_text.append(f" {_format_usd(bucket.short_usd)}", style="dim green")

            table.add_row(Text(price_str, style=price_style), long_text, marker, short_text)

        return table

    def render(self, width: int, height: int, coin: str = "") -> RenderableType:
        """Fill the given space: one coin in detail, or as many as fit."""
        coins = self.coins()
        if coin:
            coins = [c for c in coins if c.upper() == coin.upper()]
            if not coins:
                return Text(f"\n  No tracked positions on {coin.upper()} yet. Use ←→ for the coins that have some.",
                            style="yellow")
        if not coins:
            return Text("\n  Scanning positions. This takes a few seconds after start.", style="yellow")

        # Each coin needs its title, at least 9 price levels and a spacer.
        shown = coins[:max(1, min(3, height // 12))]
        # An odd number of levels puts the current price inside the middle one.
        levels = max(5, height // len(shown) - 2) // 2 * 2 - 1
        bar_width = max(4, (width - 11 - 2 - 8) // 2 - LABEL_WIDTH)
        sections: list[RenderableType] = []
        for c in shown:
            table = self._build_asset_heatmap(c, self.scanner.market_prices[c], levels, bar_width)
            sections.append(table or Text(f"  {c}: no tracked positions", style="dim"))
            sections.append(Text(""))
        return Group(*sections[:-1])

    def build_compact(self) -> Panel:
        """The panel in the combined view: top 3 coins, as far as they fit."""
        lines = Text()

        for symbol in self.coins()[:3]:
            price = self.scanner.market_prices[symbol]

            buckets = compute_heatmap_buckets(
                self.scanner.positions, price, symbol=symbol, n_buckets=9, range_pct=8.0,
            )
            if not buckets:
                continue

            max_val = max(max(b.total_usd for b in buckets), 1)
            bar_w = 10

            lines.append(f" {symbol} ${price:,.0f}\n", style="bold bright_white")
            for bucket in buckets:
                is_current = bucket.price_low <= price < bucket.price_high
                style = CURRENT_STYLE if is_current else "dim"

                if price > 1000:
                    lines.append(f"${bucket.mid:>7,.0f} ", style=style)
                else:
                    lines.append(f"${bucket.mid:>7,.1f} ", style=style)

                if bucket.long_usd > 0:
                    n = max(1, int(bucket.long_usd / max_val * bar_w))
                    lines.append("█" * n, style=LONG_STYLE)
                if bucket.short_usd > 0:
                    n = max(1, int(bucket.short_usd / max_val * bar_w))
                    lines.append("█" * n, style=SHORT_STYLE)
                if is_current:
                    lines.append(" ◄", style=CURRENT_STYLE)
                lines.append("\n")
            lines.append("\n")

        if not lines.plain.strip():
            lines.append("Waiting...", style="dim")

        return Panel(
            lines,
            title="[bold]Liq Heatmap[/]",
            border_style="bright_cyan",
            box=box.ROUNDED,
        )
