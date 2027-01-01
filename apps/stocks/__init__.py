"""Tickers you follow, and a short list each weekday morning of the ones that did something unusual."""
import json
import logging
import re

from fastapi import Form

from hub import App, now, prices as sources, today

log = logging.getLogger("stocks")
app = App(__name__, "Stocks", "Stocks and index funds you follow, and a morning list", order=20)
app.schema = """
CREATE TABLE IF NOT EXISTS tickers(symbol TEXT PRIMARY KEY, name TEXT, currency TEXT, updated TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS bars(symbol TEXT, day TEXT, close REAL, volume INTEGER, PRIMARY KEY(symbol, day));
CREATE TABLE IF NOT EXISTS mornings(day TEXT PRIMARY KEY, rows TEXT);
"""

# What puts a stock on the morning list. Change these to taste.
DAY_MOVE = .03       # moved this much in a day
WEEK_MOVE = .07      # or this much in five trading days
BUSY = 2             # or traded this many times its usual volume


def pct(n):
    return ("−" if round(n, 3) < 0 else "+" if round(n, 3) > 0 else "") + f"{abs(n) * 100:.1f}%"


def price(n):
    return f"{n:,.2f}" if n >= 1 else f"{n:.4f}"


app._env.filters.update(pct=pct, price=price)


def update(symbol):
    d = sources.fetch(symbol)
    with app.db() as con:
        con.execute("INSERT INTO tickers VALUES(?,?,?,?,NULL) ON CONFLICT(symbol) DO UPDATE SET name=excluded.name, "
                    "currency=excluded.currency, updated=excluded.updated, error=NULL",
                    (symbol, d["name"], d["currency"], now().isoformat()))
        # Replace everything, because a split rewrites old prices.
        con.execute("DELETE FROM bars WHERE symbol=?", (symbol,))
        con.executemany("INSERT INTO bars VALUES(?,?,?,?)", [(symbol, *b) for b in d["bars"]])


def update_all():
    """Returns the symbols that could not be updated."""
    with app.db() as con:
        symbols = [r["symbol"] for r in con.execute("SELECT symbol FROM tickers")]
    bad = []
    for s in symbols:
        try:
            update(s)
        except Exception as e:
            log.warning("Could not update %s: %s", s, e)
            bad.append(s)
            with app.db() as con:
                con.execute("UPDATE tickers SET error=? WHERE symbol=?", (str(e)[:200] or type(e).__name__, s))
    return bad


def look(symbol, name, currency, bars, error=None):
    """Work out the changes for one stock, and why it might be worth a look."""
    closes = [b[1] for b in bars]
    back = lambda n: closes[-1] / closes[-1 - n] - 1 if len(closes) > n else None  # noqa: E731
    r = dict(symbol=symbol, name=name, currency=currency, error=error, close=closes[-1], day=bars[-1][0],
             d1=back(1), d5=back(5), d21=back(21), why=[])
    if r["d1"] is not None and abs(r["d1"]) >= DAY_MOVE:
        r["why"].append(f"{'Up' if r['d1'] > 0 else 'Down'} {abs(r['d1']) * 100:.1f}% in a day")
    if r["d5"] is not None and abs(r["d5"]) >= WEEK_MOVE:
        r["why"].append(f"{'Up' if r['d5'] > 0 else 'Down'} {abs(r['d5']) * 100:.1f}% over five trading days")
    if len(closes) >= 200:
        if closes[-1] >= max(closes):
            r["why"].append("Highest close in a year")
        elif closes[-1] <= min(closes):
            r["why"].append("Lowest close in a year")
    vols = [b[2] for b in bars[-21:-1]]
    if len(vols) == 20 and sum(vols) and bars[-1][2] >= BUSY * sum(vols) / 20:
        r["why"].append(f"Traded {bars[-1][2] / (sum(vols) / 20):.1f} times its usual volume")
    line = closes[-64:]
    lo, hi = min(line), max(line)
    r["spark"] = " ".join(f"{i * 100 / max(1, len(line) - 1):.1f},{27 - (c - lo) / ((hi - lo) or 1) * 24:.1f}" for i, c in enumerate(line))
    return r


def table():
    with app.db() as con:
        ts = con.execute("SELECT * FROM tickers ORDER BY symbol").fetchall()
        rows = []
        for t in ts:
            bars = [tuple(b) for b in con.execute("SELECT day, close, volume FROM bars WHERE symbol=? ORDER BY day", (t["symbol"],))]
            if bars:
                rows.append(look(t["symbol"], t["name"], t["currency"], bars, t["error"]))
            else:
                rows.append(dict(symbol=t["symbol"], name=t["name"], close=None, error=t["error"], why=[], d1=None))
    return rows


def worth(rows):
    return sorted((r for r in rows if r["why"]), key=lambda r: -abs(r["d1"] or 0))


@app.job(day_of_week="mon-fri", hour=7, minute=30)
def morning():
    bad = update_all()
    rows = table()
    if not rows:
        return
    if len(bad) == len(rows):
        raise RuntimeError("No prices could be updated")
    with app.db() as con:
        con.execute("INSERT OR REPLACE INTO mornings VALUES(?,?)", (today().isoformat(), json.dumps(worth(rows))))


@app.page()
def index(msg: str = ""):
    rows = table()
    with app.db() as con:
        days = [r["day"] for r in con.execute("SELECT day FROM mornings ORDER BY day DESC LIMIT 30")]
    return app.render("stocks.html", msg=msg, rows=rows, list=worth(rows), days=days)


@app.page("/morning/{day}")
def past(day: str):
    with app.db() as con:
        r = con.execute("SELECT rows FROM mornings WHERE day=?", (day,)).fetchone()
    if not r:
        return app.back("There's no list for that day.")
    return app.render("morning.html", list=json.loads(r["rows"]), day=day)


@app.action("/add")
def add(symbols: str = Form("")):
    want = list(dict.fromkeys(s for s in re.split(r"[\s,;]+", symbols.upper()) if s))[:20]
    if not want:
        return app.back("Type a ticker, like SHOP.TO or AAPL.")
    good, wrong, later = [], [], []
    for s in want:
        if not re.fullmatch(r"[A-Z0-9^][A-Z0-9.^=-]{0,14}", s):
            wrong.append(s[:15])
            continue
        try:
            update(s)
            good.append(s)
        except sources.NotFound:
            wrong.append(s)
        except Exception as e:
            log.warning("Could not fetch %s: %s", s, e)
            later.append(s)
            with app.db() as con:
                con.execute("INSERT OR IGNORE INTO tickers VALUES(?,?,'',NULL,'No prices yet')", (s, s))
    msg = []
    if good:
        msg.append(f"Following {', '.join(good)}.")
    if wrong:
        msg.append(f"Couldn't find {', '.join(wrong)}. Toronto stocks end in .TO.")
    if later:
        msg.append(f"Added {', '.join(later)}, but the price source didn't answer. It tries again at the next update.")
    return app.back(" ".join(msg))


@app.action("/remove")
def remove(symbol: str = Form("")):
    with app.db() as con:
        con.execute("DELETE FROM tickers WHERE symbol=?", (symbol,))
        con.execute("DELETE FROM bars WHERE symbol=?", (symbol,))
    return app.back(f"Stopped following {symbol[:15]}.")


@app.action("/refresh")
def refresh():
    bad = update_all()
    return app.back(f"Couldn't update {', '.join(bad)}." if bad else "Prices updated.")


@app.card
def card():
    rows = table()
    first = worth(rows)
    rest = [r for r in rows if not r["why"]]
    return app.card_html("stocks_card.html", rows=(first + rest)[:8], more=max(0, len(rows) - 8), count=len(first))
