# Politician trades: what members of Congress bought and sold

Ask Striker Eureka about politicians' stock trades and it answers with real
names, dates and amounts from the official disclosures, instead of telling
you where to look.

| Say or type | What Striker does |
|---|---|
| "Who in Congress bought BMY?" | every House and Senate trade in BMY in the last year, buys and sells |
| "Which senators sold Nvidia this year?" | trades in NVDA, sales only |
| "What has Pelosi traded lately?" | one member's recent trades |
| "Show me the latest politician trades" | the newest trades across Congress |
| "Look into that for me" (after any of these) | stays with Striker (it used to drift back to Gipsy) |

You can also open `http://127.0.0.1:8765/api/congress-trades?ticker=BMY` in a
browser to see exactly what Striker sees.

## How it works, step by step

### 1. The law that makes this data public

The **STOCK Act** (2012) says every member of Congress has to report each
stock trade by themselves, their spouse or their dependent children within
45 days. Each report is a **Periodic Transaction Report (PTR)**. They're
free and public, with no account or API key.

What the law asks for shapes what you get:

* **Dates:** the day of the trade and the day it was disclosed. The gap can be up to 45 days, so "nobody bought it this week" might just mean nobody has reported yet.
* **Amounts are ranges** like "$1,001 - $15,000", never exact numbers.
* **Owner:** "Spouse" or "Child" means it was a family member's account, reported under the member's name.

### 2. Where the hub reads them

| Chamber | Where | What the hub does |
|---|---|---|
| House | The Clerk of the House (`disclosures-clerk.house.gov`) | Downloads the yearly index (a zip with an XML list of every filing), keeps the PTRs, then downloads each PTR's PDF and reads the trade lines out of it with `pypdf` (already installed for Projects). |
| Senate | The Senate's eFD site (`efdsearch.senate.gov`) | Ticks the "I understand the prohibitions" box like you would in a browser, asks the search for PTRs as JSON, then reads the table of trades on each report's page. |

A House trade line inside the PDF looks like this:

```
SP Bristol-Myers Squibb Company (BMY) [ST] P 03/14/2026 03/20/2026 $1,001 - $15,000
```

That's owner (SP = spouse), asset, ticker, asset type (ST = stock), P/S/E
(purchase, sale, exchange), trade date, notification date and amount. A
regular expression in `politicians.py` (`_HOUSE_ROW`) picks those apart.

Some trades have no ticker (Treasury bills, bonds, private funds, a house).
They still show up when you ask about a member, just not for a ticker.

Old **paper** filings are scanned images with no text inside, so they're
skipped (about 1 in 8). The tool says how many it couldn't read.

### 3. Why it syncs in the background

Reading a year of filings means downloading about 700 reports (535 House
PDFs and 157 Senate pages when this was built, about 6,000 trades). That
took about 75 seconds on a fast connection and could take a few minutes at
home, far too long to make you wait mid-chat. So:

1. A minute after the hub starts, it downloads the filings it hasn't read yet (newest first) and saves the trades to `congress_trades.json` in the hub folder.
2. Every 12 hours it does the same again, and only new filings get downloaded.
3. The `politician_trades` tool answers straight from that file, so it's instant.

On the very first run Striker may say the download is still going. Ask
again in a few minutes. To start a sync by hand:
`POST http://127.0.0.1:8765/api/congress-trades/sync`.

### 4. Real company names, not guesses

In the screenshot that started this, Striker called BMY "Boehringer
Ingelheim". BMY is **Bristol-Myers Squibb**. A small local model has no
way to check that from memory, so:

* the tool looks the ticker up on Yahoo Finance (same source as `get_price`) and returns the real name, falling back to the name written in the filing;
* if neither knows the ticker, the tool tells the model to say the ticker only;
* Striker's prompt and the shared prompt in `agents.json` now say "never guess what a ticker stands for".

### 5. Routing

New keywords for Striker in `agents.json`: congress, senator, politician,
lawmaker, STOCK Act, Pelosi and friends. Gipsy also got the tool, in case
it answers.

The router also learned that short asks pointing back at the last answer
("look into that for me", "can you check it?") belong to whoever answered
last. In the screenshot, that message went to Gipsy, who had no tool for it.

## Settings (config.json)

| Setting | Default | What it does |
|---|---|---|
| `congress_sync` | `true` | Turn the background download on or off |
| `congress_days` | `365` | How many days of filings to keep (30 to about 1,460) |
| `congress_sync_hours` | `12` | How often to look for new filings |

## Limits

* Educational use only. Striker won't tell you to copy anyone's trades.
* Data is only as fresh as the filings, which can be 45 days late.
* If either government site changes its layout, that chamber's sync fails and the tool says so (`data_status`). The other chamber keeps working.
