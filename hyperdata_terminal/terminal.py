"""Terminal front end: optional boot screen, then the interactive dashboard."""
from __future__ import annotations

import asyncio
import signal

from rich.console import Console

from hyperdata_terminal.dashboards.app import DashboardApp
from hyperdata_terminal.dashboards.boot import DASHBOARD_INFO, print_boot_sequence
from hyperdata_terminal.data_layer.hub import HyperDataHub


async def run_dashboard(
    view: str = "all", symbol: str | None = None, api_port: int | None = None, boot: bool = True,
) -> None:
    """Start the hub and open `view`. Returns when the user quits."""
    # `kill` must unwind like Ctrl+C: leave the full screen, restore the
    # terminal and flush the database.
    loop = asyncio.get_running_loop()
    try:
        loop.add_signal_handler(signal.SIGTERM, asyncio.current_task().cancel)
    except (NotImplementedError, RuntimeError):
        pass   # Windows
    console = Console()
    hub = HyperDataHub(demo=False, api_port=api_port)
    try:
        # Inside the try: Ctrl+C during the boot animation must still stop the hub.
        if boot:
            await print_boot_sequence(console, "LIVE", list(DASHBOARD_INFO), hub)
        else:
            console.print("  [bright_cyan]Connecting to Hyperliquid, Binance, Bybit, OKX and Deribit...[/]")
            await hub.start()
        await DashboardApp(hub, view, symbol, console).run()
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        try:   # already stopping: a second `kill` must not cut the flush short
            loop.add_signal_handler(signal.SIGTERM, lambda: None)
        except (NotImplementedError, RuntimeError):
            pass
        await hub.stop()
        console.print("[bold bright_cyan]HyperData stopped.[/]")
