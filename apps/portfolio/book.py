"""The maths for one set of investments. Everything comes out in Canadian dollars.

Shares are kept as they were bought. A later split multiplies them, because the closes and dividends
from the price source are already restated in today's shares.
"""
from bisect import bisect_left, bisect_right
from datetime import date


def at(points, day):
    """The latest (day, value) on or before day, from a sorted list, or None."""
    i = bisect_right(points, (day, float("inf")))
    return points[i - 1] if i else None


def split_factor(fund, day):
    """How many of today's shares one share bought on that day has become."""
    f = 1.0
    for d, ratio in fund["splits"]:
        if d > day:
            f *= ratio
    return f


def rate(fund, fx, day):
    """Canadian dollars for one unit of the fund's currency. None if that isn't known yet."""
    if fund["currency"] == "CAD":
        return 1.0
    p = at(fx, day)
    return p[1] if p else None


def paid(fund, fx, day):
    """What one share really cost that day, in Canadian dollars, and the day that price is from."""
    p, r = at(fund["bars"], day), rate(fund, fx, day)
    return (p[1] * split_factor(fund, day) * r, p[0]) if p and r else None


def shares_held(trades, funds, symbol, day="9999"):
    """In today's shares."""
    return sum((1 if t["kind"] == "buy" else -1) * t["shares"] * split_factor(funds[symbol], t["date"])
               for t in trades if t["symbol"] == symbol and t["date"] <= day)


def oversold(trades, funds):
    """The first sale of more than was held, or None."""
    for t in sorted(trades, key=order):
        if t["kind"] == "sell":
            before = [x for x in trades if order(x) <= order(t)]
            if shares_held(before, funds, t["symbol"]) < -1e-6:
                return t
    return None


def order(t):
    return t["date"], t["kind"] == "sell", t["created"]  # same day: buys first


def run(trades, funds, fx, today):
    """Walk through every day since the first trade.

    Returns holdings, totals and the daily history: (day, worth, put in so far, growth of 1 dollar).
    The growth ignores when money went in, so two sets of investments can be compared fairly.
    Dividends count as cash received. They aren't put back in.
    """
    trades = sorted(trades, key=order)
    if not trades:
        return dict(holdings=[], history=[], worth=0, put_in=0, dividends=0, gain=0, bought=0, pct=None)
    first = trades[0]["date"]
    used = {t["symbol"]: funds[t["symbol"]] for t in trades}
    days = {t["date"] for t in trades} | {today}
    for f in used.values():
        days.update(d for d, _ in f["bars"][bisect_left(f["bars"], (first,)):] if d <= today)
        days.update(d for d, _ in f["dividends"] if first <= d <= today)
    pos = {s: dict(symbol=s, name=f["name"], shares=0.0, cost=0.0, gain=0.0, dividends=0.0, bought=0.0) for s, f in used.items()}
    payouts = {s: dict(f["dividends"]) for s, f in used.items()}
    history, worth, put_in, growth, i = [], 0.0, 0.0, 1.0, 0
    for day in sorted(days):
        start, came_in, went_out, paid_out = worth, 0.0, 0.0, 0.0
        for s, p in pos.items():                       # only shares held before today get today's dividend
            if p["shares"] and day in payouts[s]:
                cash = p["shares"] * payouts[s][day] * (rate(used[s], fx, day) or 1)
                p["dividends"] += cash
                paid_out += cash
        # First the day's price move and dividends on what was already held, then the day's trades.
        held = sum(p["shares"] * at(used[s]["bars"], day)[1] * rate(used[s], fx, day) for s, p in pos.items() if p["shares"])
        if start > 0:
            growth *= (held + paid_out) / start
        while i < len(trades) and trades[i]["date"] == day:
            t = trades[i]
            p, n = pos[t["symbol"]], t["shares"] * split_factor(used[t["symbol"]], day)
            if t["kind"] == "buy":
                p["shares"] += n
                p["cost"] += t["amount"]
                p["bought"] += t["amount"]
                came_in += t["amount"]
                put_in += t["amount"]
            else:
                part = min(1.0, n / p["shares"]) if p["shares"] else 1.0
                p["gain"] += t["amount"] - p["cost"] * part
                p["cost"] *= 1 - part
                p["shares"] = 0.0 if part > 1 - 1e-9 else p["shares"] - n
                went_out += t["amount"]
                put_in -= t["amount"]
            i += 1
        worth = 0.0
        for s, p in pos.items():
            if p["shares"]:
                p["price"] = at(used[s]["bars"], day)
                p["worth"] = p["shares"] * p["price"][1] * rate(used[s], fx, day)
                worth += p["worth"]
            else:
                p["worth"] = 0.0
        if held + came_in > 0:
            growth *= (worth + went_out) / (held + came_in)
        history.append((day, worth, put_in, growth))
    for s, p in pos.items():
        p["currency"] = used[s]["currency"]
        p["gain"] += p["worth"] - p["cost"] + p["dividends"]
        p["pct"] = p["gain"] / p["bought"] if p["bought"] else None
    dividends, bought = sum(p["dividends"] for p in pos.values()), sum(p["bought"] for p in pos.values())
    gain = worth + dividends - put_in
    return dict(holdings=sorted(pos.values(), key=lambda p: (-p["worth"], p["symbol"])), history=history, worth=worth,
                put_in=put_in, dividends=dividends, gain=gain, bought=bought, pct=gain / bought if bought else None)


def compare(a, b):
    """Two histories as percent growth from the first day both had money in, or None if they don't overlap yet."""
    if not a or not b:
        return None
    start = max(a[0][0], b[0][0])
    out = []
    for h in (a, b):
        line = [(d, g) for d, _, _, g in h]
        base = at(line, start)[1]
        if not base:
            return None
        out.append([(start, 0.0)] + [(d, (g / base - 1) * 100) for d, g in line if d > start])
    return dict(start=start, lines=out) if min(map(len, out)) > 1 else None


def yearly(history):
    """Growth per year, once there's at least a year of it."""
    if not history:
        return None
    days = (date.fromisoformat(history[-1][0]) - date.fromisoformat(history[0][0])).days
    g = history[-1][3]
    return g ** (365.25 / days) - 1 if days >= 365 and g > 0 else None
