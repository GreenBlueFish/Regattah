"""The interest maths.

Rates are yearly, compounded on the 1st of every month. The interest is a twelfth of the yearly rate,
on whatever the balance is when the month ends, at whatever the rate is then. The day that money moved
or the rate changed within the month makes no difference. On the 1st, last month's interest is added
before anything else dated that day.

Money is counted in cents, but interest keeps ten decimal places of a cent instead of being rounded each
month. Pages round to two decimals only when they show an amount. No floats are involved.
"""
from datetime import date
from fractions import Fraction


PLACES = 10 ** 10
HALF = Fraction(1, 2)


def next_month(d):
    return date(d.year + d.month // 12, d.month % 12 + 1, 1)


def interest(balance, rate):
    """One month's interest in cents, with its decimals."""
    return Fraction(round(balance * (rate or 0) / Fraction(1200) * PLACES), PLACES)


def ledger(entries, today):
    """entries: dicts with kind ("in", "out", "rate"), amount (cents), rate (percent, as text), date, created.

    Returns (rows oldest first, rate now or None). Interest rows have a month, the one they were earned in.
    """
    es = sorted(entries, key=lambda e: (e["date"], e["created"]))
    rows, bal, rate, i = [], 0, None, 0
    if not es:
        return rows, rate
    month = date.fromisoformat(es[0]["date"]).replace(day=1)
    while True:
        end = next_month(month)
        while i < len(es) and es[i]["date"] < end.isoformat():
            e, change = es[i], 0
            if e["kind"] == "rate":
                rate = Fraction(e["rate"])
            else:
                change = e["amount"] if e["kind"] == "in" else -e["amount"]
                bal += change
                if e["kind"] == "out" and abs(bal) <= HALF:
                    bal = 0                        # took out everything the page showed, so drop the hidden fraction
            rows.append(dict(entry=e, month=None, date=e["date"], change=change, balance=bal, rate=rate))
            i += 1
        if end > today:
            return rows, rate
        change = interest(bal, rate)
        if change:
            bal += change
            rows.append(dict(entry=None, month=month.isoformat(), date=end.isoformat(), change=change, balance=bal, rate=rate))
        month = end


def years(entries, today):
    """The effective annual rate for each calendar year, oldest first, from its finished months.

    It multiplies the months' growth together, so it depends only on the rates and not on when money
    moved. A year with fewer than 12 months counted is scaled up to a full year at the same pace.
    """
    money = min((e["date"] for e in entries if e["kind"] == "in"), default=None)
    if money is None:
        return []
    rates = sorted((e for e in entries if e["kind"] == "rate"), key=lambda e: (e["date"], e["created"]))
    out, month = {}, date.fromisoformat(money).replace(day=1)
    while next_month(month) <= today:
        end = next_month(month)
        rate = next((float(e["rate"]) for e in reversed(rates) if e["date"] < end.isoformat()), 0)
        y = out.setdefault(month.year, dict(year=month.year, start=month, growth=1.0, months=0))
        y["growth"] *= 1 + rate / 1200
        y["months"] += 1
        month = end
    for y in out.values():
        y["effective"] = (y["growth"] ** (12 / y["months"]) - 1) * 100
    return list(out.values())
