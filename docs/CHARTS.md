# Striker's charts: market data and charts in the chat

Ask Striker Eureka for a chart and it shows up right there in the chat,
drawn by the app, with an **Open in TradingView** button underneath.

![A gold chart with EMAs](images/charts/gold.png)

| Say or type | What you get |
|---|---|
| "Show me a chart of gold" | 6 months of daily candles, the 20 / 50 / 200 EMAs, volume, RSI |
| "Chart NVDA for the past year with the 9 and 21 EMA" | your own EMA periods |
| "Show me bitcoin today" | 5-minute candles for the last trading day |
| "Chart the 10 year yield over 5 years as a line" | weekly line chart |
| "Compare gold vs the dollar this year" | both as % change on one chart, plus how closely they move together |
| "Compare SPY, TLT and gold since January" | up to 5 markets |

Move the mouse over the chart (or drag a finger on the phone) to read the
open, high, low and close of any candle. Every chart is saved with the chat,
so it's still there when you reopen the chat later.

![Comparing gold and the dollar](images/charts/compare.png)

## How it works, step by step

### 1. The data: Yahoo Finance's free chart feed

`get_price` and `get_emas` already used Yahoo's chart feed
(`query1.finance.yahoo.com/v8/finance/chart/...`). It has candles for
stocks, ETFs, indexes, futures (gold `GC=F`, silver `SI=F`, oil), currencies,
crypto and Treasury yields, with no account or API key.

*Why not TradingView's data?* TradingView doesn't offer a data feed that
programs on your PC are allowed to read. Its charts are for people. So
Nexus gets the numbers from a free feed and gives you a one-click link to
the same chart on TradingView.

*Why not Robinhood?* Its connector only works inside Claude on claude.ai,
not for programs on your PC (see `markets.py`). Quotes can be about 15
minutes late either way.

### 2. Two new tools for Striker (`gipsy_hub/charts.py`)

A tool is a Python function the model is allowed to ask for (see
`tools.py`). Striker now has two more:

* **`get_chart(symbol, range, emas, style)`**: downloads the candles,
  works out the EMAs and the RSI, and returns them.
* **`compare_chart(symbols, range)`**: downloads 2 to 5 markets, lines them
  up by date, turns each into "% change since the start", and measures the
  **correlation** of their daily moves (+1 = always move together, -1 =
  always opposite, 0 = unrelated).

Plain names work because both tools reuse the alias list in `tools.py`:
"gold", "bitcoin", "dollar index", "10 year yield", "s&p 500".

### 3. Downloading more than we show

An EMA needs a lot of past bars before it settles. The 200 EMA on day one
of a 6-month chart would be nonsense if we only had 6 months of data. So
`get_chart` downloads 2 years of daily candles, works the EMAs out on all of
them, then cuts the chart down to the 6 months you asked for. The `RANGES`
table at the top of `charts.py` says what's shown, the bar size, and what's
downloaded for each range.

### 4. Splitting the result: numbers for the app, a summary for the model

A 6-month chart is about 125 candles × 5 numbers plus 3 EMA lines: well
over a thousand numbers. The model doesn't need them, they'd fill up its
memory (the context window) and slow it down. So the tool returns:

* a short summary for the model: change over the range, high, low, RSI,
  whether price is above or below each EMA, and the TradingView link;
* a `_chart` part with every number.

The hub (`answer()` in `gipsy_hub.py`) takes `_chart` out before the result
goes back to the model and sends it straight to the app as a new stream
event: `{"type": "chart", "chart": {...}}`. Striker then talks about the
summary ("gold is up 30% and above all three EMAs, RSI 54...") while the
chart is already on screen.

### 5. Drawing it in the app (`gipsy_app/lib/market_chart.dart`)

The app draws the chart itself with a `CustomPainter`, Flutter's blank
canvas for drawing lines and rectangles. In order: work out the lowest and
highest price so everything fits, grid lines with round numbers on the
right, dates along the bottom, volume bars, then the candles (thin wick
from high to low, thick body from open to close, green when it closed
higher, red when lower), the EMA lines, and an orange tag with the last
price, like TradingView's.

*Why draw it instead of making a picture on the PC?* It stays sharp on
every screen, there are no image files to clean up on the PC, and you can
hover over candles. It also needs no new packages in the app or the hub.

### 6. The TradingView button

Yahoo and TradingView spell some symbols differently, so `charts.py` turns
one into the other: `GC=F` becomes `COMEX:GC1!` (gold futures), `^TNX`
becomes `TVC:US10Y`, `BTC-USD` becomes `COINBASE:BTCUSD`, `DX-Y.NYB` becomes
`TVC:DXY`. Stocks and ETFs are the same on both. The link also sets the
timeframe (`interval=D` for daily candles, `5` for 5-minute), so TradingView
opens on the same view. If you're signed in to TradingView, your own
indicators and drawings are there too.

### 7. RSI, briefly

The Relative Strength Index compares the size of recent up days with
recent down days, on a 0 to 100 scale. Above 70 is often called
"overbought", below 30 "oversold". It tells you how stretched a move is,
not that it has to turn. Striker uses Wilder's 14-day version, the same one
TradingView shows by default.

## Try it without the model

Open this on the PC while the hub runs. It returns the raw chart data:

`http://127.0.0.1:8765/api/chart?symbol=gold&range=1y&emas=50,200`

## Updating your PC

1. In `D:\Nexus\nexus` run `git pull`. No new Python packages are needed.
2. Restart the hub (`stop_hub.bat`, then `start_hub.bat`).
3. Get the new Windows app from the next build (Actions > build-apps >
   `nexus-windows`) and unzip it into `D:\Nexus\app`. The web app on your
   iPhone updates when you run `install_web_app.bat` again.

An older app still works with the new hub: it just ignores the chart event
and you get Striker's spoken answer as before.

## Limits

* Education only. Striker describes the chart; it never tells you to buy or
  sell, and nothing here can place a trade.
* Yahoo's feed is unofficial and can change or rate-limit. If it fails,
  Striker says it couldn't reach the data source.
* Comparisons use daily bars (weekly for 5 years, monthly beyond), lined up
  by date, so crypto's weekend days drop out when compared with stocks.
