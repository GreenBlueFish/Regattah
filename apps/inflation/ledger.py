"""The balance maths, ported line for line from the phone app so both always agree."""
import calendar
import math


def r2(n):
    return math.floor((n + 2.220446049250313e-16) * 100 + .5) / 100


def add_month(m, n):
    y, k = divmod(int(m[:4]) * 12 + int(m[5:7]) - 1 + n, 12)
    return f"{y}-{k + 1:02d}"


def ledger(entries, cpi):
    """Walk month by month: apply that month's entries, then that month's price change."""
    es = sorted(entries, key=lambda e: (e["date"], e["created"]))
    out = []
    if not es:
        return out
    m = es[0]["date"][:7]
    end = max(max(cpi), es[-1]["date"][:7])
    last, k = None, add_month(m, -1)
    while last is None and k >= "2016-01":
        last, k = cpi.get(k), add_month(k, -1)
    bal, i = 0, 0
    while m <= end:
        while i < len(es) and es[i]["date"][:7] == m:
            e = es[i]
            b = e["amount"] if e["kind"] == "set" else r2(bal + (-e["amount"] if e["kind"] == "out" else e["amount"]))
            out.append(dict(entry=e, month=None, date=e["date"], rate=None, change=r2(b - bal), balance=b))
            bal, i = b, i + 1
        if m in cpi:
            g = cpi[m] / last - 1
            d = r2(bal * g)
            bal = r2(bal + d)
            y, mo = int(m[:4]), int(m[5:7])
            out.append(dict(entry=None, month=m, date=f"{m}-{calendar.monthrange(y, mo)[1]}", rate=g, change=d, balance=bal))
            last = cpi[m]
        m = add_month(m, 1)
    return out
