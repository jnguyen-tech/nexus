"""Offline tests for charts.py (Striker's charts). Run: python -m unittest discover tests"""

import asyncio
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import charts  # noqa: E402
import tools  # noqa: E402

DAY = 86400
START = 1_700_000_000  # Nov 2023


def fake_bars(n, step=DAY, start=START, base=100.0, weekend_gap=False):
    ts, o, h, l, c, v = [], [], [], [], [], []
    t = start
    for i in range(n):
        price = base + 10 * math.sin(i / 15) + i * 0.05
        ts.append(t)
        o.append(price - 0.5)
        h.append(price + 1)
        l.append(price - 1)
        c.append(price)
        v.append(1000 + i)
        t += step
    c[5] = None  # Yahoo sometimes has empty bars: they must be skipped
    return {"meta": {"shortName": "Test Co"}, "timestamp": ts,
            "indicators": {"quote": [{"open": o, "high": h, "low": l, "close": c, "volume": v}]}}


CALLS = []


async def fake_yahoo(symbol, rng, interval):
    CALLS.append((symbol, rng, interval))
    if symbol == "BTC-USD":  # crypto: every day, starting at midnight
        return fake_bars(800, start=START - START % DAY, base=40000)
    return fake_bars(500)


def run(coro):
    return asyncio.run(coro)


class ChartTests(unittest.TestCase):
    def setUp(self):
        CALLS.clear()
        self._orig = tools._yahoo_chart
        tools._yahoo_chart = fake_yahoo

    def tearDown(self):
        tools._yahoo_chart = self._orig

    def test_price_chart_downloads_extra_history_for_emas(self):
        out = run(charts.get_chart("aapl", "6mo"))
        self.assertEqual(CALLS[0], ("AAPL", "2y", "1d"))
        ch = out["_chart"]
        self.assertEqual(ch["kind"], "price")
        n = len(ch["t"])
        self.assertTrue(180 <= n <= 186, n)  # about 6 months of daily bars
        for key in "ohlcv":
            self.assertEqual(len(ch[key]), n)
        self.assertEqual([x["label"] for x in ch["lines"]], ["EMA20", "EMA50", "EMA200"])
        for line in ch["lines"]:
            self.assertEqual(len(line["values"]), n)
            self.assertIsNotNone(line["values"][0])  # warmed up before the first shown bar
        self.assertIn("rsi14", out)
        self.assertIn("above", str(out["emas"]) + "below")

    def test_model_summary_is_small(self):
        out = run(charts.get_chart("gold", "1y"))
        out.pop("_chart")
        self.assertLess(len(str(out)), 1500)  # no arrays of numbers for the model
        self.assertIn("symbol=COMEX%3AGC1%21", out["tradingview_link"])

    def test_ranges_and_words(self):
        self.assertEqual(charts.pick_range("1 year"), "1y")
        self.assertEqual(charts.pick_range("today"), "1d")
        self.assertEqual(charts.pick_range("YTD"), "ytd")
        self.assertEqual(charts.pick_range("banana"), "6mo")

    def test_intraday_shows_only_the_last_day(self):
        CALLS.clear()

        async def five_min(symbol, rng, interval):
            CALLS.append((symbol, rng, interval))
            return fake_bars(390, step=300)  # 5-minute bars over a few days

        tools._yahoo_chart = five_min
        ch = run(charts.get_chart("SPY", "1d", emas=[9]))["_chart"]
        self.assertEqual(CALLS[0][1:], ("5d", "5m"))
        days = {t // DAY for t in ch["t"]}
        self.assertEqual(len(days), 1)
        self.assertEqual(ch["tradingview"], "https://www.tradingview.com/chart/?symbol=SPY&interval=5")

    def test_no_emas_and_line_style(self):
        ch = run(charts.get_chart("TSLA", "3mo", emas=[], style="line"))["_chart"]
        self.assertEqual(ch["lines"], [])
        self.assertEqual(ch["style"], "line")

    def test_tradingview_symbols(self):
        self.assertEqual(charts.tradingview_symbol("BTC-USD"), "COINBASE:BTCUSD")
        self.assertEqual(charts.tradingview_symbol("^TNX"), "TVC:US10Y")
        self.assertEqual(charts.tradingview_symbol("DX-Y.NYB"), "TVC:DXY")
        self.assertEqual(charts.tradingview_symbol("EURUSD=X"), "FX:EURUSD")
        self.assertEqual(charts.tradingview_symbol("JPY=X"), "FX:USDJPY")
        self.assertEqual(charts.tradingview_symbol("BRK-B"), "BRK.B")
        self.assertIn("symbol=SP%3ASPX", charts.tradingview_url("^GSPC"))

    def test_rsi(self):
        self.assertEqual(charts.rsi([float(i) for i in range(30)]), 100.0)  # only up days
        r = charts.rsi([100 + (1 if i % 2 else -1) for i in range(40)])
        self.assertAlmostEqual(r, 50, delta=5)
        self.assertIsNone(charts.rsi([1, 2, 3]))

    def test_correlation(self):
        a = [100 * (1.01 ** i) * (1 + 0.02 * math.sin(i)) for i in range(60)]
        self.assertAlmostEqual(charts.correlation(a, a), 1.0, places=6)
        self.assertLess(charts.correlation(a, [1 / x for x in a]), -0.9)

    def test_compare_lines_up_crypto_and_stocks(self):
        out = run(charts.compare_chart(["bitcoin", "nasdaq"], "6mo"))
        ch = out["_chart"]
        self.assertEqual(ch["kind"], "compare")
        self.assertEqual([s["label"] for s in ch["series"]], ["BTC-USD", "^IXIC"])
        for s in ch["series"]:
            self.assertEqual(len(s["values"]), len(ch["t"]))
            self.assertEqual(s["values"][0], 0)  # % change from the start
        self.assertGreater(len(ch["t"]), 100)
        self.assertIn("BTC-USD vs ^IXIC", out["correlation_of_daily_moves"])

    def test_compare_accepts_text(self):
        out = run(charts.compare_chart("gold vs silver", "1y"))
        self.assertEqual(list(out["performance"]), ["GC=F", "SI=F"])

    def test_compare_needs_two(self):
        res = run(tools.run_tool("compare_chart", {"symbols": ["gold"]}))
        self.assertIn("error", res)


if __name__ == "__main__":
    unittest.main()
