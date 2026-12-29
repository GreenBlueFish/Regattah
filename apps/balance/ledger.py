"""The interest maths.

Rates are yearly, compounded monthly: a full calendar month earns a twelfth of the yearly rate, and
that interest joins the balance at the end of the month. When money moves or the rate changes partway
through a month, each day earns its share of that month at that day's balance and rate.

Money is whole cents and rates are exact fractions, so nothing drifts over the years.
"""
import calendar
import math
from datetime import date, timedelta
from fractions import Fraction


def cents(x):
    """Round half up to a whole cent."""
    return math.floor(x + Fraction(1, 2))


def ledger(entries, today):
    """entries: dicts with kind ("in", "out", "rate"), amount (cents), rate (percent, as text), date, created.

    Returns (rows oldest first, interest earned so far this month in cents, rate now or None).
    """
    es = sorted(entries, key=lambda e: (e["date"], e["created"]))
    rows, bal, rate, i = [], 0, None, 0
    if not es:
        return rows, 0, rate
    start = date.fromisoformat(es[0]["date"]).replace(day=1)
    while True:
        length = calendar.monthrange(start.year, start.month)[1]
        end = start + timedelta(days=length)      # the first of next month
        stop = min(end, today)                    # today hasn't finished, so it hasn't earned yet
        earned, day, used = Fraction(0), start, []

        def earn(until):
            nonlocal earned, day
            days = (until - day).days
            if days > 0:
                if bal and rate is not None:
                    earned += bal * rate / 1200 * Fraction(days, length)
                    if rate not in used:
                        used.append(rate)
                day = until

        while i < len(es) and date.fromisoformat(es[i]["date"]) < end:
            e = es[i]
            earn(min(date.fromisoformat(e["date"]), stop))
            change = 0
            if e["kind"] == "rate":
                rate = Fraction(e["rate"])
            else:
                change = e["amount"] if e["kind"] == "in" else -e["amount"]
                bal += change
            rows.append(dict(entry=e, date=e["date"], change=change, balance=bal, rates=[]))
            i += 1
        earn(stop)
        if end > today:
            return rows, cents(earned), rate
        change = cents(earned)
        if change:
            bal += change
            rows.append(dict(entry=None, date=(end - timedelta(days=1)).isoformat(), change=change, balance=bal, rates=used))
        start = end
