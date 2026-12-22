"""Offline tests: finding a ticker from a company name, and the plain-word
readings (trend, EMA distance, RSI) that stop Striker misreading numbers.
Run: python -m unittest discover tests"""

import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import charts  # noqa: E402
import tools  # noqa: E402
from test_charts import fake_bars  # noqa: E402

KNOWN = {"AMKR", "ORCL", "IREN", "BMY", "GC=F"}
SEARCH = {
    "AMKOR": [{"symbol": "AMKR", "name": "Amkor Technology, Inc.", "type": "EQUITY", "exchange": "NASDAQ"}],
    "oracle": [
        {"symbol": "ORCL", "name": "Oracle Corporation", "type": "EQUITY", "exchange": "NYSE"},
        {"symbol": "ORCL.MX", "name": "Oracle Corporation", "type": "EQUITY", "exchange": "Mexico"},
    ],
}


async def fake_yahoo(symbol, rng, interval):
    if symbol not in KNOWN:
        raise LookupError(f"No symbol called {symbol}")
    return fake_bars(500)


async def fake_search(query):
    return SEARCH.get(query.strip(), [])


def run(coro):
    return asyncio.run(coro)


class LookupTests(unittest.TestCase):
    def setUp(self):
        self._orig = (tools._yahoo_chart, tools.yahoo_search)
        tools._yahoo_chart, tools.yahoo_search = fake_yahoo, fake_search

    def tearDown(self):
        tools._yahoo_chart, tools.yahoo_search = self._orig

    def test_ticker_used_as_is(self):
        sym, _, note = run(tools.market_data("bmy", "5d", "1d"))
        self.assertEqual((sym, note), ("BMY", ""))

    def test_misspelt_ticker_found_by_search(self):
        out = run(charts.get_chart("AMKOR", "6mo"))
        self.assertEqual(out["symbol"], "AMKR")
        self.assertIn("AMKR", out["looked_up"])
        self.assertIn("Amkor Technology", out["looked_up"])

    def test_company_name_prefers_us_listing(self):
        out = run(tools.get_emas("oracle"))
        self.assertEqual(out["symbol"], "ORCL")

    def test_compare_with_names(self):
        out = run(charts.compare_chart(["iren", "oracle", "AMKOR", "bmy"], "6mo"))
        self.assertEqual(list(out["performance"]), ["IREN", "ORCL", "AMKR", "BMY"])
        self.assertEqual(len(out["looked_up"]), 2)

    def test_nothing_found_says_so(self):
        with self.assertRaises(LookupError) as e:
            run(tools.get_price("zzqqx"))
        self.assertIn("found no matching stock", str(e.exception))

    def test_best_match_skips_news_and_options(self):
        res = [{"symbol": "X", "name": "", "type": "OPTION", "exchange": ""}]
        self.assertIsNone(tools.best_match("x", res))


class ReadingTests(unittest.TestCase):
    def test_ema_distance_in_words(self):
        # The real mistake: $54.98 vs a 200 EMA of $59.84 was called "just below".
        self.assertEqual(tools.ema_distance(54.98, 59.84), "well below, by 8.1%")
        self.assertEqual(tools.ema_distance(101, 100), "just above, by 1.0%")
        self.assertEqual(tools.ema_distance(100.2, 100), "right at it (within 0.5%)")

    def test_rsi_words(self):
        self.assertIn("NOT oversold", tools.rsi_reading(34.9))
        self.assertIn("oversold", tools.rsi_reading(28))
        self.assertIn("overbought", tools.rsi_reading(75))
        self.assertIn("neutral", tools.rsi_reading(50))

    def test_trend_words(self):
        falling = {20: (58, False), 50: (59, False), 200: (60, False)}
        self.assertTrue(tools.trend_reading(55, falling).startswith("downtrend"))
        rising = {20: (50, True), 50: (48, True), 200: (45, True)}
        self.assertTrue(tools.trend_reading(55, rising).startswith("uptrend"))
        self.assertTrue(tools.trend_reading(49, rising).startswith("mixed"))

    def test_chart_summary_has_readings(self):
        orig = tools._yahoo_chart
        tools._yahoo_chart = fake_yahoo
        try:
            out = run(charts.get_chart("BMY", "6mo"))
        finally:
            tools._yahoo_chart = orig
        self.assertIn(":", out["rsi14"])
        self.assertIn("trend", out)
        self.assertIn("by", out["emas"]["EMA50"]["price_is"])


if __name__ == "__main__":
    unittest.main()
