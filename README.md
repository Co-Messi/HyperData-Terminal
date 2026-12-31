<div align="center">

# HyperData Terminal

**Hyperliquid whales, liquidation heatmaps and order flow from five exchanges, live in your terminal.**<br>
Free and open source. Public feeds only: no API keys, no account, nothing to sign.

[![PyPI](https://img.shields.io/pypi/v/hyperdata-terminal.svg)](https://pypi.org/project/hyperdata-terminal/)
[![CI](https://github.com/Co-Messi/HyperData-Terminal/actions/workflows/ci.yml/badge.svg)](https://github.com/Co-Messi/HyperData-Terminal/actions)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org)
[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](LICENSE)

<img src="https://raw.githubusercontent.com/Co-Messi/HyperData-Terminal/main/assets/demo.gif" width="900" alt="hyperdata: the overview, then the largest Hyperliquid positions, one wallet opened with enter, positions closest to liquidation filtered to ETH, the liquidation heatmap and the market table">

```bash
pipx install hyperdata-terminal
hyperdata
```

</div>

## Why people run it

- **See where leverage gets wiped before it happens.** A liquidation heatmap and a "closest to liquidation" list built from the liquidation prices Hyperliquid itself reports for its top traders and active wallets, for every listed asset. The kind of view paid dashboards charge for.
- **Watch the biggest books on Hyperliquid.** About 400 wallets picked daily from its public leaderboard, scanned first: size, entry, liquidation price, PnL and leverage, and one key to open everything a wallet holds. Plus Hyperliquid's own market maker (the HLP vault: AUM, net delta, gross exposure) and the liquidations it absorbs.
- **Know when the data is wrong.** Every feed is cross-checked and labelled LIVE, PARTIAL, STALE or DRIFT. Confirmed liquidations are never mixed with guesses. Order flow says when a timeframe is still warming up instead of printing a fake signal. See [docs/DATA_INTEGRITY.md](docs/DATA_INTEGRITY.md).
- **Plug it into your AI agent.** `hyperdata mcp` gives Claude, Cursor or any MCP client ten read only tools over the same live data.
- **Build on it.** A local REST and WebSocket API, and a paper trading engine that runs your strategy file on live prices.

## Install

```bash
pipx install hyperdata-terminal         # or: uv tool install hyperdata-terminal
uvx hyperdata-terminal                  # or run once without installing
pip install hyperdata-terminal          # into the current environment
pipx install git+https://github.com/Co-Messi/HyperData-Terminal   # latest main
```

Requires Python 3.12 or newer. Want the MCP server too? `pipx install "hyperdata-terminal[mcp]"`.

## Use

| Command | What you get |
|---|---|
| `hyperdata` | The interactive dashboard (starts on the overview) |
| `hyperdata heatmap --symbol ETH` | Price levels where positions get liquidated |
| `hyperdata whales` | Largest open Hyperliquid positions |
| `hyperdata liq` | Positions closest to liquidation |
| `hyperdata stream` | Liquidations across Hyperliquid, Binance, Bybit and OKX |
| `hyperdata cvd --symbol SOL` | Cumulative volume delta and order flow signals |
| `hyperdata market` | Top Hyperliquid perps and funding extremes |
| `hyperdata api --port 8420` | Headless REST and WebSocket API |
| `hyperdata paper -s ./my_strategy.py` | Paper trade a strategy on live data |
| `hyperdata mcp` | MCP server for AI agents (stdio) |
| `hyperdata verify` | One shot data integrity report, exits 1 on failure |

`hyperdata whales` and the like only choose the first view. Once inside:

| Key | Does |
|---|---|
| `1` to `7`, `tab` | Switch view: All, Whales, Near liq, Heatmap, Flow, Liqs, Market |
| `↑` `↓`, page up/down | Move through a table |
| `enter` | Open the wallet, or the coin's heatmap |
| `/` | Show one coin only |
| `s` | Change the sort order |
| `←` `→` | Previous or next coin (heatmap, order flow) |
| `?` | All keys, and which data checks pass |
| `esc`, `q` | Back, quit |

Add `--no-boot` to skip the start animation. The largest whales show within about 10 seconds of the first start on a fast connection, all of them within two minutes. To know who the whales are it downloads Hyperliquid's leaderboard (about 40 MB) on the first start and then once a day; on a slow line the list fills in as it downloads, and the app says so. It works from 80x24 up; the full overview needs about 156x45.

## Dashboards

| View | What it shows |
|---|---|
| **All** | The most important panels your terminal has room for. At full size also the HLP vault, smart money ranking, Deribit implied volatility, spot basis and long/short ratios. |
| **Whales** | The largest open positions among tracked wallets with entry, liquidation price, distance, PnL and leverage. Enter opens the wallet. |
| **Near liq** | Positions of $10K or more closest to liquidation, with long and short totals within 1%, 2% and 5%. |
| **Heatmap** | USD that gets liquidated at each price level around the current price: longs below, shorts above. Any listed asset. |
| **Flow** | Buy versus sell aggression for 1m to 4h windows, combined from Hyperliquid and Binance trades and always shown per venue. |
| **Liqs** | Confirmed liquidations from OKX, Bybit, Binance and Hyperliquid. `e` adds large Hyperliquid trades, clearly marked. |
| **Market** | Every Hyperliquid perp: price, 24h change, volume, open interest, funding and premium. |

## MCP server for AI agents

```bash
pipx install "hyperdata-terminal[mcp]"
claude mcp add hyperdata -- hyperdata mcp          # Claude Code
```

For Claude Desktop, Cursor and other clients, add it to the MCP config:

```json
{
  "mcpServers": {
    "hyperdata": { "command": "hyperdata", "args": ["mcp"] }
  }
}
```

Then ask things like *"Where are the biggest BTC liquidation clusters right now?"*, *"Which Hyperliquid whales are within 2% of liquidation?"* or *"Is anything showing extreme funding, and does order flow agree?"*

| Tool | Returns |
|---|---|
| `get_market_overview` | Perps ranked by open interest, volume, move or funding |
| `get_asset` | One asset: funding on every venue, long/short ratio, basis, order flow, positions near liquidation |
| `get_liquidation_heatmap` | Liquidation USD per price level, largest clusters |
| `get_positions_near_liquidation` | Tracked positions within N% of liquidation |
| `get_whale_positions` | Largest open positions |
| `get_liquidations` | Confirmed liquidations with coverage notes; estimated ones only on request |
| `get_order_flow` | CVD and imbalance per timeframe, per venue |
| `get_hlp_vault` | HLP AUM, net delta and z score, top positions, absorbed liquidations |
| `get_funding_extremes` | Assets with extreme funding, compared across venues |
| `get_data_health` | The self verification report |

Every result carries a `meta` block with uptime and warmup warnings, so an agent can tell "not loaded yet" from "nothing happened". The server is read only: no keys, no orders, no account access.

## REST API

```bash
hyperdata api --port 8420
curl http://localhost:8420/v1/liquidations/stats?include_estimated=false
curl http://localhost:8420/v1/positions/danger-zone
```

<details>
<summary>All endpoints</summary>

| Endpoint | Description |
|---|---|
| `GET /v1/live` | Minimal liveness probe (always unauthenticated) |
| `GET /v1/health` | Status, per feed freshness and the data integrity report. `status` is `initializing` until the first self check, then `ok`, `warn` or `degraded`, never `ok` for a terminal that is not. |
| `GET /v1/market` | All assets: prices, OI, funding |
| `GET /v1/market/{symbol}` | Single asset detail |
| `GET /v1/liquidations` | Recent liquidation events (each with `confirmed`) |
| `GET /v1/liquidations/stats` | Aggregates; `?include_estimated=false` for confirmed only |
| `GET /v1/orderflow/{symbol}` | CVD per timeframe with window `coverage`, per venue CVD |
| `GET /v1/funding-rates` | Funding across exchanges |
| `GET /v1/funding-rates/{symbol}` | Single asset funding |
| `GET /v1/long-short-ratio` | Long/short account ratio |
| `GET /v1/basis` | Perp versus spot basis |
| `GET /v1/deribit/iv` | DVOL implied volatility |
| `GET /v1/orderbook/{symbol}` | Orderbook snapshot |
| `GET /v1/whales` | Top whale positions |
| `GET /v1/positions/danger-zone` | Positions closest to liquidation |
| `GET /v1/public/metrics` | Server metrics and component health |
| `WS /v1/ws` | Event stream: liquidations, trades, signals |

</details>

> **Local only by default.** The API binds to `127.0.0.1` and serves wallet level positions and order flow. A non loopback bind (`HYPERDATA_API_HOST=0.0.0.0`) is refused unless you set `HYPERDATA_API_KEY` (then every non health route needs `Authorization: Bearer <key>` or `X-API-Key`) or explicitly accept the risk with `HYPERDATA_UNSAFE_PUBLIC_API=1`. Browsers get no cross origin access unless you list the origin in `HYPERDATA_CORS_ORIGINS`, and on loopback the `Host` header must be loopback too (DNS rebinding guard).

## Paper trading

A strategy is one class with one method, in a file anywhere on disk:

```python
# my_strategy.py
from hyperdata_terminal.strategies import Signal, Strategy

class CvdBreakout(Strategy):
    name = "cvd_breakout"

    def evaluate(self, hub) -> Signal | None:
        snap = hub.orderflow.get_snapshot("BTC", "5m")
        if snap.warming_up:          # window not filled yet
            return None
        if snap.cvd > 100_000:
            return Signal("BTC", "BUY", size_usd=100, reason="buyers in control")
        if snap.cvd < -100_000:
            return Signal("BTC", "SELL", size_usd=100, reason="sellers in control")
        return None
```

```bash
hyperdata paper -s ./my_strategy.py -s funding_rate_arb --interval 30
```

Helper modules next to your strategy file can be imported, at the top of the file. Trades print as they happen and are logged to SQLite; `Ctrl+C` prints the portfolio. Built in strategies: `cvd_momentum`, `funding_rate_arb`, `liquidation_cascade`, `whale_follow`, and `llm_agent`, which asks any OpenAI compatible model (OpenAI, Ollama, LM Studio, Groq, Together) for a decision. The full list of what `hub` exposes is in [`strategies/base.py`](hyperdata_terminal/strategies/base.py).

## Data sources

| Source | Data | Connection |
|---|---|---|
| **Hyperliquid** | Trades, positions, funding, OI, HLP vault, absorbed liquidations | WebSocket + REST |
| **Binance** | Futures trades for CVD, liquidations (throttled at source), orderbook, spot, long/short | WebSocket + REST |
| **Bybit** | Liquidations, long/short fallback | WebSocket + REST |
| **OKX** | Liquidations, spot and long/short fallback, price cross check | WebSocket + REST |
| **Coinbase** | Spot fallback for basis | REST |
| **Deribit** | DVOL implied volatility | REST |

Coverage is honest, not a census. Positions come from about 400 leaderboard wallets plus up to 2,000 seen trading, so totals are a lower bound, and a position Hyperliquid gives no liquidation price is never given a made up one. Hyperliquid has no public liquidation feed, so its confirmed liquidations are the ones an HLP vault took the other side of (a few an hour, counted once per liquidation even when two vaults filled it); trades of $10K or more are shown separately as estimated large prints and never counted as liquidations. Binance futures is blocked in some regions (the US among them): there the Binance CVD leg reads `silent` and spot, long/short and the price cross check fall back to Coinbase, Bybit or OKX, each value naming its source. Details: [docs/DATA_INTEGRITY.md](docs/DATA_INTEGRITY.md).

## Configuration

Everything works without configuration. Optional settings go in a `.env` in the directory you run from ([`.env.example`](.env.example)):

| Variable | Used for |
|---|---|
| `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` | The `llm_agent` strategy |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `DISCORD_WEBHOOK_URL` | Alert notifications |
| `HYPERDATA_API_HOST`, `HYPERDATA_API_KEY`, `HYPERDATA_CORS_ORIGINS` | API exposure (see the security note above) |
| `HYPERDATA_DATA_DIR` | Where SQLite stores and logs live. Default: the per user data directory (`~/Library/Application Support/hyperdata`, `~/.local/share/hyperdata`, `%LOCALAPPDATA%\hyperdata`), or `./data` in an existing source checkout |

## How it works

```
Hyperliquid  Binance  Bybit  OKX  Coinbase  Deribit      (public WebSocket + REST)
        \       |       |     |      |       /
         HyperDataHub: 15 async components, one event loop, SQLite writer thread
        /        |            |             \
  dashboards   REST + WS    MCP server    paper trading
   (Rich)       (/v1/*)     (stdio)       (your strategies)
```

The hub owns every data component and its lifecycle; dashboards, API, MCP server and strategies all read the same in memory state.

## Development

```bash
git clone https://github.com/Co-Messi/HyperData-Terminal.git
cd HyperData-Terminal
pip install -e ".[mcp]" pytest pytest-asyncio ruff
python -m pytest tests -q          # live exchange tests need --live
ruff check hyperdata_terminal tests
```

The demo GIF is reproducible: `vhs assets/demo.tape`.

## Contributing

Issues and pull requests are welcome. Good places to start: a new exchange adapter (Bitget, Gate, Hyperliquid spot), a new dashboard over data the hub already has, or a new MCP tool. Please run the tests and `ruff` before opening a PR.

## License

Apache License 2.0, see [LICENSE](LICENSE). Market data belongs to the exchanges that publish it; this project only reads public endpoints. Nothing here is financial advice.
