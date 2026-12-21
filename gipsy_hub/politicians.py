"""
Politician trades for Striker Eureka: what members of Congress bought and sold.

Why this exists
---------------
Since 2012 the STOCK Act makes every member of the House and Senate report
each stock trade (theirs, their spouse's or their children's) within 45 days,
in a "Periodic Transaction Report" (PTR). The reports are public and free.
Striker's model can't browse, and it doesn't know anything after its
training date, so without this file it can only guess. With it, Striker can
answer "who in Congress bought BMY?" with real names, dates and amounts.

Where the data comes from (official, free, no API key)
------------------------------------------------------
House   The Clerk of the House publishes a yearly index of every disclosure:
          https://disclosures-clerk.house.gov/public_disc/financial-pdfs/2026FD.zip
        It's a zip with an XML list: name, state/district, filing type,
        filing date and a document ID. Filing type "P" is a PTR. Each PTR is
        a PDF at .../public_disc/ptr-pdfs/<year>/<docid>.pdf. We read the
        text out of the PDF with pypdf and pick out each trade line, which
        looks like:
          SP Bristol-Myers Squibb Company (BMY) [ST] P 03/14/2026 04/02/2026 $1,001 - $15,000
        (owner, asset, ticker, asset type, P/S/E, trade date, notified date,
        amount range). Old paper filings are scanned images with no text, so
        they're skipped and counted.
Senate  The Senate's eFD site (efdsearch.senate.gov) has a search page. You
        tick "I understand the prohibitions" once, then it lists PTRs as
        JSON. Each electronic PTR is a web page with a table of trades.

How it runs
-----------
Reading hundreds of filings takes a few minutes, far too long to do while
you wait for an answer. So the hub syncs in the background: a minute after it
starts and then every 12 hours it downloads only the filings it hasn't read
yet and saves the trades to congress_trades.json in the data folder. The
politician_trades tool then answers instantly from that file. Newest filings
are read first, so recent trades are ready soonest.

The company name comes from Yahoo Finance (same source as get_price) or the
filing itself, so the model never has to guess what a ticker stands for.

Settings (config.json): "congress_sync" (true), "congress_days" (365 = how far
back to read), "congress_sync_hours" (12).

Educational use only. Reports can be up to 45 days late, amounts are ranges
(the law doesn't ask for exact numbers), and a trade by a spouse is reported
under the member's name.
"""

from __future__ import annotations

import asyncio
import html
import io
import json
import logging
import os
import re
import time
import zipfile
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Optional

import httpx

from tools import TIMEOUT, UA

log = logging.getLogger("gipsy")

HOUSE = "https://disclosures-clerk.house.gov"
SENATE = "https://efdsearch.senate.gov"

HERE = Path(__file__).resolve().parent
STORE_PATH = Path(os.environ.get("GIPSY_DATA_DIR") or HERE) / "congress_trades.json"

SETTINGS: dict[str, Any] = {"congress_sync": True, "congress_days": 365, "congress_sync_hours": 12}

OWNERS = {"SP": "Spouse", "JT": "Joint", "DC": "Child", "": "Self"}
HOUSE_TYPES = {"P": "Purchase", "S": "Sale", "S (partial)": "Sale (partial)", "E": "Exchange"}


def us_date(s: str) -> str:
    """'3/14/2026' -> '2026-03-14' (sorts properly). Unknown stays as it was."""
    try:
        return datetime.strptime(s.strip(), "%m/%d/%Y").strftime("%Y-%m-%d")
    except ValueError:
        return s.strip()


def is_buy(kind: str) -> bool:
    return kind.lower().startswith("purchase")


def is_sell(kind: str) -> bool:
    return kind.lower().startswith("sale")


# ------------------------------------------------------------ House ---------


def parse_house_index(xml_text: str) -> list[dict[str, str]]:
    """The yearly XML index -> the PTRs in it (FilingType P)."""
    root = ET.fromstring(xml_text)
    out: list[dict[str, str]] = []
    for m in root.iter("Member"):
        if (m.findtext("FilingType") or "").strip() != "P":
            continue
        first = (m.findtext("First") or "").strip()
        last = (m.findtext("Last") or "").strip()
        suffix = (m.findtext("Suffix") or "").strip()
        # The index sometimes has titles inside names ("John J Mr McGuire III").
        name = " ".join(x for x in (first, last, suffix) if x)
        name = " ".join(w for w in name.split() if w.rstrip(".").lower() not in ("mr", "mrs", "ms", "dr", "hon"))
        out.append({
            "id": (m.findtext("DocID") or "").strip(),
            "name": name,
            "district": (m.findtext("StateDst") or "").strip(),
            "year": (m.findtext("Year") or "").strip(),
            "filed": us_date(m.findtext("FilingDate") or ""),
        })
    return [d for d in out if d["id"]]


# One trade line in a House PTR. The asset name is whatever comes before
# "(TICKER) [XX]". Assets with no ticker (Treasury bills, funds, property)
# have just "[XX]", the asset type code.
_HOUSE_ROW = re.compile(
    r"(?:\((?P<ticker>[A-Z][A-Z0-9.\-/]{0,9})\)\s*)?\[(?P<kind>[A-Z]{2})\]\s*"
    r"(?P<tx>S\s*\(partial\)|P|S|E)\s+"
    r"(?P<traded>\d{1,2}/\d{1,2}/\d{4})\s*(?P<notified>\d{1,2}/\d{1,2}/\d{4})\s*"
    r"(?P<amount>Over \$[\d,]+|\$[\d,]+\s*-\s*\$[\d,]+|\$[\d,]+(?:\s*-)?)"
)
# Lines between rows that aren't part of an asset name: the table header
# (split over several lines), "F S: New" (filing status), "S O: account"
# (sub-owner), "D: description", "C: comment", page footers.
_NOISE_LINE = re.compile(
    r"^(?:F\s*S\s*:|S\s*O\s*:|D\s*:|C\s*:|L\s*:|\*|Filing ID|ID\s+Owner|Type$|Date(\s+Notification)?$|"
    r"Amount(\s+Cap\.)?$|Gains\s*>|\$200\?|Cap\.|Name:|Status:|State/District|Clerk of the House|Digitally Signed|"
    r"I CERTIFY|I V D|P T R|F I$|T$|Yes|No$)",
    re.I,
)


def _clean_pdf_text(text: str) -> str:
    text = text.replace("\x00", "").replace("\u2019", "'").replace("\r", "")
    lines = [re.sub(r"[ \t\u00a0]+", " ", ln).strip() for ln in text.split("\n")]
    return "\n".join(ln for ln in lines if ln)


def _asset_name(before: str) -> tuple[str, str]:
    """Text between the previous row and '(TICKER) [XX]' -> (owner code, asset name).

    The asset name is the text on the ticker's own line, plus the line just
    above it when the name wrapped ("Bristol-Myers Squibb Company" then
    "(BMY) [ST]" on the next line). Filing status, sub-owner, location and
    description lines ("F S:", "S O:", "L:", "D:") are not part of it. A
    leading SP / JT / DC is the owner."""
    lines = [ln.strip() for ln in before.split("\n")]
    same_line = lines[-1]
    above = lines[-2] if len(lines) >= 2 else ""
    if above and _NOISE_LINE.match(above):
        above = ""
    parts = [same_line] if same_line else []
    if above and not re.match(r"^(SP|JT|DC)\b", same_line):
        parts.insert(0, above)
    words = " ".join(parts).split()
    owner = ""
    if words and words[0] in ("SP", "JT", "DC"):
        owner = words.pop(0)
    return owner, " ".join(words[-16:]).strip(" -:")


def parse_house_ptr(text: str) -> list[dict[str, str]]:
    """Text of a House PTR PDF -> its trades."""
    text = _clean_pdf_text(text)
    trades: list[dict[str, str]] = []
    pos = 0
    for m in _HOUSE_ROW.finditer(text):
        owner, asset = _asset_name(text[pos:m.start()])
        pos = m.end()
        amount = re.sub(r"\s*-\s*", " - ", m.group("amount")).strip().rstrip(" -")
        if re.fullmatch(r"\$[\d,]+", amount) and not amount.startswith("Over"):
            # "$15,001 -" with the top of the range on the next line: look ahead.
            nxt = re.match(r"\s*-?\s*(\$[\d,]+)", text[pos:])
            if nxt:
                amount = f"{amount} - {nxt.group(1)}"
                pos += nxt.end()
        trades.append({
            "ticker": (m.group("ticker") or "").upper(),
            "asset": asset,
            "asset_type": m.group("kind"),
            "type": HOUSE_TYPES.get(re.sub(r"\s+", " ", m.group("tx")), m.group("tx")),
            "owner": OWNERS.get(owner, owner),
            "traded": us_date(m.group("traded")),
            "notified": us_date(m.group("notified")),
            "amount": amount,
        })
    return trades


def pdf_text(data: bytes) -> str:
    from pypdf import PdfReader  # already a hub requirement (projects.py)

    reader = PdfReader(io.BytesIO(data))
    return "\n".join((p.extract_text() or "") for p in reader.pages)


# ----------------------------------------------------------- Senate ---------


class _Table(HTMLParser):
    """Collects the text of every <td> in every <tr>, and the first link."""

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[list[str]] = []
        self._row: Optional[list[str]] = None
        self._cell: Optional[list[str]] = None
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        if tag == "tr":
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []
        elif tag in ("h1", "h2"):
            self._in_title = True

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "th") and self._row is not None and self._cell is not None:
            self._row.append(re.sub(r"\s+", " ", "".join(self._cell)).strip())
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._row:
                self.rows.append(self._row)
            self._row = None
        elif tag in ("h1", "h2"):
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)
        if self._in_title:
            self.title += data


def parse_senate_ptr(page: str) -> list[dict[str, str]]:
    """An electronic Senate PTR page -> its trades.

    Its table columns: #, Transaction Date, Owner, Ticker, Asset Name,
    Asset Type, Type, Amount, Comment. We find the columns by their headers,
    so a reordered table still works."""
    t = _Table()
    t.feed(page)
    head: Optional[list[str]] = None
    trades: list[dict[str, str]] = []
    for row in t.rows:
        low = [c.lower() for c in row]
        if "ticker" in low and any("date" in c for c in low):
            head = low
            continue
        if not head or len(row) < len(head):
            continue
        cell = {h: row[i] for i, h in enumerate(head)}
        ticker = cell.get("ticker", "").strip()
        asset = cell.get("asset name", "")
        if not ticker or ticker in ("--", "N/A"):
            # Some reports leave the Ticker column empty and write the
            # ticker into the name instead: "AAPL - Apple Inc. - Common Stock".
            m = re.match(r"^([A-Z][A-Z0-9.\-]{0,6}) - (.+)$", asset)
            ticker, asset = (m.group(1), m.group(2)) if m else ("", asset)
        kind = cell.get("type", "")
        trades.append({
            "ticker": ticker.upper(),
            "asset": asset,
            "asset_type": cell.get("asset type", ""),
            "type": kind.replace("Sale (Full)", "Sale").replace("(Partial)", "(partial)").strip(),
            "owner": cell.get("owner", "") or "Self",
            "traded": us_date(cell.get("transaction date", "")),
            "amount": cell.get("amount", ""),
        })
    return trades


def parse_senate_list(rows: list[list[str]]) -> list[dict[str, str]]:
    """Rows from the eFD search JSON -> PTRs we can read.

    Each row: [first name, last name, office, '<a href="/search/view/ptr/ID/">...', 'MM/DD/YYYY'].
    Links to /view/paper/ are scanned images, so we note them but can't read them."""
    out: list[dict[str, str]] = []
    for r in rows:
        if len(r) < 5:
            continue
        link = re.search(r'href="([^"]+)"', r[3])
        if not link:
            continue
        href = link.group(1)
        m = re.search(r"/view/(ptr|paper)/([\w-]+)/?", href)
        if not m:
            continue
        name = html.unescape(f"{r[0]} {r[1]}").strip()
        name = re.sub(r"\s+", " ", name)
        out.append({
            "id": m.group(2),
            "name": name,
            "office": html.unescape(r[2]).strip(),
            "filed": us_date(r[4]),
            "paper": m.group(1) == "paper",
            "url": SENATE + href if href.startswith("/") else href,
        })
    return out


# ------------------------------------------------------------ store ---------


class Store:
    """congress_trades.json: every filing we've read and its trades."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.data: dict[str, Any] = {"house": {}, "senate": {}, "synced_at": "", "errors": {}}
        if path.exists():
            try:
                self.data.update(json.loads(path.read_text(encoding="utf-8")))
            except ValueError:
                log.warning("congress_trades.json was unreadable; starting fresh")

    def save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, separators=(",", ":")), encoding="utf-8")
        tmp.replace(self.path)

    def has(self, chamber: str, doc_id: str) -> bool:
        return doc_id in self.data[chamber]

    def add(self, chamber: str, filing: dict[str, Any]) -> None:
        self.data[chamber][filing["id"]] = filing

    def prune(self, oldest: str) -> None:
        for chamber in ("house", "senate"):
            self.data[chamber] = {k: v for k, v in self.data[chamber].items() if v.get("filed", "") >= oldest}

    def all_trades(self) -> list[dict[str, Any]]:
        """Every trade, flattened, with who filed it. Duplicates from amended
        filings (same member, ticker, date, type and amount) count once."""
        seen: set[tuple[str, ...]] = set()
        out: list[dict[str, Any]] = []
        for chamber, label in (("house", "House"), ("senate", "Senate")):
            for f in sorted(self.data[chamber].values(), key=lambda f: f.get("filed", ""), reverse=True):
                for t in f.get("trades", []):
                    key = (f["name"], t.get("ticker", ""), t.get("asset", "")[:30], t.get("traded", ""), t.get("type", ""), t.get("amount", ""), t.get("owner", ""))
                    if key in seen:
                        continue
                    seen.add(key)
                    out.append({**t, "member": f["name"], "chamber": label, "district": f.get("district", ""),
                                "disclosed": f.get("filed", ""), "filing": f.get("url", "")})
        return out

    def counts(self) -> dict[str, Any]:
        h, s = self.data["house"].values(), self.data["senate"].values()
        return {
            "house_filings": len(h), "senate_filings": len(s),
            "unreadable_paper_filings": sum(1 for f in [*h, *s] if f.get("paper")),
            "trades": sum(len(f.get("trades", [])) for f in [*h, *s]),
        }


# ------------------------------------------------------------- sync ---------


class Syncer:
    """Downloads filings we haven't read yet, in the background."""

    def __init__(self, store: Store) -> None:
        self.store = store
        self.running = False
        self.progress = ""
        self._task: Optional[asyncio.Task] = None
        self._loop: Optional[asyncio.Task] = None

    @property
    def days(self) -> int:
        return max(30, min(int(SETTINGS.get("congress_days", 365) or 365), 365 * 4))

    def start(self, delay: float = 60) -> None:
        """Called once by the hub at startup: sync now-ish, then every N hours."""
        if not SETTINGS.get("congress_sync", True) or self._loop:
            return

        async def loop() -> None:
            await asyncio.sleep(delay)
            while True:
                await self.sync()
                await asyncio.sleep(float(SETTINGS.get("congress_sync_hours", 12) or 12) * 3600)

        self._loop = asyncio.get_running_loop().create_task(loop())

    def kick(self) -> None:
        """Start a sync now unless one is running (the tool calls this when the
        file is empty or old)."""
        if self.running:
            return
        try:
            self._task = asyncio.get_running_loop().create_task(self.sync())
        except RuntimeError:
            pass

    async def sync(self) -> None:
        if self.running:
            return
        self.running = True
        oldest = (date.today() - timedelta(days=self.days)).isoformat()
        t0 = time.time()
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(30, connect=8), headers=UA, follow_redirects=True) as c:
                for chamber, fn in (("house", self._sync_house), ("senate", self._sync_senate)):
                    try:
                        await fn(c, oldest)
                        self.store.data["errors"].pop(chamber, None)
                    except Exception as e:
                        log.warning("Congress trades: %s sync failed: %s", chamber, e)
                        self.store.data["errors"][chamber] = f"{type(e).__name__}: {e}"[:200]
            self.store.prune(oldest)
            self.store.data["synced_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
            self.store.save()
            log.info("Congress trades: synced in %.0f s (%s)", time.time() - t0, self.store.counts())
        finally:
            self.running = False
            self.progress = ""

    async def _read_all(self, chamber: str, todo: list[dict[str, Any]], read_one: Any) -> None:
        """Read filings 3 at a time, newest first, saving every 25."""
        todo.sort(key=lambda d: d.get("filed", ""), reverse=True)
        sem = asyncio.Semaphore(3)
        done = 0

        async def one(d: dict[str, Any]) -> None:
            nonlocal done
            async with sem:
                try:
                    d["trades"] = await read_one(d)
                except httpx.HTTPError as e:
                    log.info("Congress trades: couldn't read %s %s (%s)", chamber, d["id"], e)
                    return  # try again next sync
                except Exception as e:
                    log.info("Congress trades: %s %s unreadable (%s)", chamber, d["id"], e)
                    d["trades"], d["paper"] = [], True
                self.store.add(chamber, d)
                done += 1
                self.progress = f"{chamber}: {done} of {len(todo)} new filings read"
                if done % 25 == 0:
                    self.store.save()
                await asyncio.sleep(0.2)  # be polite to government servers

        await asyncio.gather(*(one(d) for d in todo))
        self.store.save()

    async def _sync_house(self, c: httpx.AsyncClient, oldest: str) -> None:
        years = sorted({int(oldest[:4]), date.today().year})
        filings: list[dict[str, Any]] = []
        for y in range(years[0], years[-1] + 1):
            r = await c.get(f"{HOUSE}/public_disc/financial-pdfs/{y}FD.zip")
            if r.status_code == 404:
                continue
            r.raise_for_status()
            with zipfile.ZipFile(io.BytesIO(r.content)) as z:
                name = next((n for n in z.namelist() if n.lower().endswith(".xml")), None)
                if not name:
                    continue
                filings += parse_house_index(z.read(name).decode("utf-8", "replace"))
        todo = []
        for f in filings:
            if f["filed"] < oldest or self.store.has("house", f["id"]):
                continue
            f["url"] = f"{HOUSE}/public_disc/ptr-pdfs/{f['year']}/{f['id']}.pdf"
            todo.append(f)

        async def read(f: dict[str, Any]) -> list[dict[str, str]]:
            r = await c.get(f["url"])
            r.raise_for_status()
            text = await asyncio.to_thread(pdf_text, r.content)
            if len(text.strip()) < 40:
                f["paper"] = True  # a scanned paper form: no text to read
                return []
            return parse_house_ptr(text)

        await self._read_all("house", todo, read)

    async def _senate_session(self, c: httpx.AsyncClient) -> str:
        """Tick the eFD 'I understand' box. Returns the CSRF token for searches."""
        home = f"{SENATE}/search/home/"
        r = await c.get(home)
        r.raise_for_status()
        m = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', r.text)
        if not m:
            raise LookupError("eFD agreement page changed (no CSRF token)")
        r = await c.post(home, data={"csrfmiddlewaretoken": m.group(1), "prohibition_agreement": "1"},
                         headers={"Referer": home})
        r.raise_for_status()
        token = next((v for k, v in c.cookies.items() if "csrf" in k.lower()), "") or m.group(1)
        return token

    async def _sync_senate(self, c: httpx.AsyncClient, oldest: str) -> None:
        token = await self._senate_session(c)
        start_us = datetime.strptime(oldest, "%Y-%m-%d").strftime("%m/%d/%Y 00:00:00")
        listed: list[dict[str, Any]] = []
        offset = 0
        while True:
            r = await c.post(f"{SENATE}/search/report/data/", headers={"Referer": f"{SENATE}/search/", "X-CSRFToken": token}, data={
                "start": str(offset), "length": "100", "report_types": "[11]", "filer_types": "[]",
                "submitted_start_date": start_us, "submitted_end_date": "", "candidate_state": "",
                "senator_state": "", "office_id": "", "first_name": "", "last_name": "",
                "csrfmiddlewaretoken": token,
            })
            r.raise_for_status()
            body = r.json()
            rows = body.get("data") or []
            listed += parse_senate_list(rows)
            offset += len(rows)
            if not rows or offset >= int(body.get("recordsFiltered") or body.get("recordsTotal") or 0):
                break
        todo = []
        for f in listed:
            if f["filed"] < oldest or self.store.has("senate", f["id"]):
                continue
            if f["paper"]:
                f["trades"] = []
                self.store.add("senate", f)
                continue
            todo.append(f)

        async def read(f: dict[str, Any]) -> list[dict[str, str]]:
            r = await c.get(f["url"], headers={"Referer": f"{SENATE}/search/"})
            r.raise_for_status()
            if "prohibition_agreement" in r.text:  # session ran out; agree again
                await self._senate_session(c)
                r = await c.get(f["url"], headers={"Referer": f"{SENATE}/search/"})
                r.raise_for_status()
            return parse_senate_ptr(r.text)

        await self._read_all("senate", todo, read)


STORE: Optional[Store] = None
SYNC: Optional[Syncer] = None


def init(cfg: dict[str, Any], path: Path = STORE_PATH) -> Syncer:
    """Called by the hub: read settings, open the store."""
    global STORE, SYNC
    for k in SETTINGS:
        if k in cfg:
            SETTINGS[k] = cfg[k]
    STORE = Store(path)
    SYNC = Syncer(STORE)
    return SYNC


# ------------------------------------------------------------- tool ---------


async def company_name(ticker: str) -> str:
    """The real company name for a ticker, from Yahoo (like get_price)."""
    from tools import _yahoo_chart

    try:
        meta = (await _yahoo_chart(ticker, "5d", "1d")).get("meta") or {}
        return meta.get("longName") or meta.get("shortName") or ""
    except Exception:
        return ""


def _who(t: dict[str, Any]) -> str:
    title = "Rep." if t["chamber"] == "House" else "Sen."
    where = f" ({t['district']})" if t.get("district") else ""
    return f"{title} {t['member']}{where}"


def filter_trades(trades: list[dict[str, Any]], ticker: str = "", member: str = "", action: str = "any",
                  days: int = 365) -> list[dict[str, Any]]:
    ticker = ticker.strip().upper().lstrip("$")
    member = member.strip().lower()
    since = (date.today() - timedelta(days=max(1, days))).isoformat()
    out = []
    for t in trades:
        if ticker and t.get("ticker", "") != ticker:
            continue
        if member and not all(w in t["member"].lower() for w in member.replace(",", " ").split()
                              if w not in ("rep", "rep.", "sen", "sen.", "senator", "representative", "congressman", "congresswoman")):
            continue
        if action == "buy" and not is_buy(t.get("type", "")):
            continue
        if action == "sell" and not is_sell(t.get("type", "")):
            continue
        if (t.get("traded") or t.get("disclosed") or "") < since:
            continue
        out.append(t)
    out.sort(key=lambda t: (t.get("traded") or "", t.get("disclosed") or ""), reverse=True)
    return out


async def politician_trades(ticker: str = "", member: str = "", action: str = "any", days: int = 365,
                            limit: int = 12) -> dict[str, Any]:
    if STORE is None or SYNC is None:
        init({})
    assert STORE is not None and SYNC is not None
    action = (action or "any").lower().strip()
    action = {"bought": "buy", "buys": "buy", "purchase": "buy", "sold": "sell", "sells": "sell", "sale": "sell"}.get(action, action)
    if action not in ("buy", "sell"):
        action = "any"
    days = max(1, min(int(days or 365), 365 * 4))
    limit = max(1, min(int(limit or 12), 30))
    ticker = (ticker or "").strip().upper().lstrip("$")

    counts = STORE.counts()
    stale = not STORE.data.get("synced_at")
    if stale or SYNC.running:
        SYNC.kick()
    found = filter_trades(STORE.all_trades(), ticker, member or "", action, days)

    out: dict[str, Any] = {}
    if ticker:
        out["ticker"] = ticker
        filed_as = Counter(t["asset"] for t in found if t.get("asset")).most_common(1)
        name = await company_name(ticker) or (filed_as[0][0] if filed_as else "")
        out["company"] = name or "unknown (say the ticker only; don't guess the company)"
    if member:
        out["member_search"] = member
    buys = [t for t in found if is_buy(t.get("type", ""))]
    sells = [t for t in found if is_sell(t.get("type", ""))]
    out["summary"] = {
        "trades_found": len(found),
        "purchases": len(buys),
        "sales": len(sells),
        "members": sorted({_who(t) for t in found}),
        "period": f"trades in the last {days} days",
    }
    out["trades"] = [
        {
            "who": _who(t),
            "chamber": t["chamber"],
            "ticker": t.get("ticker", ""),
            "asset": t.get("asset", ""),
            "type": t.get("type", ""),
            "owner": t.get("owner", ""),
            "traded": t.get("traded", ""),
            "disclosed": t.get("disclosed", ""),
            "amount": t.get("amount", ""),
        }
        for t in found[:limit]
    ]
    if len(found) > limit:
        out["more"] = f"{len(found) - limit} more not shown"
    if found and found[0].get("filing"):
        out["latest_filing"] = found[0]["filing"]

    status = f"Read {counts['house_filings']} House and {counts['senate_filings']} Senate filings"
    status += f", last synced {STORE.data['synced_at']}." if STORE.data.get("synced_at") else "."
    if SYNC.running:
        status += f" A sync is running now ({SYNC.progress or 'starting'}), so newer trades may be missing: say so."
    elif stale:
        status += " The first download has just started and takes a few minutes: tell John to ask again shortly."
    if STORE.data.get("errors"):
        status += " Last sync problems: " + "; ".join(f"{k}: {v}" for k, v in STORE.data["errors"].items())
    out["data_status"] = status
    out["source"] = "Official STOCK Act periodic transaction reports: House Clerk and Senate eFD."
    out["note"] = (
        "Members have up to 45 days to report, so recent trades may not show yet. Amounts are ranges set by law. "
        "'Spouse' or 'Child' means the trade was in a family member's account. Scanned paper filings can't be read. "
        "Educational use only: never suggest copying these trades."
    )
    return out


TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "politician_trades",
            "description": (
                "Stock trades by members of Congress (House and Senate), from their official STOCK Act "
                "disclosures: who bought or sold, when, and how much (a range). Use for 'who in Congress bought "
                "NVDA', 'politician trades', 'what has Pelosi traded', 'senators selling BMY'. Give a ticker, a "
                "member's name, or neither for the latest trades. Returns the real company name: use it, never guess."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "ticker": {"type": "string", "description": "Stock ticker, e.g. BMY or NVDA"},
                    "member": {"type": "string", "description": "Member's name, e.g. 'Pelosi' or 'Tommy Tuberville'"},
                    "action": {"type": "string", "enum": ["any", "buy", "sell"]},
                    "days": {"type": "integer", "description": "How far back, default 365"},
                    "limit": {"type": "integer", "description": "How many trades to list, default 12"},
                },
            },
        },
    },
]

FUNCTIONS = {"politician_trades": politician_trades}


def describe(args: dict[str, Any]) -> str:
    who = (args.get("ticker") or args.get("member") or "").strip()
    return f"Checking Congress trades: {who}" if who else "Checking the latest Congress trades"
