"""Offline tests: the price check (pricecheck.py), several prices in one
get_price call, and the stock_report tool (fundamentals.py) on fake Yahoo data.
Run: python -m unittest discover tests"""

import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fundamentals  # noqa: E402
import pricecheck  # noqa: E402
import tools  # noqa: E402
from test_charts import fake_bars  # noqa: E402

# Part of the real reply John pasted (2026-12-23): prices nobody fetched.
JOHNS_REPLY = """I've fetched the current prices for **T (AT&T)**, **KO (Coca-Cola)**.

### 📈 1. **Semiconductors – NVIDIA (NVDA)**
- **Price**: $345.00 (as of now)
- **Allocation**: $322 → ~0.93 shares

### 📈 3. **Electrical Equipment – Siemens (SI)**
- **Price**: $140.00

### 📈 4. **Automobiles – Ford (F)**
- **Price**: $12.00
- **Allocation**: $322 → ~26.8 shares

| Sector | Stock | Price |
|--------|-------|-------|
| Semiconductors | NVDA | $345 |
| Automobiles | F | $12 |
"""

REAL = {"NVDA": ("186.50", "NVIDIA Corporation"), "F": ("12.10", "Ford Motor Company")}


async def fake_lookup(t):
    if t in REAL:
        return {"symbol": t, "price": REAL[t][0], "name": REAL[t][1]}
    return {"error": f"No symbol called {t}, and a search for '{t}' found no matching stock."}


def run(coro):
    return asyncio.run(coro)


class PriceCheckTests(unittest.TestCase):
    def test_finds_ticker_price_pairs(self):
        pairs = {t: p for t, p, _ in pricecheck.mentions(JOHNS_REPLY)}
        self.assertEqual(pairs, {"NVDA": 345.0, "SI": 140.0, "F": 12.0})  # $322 budget never paired

    def test_wrong_and_fake_prices_are_flagged(self):
        note = run(pricecheck.check(JOHNS_REPLY, {}, fake_lookup))
        self.assertIn("NVDA (NVIDIA Corporation) is about $186.50, not $345.00", note)
        self.assertIn("SI doesn't look like a real ticker", note)
        self.assertNotIn("Ford", note)  # $12.00 vs $12.10 is within 3%

    def test_prices_from_tools_are_trusted(self):
        known = {"NVDA": (345.2, "NVIDIA"), "SI": (140.0, "x"), "F": (12.0, "Ford")}

        async def never(t):
            raise AssertionError("shouldn't look up what a tool already fetched")

        self.assertEqual(run(pricecheck.check(JOHNS_REPLY, known, never)), "")

    def test_offline_stays_quiet(self):
        async def offline(t):
            raise OSError("no internet")

        self.assertEqual(run(pricecheck.check(JOHNS_REPLY, {}, offline)), "")

    def test_reads_tool_results(self):
        got = pricecheck.prices_from_tools("get_price", {"prices": [{"symbol": "AAPL", "price": "1,234.50", "name": "Apple"}]})
        self.assertEqual(got, {"AAPL": (1234.5, "Apple")})
        got = pricecheck.prices_from_tools("stock_report", {"reports": [{"symbol": "F", "price": "12.10", "name": "Ford"}]})
        self.assertEqual(got["F"][0], 12.1)

    def test_no_prices_no_check(self):
        self.assertEqual(pricecheck.mentions("The EMA (EMA) and **RSI** are tools. Spend $300."), [])


async def fake_yahoo(symbol, rng, interval):
    if symbol not in ("NVDA", "F", "DAL"):
        raise LookupError(f"No symbol called {symbol}")
    bars = fake_bars(260 if rng == "1y" else 500)
    bars["meta"].update({"regularMarketPrice": 100.0, "longName": f"{symbol} Corp"})
    return bars


async def no_search(q):
    return []


QS = {
    "assetProfile": {"sector": "Technology", "industry": "Semiconductors",
                     "longBusinessSummary": "Makes chips for games and AI. It was founded long ago."},
    "summaryDetail": {"trailingPE": {"raw": 45.2}, "forwardPE": {"raw": 30.1}, "marketCap": {"raw": 4.5e12},
                      "dividendYield": {"raw": 0.0003}, "payoutRatio": {"raw": 0.01}, "beta": {"raw": 1.7}},
    "defaultKeyStatistics": {"pegRatio": {"raw": 1.2}, "priceToBook": {"raw": 40.0}},
    "financialData": {"totalRevenue": {"raw": 1.65e11}, "revenueGrowth": {"raw": 0.62}, "grossMargins": {"raw": 0.71},
                      "freeCashflow": {"raw": 6e10}, "totalCash": {"raw": 5e10}, "totalDebt": {"raw": 1e10},
                      "targetMeanPrice": {"raw": 120.0}, "targetLowPrice": {"raw": 80.0}, "targetHighPrice": {"raw": 160.0},
                      "numberOfAnalystOpinions": {"raw": 50}, "recommendationKey": "strong_buy"},
    "calendarEvents": {"earnings": {"earningsDate": [{"raw": 1, "fmt": "2027-02-25"}]}},
}


async def fake_qs(sym):
    if sym == "DAL":
        raise LookupError("Yahoo refused the request")
    return QS


async def fake_news(query="", limit=6):
    return {"results": [{"title": "Chips rally", "source": "Wire", "published": "2026-12-22 10:00 UTC"}]}


class ReportTests(unittest.TestCase):
    def setUp(self):
        self._orig = (tools._yahoo_chart, tools.yahoo_search, fundamentals.quote_summary, tools.search_news)
        tools._yahoo_chart, tools.yahoo_search = fake_yahoo, no_search
        fundamentals.quote_summary, tools.search_news = fake_qs, fake_news

    def tearDown(self):
        tools._yahoo_chart, tools.yahoo_search, fundamentals.quote_summary, tools.search_news = self._orig

    def test_one_stock_full_report(self):
        r = run(fundamentals.stock_report("NVDA"))
        self.assertEqual(r["symbol"], "NVDA")
        self.assertEqual(r["sector"], "Technology / Semiconductors")
        self.assertEqual(r["about"], "Makes chips for games and AI.")
        self.assertIn("very expensive-looking", r["valuation"]["in_words"])
        self.assertIn("grow", r["valuation"]["in_words"])
        self.assertEqual(r["valuation"]["market_cap"], "$4.50T")
        self.assertEqual(r["business"]["revenue_growth_yoy"], "+62.0%")
        self.assertEqual(r["business"]["gross_margin"], "71.0%")
        self.assertEqual(r["analysts"]["average_target_vs_price"], "+20.0%")
        self.assertEqual(r["analysts"]["rating"], "strong buy")
        self.assertEqual(r["next_earnings"], "2027-02-25")
        self.assertIn("volatility_pct", r["risk"])
        self.assertIn("in_words", r["trend"])
        self.assertEqual(len(r["news"]), 1)

    def test_several_stocks_compact_and_failures_reported(self):
        r = run(fundamentals.stock_report(symbols=["NVDA", "DAL", "ZZZZ"]))
        self.assertEqual([x["symbol"] for x in r["reports"]], ["NVDA", "DAL"])
        self.assertNotIn("about", r["reports"][0])  # compact
        self.assertIn("unavailable", r["reports"][1]["company_numbers"])  # still has price, trend, risk
        self.assertIn("risk", r["reports"][1])
        self.assertTrue(any("ZZZZ" in p for p in r["problems"]))
        import json
        self.assertLess(len(json.dumps(r)), 9000)  # fits what the hub sends the model

    def test_several_prices_in_one_call(self):
        r = run(tools.get_price(symbols=["NVDA", "F", "ZZZZ"]))
        self.assertEqual([p["symbol"] for p in r["prices"]], ["NVDA", "F"])
        self.assertIn("ZZZZ", r["problems"][0])

    def test_readings(self):
        self.assertIn("negative", fundamentals.pe_words(-5, None))
        self.assertIn("about average", fundamentals.pe_words(20, None))
        self.assertIn("calm", fundamentals.volatility_words(15))
        self.assertEqual(fundamentals.risk_stats([100, 120, 90, 110] * 10)["max_drawdown_1y"], "-25.0%")


if __name__ == "__main__":
    unittest.main()
