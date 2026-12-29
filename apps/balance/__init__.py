"""What your money is worth now, from the deposits, withdrawals and interest rates you type in."""
import math
import re
import time
from datetime import date as Date
from decimal import Decimal, InvalidOperation

from fastapi import Form

from hub import App, fmt_day, today

from .ledger import HALF, interest, ledger, next_month, years

app = App(__name__, "Balance", "Your money, with interest compounded monthly", order=10)
app.schema = """
CREATE TABLE IF NOT EXISTS entries(
    id INTEGER PRIMARY KEY, kind TEXT, amount INTEGER, rate TEXT, date TEXT, note TEXT, created INTEGER);
"""  # amount is in cents. rate is the yearly percent as typed.
KINDS = {"in": "Put in", "out": "Took out", "rate": "Rate change"}
MIN = "1970-01-01"


def entries():
    with app.db() as con:
        return [dict(r) for r in con.execute("SELECT * FROM entries")]


def shown(c):
    """An amount rounded to a whole cent, for showing only."""
    n = math.floor(abs(c) + HALF)
    return -n if c < 0 else n


def cash(c):
    c = shown(c)
    return ("−" if c < 0 else "") + f"${abs(c) // 100:,}.{abs(c) % 100:02d}"


def sign(c):
    return ("+" if shown(c) > 0 else "") + cash(c)


def pct(r):
    return f"{float(r):.4f}".rstrip("0").rstrip(".") + "%"


def month(d):
    return Date.fromisoformat(d).strftime("%B %Y")


app._env.filters.update(cash=cash, sign=sign, pct=pct, month=month)
app._env.globals["KINDS"] = KINDS


def by_year(es, rows):
    """Newest first: the effective rate, and the interest earned in that year's months."""
    out = years(es, today())
    for y in out:
        y["interest"] = sum(r["change"] for r in rows if r["month"] and r["month"][:4] == str(y["year"]))
        y["label"] = "" if y["months"] == 12 else "so far" if y["year"] == today().year else f"from {y['start']:%B}"
    return out[::-1]


def summary():
    es = entries()
    rows, rate = ledger(es, today())
    bal = rows[-1]["balance"] if rows else 0
    put_in = sum(r["change"] for r in rows if r["entry"])
    first_rate = min((e["date"] for e in es if e["kind"] == "rate"), default=None)
    first_money = min((e["date"] for e in es if e["kind"] == "in"), default=None)
    # A rate only has to be there by the end of the month the money arrived in.
    return dict(rows=rows, years=by_year(es, rows), has=bool(es), balance=bal, put_in=put_in, interest=bal - put_in, rate=rate,
                coming=interest(bal, rate), due=next_month(today()).isoformat(), first_rate=first_rate, first_money=first_money,
                gap=bool(first_money and (not first_rate or first_rate[:7] > first_money[:7])))


def chart(rows, balance):
    """A stepped line, drawn here so the browser has nothing to do."""
    pts = [(Date.fromisoformat(r["date"]).toordinal(), float(r["balance"])) for r in rows if r["change"]]
    if not pts:
        return None
    a, z = pts[0][0], today().toordinal()
    if z - a < 2:
        return None
    pts.append((z, float(balance)))
    W, H = 800, 180
    hi, lo = max(b for _, b in pts), min(b for _, b in pts)
    pad = (hi - lo) * .08 or 1
    x = lambda t: round((t - a) / (z - a) * W, 1)  # noqa: E731
    y = lambda b: round(H - (b - lo + pad) / (hi - lo + 2 * pad) * H, 1)  # noqa: E731
    line = f"M0 {y(pts[0][1])}" + "".join(f"H{x(t)}V{y(b)}" for t, b in pts[1:])
    return dict(line=line, hi=hi, lo=lo, start=Date.fromordinal(a).isoformat())


def show(msg="", err="", form=None, edit=None, all=0, status=200):
    s = summary()
    form = form or dict(kind="in", amount="", rate="", date=today().isoformat(), note="")
    return app.render("balance.html", status, msg=msg, err=err, form=form, edit=edit, all=all,
                      chart=chart(s["rows"], s["balance"]), min=MIN, max=today().isoformat(), **s)


@app.page()
def index(msg: str = "", edit: int = 0, kind: str = "in", all: int = 0):
    e = next((e for e in entries() if e["id"] == edit), None)
    if e:
        form = dict(e, amount=f"{e['amount'] / 100:.2f}" if e["amount"] is not None else "", rate=e["rate"] or "")
        return show(msg, form=form, edit=e["id"], all=all)
    return show(msg, form=dict(kind=kind if kind in KINDS else "in", amount="", rate="", date=today().isoformat(), note=""), all=all)


def number(text):
    """A plain non-negative number, or None."""
    text = re.sub(r"[\s$,%]", "", text)
    if not re.fullmatch(r"\d{1,12}(\.\d*)?|\.\d+", text):
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def overdrawn(es):
    r = next((r for r in ledger(es, today())[0] if r["balance"] < 0), None)
    return r and (f"That would leave you at {cash(r['balance'])} on {fmt_day(r['date'])}. Lower the amount or change the date. "
                  "A month's interest can be taken out from the first of the next month.")


@app.action("/save")
def save(kind: str = Form("in"), amount: str = Form(""), rate: str = Form(""), date: str = Form(""),
         note: str = Form(""), id: int = Form(0)):
    form = dict(kind=kind, amount=amount, rate=rate, date=date, note=note)
    es, err = entries(), ""
    old = next((e for e in es if e["id"] == id), None)
    if id and not old:
        return app.back("That entry was already deleted.")
    first = not es
    a, p = number(amount), number(rate)
    try:
        ok_date = Date.fromisoformat(date).isoformat() == date
    except ValueError:
        ok_date = False
    wants_rate = kind == "rate" or first
    if kind not in KINDS or (first and kind != "in"):
        err = "Start by putting money in." if first else "Pick put in, take out or rate change."
    elif kind != "rate" and (a is None or round(a * 100) == 0 or a > 10 ** 10):
        err = "Type an amount, like 1000 or 1000.50."
    elif wants_rate and (p is None or p > 100):
        err = "Type the yearly rate as a percent, like 4.9."
    elif not ok_date:
        err = "Pick a date."
    elif date > today().isoformat():
        err = "Pick today or an earlier date."
    elif date < MIN:
        err = "Pick a date after 1970."
    elif kind == "rate" and any(e["kind"] == "rate" and e["date"] == date and e is not old for e in es):
        err = f"There's already a rate for {fmt_day(date)}. Edit that one in the history instead."
    if err:
        return show(err=err, form=form, edit=old and old["id"], status=400)
    t = int(time.time() * 1000)
    base = dict(date=date, note=note.strip()[:80])
    if kind == "rate":
        new = [dict(base, kind="rate", amount=None, rate=str(p), created=t)]
    else:
        new = [dict(base, kind=kind, amount=int(round(a * 100)), rate=None, created=t)]
        if first:
            new.insert(0, dict(kind="rate", amount=None, rate=str(p), date=date, note="", created=t - 1))
    if old:
        new[0]["created"] = old["created"]
    err = overdrawn([e for e in es if e is not old] + new)
    if err:
        return show(err=err, form=form, edit=old and old["id"], status=400)
    with app.db() as con:
        if old:
            con.execute("UPDATE entries SET kind=:kind, amount=:amount, rate=:rate, date=:date, note=:note WHERE id=:id", dict(new[0], id=id))
        else:
            con.executemany("INSERT INTO entries(kind,amount,rate,date,note,created) VALUES(:kind,:amount,:rate,:date,:note,:created)", new)
    return app.back("Saved.")


@app.action("/delete")
def delete(id: int = Form(0)):
    err = overdrawn([e for e in entries() if e["id"] != id])
    if err:
        return show(err=err, status=400)
    with app.db() as con:
        con.execute("DELETE FROM entries WHERE id=?", (id,))
    return app.back("Entry deleted.")


@app.card
def card():
    return app.card_html("balance_card.html", **summary())
