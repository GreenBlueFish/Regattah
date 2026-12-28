"""A sum of money that grows with Canadian inflation. Same rules as the Inflation balance phone app."""
import csv
import io
import time
from collections import Counter
from datetime import date

from fastapi import Form
from fastapi.responses import Response

from hub import App, fmt_day, today

from . import cpi
from .ledger import add_month, ledger, r2

app = App(__name__, "Inflation balance", "Your money, kept level with Canadian prices", order=10)
app.schema = """
CREATE TABLE IF NOT EXISTS entries(id INTEGER PRIMARY KEY, kind TEXT, amount REAL, date TEXT, note TEXT, created INTEGER);
CREATE TABLE IF NOT EXISTS cpi(month TEXT PRIMARY KEY, value REAL);
"""
MIN = "2016-02-01"
KINDS = {"in": "Put in", "out": "Took out", "set": "Set total"}


# Data

def rates():
    with app.db() as con:
        return {**cpi.built_in(), **{r["month"]: r["value"] for r in con.execute("SELECT * FROM cpi")}}


def entries():
    with app.db() as con:
        return [dict(r) for r in con.execute("SELECT * FROM entries")]


@app.job(hour="9,14,20", minute=5)
def check_cpi():
    fresh = cpi.download()
    with app.db() as con:
        con.executemany("INSERT OR REPLACE INTO cpi VALUES(?,?)", fresh.items())


# Wording

def cash(n):
    return ("−" if n < 0 else "") + f"${abs(n):,.2f}"


def sign(n):
    return ("+" if n > 0 else "") + cash(n)


def pct(n):
    return ("−" if round(n, 3) < 0 else "") + f"{abs(n) * 100:.1f}%"


def mon(m, short=False):
    return date.fromisoformat(m + "-01").strftime("%b %Y" if short else "%B %Y")


app._env.filters.update(cash=cash, sign=sign, pct=pct, mon=mon)
app._env.globals["KINDS"] = KINDS


def next_release(latest):
    m = add_month(latest, 1)
    day = cpi.RELEASES.get(m)
    if not day:
        return f"Next up: the {mon(m)} figure, usually published in the third week of {mon(add_month(m, 1))}."
    if today().isoformat() < day:
        return f"Next update: {mon(m)} inflation comes out {fmt_day(day)}."
    return f"{mon(m)} inflation came out {fmt_day(day)}. It shows up here once the Bank of Canada posts it."


def summary():
    c = rates()
    rows = ledger(entries(), c)
    latest = max(c)
    infl = r2(sum(x["change"] for x in rows if x["month"]))
    bal = rows[-1]["balance"] if rows else 0
    return dict(rows=rows, has=bool(rows), balance=bal, infl=infl, put_in=r2(bal - infl), latest=latest,
                year=c[latest] / c[add_month(latest, -12)] - 1, last=next((x for x in reversed(rows) if x["month"]), None),
                next=next_release(latest), cpi=c)


def chart(rows):
    """A stepped line, drawn here so the browser has nothing to do."""
    pts = [(date.fromisoformat(x["date"]).toordinal(), x["balance"]) for x in rows]
    if len(pts) < 2 or pts[0][0] == pts[-1][0]:
        return None
    W, H, a = 800, 180, pts[0][0]
    z = max(pts[-1][0], today().toordinal())
    hi, lo = max(b for _, b in pts), min(b for _, b in pts)
    pad = (hi - lo) * .08 or 1
    x = lambda t: round((t - a) / (z - a) * W, 1)  # noqa: E731
    y = lambda b: round(H - (b - lo + pad) / (hi - lo + 2 * pad) * H, 1)  # noqa: E731
    d = f"M0 {y(pts[0][1])}" + "".join(f"H{x(t)}V{y(b)}" for t, b in pts[1:]) + f"H{W}"
    return dict(line=d, hi=hi, lo=lo, start=mon(date.fromordinal(a).isoformat()[:7], True), end=mon(date.fromordinal(z).isoformat()[:7], True))


# Pages

def show(msg="", err="", form=None, edit=None, all=0, status=200):
    s = summary()
    c, latest = s["cpi"], s["latest"]
    months = sorted((m for m in c if m >= "2017-01"), reverse=True)
    if not all:
        months = months[:12]
    table = [(m, c[m], c[m] / c[add_month(m, -1)] - 1, c[m] / c[add_month(m, -12)] - 1) for m in months]
    form = form or dict(kind="in", amount="", date=today().isoformat(), note="")
    return app.render("inflation.html", status, msg=msg, err=err, form=form, edit=edit, all=all, table=table,
                      chart=chart(s["rows"]), min=MIN, max=today().isoformat(), **s)


@app.page()
def index(msg: str = "", edit: int = 0, all: int = 0):
    e = next((e for e in entries() if e["id"] == edit), None)
    return show(msg, form=e and dict(e, amount=f"{e['amount']:.2f}"), edit=e and e["id"], all=all)


def overdrawn(es):
    x = next((x for x in ledger(es, rates()) if x["balance"] < 0), None)
    return x and f"That would leave you at {cash(x['balance'])} on {fmt_day(x['date'])}. Lower the amount or change the date."


@app.action("/save")
def save(kind: str = Form("in"), amount: str = Form(""), date: str = Form(""), note: str = Form(""), id: int = Form(0)):
    form = dict(kind=kind, amount=amount, date=date, note=note)
    note = note.strip()[:80]
    es, err = entries(), ""
    old = next((e for e in es if e["id"] == id), None)
    try:
        a = r2(float(amount.replace("$", "").replace(",", "").replace(" ", "")))
    except (ValueError, OverflowError):
        a = -1
    if kind not in KINDS:
        err = "Pick put in, take out or set total."
    elif not 0 <= a or (a == 0 and kind != "set"):
        err = "Type an amount, like 2500 or 2500.50."
    elif a > 1e12:
        err = "That amount is too big to track."
    elif not cpi.is_day(date):
        err = "Pick a date."
    elif date > today().isoformat():
        err = "Pick today or an earlier date."
    elif date < MIN:
        err = "The rates here start in February 2016. Pick a later date."
    new = dict(kind=kind, amount=a, date=date, note=note, created=old["created"] if old else int(time.time() * 1000))
    err = err or overdrawn([e for e in es if e is not old] + [new])
    if err:
        return show(err=err, form=form, edit=old and old["id"], status=400)
    with app.db() as con:
        if old:
            con.execute("UPDATE entries SET kind=:kind, amount=:amount, date=:date, note=:note WHERE id=:id", dict(new, id=id))
        else:
            con.execute("INSERT INTO entries(kind,amount,date,note,created) VALUES(:kind,:amount,:date,:note,:created)", new)
    return app.back("Saved.")


@app.action("/delete")
def delete(id: int = Form(0)):
    err = overdrawn([e for e in entries() if e["id"] != id])
    if err:
        return show(err=err, status=400)
    with app.db() as con:
        con.execute("DELETE FROM entries WHERE id=?", (id,))
    return app.back("Entry deleted.")


@app.action("/check")
def check_now():
    before = max(rates())
    try:
        check_cpi()
    except Exception:
        return app.back("Couldn't reach the Bank of Canada. Using the figures already saved.")
    after = max(rates())
    return app.back(f"{mon(after)} inflation is in." if after > before else f"No new figure yet. {mon(after)} is still the latest.")


# Moving data between this and the phone app. Both use the same CSV.

HEADER = ["Date", "Type", "Note", "Monthly inflation %", "Change", "Balance"]


def parse_csv(text):
    rows = list(csv.reader(io.StringIO(text.strip())))
    if not rows or [h.strip() for h in rows[0]] != HEADER:
        raise ValueError("That isn't the phone app's CSV. In the app, go to History and tap Copy as CSV.")
    kinds, out = {v: k for k, v in KINDS.items()}, []
    for n, r in enumerate(rows[1:], 2):
        if not r or (len(r) > 1 and r[1] == "Inflation"):
            continue
        try:
            kind, note = kinds[r[1]], r[2]
            amount = r2(float(r[5]) if kind == "set" else abs(float(r[4])))
            if not cpi.is_day(r[0]) or not MIN <= r[0] <= today().isoformat() or not 0 <= amount <= 1e12:
                raise ValueError
        except (KeyError, IndexError, ValueError):
            raise ValueError(f"Line {n} couldn't be read, so nothing was imported.")
        if note[:1] == "'" and note[1:2] in "=+-@":  # the export's guard against spreadsheet formulas
            note = note[1:]
        out.append((kind, amount, r[0], note[:80]))
    return out


@app.action("/import")
def import_csv(text: str = Form(""), replace: int = Form(0)):
    try:
        incoming = parse_csv(text)
    except (ValueError, csv.Error) as e:
        return show(err=str(e), status=400)
    if not incoming:
        return show(err="There are no entries in that text.", status=400)
    have = [] if replace else entries()
    seen = Counter((e["kind"], e["amount"], e["date"], e["note"]) for e in have)
    new = []
    for i, e in enumerate(incoming):  # skip ones already here, but keep two genuine identical entries
        if seen[e] > 0:
            seen[e] -= 1
        else:
            new.append(dict(kind=e[0], amount=e[1], date=e[2], note=e[3], created=int(time.time() * 1000) + i))
    err = overdrawn(have + new)
    if err:
        return show(err=err, status=400)
    with app.db() as con:
        if replace:
            con.execute("DELETE FROM entries")
        con.executemany("INSERT INTO entries(kind,amount,date,note,created) VALUES(:kind,:amount,:date,:note,:created)", new)
    skipped = len(incoming) - len(new)
    return app.back(f"Imported {len(new)} {'entry' if len(new) == 1 else 'entries'}." + (f" {skipped} already here." if skipped else ""))


@app.router.get("/export.csv")
def export():
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(HEADER)
    for x in ledger(entries(), rates()):
        e = x["entry"]
        note = mon(x["month"]) if x["month"] else e["note"]
        w.writerow([x["date"], "Inflation" if x["month"] else KINDS[e["kind"]], "'" + note if note[:1] in tuple("=+-@") else note,
                    f"{x['rate'] * 100:.2f}" if x["month"] else "", f"{x['change']:.2f}", f"{x['balance']:.2f}"])
    return Response(out.getvalue(), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="inflation-balance.csv"'})


@app.card
def card():
    return app.card_html("inflation_card.html", **summary())
