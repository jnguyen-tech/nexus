"""
Charts for Striker Eureka: price charts with EMAs, and comparison charts.

How a chart gets from here into the chat
----------------------------------------
1. John asks "show me a chart of gold with the 50 and 200 EMA".
2. Striker's model calls the get_chart tool (like any other tool).
3. get_chart downloads candles from Yahoo Finance (free, no key), works out
   the EMAs and a few numbers (change over the period, high, low, RSI).
4. It returns two things:
     - a short summary for the model to talk about (numbers, no arrays), and
     - "_chart": every candle and EMA point, for the app to draw.
   The hub (gipsy_hub.py) takes "_chart" out before the model sees the
   result, because hundreds of numbers would only fill up the model's
   memory, and sends it to the app as a {"type": "chart"} stream event.
5. The app draws the chart itself (market_chart.dart). That keeps it sharp
   on every screen, needs no picture files on the PC, and lets you hover
   over a candle to read its numbers.
6. Every chart also gets an "Open in TradingView" link with the same symbol
   and timeframe, for drawing tools and the full TradingView experience.

Tools here (no API keys):
  get_chart       candles or a line for one symbol over a range, with EMAs,
                  volume and RSI
  compare_chart   several symbols on one chart as % change from the start,
                  plus how closely they move together (correlation). Good
                  for intermarket questions: gold vs the dollar, bonds vs
                  stocks, bitcoin vs the Nasdaq.

All of this is read-only market data. Nothing here can trade.
"""

from __future__ import annotations

import itertools
import math
import time
import urllib.parse
from datetime import datetime, timezone
from typing import Any

import tools as _tools
from tools import YIELD_SYMBOLS, _fmt, ema

# ------------------------------------------------------------- ranges -------

# What John says -> (range shown, bar size, range downloaded).
# We download MORE than we show, so long EMAs (the 200) are already "warmed
# up" on the first bar you see. An EMA needs about `period` bars before it
# means anything.
RANGES: dict[str, tuple[str, str, str]] = {
    "1d": ("1d", "5m", "5d"),
    "5d": ("5d", "30m", "1mo"),
    "1mo": ("1mo", "1d", "2y"),
    "3mo": ("3mo", "1d", "2y"),
    "6mo": ("6mo", "1d", "2y"),
    "ytd": ("ytd", "1d", "2y"),
    "1y": ("1y", "1d", "2y"),
    "2y": ("2y", "1wk", "10y"),
    "5y": ("5y", "1wk", "10y"),
    "10y": ("10y", "1mo", "max"),
    "max": ("max", "1mo", "max"),
}

RANGE_WORDS: dict[str, str] = {
    "today": "1d", "day": "1d", "1 day": "1d", "intraday": "1d",
    "week": "5d", "1 week": "5d", "5 days": "5d", "this week": "5d",
    "month": "1mo", "1 month": "1mo",
    "3 months": "3mo", "quarter": "3mo",
    "6 months": "6mo", "half year": "6mo",
    "year to date": "ytd",
    "year": "1y", "1 year": "1y", "12 months": "1y",
    "2 years": "2y", "5 years": "5y", "10 years": "10y",
    "all": "max", "all time": "max",
}

RANGE_SECONDS = {"1d": 86400, "5d": 5 * 86400, "1mo": 31 * 86400, "3mo": 92 * 86400, "6mo": 183 * 86400,
                 "1y": 366 * 86400, "2y": 731 * 86400, "5y": 1827 * 86400, "10y": 3653 * 86400}

# Colours the app uses for EMA lines, fastest first (orange = Nexus accent).
EMA_COLORS = ["#FA992C", "#4FC3F7", "#BA68C8", "#81C784", "#F06292"]
COMPARE_COLORS = ["#FA992C", "#4FC3F7", "#81C784", "#BA68C8", "#F06292"]


def pick_range(rng: str | None) -> str:
    key = (rng or "6mo").strip().lower()
    key = RANGE_WORDS.get(key, key).replace(" ", "")
    return key if key in RANGES else "6mo"


# --------------------------------------------------------- TradingView ------

# Yahoo symbol -> TradingView symbol. Stocks and ETFs are the same on both
# (TradingView finds the exchange itself); futures, indexes, yields and
# crypto are spelled differently.
TV_SYMBOLS: dict[str, str] = {
    "GC=F": "COMEX:GC1!", "SI=F": "COMEX:SI1!", "HG=F": "COMEX:HG1!",
    "CL=F": "NYMEX:CL1!", "NG=F": "NYMEX:NG1!",
    "^GSPC": "SP:SPX", "^IXIC": "NASDAQ:IXIC", "^NDX": "NASDAQ:NDX", "^DJI": "DJ:DJI",
    "^RUT": "TVC:RUT", "^VIX": "TVC:VIX", "DX-Y.NYB": "TVC:DXY",
    "^TNX": "TVC:US10Y", "^FVX": "TVC:US05Y", "^TYX": "TVC:US30Y", "^IRX": "TVC:US03MY",
}
TV_INTERVALS = {"5m": "5", "30m": "30", "1d": "D", "1wk": "W", "1mo": "M"}


def tradingview_symbol(sym: str) -> str:
    if sym in TV_SYMBOLS:
        return TV_SYMBOLS[sym]
    if sym.endswith("-USD"):  # BTC-USD -> COINBASE:BTCUSD
        return f"COINBASE:{sym[:-4]}USD"
    if sym.endswith("=X"):  # EURUSD=X -> FX:EURUSD, JPY=X -> FX:USDJPY
        pair = sym[:-2]
        return f"FX:{pair if len(pair) == 6 else 'USD' + pair}"
    return sym.replace("-", ".")  # BRK-B -> BRK.B


def tradingview_url(sym: str, interval: str = "1d") -> str:
    q = {"symbol": tradingview_symbol(sym), "interval": TV_INTERVALS.get(interval, "D")}
    return "https://www.tradingview.com/chart/?" + urllib.parse.urlencode(q)


# --------------------------------------------------------------- maths ------


def ohlcv(chart: dict[str, Any]) -> list[tuple[int, float, float, float, float, float]]:
    """Yahoo's chart JSON -> [(time, open, high, low, close, volume)], skipping empty bars."""
    ts = chart.get("timestamp") or []
    q = ((chart.get("indicators") or {}).get("quote") or [{}])[0]
    cols = [q.get(k) or [] for k in ("open", "high", "low", "close", "volume")]
    out = []
    for i, t in enumerate(ts):
        row = [c[i] if i < len(c) else None for c in cols]
        if row[3] is None:
            continue
        c = float(row[3])
        o = float(row[0]) if row[0] is not None else c
        h = float(row[1]) if row[1] is not None else max(o, c)
        lo = float(row[2]) if row[2] is not None else min(o, c)
        out.append((int(t), o, h, lo, c, float(row[4] or 0)))
    return out


def rsi(closes: list[float], period: int = 14) -> float | None:
    """Relative Strength Index (Wilder's smoothing), 0-100.

    Compares the size of recent up days with recent down days. Above 70 is
    often called "overbought" and below 30 "oversold": a description of how
    stretched the move is, not a signal that it must turn.
    """
    if len(closes) <= period:
        return None
    gains = [max(closes[i] - closes[i - 1], 0) for i in range(1, len(closes))]
    losses = [max(closes[i - 1] - closes[i], 0) for i in range(1, len(closes))]
    avg_g = sum(gains[:period]) / period
    avg_l = sum(losses[:period]) / period
    for g, lo in zip(gains[period:], losses[period:]):
        avg_g = (avg_g * (period - 1) + g) / period
        avg_l = (avg_l * (period - 1) + lo) / period
    if avg_l == 0:
        return 100.0
    return 100 - 100 / (1 + avg_g / avg_l)


def correlation(a: list[float], b: list[float]) -> float | None:
    """Pearson correlation of daily % changes: +1 move together, -1 opposite, 0 unrelated."""
    ra = [a[i] / a[i - 1] - 1 for i in range(1, len(a)) if a[i - 1]]
    rb = [b[i] / b[i - 1] - 1 for i in range(1, len(b)) if b[i - 1]]
    n = min(len(ra), len(rb))
    if n < 10:
        return None
    ra, rb = ra[-n:], rb[-n:]
    ma, mb = sum(ra) / n, sum(rb) / n
    cov = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    va = math.sqrt(sum((x - ma) ** 2 for x in ra))
    vb = math.sqrt(sum((y - mb) ** 2 for y in rb))
    if not va or not vb:
        return None
    return cov / (va * vb)


def _first_shown(times: list[int], rng: str) -> int:
    """Index of the first bar inside the range John asked for."""
    if not times:
        return 0
    last = times[-1]
    if rng == "1d":  # just the last trading day
        day = datetime.fromtimestamp(last, timezone.utc).date()
        for i, t in enumerate(times):
            if datetime.fromtimestamp(t, timezone.utc).date() == day:
                return i
        return 0
    if rng == "max":
        return 0
    if rng == "ytd":
        start = datetime(datetime.fromtimestamp(last, timezone.utc).year, 1, 1, tzinfo=timezone.utc).timestamp()
    else:
        start = last - RANGE_SECONDS[rng]
    for i, t in enumerate(times):
        if t >= start:
            return i
    return 0


def _round(v: float | None) -> float | None:
    if v is None:
        return None
    return float(f"{v:.6g}")


def _pct(a: float, b: float) -> str:
    return f"{(b - a) / a * 100:+.2f}%" if a else ""


# --------------------------------------------------------------- tools ------


async def get_chart(symbol: str, range: str = "6mo", emas: list[int] | None = None, style: str = "candles") -> dict[str, Any]:  # noqa: A002
    rng = pick_range(range)
    _, interval, download = RANGES[rng]
    periods = sorted({int(p) for p in (emas if emas is not None else [20, 50, 200]) if 2 <= int(p) <= 400})[:5]

    # Finds the symbol too: "AMKOR" or "Oracle" become AMKR / ORCL via Yahoo's search.
    sym, raw, looked_up = await _tools.market_data(symbol, download, interval)
    bars = ohlcv(raw)
    if not bars:
        raise LookupError(f"No chart data for {sym}")
    meta = raw.get("meta") or {}
    times = [b[0] for b in bars]
    closes = [b[4] for b in bars]
    start = _first_shown(times, rng)
    shown = bars[start:]

    # EMAs are worked out on ALL the bars we downloaded, then cut to what is
    # shown, so the line is already settled at the left edge of the chart.
    lines = []
    ema_now: dict[str, Any] = {}
    trend_input: dict[int, tuple[float, bool]] = {}
    last_close = closes[-1]
    for i, p in enumerate(periods):
        series = ema(closes, p)
        if not series:
            ema_now[f"EMA{p}"] = "not enough history for this timeframe"
            continue
        full: list[float | None] = [None] * (len(closes) - len(series)) + series
        lines.append({"label": f"EMA{p}", "color": EMA_COLORS[i % len(EMA_COLORS)], "values": [_round(v) for v in full[start:]]})
        ema_now[f"EMA{p}"] = {"value": _fmt(sym, series[-1]), "price_is": _tools.ema_distance(last_close, series[-1])}
        trend_input[p] = (series[-1], len(series) > 5 and series[-1] > series[-6])

    first_close = shown[0][4]
    high = max(b[2] for b in shown)
    low = min(b[3] for b in shown)
    r = rsi(closes)
    name = meta.get("longName") or meta.get("shortName") or sym
    is_yield = sym in YIELD_SYMBOLS
    change = (f"{last_close - first_close:+.2f} pts" if is_yield else _pct(first_close, last_close))
    stats = {
        "last": _fmt(sym, last_close),
        "change": change,
        "high": _fmt(sym, high),
        "low": _fmt(sym, low),
        "rsi14": round(r, 1) if r is not None else None,
    }
    tv = tradingview_url(sym, interval)
    style = "line" if (style or "").lower().startswith("line") else "candles"

    chart = {
        "kind": "price",
        "symbol": sym,
        "name": name,
        "range": rng,
        "interval": interval,
        "style": style,
        "yield": is_yield,
        "t": [b[0] for b in shown],
        "o": [_round(b[1]) for b in shown],
        "h": [_round(b[2]) for b in shown],
        "l": [_round(b[3]) for b in shown],
        "c": [_round(b[4]) for b in shown],
        "v": [round(b[5]) for b in shown],
        "lines": lines,
        "stats": stats,
        "tradingview": tv,
        "made": int(time.time()),
    }
    out: dict[str, Any] = {
        "shown_in_chat": f"A {style} chart of {name} ({sym}) over {rng} ({interval} bars) is now on John's screen.",
        "symbol": sym,
        "name": name,
        "from": datetime.fromtimestamp(shown[0][0], timezone.utc).strftime("%Y-%m-%d"),
        "to": datetime.fromtimestamp(shown[-1][0], timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "change_over_range": change,
        "range_high": stats["high"],
        "range_low": stats["low"],
        "last": stats["last"],
        "rsi14": _tools.rsi_reading(stats["rsi14"]),
        "emas": ema_now,
        "trend": _tools.trend_reading(last_close, trend_input) if trend_input else "no EMAs asked for",
        "tradingview_link": tv,
        "note": "There is an 'Open in TradingView' button under the chart. Quotes can be delayed. Education only.",
        "_chart": chart,
    }
    if looked_up:
        out["looked_up"] = looked_up
    return out


async def compare_chart(symbols: list[str] | str, range: str = "1y") -> dict[str, Any]:  # noqa: A002
    if isinstance(symbols, str):
        symbols = [s for s in symbols.replace(" vs ", ",").replace(" and ", ",").split(",")]
    asked = [str(s).strip() for s in symbols if str(s).strip()][:5]
    if len(asked) < 2:
        raise LookupError("Give at least two symbols to compare, e.g. gold and the dollar index.")
    rng = pick_range(range)
    if rng in ("1d", "5d"):
        rng = "1mo"  # % comparisons need daily bars
    # No EMAs here, so we download exactly the range shown.
    interval = "1d" if rng in ("1mo", "3mo", "6mo", "ytd", "1y", "2y") else ("1wk" if rng == "5y" else "1mo")

    def bucket(t: int) -> int:
        """Line bars up by calendar day / week / month. Crypto trades at
        weekends and starts its day at midnight, stocks don't, so raw
        timestamps never match exactly."""
        d = datetime.fromtimestamp(t, timezone.utc).date()
        if interval == "1d":
            return d.toordinal()
        if interval == "1wk":
            y, w, _ = d.isocalendar()
            return y * 100 + w
        return d.year * 100 + d.month

    data: dict[str, dict[int, float]] = {}
    stamp: dict[int, int] = {}
    names: dict[str, str] = {}
    problems: list[str] = []
    looked_up: list[str] = []
    for name in asked:
        try:
            # Also finds the ticker for a company name ("Amkor" -> AMKR).
            s, raw, note = await _tools.market_data(name, rng, interval)
            if s in data:
                continue
            if note:
                looked_up.append(note)
            bars = ohlcv(raw)
            if not bars:
                raise LookupError("no data")
            data[s] = {}
            for b in bars:
                k = bucket(b[0])
                data[s][k] = b[4]
                stamp.setdefault(k, b[0])
            meta = raw.get("meta") or {}
            names[s] = meta.get("shortName") or meta.get("longName") or s
        except Exception as e:
            problems.append(f"{name}: {e}")
    if len(data) < 2:
        raise LookupError("Couldn't get enough data to compare. " + "; ".join(problems))

    days = sorted(set.intersection(*(set(d) for d in data.values())))
    if len(days) < 2:
        raise LookupError("Those markets don't share enough trading days in that range.")

    series = []
    summary: dict[str, Any] = {}
    for i, s in enumerate(data):
        vals = [data[s][d] for d in days]
        base = vals[0]
        series.append({
            "label": s,
            "name": names[s],
            "color": COMPARE_COLORS[i % len(COMPARE_COLORS)],
            "values": [_round((v / base - 1) * 100) for v in vals],
            "tradingview": tradingview_url(s, interval),
        })
        summary[s] = {"name": names[s], "change_over_range": _pct(base, vals[-1]), "last": _fmt(s, vals[-1])}

    keys = list(data)
    corr: dict[str, float] = {}
    for a, b in itertools.combinations(keys, 2):
        c = correlation([data[a][d] for d in days], [data[b][d] for d in days])
        if c is not None:
            corr[f"{a} vs {b}"] = round(c, 2)

    chart = {
        "kind": "compare",
        "range": rng,
        "interval": interval,
        "t": [stamp[d] for d in days],
        "series": series,
        "correlation": corr,
        "made": int(time.time()),
    }
    out: dict[str, Any] = {
        "shown_in_chat": f"A comparison chart (% change since the start) of {', '.join(keys)} over {rng} is now on John's screen.",
        "from": datetime.fromtimestamp(stamp[days[0]], timezone.utc).strftime("%Y-%m-%d"),
        "to": datetime.fromtimestamp(stamp[days[-1]], timezone.utc).strftime("%Y-%m-%d"),
        "performance": summary,
        "correlation_of_daily_moves": corr,
        "how_to_read_correlation": "+1 = always move the same way, -1 = always opposite, near 0 = unrelated. It describes the past, it doesn't predict.",
        "_chart": chart,
    }
    if problems:
        out["problems"] = problems
    if looked_up:
        out["looked_up"] = looked_up
    return out


# ------------------------------------------------------- tool registry ------

TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_chart",
            "description": (
                "Show John a price chart in the chat (candles or a line) for a stock, ETF, index, gold, silver, "
                "oil, crypto, the dollar or a bond yield, with EMA lines, volume and RSI, plus an 'Open in "
                "TradingView' button. Use whenever he says chart, show me, graph, plot, or asks what something "
                "looks like. The chart appears by itself: talk about what it shows in a few sentences."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "description": "Ticker (AAPL, SPY, BTC-USD) or a name: gold, silver, bitcoin, s&p 500, 10 year yield, dollar index"},
                    "range": {"type": "string", "description": "1d, 5d, 1mo, 3mo, 6mo (default), ytd, 1y, 2y, 5y, 10y or max"},
                    "emas": {"type": "array", "items": {"type": "integer"}, "description": "EMA periods, default [20, 50, 200]; [] for none"},
                    "style": {"type": "string", "description": "candles (default) or line"},
                },
                "required": ["symbol"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "compare_chart",
            "description": (
                "Show John one chart comparing 2 to 5 markets as % change from the start of the range, with "
                "how closely they move together (correlation). Use for 'compare', 'vs', and intermarket "
                "questions like gold vs the dollar, bonds vs stocks, bitcoin vs the nasdaq, silver vs gold."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "symbols": {"type": "array", "items": {"type": "string"}, "description": "e.g. ['gold', 'dollar index']"},
                    "range": {"type": "string", "description": "1mo, 3mo, 6mo, ytd, 1y (default), 2y, 5y, 10y or max"},
                },
                "required": ["symbols"],
            },
        },
    },
]

FUNCTIONS = {"get_chart": get_chart, "compare_chart": compare_chart}


def describe(name: str, args: dict[str, Any]) -> str:
    if name == "get_chart":
        return f"Drawing a chart of {args.get('symbol', '')}".strip()
    syms = args.get("symbols") or []
    if isinstance(syms, list):
        syms = " vs ".join(str(s) for s in syms)
    return f"Comparing {syms}".strip()
