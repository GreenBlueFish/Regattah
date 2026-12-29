"""The interest maths.

Rates are yearly, compounded monthly: a full calendar month earns a twelfth of the yearly rate, and
that interest joins the balance on the first of the next month, before anything else that day. When money moves or the rate changes partway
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
            rows.append(dict(entry=None, date=end.isoformat(), month=start.isoformat(), change=change, balance=bal, rates=used))
        start = end


def years(entries, today):
    """The effective annual rate for each calendar year, oldest first.

    It multiplies the months' growth together, so it depends only on the rates and not on when money
    moved. A year that is only partly covered is scaled up to a full year at the same pace.
    """
    money = min((e["date"] for e in entries if e["kind"] == "in"), default=None)
    if money is None:
        return []
    rates = [(date.fromisoformat(e["date"]), float(e["rate"])) for e in
             sorted((e for e in entries if e["kind"] == "rate"), key=lambda e: (e["date"], e["created"]))]
    out, day = {}, date.fromisoformat(money)
    while day < today:
        length = calendar.monthrange(day.year, day.month)[1]
        stop = min(day.replace(day=1) + timedelta(days=length), today)
        total = 0                                  # rate times days, for the days covered this month
        for d in range((stop - day).days):
            now = day + timedelta(days=d)
            total += next((r for since, r in reversed(rates) if since <= now), 0)
        days = (stop - day).days
        y = out.setdefault(day.year, dict(year=day.year, start=day, growth=1.0, months=0.0))
        y["growth"] *= (1 + total / days / 1200) ** (days / length)
        y["months"] += days / length
        y["end"] = stop
        day = stop
    for y in out.values():
        y["effective"] = (y["growth"] ** (12 / y["months"]) - 1) * 100
        y["full"] = y["start"] == date(y["year"], 1, 1) and y["end"] == date(y["year"] + 1, 1, 1)
    return list(out.values())
