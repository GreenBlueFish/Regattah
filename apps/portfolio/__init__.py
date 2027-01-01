"""What your investments are worth, and how a pretend set would have done beside them."""
import logging
import re
import time
from datetime import date as Date, datetime, timedelta

from fastapi import Form

from hub import App, fmt_day, now, prices, today

from . import book

log = logging.getLogger("portfolio")
app = App(__name__, "Portfolio", "Your real investments, and ones you're trying out", order=12)
app.schema = """
CREATE TABLE IF NOT EXISTS trades(id INTEGER PRIMARY KEY, book TEXT, kind TEXT, symbol TEXT, shares REAL,
    amount REAL, date TEXT, note TEXT, created INTEGER);
CREATE TABLE IF NOT EXISTS funds(symbol TEXT PRIMARY KEY, name TEXT, currency TEXT, updated TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS bars(symbol TEXT, day TEXT, close REAL, PRIMARY KEY(symbol, day));
CREATE TABLE IF NOT EXISTS events(symbol TEXT, day TEXT, kind TEXT, value REAL, PRIMARY KEY(symbol, day, kind));
"""  # shares are as bought, before later splits. amount is in Canadian dollars.
BOOKS = {"real": "Real", "pretend": "Pretend"}
START = "2010-01-01"   # how far back prices are fetched
FX = "CAD=X"           # Canadian dollars for one US dollar


def money(n):
    return ("−" if round(n, 2) < 0 else "") + f"${abs(n):,.2f}"


def sign(n):
    return ("+" if round(n, 2) > 0 else "") + money(n)


def pct(n):
    return ("−" if round(n, 3) < 0 else "+" if round(n, 3) > 0 else "") + f"{abs(n) * 100:.1f}%"


def count(n):
    return f"{n:,.4f}".rstrip("0").rstrip(".")


app._env.filters.update(money=money, sign=sign, pct=pct, count=count)
app._env.globals["BOOKS"] = BOOKS


# Prices

def update(symbol):
    d = prices.fetch(symbol, START)
    if symbol != FX and d["currency"] not in ("CAD", "USD"):
        raise ValueError(f"{symbol} trades in {d['currency'] or 'an unknown currency'}. Only Canadian and US dollars work here.")
    with app.db() as con:
        con.execute("INSERT INTO funds VALUES(?,?,?,?,NULL) ON CONFLICT(symbol) DO UPDATE SET name=excluded.name, "
                    "currency=excluded.currency, updated=excluded.updated, error=NULL", (symbol, d["name"], d["currency"], now().isoformat()))
        # Replace everything, because a split rewrites old prices.
        con.execute("DELETE FROM bars WHERE symbol=?", (symbol,))
        con.executemany("INSERT INTO bars VALUES(?,?,?)", [(symbol, b[0], b[1]) for b in d["bars"]])
        con.execute("DELETE FROM events WHERE symbol=?", (symbol,))
        con.executemany("INSERT OR REPLACE INTO events VALUES(?,?,?,?)",
                        [(symbol, day, k, v) for k in ("dividends", "splits") for day, v in d[k]])


def trades(name=None):
    with app.db() as con:
        return [dict(r) for r in con.execute("SELECT * FROM trades") if name in (None, r["book"])]


@app.job(day_of_week="mon-fri", hour="7,10,13,17", minute=10)
def update_all():
    """Returns the tickers that could not be updated."""
    symbols = sorted({t["symbol"] for t in trades()})
    if not symbols:
        return []
    bad = []
    for s in [FX] + symbols:
        try:
            update(s)
        except Exception as e:
            log.warning("Could not update %s: %s", s, e)
            bad.append(s)
            with app.db() as con:
                con.execute("UPDATE funds SET error=? WHERE symbol=?", (str(e)[:200] or type(e).__name__, s))
    if len(bad) == len(symbols) + 1:
        raise RuntimeError("No prices could be updated")
    return bad


def load(symbols):
    """-> ({symbol: fund}, US dollar rates)"""
    funds = {}
    with app.db() as con:
        for s in {*symbols, FX}:
            f = con.execute("SELECT * FROM funds WHERE symbol=?", (s,)).fetchone()
            if f:
                get = lambda sql: [tuple(r) for r in con.execute(sql, (s,))]  # noqa: E731, B023
                funds[s] = dict(f, bars=get("SELECT day, close FROM bars WHERE symbol=? ORDER BY day"),
                                dividends=get("SELECT day, value FROM events WHERE symbol=? AND kind='dividends' ORDER BY day"),
                                splits=get("SELECT day, value FROM events WHERE symbol=? AND kind='splits' ORDER BY day"))
    return funds, funds[FX]["bars"] if FX in funds else []


def ready(symbol):
    """Make sure there are fairly fresh prices for a fund. Old ones will do if the source is down."""
    funds, _ = load([symbol])
    for s in (symbol, FX):
        if s == FX and load([symbol])[0][symbol]["currency"] == "CAD":
            break
        f = funds.get(s)
        if f and now() - datetime.fromisoformat(f["updated"]) < timedelta(hours=1):
            continue
        try:
            update(s)
        except Exception as e:
            log.warning("Could not fetch %s: %s", s, e)
            if not f:
                raise


# Charts, drawn here so the browser has nothing to do

def draw(lines, height=200, zero=False):
    """lines: lists of (day, value). Returns SVG points for each, and labelled grid lines."""
    a, z = min(line[0][0] for line in lines), max(line[-1][0] for line in lines)
    a, z = Date.fromisoformat(a).toordinal(), Date.fromisoformat(z).toordinal()
    vals = [v for line in lines for _, v in line] + ([0] if zero else [])
    if z - a < 2:
        return None
    lo, hi = min(vals), max(vals)
    pad = (hi - lo) * .06 or 1
    lo, hi = lo - pad, hi + pad
    x = lambda d: round((Date.fromisoformat(d).toordinal() - a) / (z - a) * 800, 1)  # noqa: E731
    y = lambda v: round(height - (v - lo) / (hi - lo) * height, 1)  # noqa: E731

    def thin(line):
        step = len(line) // 400 + 1
        return line[:-1:step] + line[-1:]
    step = next(m * 10 ** e for e in range(-2, 10) for m in (1, 2, 5) if (hi - lo) / (m * 10 ** e) <= 5)
    first = int(lo // step) + 1
    grid = [(n * step, y(n * step)) for n in range(first, int(hi // step) + 1)]
    return dict(lines=[" ".join(f"{x(d)},{y(v)}" for d, v in thin(line)) for line in lines], grid=grid, start=min(line[0][0] for line in lines))


def books():
    """Everything the page shows for each set of investments."""
    out, every = {}, trades()
    funds, fx = load({t["symbol"] for t in every})
    for name, title in BOOKS.items():
        ts = [t for t in every if t["book"] == name]
        b = book.run(ts, funds, fx, today().isoformat())
        b.update(name=name, title=title, trades=sorted(ts, key=book.order, reverse=True), yearly=book.yearly(b["history"]))
        h = b["history"]
        b["chart"] = draw([[(d, w) for d, w, _, _ in h], [(d, p) for d, _, p, _ in h]], 180) if h else None
        out[name] = b
    return out, funds


def show(msg="", err="", form=None, edit=None, status=200):
    bs, funds = books()
    form = form or dict(book="real", kind="buy", symbol="", amount="", shares="", date=today().isoformat(), note="")
    both = book.compare(bs["real"]["history"], bs["pretend"]["history"])
    lines = both and both["lines"]
    return app.render("portfolio.html", status, msg=msg, err=err, form=form, edit=edit, books=list(bs.values()),
                      any=any(b["trades"] for b in bs.values()), failed=sorted(f["symbol"] for f in funds.values() if f["error"]),
                      index=any(s.startswith("^") for s in funds), both=both, ends=lines and [line[-1][1] / 100 for line in lines],
                      chart=lines and draw(lines, zero=True), min=START, max=today().isoformat())


@app.page()
def index(msg: str = "", edit: int = 0, book: str = "real", symbol: str = "", kind: str = "buy"):
    t = next((t for t in trades() if t["id"] == edit), None)
    if t:
        return show(msg, form=dict(t, amount=f"{t['amount']:.2f}", shares=repr(t["shares"])), edit=t["id"])
    return show(msg, form=dict(book=book if book in BOOKS else "real", kind="sell" if kind == "sell" else "buy", symbol=symbol[:15],
                               amount="", shares="", date=today().isoformat(), note=""))


def number(text):
    """A plain positive number, None if the box is empty, or 0 if it can't be read."""
    text = re.sub(r"[\s$,]", "", text)
    if not text:
        return None
    return float(text) if re.fullmatch(r"\d{1,11}(\.\d*)?|\.\d+", text) else 0


@app.action("/save")
def save(book_: str = Form("real", alias="book"), kind: str = Form("buy"), symbol: str = Form(""), amount: str = Form(""),
         shares: str = Form(""), all: int = Form(0), date: str = Form(""), note: str = Form(""), id: int = Form(0)):
    symbol = re.sub(r"\s", "", symbol).upper()
    form = dict(book=book_, kind=kind, symbol=symbol, amount=amount, shares=shares, all=all, date=date, note=note)
    every = trades()
    old = next((t for t in every if t["id"] == id), None)
    if id and not old:
        return app.back("That entry was already deleted.")
    a, n = number(amount), number(shares)
    sell_all = bool(all) and kind == "sell"

    def stop(err):
        return show(err=err, form=form, edit=old and old["id"], status=400)
    try:
        ok_date = Date.fromisoformat(date).isoformat() == date
    except ValueError:
        ok_date = False
    if book_ not in BOOKS or kind not in ("buy", "sell"):
        return stop("Pick real or pretend, and bought or sold.")
    if not re.fullmatch(r"[A-Z0-9^][A-Z0-9.^-]{0,14}", symbol):
        return stop("Type a ticker, like VOO or XIU.TO.")
    if a == 0 or (n == 0 and not sell_all):
        return stop("Type amounts as plain numbers, like 1000 or 12.5.")
    if a is None and n is None and not sell_all:
        return stop("Type how much money or how many shares. Either one is enough.")
    if not ok_date or not START <= date <= today().isoformat():
        return stop(f"Pick a date from {fmt_day(START)} to today.")
    try:
        ready(symbol)
    except prices.NotFound:
        return stop(f"Couldn't find {symbol}. Anything listed in Toronto ends in .TO.")
    except ValueError as e:
        return stop(str(e))
    except Exception:
        return stop("The price source didn't answer. Try again in a few minutes.")
    funds, fx = load({t["symbol"] for t in every} | {symbol})
    fund = funds[symbol]
    price = book.paid(fund, fx, date)
    if not price:
        return stop(f"There's no price for {symbol} on {fmt_day(date)}. Its prices start {fmt_day(fund['bars'][0][0])}.")
    each, day = price
    if Date.fromisoformat(date) - Date.fromisoformat(day) > timedelta(days=7):
        return stop(f"The latest price for {symbol} is from {fmt_day(day)}, which is too old to use. Try again later.")
    others = [t for t in every if t["book"] == book_ and t is not old]
    if sell_all:
        n = book.shares_held(others, funds, symbol, date) / book.split_factor(fund, date)
        if n <= 1e-9:
            return stop(f"You didn't have any {symbol} on {fmt_day(date)}.")
    if n is None:
        n = a / each
    elif a is None:
        a = n * each
    elif not .8 < a / n / each < 1.25:
        return stop(f"Those work out to {money(a / n)} a share, but {symbol} was about {money(each)} in Canadian dollars. Check both numbers.")
    new = dict(book=book_, kind=kind, symbol=symbol, shares=n, amount=round(a, 2), date=date, note=note.strip()[:80],
               created=old["created"] if old else int(time.time() * 1000))
    for check in [others + [new]] + ([[t for t in every if t["book"] == old["book"] and t is not old]] if old and old["book"] != book_ else []):
        bad = book.oversold(check, funds)
        if bad:
            return stop(f"That would mean selling more {bad['symbol']} on {fmt_day(bad['date'])} than you had.")
    with app.db() as con:
        if old:
            con.execute("UPDATE trades SET book=:book, kind=:kind, symbol=:symbol, shares=:shares, amount=:amount, date=:date, note=:note WHERE id=:id", dict(new, id=id))
        else:
            con.execute("INSERT INTO trades(book,kind,symbol,shares,amount,date,note,created) VALUES(:book,:kind,:symbol,:shares,:amount,:date,:note,:created)", new)
    msg = f"Saved: {'bought' if kind == 'buy' else 'sold'} {count(n)} {symbol} for {money(a)}."
    if day != date and (number(amount) is None or number(shares) is None):
        msg += f" There was no price for {fmt_day(date)} yet, so it used {fmt_day(day)}'s."
    return app.back(msg)


@app.action("/delete")
def delete(id: int = Form(0)):
    every = trades()
    old = next((t for t in every if t["id"] == id), None)
    if old:
        bad = book.oversold([t for t in every if t["book"] == old["book"] and t is not old], load({t["symbol"] for t in every})[0])
        if bad:
            return show(err=f"Delete the sale on {fmt_day(bad['date'])} first. It sold some of these shares.", status=400)
        with app.db() as con:
            con.execute("DELETE FROM trades WHERE id=?", (id,))
    return app.back("Entry deleted.")


@app.action("/refresh")
def refresh():
    try:
        bad = update_all()
    except RuntimeError as e:
        return app.back(f"{e}. Showing the last ones.")
    return app.back(f"Couldn't update {', '.join(bad)}." if bad else "Prices updated.")


@app.card
def card():
    return app.card_html("portfolio_card.html", books=[b for b in books()[0].values() if b["trades"]])
