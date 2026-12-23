"""
Price check: catches prices a model made up.

What went wrong (2026-12-23): Striker said "I've fetched the current prices
for T, KO, KHC, PG and XOM", then quoted prices for five other stocks it had
never looked up (NVDA at $345, Ford at $12...). A rule in the prompt helps,
but a small local model can still ignore it. So after every Striker reply
the hub checks the prices itself:

1. Find each stock in the reply that has a price next to it:
   "NVIDIA (NVDA) ... Price: $345.00" or a table row "| NVDA | $345 |".
2. Get the real price: from the tools Striker called this turn if it called
   one, otherwise look it up now (same Yahoo source as get_price).
3. If the quoted price is more than 3% away from the real one, or the ticker
   doesn't exist, add a short "Price check" note at the end of the reply.

The note is plain words, so it is also spoken. Nothing is removed from the
reply: John sees what the model said and the correction under it.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Awaitable, Callable

log = logging.getLogger("gipsy")

TOLERANCE = 0.03  # 3%: quotes are delayed, and models round
MAX_CHECKS = 8

# A ticker the model wrote: (NVDA), **NVDA**, | NVDA |, or "NVDA:" at the start of a line.
_TICKER = re.compile(
    r"\((?P<a>[A-Z]{1,5}(?:[.-][A-Z]{1,2})?)\)"
    r"|\*\*(?P<b>[A-Z]{1,5}(?:[.-][A-Z]{1,2})?)\*\*"
    r"|\|\s*(?P<c>[A-Z]{1,5}(?:[.-][A-Z]{1,2})?)\s*\|"
    r"|^\s*(?:[-*•]\s*)?(?P<d>[A-Z]{1,5})\s*:",
    re.M,
)
_PRICE = re.compile(r"\$\s?(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(?!\s?(?:[kKmMbBtT]\b|million|billion|trillion))")

# Capitals that look like tickers but aren't (in these spots, in replies).
NOT_TICKERS = {
    "A", "I", "AI", "EV", "EVS", "US", "USA", "UK", "EU", "CEO", "CFO", "EPS", "PE", "P", "E", "ETF", "ETFS",
    "EMA", "EMAS", "SMA", "RSI", "MACD", "GDP", "CPI", "FED", "FOMC", "IPO", "ADR", "OTC", "NYSE", "SEC",
    "YOY", "YTD", "TTM", "Q", "QOQ", "ROI", "ROE", "FCF", "IRA", "TLDR", "NOTE", "PROS", "CONS", "TOTAL",
    "BUY", "SELL", "HOLD", "OK", "N", "NA", "TBD", "USD", "EUR", "GBP", "JPY", "NEWS", "RISK", "DCA", "LLC",
    "INC", "CO", "THE", "AND", "OR", "VS", "PRICE", "STOCK", "SECTOR", "SHARES", "NOTES",
}


def mentions(text: str) -> list[tuple[str, float, str]]:
    """[(ticker, quoted price, the text quoted)] in the order they appear.
    A price counts for the ticker before it, up to the next ticker (or 400
    characters), so "NVIDIA (NVDA) ... Price: $345" pairs NVDA with 345."""
    found = []
    for m in _TICKER.finditer(text):
        t = m.group("a") or m.group("b") or m.group("c") or m.group("d")
        if t and t not in NOT_TICKERS:
            found.append((t, m.start(), m.end()))
    out: list[tuple[str, float, str]] = []
    seen: set[str] = set()
    for i, (t, _, end) in enumerate(found):
        if t in seen:
            continue
        stop = min(found[i + 1][1] if i + 1 < len(found) else len(text), end + 400)
        # The same ticker again right away (bold then a table cell) isn't a stop.
        j = i + 1
        while j < len(found) and found[j][0] == t:
            j += 1
        if j > i + 1:
            stop = min(found[j][1] if j < len(found) else len(text), end + 400)
        p = _PRICE.search(text, end, stop)
        if not p:
            continue
        value = float(p.group(1).replace(",", "") + (p.group(2) or ""))
        if value <= 0:
            continue
        seen.add(t)
        out.append((t, value, p.group(0)))
    return out


def _num(v: Any) -> float | None:
    try:
        return float(str(v).replace(",", "").replace("$", "").strip())
    except (TypeError, ValueError):
        return None


def prices_from_tools(name: str, result: Any) -> dict[str, tuple[float, str]]:
    """Real prices from this turn's tool results: {ticker: (price, company name)}."""
    out: dict[str, tuple[float, str]] = {}
    if not isinstance(result, dict):
        return out

    def add(sym: Any, price: Any, nm: Any = "") -> None:
        v = _num(price)
        if sym and v:
            out[str(sym).upper()] = (v, str(nm or sym))

    if name == "get_price":
        for r in result.get("prices") or [result]:
            add(r.get("symbol"), r.get("price"), r.get("name"))
    elif name == "get_chart":
        add(result.get("symbol"), result.get("last"), result.get("name"))
    elif name == "get_emas":
        add(result.get("symbol"), result.get("last_close"), result.get("name"))
    elif name == "compare_chart":
        for sym, r in (result.get("performance") or {}).items():
            add(sym, r.get("last"), r.get("name"))
    elif name == "stock_report":
        for r in result.get("reports") or [result]:
            add(r.get("symbol"), r.get("price"), r.get("name"))
    return out


Lookup = Callable[[str], Awaitable[dict[str, Any]]]


async def check(reply: str, known: dict[str, tuple[float, str]], lookup: Lookup) -> str:
    """The "Price check" note for this reply, or "" when every price is right."""
    items = mentions(reply)[:MAX_CHECKS]
    if not items:
        return ""
    todo = [t for t, _, _ in items if t not in known]

    async def one(t: str) -> tuple[str, Any]:
        try:
            return t, await asyncio.wait_for(lookup(t), 15)
        except Exception as e:  # noqa: BLE001 - any failure means "couldn't verify"
            return t, e

    fetched = dict(await asyncio.gather(*(one(t) for t in todo))) if todo else {}
    fixes: list[str] = []
    for t, quoted, as_written in items:
        if t in known:
            real, name = known[t]
        else:
            got = fetched.get(t)
            if isinstance(got, Exception) or not isinstance(got, dict) or "error" in got:
                why = got.get("error") if isinstance(got, dict) else got
                if "No symbol" in str(why) or "no matching" in str(why):
                    fixes.append(f"{t} doesn't look like a real ticker, so its price of {as_written} can't be right.")
                continue  # offline or Yahoo hiccup: don't cry wolf
            if str(got.get("symbol", t)).upper() != t:
                fixes.append(f"{t} isn't a ticker on its own ({got.get('name')} is {got.get('symbol')}).")
                continue
            real, name = _num(got.get("price")) or 0, str(got.get("name") or t)
        if not real:
            continue
        if abs(quoted - real) / real > TOLERANCE:
            fixes.append(f"{t} ({name}) is about ${real:,.2f}, not {as_written}.")
    if not fixes:
        return ""
    return "Price check from live data (can be about 15 minutes delayed): " + " ".join(fixes)
