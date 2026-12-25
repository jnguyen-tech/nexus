"""
Deeper stock analysis for Striker Eureka: the stock_report tool.

John asked for "deeper analysis on stocks". A price alone can't tell you
much, so stock_report gathers, for each stock:

  - what the company is: name, sector, industry, a one-line description
  - price, 52-week range and the change over one year
  - how bumpy the ride is: volatility (how much it swings in a year), the
    worst fall from a high in the last year (max drawdown), beta
  - valuation: P/E (price / yearly profit per share), forward P/E, PEG,
    price to sales and to book, market cap
  - the business: revenue and profit growth, margins, free cash flow,
    cash vs debt
  - dividends: yield and how much of profit is paid out
  - what analysts think: average target price, high/low, rating, how many
  - the next earnings date
  - trend: where price sits against the 20/50/200-day EMAs and the RSI
    (worked out in tools.py, in words)
  - the latest headlines

Then it adds "in_words" readings worked out here in code, using rough rules
of thumb, because small local models misread raw numbers.

Where the numbers come from
---------------------------
Yahoo Finance, the same free source as prices and charts. Price history is
the chart API (tools.py). Company numbers are Yahoo's "quoteSummary" API,
which wants a cookie and a "crumb" (a token): we get both the way a browser
does (visit fc.yahoo.com for the cookie, then ask for the crumb) and reuse
them for hours. If Yahoo ever changes that, the report still comes back
with price, trend, risk and news, and says the company numbers were
unavailable, so Striker never has to make them up.

Education only. Nothing here can trade.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from typing import Any

import httpx

import tools as _tools

log = logging.getLogger("gipsy")

QS_URL = "https://query2.finance.yahoo.com/v10/finance/quoteSummary/{sym}"
CRUMB_URL = "https://query1.finance.yahoo.com/v1/test/getcrumb"
MODULES = "price,summaryDetail,defaultKeyStatistics,financialData,calendarEvents,assetProfile"

_session: dict[str, Any] = {"cookies": None, "crumb": "", "at": 0.0}
_lock = asyncio.Lock()


async def _crumb(client: httpx.AsyncClient, fresh: bool = False) -> str:
    """Cookie + crumb, like a browser visiting Yahoo. Kept for 6 hours."""
    async with _lock:
        if not fresh and _session["crumb"] and time.time() - _session["at"] < 6 * 3600:
            client.cookies.update(_session["cookies"])
            return _session["crumb"]
        try:
            await client.get("https://fc.yahoo.com", follow_redirects=True)  # sets the cookie; a 404 is normal
        except httpx.HTTPError:
            pass
        r = await client.get(CRUMB_URL)
        r.raise_for_status()
        crumb = r.text.strip()
        if not crumb or "<" in crumb or " " in crumb:
            raise LookupError("Yahoo didn't hand out a crumb")
        _session.update(cookies=httpx.Cookies(client.cookies), crumb=crumb, at=time.time())
        return crumb


async def quote_summary(sym: str) -> dict[str, Any]:
    """Yahoo's company numbers for one symbol, as {module: {...}}."""

    async def fetch() -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=_tools.TIMEOUT, headers=_tools.UA) as c:
            for attempt in range(2):
                crumb = await _crumb(c, fresh=attempt > 0)
                r = await c.get(QS_URL.format(sym=sym), params={"modules": MODULES, "crumb": crumb})
                if r.status_code in (401, 403) and attempt == 0:
                    continue  # stale crumb: get a new one once
                if r.status_code == 404:
                    raise LookupError(f"Yahoo has no company data for {sym}")
                r.raise_for_status()
                res = (r.json().get("quoteSummary") or {}).get("result") or []
                if not res:
                    raise LookupError(f"Yahoo has no company data for {sym}")
                return res[0]
        raise LookupError("Yahoo refused the request")

    return await _tools.cached(f"qs:{sym}", 3600, fetch)


# ------------------------------------------------------------- helpers ------


def raw(d: dict[str, Any] | None, key: str) -> float | None:
    """Yahoo wraps numbers as {"raw": 12.3, "fmt": "12.30"}."""
    v = (d or {}).get(key)
    if isinstance(v, dict):
        v = v.get("raw")
    if isinstance(v, (int, float)) and not (isinstance(v, float) and math.isnan(v)):
        return float(v)
    return None


def money(v: float | None) -> str | None:
    if v is None:
        return None
    a = abs(v)
    sign = "-" if v < 0 else ""
    for size, unit in ((1e12, "T"), (1e9, "B"), (1e6, "M")):
        if a >= size:
            return f"{sign}${a / size:.2f}{unit}"
    return f"{sign}${a:,.2f}"


def pct(v: float | None) -> str | None:
    return None if v is None else f"{v * 100:+.1f}%"


def ratio(v: float | None) -> str | None:
    return None if v is None else f"{v:.1f}"


def pe_words(pe: float | None, forward: float | None) -> str:
    """Rough rule of thumb. The S&P 500 has usually traded around 15-25x profits."""
    if pe is None and forward is None:
        return "no P/E: the company may be losing money, or Yahoo has no figure"
    v = pe if pe is not None else forward
    which = "P/E" if pe is not None else "forward P/E"
    if v < 0:
        return f"{which} is negative: it lost money over the last year"
    band = ("cheap-looking (under 15)" if v < 15 else "about average (15-25)" if v < 25
            else "expensive-looking (25-40)" if v < 40 else "very expensive-looking (over 40)")
    out = f"{which} {v:.1f} is {band} next to the usual market range of about 15-25"
    if pe is not None and forward is not None and forward > 0:
        out += "; analysts expect profits to " + ("grow" if forward < pe else "shrink") + " next year (forward P/E " + f"{forward:.1f})"
    return out + ". High P/E means investors expect growth; it is not good or bad by itself."


def volatility_words(vol: float | None) -> str:
    if vol is None:
        return "not enough history"
    band = ("calm (under 20% a year)" if vol < 20 else "moderate (20-35%)" if vol < 35
            else "bumpy (35-60%)" if vol < 60 else "very bumpy (over 60%)")
    return f"swings about {vol:.0f}% a year: {band}. The S&P 500 is usually around 15-20%."


def risk_stats(closes: list[float]) -> dict[str, Any]:
    """Volatility (yearly, from daily moves) and the worst fall from a high."""
    out: dict[str, Any] = {}
    if len(closes) < 30:
        return out
    moves = [math.log(b / a) for a, b in zip(closes, closes[1:]) if a > 0 and b > 0]
    mean = sum(moves) / len(moves)
    sd = math.sqrt(sum((m - mean) ** 2 for m in moves) / (len(moves) - 1))
    out["volatility_pct"] = round(sd * math.sqrt(252) * 100, 1)
    peak, worst = closes[0], 0.0
    for c in closes:
        peak = max(peak, c)
        worst = min(worst, c / peak - 1)
    out["max_drawdown_1y"] = f"{worst * 100:.1f}%"
    out["change_1y"] = f"{(closes[-1] / closes[0] - 1) * 100:+.1f}%"
    return out


# -------------------------------------------------------------- report ------


async def _report(name: str, compact: bool) -> dict[str, Any]:
    sym, chart, looked_up = await _tools.market_data(name, "1y", "1d")
    meta = chart.get("meta") or {}
    _, closes = _tools._closes(chart)
    if not closes:
        raise LookupError(f"No price history for {sym}")
    price = float(meta.get("regularMarketPrice") or closes[-1])
    out: dict[str, Any] = {"symbol": sym, "name": meta.get("longName") or meta.get("shortName") or sym}
    if looked_up:
        out["looked_up"] = looked_up
    out["price"] = _tools._fmt(sym, price)
    lo, hi = min(closes), max(closes)
    out["range_1y"] = f"{_tools._fmt(sym, lo)} to {_tools._fmt(sym, hi)}"
    out["risk"] = risk_stats(closes)
    out["risk"]["in_words"] = volatility_words(out["risk"].get("volatility_pct"))

    jobs = [quote_summary(sym), _tools.get_emas(sym)]
    if not compact:
        jobs.append(_tools.search_news(f"{out['name']} stock", 4))
    got = await asyncio.gather(*jobs, return_exceptions=True)
    qs, emas = got[0], got[1]
    news = got[2] if len(got) > 2 else None

    if isinstance(emas, dict):
        out["trend"] = {
            "in_words": emas.get("trend"),
            "vs_emas": {k: v.get("in_words") for k, v in (emas.get("emas") or {}).items() if isinstance(v, dict)},
        }
    rsi = None
    try:
        from charts import rsi as _rsi
        rsi = _rsi(closes)
    except Exception:
        pass
    out.setdefault("trend", {})["rsi14"] = _tools.rsi_reading(rsi)

    if isinstance(qs, dict):
        out.update(_company(qs, price, compact))
        if not out.get("name") or out["name"] == sym:
            out["name"] = ((qs.get("price") or {}).get("longName")) or out["name"]
    else:
        log.info("Company numbers for %s unavailable: %s", sym, qs)
        out["company_numbers"] = f"unavailable right now ({qs}). Don't guess them; say they couldn't be fetched."

    if isinstance(news, dict) and news.get("results"):
        out["news"] = [f"{n.get('published', '')[:16]} {n.get('title', '')} ({n.get('source', '')})".strip()
                       for n in news["results"][:4]]
    return out


def _company(qs: dict[str, Any], price: float, compact: bool) -> dict[str, Any]:
    prof = qs.get("assetProfile") or {}
    sd = qs.get("summaryDetail") or {}
    ks = qs.get("defaultKeyStatistics") or {}
    fd = qs.get("financialData") or {}
    cal = (qs.get("calendarEvents") or {}).get("earnings") or {}
    out: dict[str, Any] = {}
    if prof.get("sector"):
        out["sector"] = f"{prof.get('sector')} / {prof.get('industry', '')}".strip(" /")
    about = (prof.get("longBusinessSummary") or "").strip()
    if about and not compact:
        first = about.split(". ")[0]
        out["about"] = (first[:280] + "...") if len(first) > 280 else first + "."

    pe, fpe = raw(sd, "trailingPE"), raw(sd, "forwardPE") or raw(ks, "forwardPE")
    val = {
        "market_cap": money(raw(sd, "marketCap")),
        "pe": ratio(pe),
        "forward_pe": ratio(fpe),
        "peg": ratio(raw(ks, "pegRatio")),
        "price_to_sales": ratio(raw(sd, "priceToSalesTrailing12Months")),
        "price_to_book": ratio(raw(ks, "priceToBook")),
        "beta": ratio(raw(sd, "beta") or raw(ks, "beta")),
    }
    out["valuation"] = {k: v for k, v in val.items() if v is not None}
    out["valuation"]["in_words"] = pe_words(pe, fpe)

    biz = {
        "revenue": money(raw(fd, "totalRevenue")),
        "revenue_growth_yoy": pct(raw(fd, "revenueGrowth")),
        "earnings_growth_yoy": pct(raw(fd, "earningsGrowth")),
        "gross_margin": pct(raw(fd, "grossMargins")),
        "operating_margin": pct(raw(fd, "operatingMargins")),
        "profit_margin": pct(raw(fd, "profitMargins") or raw(ks, "profitMargins")),
        "free_cash_flow": money(raw(fd, "freeCashflow")),
        "cash": money(raw(fd, "totalCash")),
        "debt": money(raw(fd, "totalDebt")),
        "debt_to_equity": ratio(raw(fd, "debtToEquity")),
    }
    out["business"] = {k: v.replace("+", "") if k in ("gross_margin", "operating_margin", "profit_margin") else v
                       for k, v in biz.items() if v is not None}

    dy = raw(sd, "dividendYield")
    if dy:
        out["dividend"] = {"yield": f"{dy * 100:.2f}%", "payout_ratio": pct(raw(sd, "payoutRatio"))}
        if out["dividend"]["payout_ratio"]:
            out["dividend"]["payout_ratio"] = out["dividend"]["payout_ratio"].replace("+", "")
    else:
        out["dividend"] = "pays no dividend"

    target, n = raw(fd, "targetMeanPrice"), raw(fd, "numberOfAnalystOpinions")
    if target and n:
        out["analysts"] = {
            "count": int(n),
            "rating": (fd.get("recommendationKey") or "").replace("_", " ") or None,
            "average_target": f"${target:,.2f}",
            "target_range": f"${raw(fd, 'targetLowPrice') or 0:,.2f} to ${raw(fd, 'targetHighPrice') or 0:,.2f}",
            "average_target_vs_price": f"{(target / price - 1) * 100:+.1f}%",
            "note": "Analyst targets are opinions and are often wrong.",
        }
    dates = cal.get("earningsDate") or []
    if dates and isinstance(dates[0], dict) and dates[0].get("fmt"):
        out["next_earnings"] = dates[0]["fmt"]
    return out


async def stock_report(symbol: str = "", symbols: list[str] | str | None = None) -> dict[str, Any]:
    many = symbols if isinstance(symbols, list) else [x for x in (symbols or "").split(",")]
    many = [str(x).strip() for x in many if str(x).strip()]
    if symbol.strip() and symbol.strip() not in many:
        many.insert(0, symbol.strip())
    if not many:
        raise LookupError("Give one to five tickers or company names.")
    many = many[:5]
    compact = len(many) > 1  # keep five reports small enough for the model's memory
    results = await asyncio.gather(*(_report(x, compact) for x in many), return_exceptions=True)
    reports, problems = [], []
    for asked, r in zip(many, results):
        if isinstance(r, Exception):
            problems.append(f"{asked}: {r}")
        else:
            reports.append(r)
    if not reports:
        raise LookupError("Couldn't build a report. " + "; ".join(problems))
    out: dict[str, Any] = {"reports": reports} if compact else dict(reports[0])
    if problems:
        out["problems"] = problems
    out["source"] = "Yahoo Finance (prices can be delayed ~15 min; company numbers are the latest reported)"
    out["how_to_use"] = ("Build pros and cons only from these fields. Use the in_words readings as given. "
                         "Education only: lay out the facts, don't tell John what to buy.")
    return out


def describe(args: dict[str, Any]) -> str:
    names = args.get("symbols") or args.get("symbol") or ""
    if isinstance(names, list):
        names = ", ".join(map(str, names))
    return f"Building a stock report: {names}" if names else "Building a stock report"


TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "stock_report",
            "description": (
                "Deeper analysis of one to five stocks in one call: what the company does, price and 1-year "
                "range, risk (volatility, worst fall), valuation (P/E, forward P/E, PEG, market cap), growth "
                "and margins, cash and debt, dividend, analyst targets, next earnings date, EMA trend and RSI, "
                "and headlines. Use it when John asks for analysis, a deeper look, pros and cons, fundamentals, "
                "or to compare stocks he is thinking of buying."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "description": "One ticker or company name"},
                    "symbols": {"type": "array", "items": {"type": "string"},
                                "description": "Up to five, e.g. ['NVDA', 'MP', 'F']"},
                },
            },
        },
    },
]

FUNCTIONS = {"stock_report": stock_report}
