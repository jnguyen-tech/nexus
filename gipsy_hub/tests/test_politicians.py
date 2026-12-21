"""Offline tests for politicians.py (Congress trades). Run: python -m unittest discover tests"""

import asyncio
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import politicians as pol  # noqa: E402
import tools  # noqa: E402


def run(coro):
    return asyncio.run(coro)


def days_ago(n):
    return (date.today() - timedelta(days=n)).strftime("%m/%d/%Y")


HOUSE_XML = """<?xml version="1.0" encoding="utf-8"?>
<FinancialDisclosure>
  <Member><Prefix>Hon.</Prefix><Last>Smith</Last><First>Jane Mrs</First><Suffix /><FilingType>P</FilingType>
    <StateDst>CA11</StateDst><Year>2026</Year><FilingDate>4/2/2026</FilingDate><DocID>20030001</DocID></Member>
  <Member><Prefix /><Last>Jones</Last><First>Bob</First><Suffix>Jr.</Suffix><FilingType>O</FilingType>
    <StateDst>TX02</StateDst><Year>2026</Year><FilingDate>5/15/2026</FilingDate><DocID>10070001</DocID></Member>
  <Member><Prefix /><Last>Lee</Last><First>Ann</First><Suffix /><FilingType>P</FilingType>
    <StateDst>NY14</StateDst><Year>2026</Year><FilingDate>6/1/2026</FilingDate><DocID>8220001</DocID></Member>
</FinancialDisclosure>"""

# Roughly what pypdf reads out of an electronic House PTR: the table header
# split over lines, rows that wrap, filing-status and description lines.
HOUSE_TEXT = """Clerk of the House of Representatives \u2022 Legislative Resource Center
P T R
F I
Name: Hon. Jane Smith
Status: Member
State/District:CA11
T
ID Owner Asset Transaction
Type
Date Notification
Date
Amount Cap.
Gains >
$200?
SP Bristol-Myers Squibb Company
(BMY) [ST]
P 03/14/2026 03/20/2026 $1,001 - $15,000
F S: New
S O: Brokerage Account
Apple Inc. (AAPL) [ST] S (partial) 03/02/2026 03/05/2026 $15,001 -
$50,000
F S: New
D: Sold to rebalance the account after a large gain this year.
JT NVIDIA Corporation - Common Stock
(NVDA) [OP]
E 02/27/2026 02/28/2026 Over $50,000,000
F S: New
US Tres Bill Int 0.000% mat
11/26/2027 dtd 11/27/2026 [GS]
P 11/27/2026 12/08/2026 $250,001 -
$500,000
F\x00\x00 S\x00\x00: New
S\x00 O\x00: Stephens Advantage Account
SP 1635 Chestnut Street [OT] P 11/16/2026 11/16/2026 $1,000,001 -
$5,000,000
F S: New
L: San Francisco, CA, US
D: Purchase of residential investment condominium.
* For the complete list of asset type abbreviations, please visit https://fd.house.gov/reference/asset-type-codes.aspx.
I V D
"""

SENATE_LIST = [
    ["Tommy", "Tuberville", "Tuberville, Tommy (Senator)",
     '<a href="/search/view/ptr/aaaa-1111/" target="_blank">Periodic Transaction Report for 04/01/2026</a>', "04/03/2026"],
    ["Ron L", "Wyden", "Wyden, Ron (Senator)",
     '<a href="/search/view/paper/bbbb-2222/" target="_blank">Periodic Transaction Report (paper)</a>', "03/30/2026"],
    ["broken row"],
]

SENATE_PAGE = """<html><body><h2>Periodic Transaction Report for 04/01/2026</h2>
<table class="table table-striped">
<thead><tr><th>#</th><th>Transaction Date</th><th>Owner</th><th>Ticker</th><th>Asset Name</th>
<th>Asset Type</th><th>Type</th><th>Amount</th><th>Comment</th></tr></thead>
<tbody>
<tr><td>1</td><td>03/25/2026</td><td>Spouse</td><td><a href="https://finance.yahoo.com/q?s=BMY">BMY</a></td>
<td>Bristol-Myers Squibb Company <div class="text-muted">Common Stock</div></td><td>Stock</td><td>Purchase</td>
<td>$15,001 - $50,000</td><td>--</td></tr>
<tr><td>2</td><td>03/26/2026</td><td>Self</td><td>--</td><td>US Treasury Bill</td><td>Other</td><td>Sale (Full)</td>
<td>$50,001 - $100,000</td><td>--</td></tr>
<tr><td>3</td><td>
  11/30/2026 </td><td>Self</td><td>
  -- </td><td>
  AAPL - Apple Inc. - Common Stock </td><td>Stock</td><td>Sale (Partial)</td>
<td>$50,001 - $100,000</td><td>--</td></tr>
</tbody></table></body></html>"""


class Parsers(unittest.TestCase):
    def test_house_index_keeps_only_ptrs(self):
        rows = pol.parse_house_index(HOUSE_XML)
        self.assertEqual([r["id"] for r in rows], ["20030001", "8220001"])
        self.assertEqual(rows[0], {"id": "20030001", "name": "Jane Smith", "district": "CA11", "year": "2026", "filed": "2026-04-02"})

    def test_house_ptr_rows(self):
        trades = pol.parse_house_ptr(HOUSE_TEXT)
        self.assertEqual(len(trades), 5)
        bmy, aapl, nvda, tbill, condo = trades
        self.assertEqual(bmy["ticker"], "BMY")
        self.assertEqual(bmy["asset"], "Bristol-Myers Squibb Company")
        self.assertEqual(bmy["owner"], "Spouse")
        self.assertEqual(bmy["type"], "Purchase")
        self.assertEqual((bmy["traded"], bmy["notified"]), ("2026-03-14", "2026-03-20"))
        self.assertEqual(bmy["amount"], "$1,001 - $15,000")
        self.assertEqual(aapl["asset"], "Apple Inc.")
        self.assertEqual(aapl["owner"], "Self")
        self.assertEqual(aapl["type"], "Sale (partial)")
        self.assertEqual(aapl["amount"], "$15,001 - $50,000")  # the range wrapped onto the next line
        self.assertEqual(nvda["owner"], "Joint")
        self.assertEqual(nvda["asset_type"], "OP")
        self.assertEqual(nvda["type"], "Exchange")
        self.assertEqual(nvda["amount"], "Over $50,000,000")
        self.assertEqual(nvda["asset"], "NVIDIA Corporation - Common Stock")
        # No ticker: a Treasury bill and a property still count for "what did X trade".
        self.assertEqual((tbill["ticker"], tbill["asset_type"]), ("", "GS"))
        self.assertEqual(tbill["asset"], "US Tres Bill Int 0.000% mat 11/26/2027 dtd 11/27/2026")
        self.assertEqual(tbill["amount"], "$250,001 - $500,000")
        self.assertEqual((condo["owner"], condo["asset"], condo["amount"]), ("Spouse", "1635 Chestnut Street", "$1,000,001 - $5,000,000"))

    def test_house_ptr_text_from_a_real_pdf(self):
        """pypdf really reads a PDF; scanned (textless) PDFs give no trades."""
        try:
            from reportlab.pdfgen import canvas
        except ImportError:
            self.skipTest("reportlab not installed")
        import io

        buf = io.BytesIO()
        c = canvas.Canvas(buf)
        y = 800
        for line in ["ID Owner Asset Transaction", "SP Bristol-Myers Squibb Company (BMY) [ST] P 03/14/2026 03/20/2026 $1,001 - $15,000"]:
            c.drawString(40, y, line)
            y -= 20
        c.save()
        trades = pol.parse_house_ptr(pol.pdf_text(buf.getvalue()))
        self.assertEqual([(t["ticker"], t["owner"], t["amount"]) for t in trades], [("BMY", "Spouse", "$1,001 - $15,000")])

    def test_senate_list(self):
        rows = pol.parse_senate_list(SENATE_LIST)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["id"], "aaaa-1111")
        self.assertEqual(rows[0]["name"], "Tommy Tuberville")
        self.assertEqual(rows[0]["filed"], "2026-04-03")
        self.assertFalse(rows[0]["paper"])
        self.assertEqual(rows[0]["url"], "https://efdsearch.senate.gov/search/view/ptr/aaaa-1111/")
        self.assertTrue(rows[1]["paper"])

    def test_senate_ptr_page(self):
        trades = pol.parse_senate_ptr(SENATE_PAGE)
        self.assertEqual(len(trades), 3)
        self.assertEqual(trades[0]["ticker"], "BMY")
        self.assertEqual(trades[0]["asset"], "Bristol-Myers Squibb Company Common Stock")
        self.assertEqual(trades[0]["owner"], "Spouse")
        self.assertEqual(trades[0]["type"], "Purchase")
        self.assertEqual(trades[0]["traded"], "2026-03-25")
        self.assertEqual(trades[1]["ticker"], "")
        self.assertEqual(trades[1]["type"], "Sale")
        # Ticker column empty, ticker written into the name instead.
        self.assertEqual((trades[2]["ticker"], trades[2]["asset"], trades[2]["type"]), ("AAPL", "Apple Inc. - Common Stock", "Sale (partial)"))


class Tool(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        pol.init({"congress_sync": False}, Path(self.tmp.name) / "congress_trades.json")
        recent = (date.today() - timedelta(days=20)).isoformat()
        old = (date.today() - timedelta(days=500)).isoformat()
        filing = {"id": "20030001", "name": "Jane Smith", "district": "CA11", "filed": recent,
                  "url": "https://disclosures-clerk.house.gov/public_disc/ptr-pdfs/2026/20030001.pdf",
                  "trades": [{"ticker": "BMY", "asset": "Bristol-Myers Squibb Company", "type": "Purchase", "owner": "Spouse",
                              "traded": recent, "amount": "$1,001 - $15,000"},
                             {"ticker": "AAPL", "asset": "Apple Inc.", "type": "Sale (partial)", "owner": "Self",
                              "traded": recent, "amount": "$15,001 - $50,000"},
                             {"ticker": "BMY", "asset": "Bristol-Myers Squibb", "type": "Purchase", "owner": "Self",
                              "traded": old, "amount": "$1,001 - $15,000"}]}
        amended = {**filing, "id": "20030002"}  # an amendment repeating the same trades
        senate = {"id": "aaaa-1111", "name": "Tommy Tuberville", "filed": recent, "url": "https://efdsearch.senate.gov/x",
                  "trades": [{"ticker": "BMY", "asset": "Bristol-Myers Squibb Co", "type": "Sale", "owner": "Self",
                              "traded": recent, "amount": "$15,001 - $50,000"}]}
        pol.STORE.add("house", filing)
        pol.STORE.add("house", amended)
        pol.STORE.add("senate", senate)
        pol.STORE.data["synced_at"] = "2026-12-21 06:00"
        self._yahoo = tools._yahoo_chart

        async def fake_yahoo(symbol, rng, interval):
            if symbol == "BMY":
                return {"meta": {"longName": "Bristol-Myers Squibb Company"}}
            raise LookupError("no such symbol")

        tools._yahoo_chart = fake_yahoo

    def tearDown(self):
        tools._yahoo_chart = self._yahoo
        self.tmp.cleanup()

    def test_who_traded_a_ticker(self):
        out = run(pol.politician_trades(ticker="$bmy"))
        self.assertEqual(out["ticker"], "BMY")
        self.assertEqual(out["company"], "Bristol-Myers Squibb Company")  # not Boehringer Ingelheim
        self.assertEqual(out["summary"]["trades_found"], 2)  # the amendment didn't double count; the old one is out of range
        self.assertEqual(out["summary"]["purchases"], 1)
        self.assertEqual(out["summary"]["sales"], 1)
        self.assertEqual(out["summary"]["members"], ["Rep. Jane Smith (CA11)", "Sen. Tommy Tuberville"])
        self.assertIn("House Clerk", out["source"])
        self.assertIn("45 days", out["note"])

    def test_buys_only_and_longer_range(self):
        out = run(pol.politician_trades(ticker="BMY", action="bought", days=730))
        self.assertEqual([t["traded"] for t in out["trades"]], sorted([t["traded"] for t in out["trades"]], reverse=True))
        self.assertTrue(all(t["type"] == "Purchase" for t in out["trades"]))
        self.assertEqual(out["summary"]["trades_found"], 2)

    def test_by_member(self):
        out = run(pol.politician_trades(member="Sen. Tuberville"))
        self.assertEqual([t["who"] for t in out["trades"]], ["Sen. Tommy Tuberville"])
        self.assertNotIn("ticker", out)

    def test_unknown_company_is_not_guessed(self):
        out = run(pol.politician_trades(ticker="ZZZZ"))
        self.assertIn("don't guess", out["company"])
        self.assertEqual(out["summary"]["trades_found"], 0)

    def test_filing_name_used_when_yahoo_is_down(self):
        async def down(*a):
            raise LookupError("offline")

        tools._yahoo_chart = down
        out = run(pol.politician_trades(ticker="AAPL"))
        self.assertEqual(out["company"], "Apple Inc.")

    def test_store_saves_and_prunes(self):
        pol.STORE.save()
        again = pol.Store(pol.STORE.path)
        self.assertEqual(again.counts()["house_filings"], 2)
        again.prune((date.today() - timedelta(days=5)).isoformat())
        self.assertEqual(again.counts()["trades"], 0)

    def test_never_synced_says_so(self):
        pol.STORE.data["synced_at"] = ""
        kicked = []
        pol.SYNC.kick = lambda: kicked.append(1)
        out = run(pol.politician_trades(ticker="BMY"))
        self.assertTrue(kicked)
        self.assertIn("ask again shortly", out["data_status"])

    def test_registered_like_other_tools(self):
        names = [t["function"]["name"] for t in pol.TOOLS]
        self.assertEqual(names, ["politician_trades"])
        self.assertEqual(pol.describe({"ticker": "BMY"}), "Checking Congress trades: BMY")


if __name__ == "__main__":
    unittest.main()
