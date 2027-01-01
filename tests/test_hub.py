import json
import os
import re
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

os.environ["HUB_DATA"] = tempfile.mkdtemp()

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from apps import balance, cpi, energy, metals, portfolio, stocks  # noqa: E402
from hub import App, auth, main  # noqa: E402

PW = "a long test password"
ROOT = Path(__file__).resolve().parent.parent


def yahoo(closes, vols=None, name="Test Co"):
    """A reply in the shape of Yahoo's chart feed, including a null day."""
    start = datetime(2026, 1, 1, 14, 30, tzinfo=timezone.utc)
    ts = [int((start + timedelta(days=i)).timestamp()) for i in range(len(closes) + 1)]
    return json.dumps({"chart": {"error": None, "result": [{
        "meta": {"symbol": "T", "currency": "CAD", "longName": name, "gmtoffset": -18000}, "timestamp": ts,
        "indicators": {"quote": [{"close": [None] + closes, "volume": [None] + (vols or [100] * len(closes))}]}}]}})


@pytest.fixture
def c(monkeypatch):
    for a, tables in ((balance.app, ("entries",)), (portfolio.app, ("trades", "funds", "bars", "events")), (stocks.app, ("tickers", "bars", "mornings")), *((x.app, ("points", "status")) for x in (metals, energy, cpi))):
        with a.db() as con:
            for t in tables:
                con.execute(f"DELETE FROM {t}")
    auth.set_password(PW)
    auth._fails.clear()
    client = TestClient(main.web)  # not used as a context manager, so no scheduled jobs start
    assert client.post("/login", data={"password": PW}).status_code == 200
    return client


def test_login_guards_everything(c):
    out = TestClient(main.web, follow_redirects=False)
    for path in ("/", "/balance/", "/stocks/", "/screens", "/screen/ipad", "/balance/?all=1"):
        r = out.get(path)
        assert r.status_code == 303 and r.headers["location"].startswith("/login"), path
        assert c.get(path).status_code == 200, path
    assert out.get("/screen/ipad?part=1").status_code == 401
    assert out.post("/balance/save", data={"amount": "5"}).status_code == 401
    assert out.get("/health").json() == {"ok": True}


def test_login_details(c):
    out = TestClient(main.web, follow_redirects=False)
    assert out.post("/login", data={"password": PW, "next": "/screen/ipad"}).headers["location"] == "/screen/ipad"
    assert out.post("/login", data={"password": PW, "next": "//evil.example"}).headers["location"] == "/"
    c.post("/logout")
    assert "Log in" in c.get("/").text
    for _ in range(auth.MAX_FAILS):
        assert out.post("/login", data={"password": "nope"}).status_code == 401
    assert out.post("/login", data={"password": PW}).status_code == 429


def test_changing_password_logs_out(c):
    auth.set_password("another long password")
    assert "Log in" in c.get("/").text


def test_other_sites_cannot_post(c):
    assert c.post("/balance/save", data={"amount": "5"}, headers={"origin": "http://evil.example"}).status_code == 403
    assert c.post("/balance/save", data={"amount": "5", "rate": "3", "date": "2026-01-02"}, headers={"origin": "http://testserver"}).status_code == 200


def whole_cents(x):
    return int(x + 0.5)


def test_interest_example(c, monkeypatch):
    """The example from the request: $1,000 at 4.9%, 4.8% from June, $2,000 in September, 3% from November, $500 out."""
    monkeypatch.setattr(balance, "today", lambda: date(2026, 4, 1))
    save = lambda **d: c.post("/balance/save", data=d)  # noqa: E731
    assert "Saved." in save(kind="in", amount="$1,000", rate="4.9%", date="2025-01-17", note="<b>x</b>").text
    save(kind="rate", rate="4.8", date="2025-06-30")
    save(kind="in", amount="2000", date="2025-09-01")
    save(kind="rate", rate="3", date="2025-11-01")
    r = save(kind="out", amount="500", date="2026-02-28")
    assert "&lt;b&gt;x" in r.text
    # The same thing worked out separately, a month at a time in cents.
    bal = 100000
    for i in range(15):
        bal += 200000 if i == 8 else -50000 if i == 13 else 0
        bal += whole_cents(bal * (4.9 if i < 5 else 4.8 if i < 10 else 3) / 1200)
    s = balance.summary()
    assert (s["balance"], s["put_in"]) == (bal, 250000)
    assert balance.cash(bal) in r.text and balance.cash(bal) in c.get("/screen/ipad").text


def entry(kind, day, v, n=0):
    return dict(kind=kind, date=day, created=n, amount=v if kind != "rate" else None, rate=v)


def test_only_the_month_end_counts():
    def april(*es, today=date(2026, 5, 1)):
        return balance.ledger([entry("rate", "2026-04-01", "12"), *es], today)[0][-1]
    first = april(entry("in", "2026-04-01", 100000, 1))
    last = april(entry("in", "2026-04-30", 100000, 1))
    assert first["change"] == last["change"] == 1000 and first["date"] == "2026-05-01" and first["month"] == "2026-04-01"
    # Nothing builds up before the 1st
    assert april(entry("in", "2026-04-01", 100000, 1), today=date(2026, 4, 30))["balance"] == 100000
    # Money taken out on the last day earns nothing for the month, and a late rate change covers all of it
    assert april(entry("in", "2026-04-01", 100000, 1), entry("out", "2026-04-30", 50000, 2))["change"] == 500
    late = april(entry("in", "2026-04-01", 100000, 1), entry("rate", "2026-04-30", "6", 2))
    assert late["change"] == 500 and late["rate"] == 6
    # Dated the 1st, it belongs to the month that's starting
    may = april(entry("in", "2026-04-01", 100000, 1), entry("in", "2026-05-01", 100000, 2), entry("rate", "2026-05-01", "6", 3), today=date(2026, 6, 1))
    assert may["change"] == 1005
    assert balance.ledger([entry("in", "2026-01-01", 100000)], date(2026, 6, 1))[0][-1]["balance"] == 100000  # no rate


def test_effective_annual_rate(c, monkeypatch):
    es = [entry("rate", "2025-01-01", "4.9"), entry("in", "2025-01-31", 100000, 1), entry("rate", "2025-06-15", "4.8", 2),
          entry("in", "2025-09-01", 200000, 3), entry("rate", "2025-11-30", "3", 4)]
    full, part = balance.years(es, date(2026, 12, 28))
    assert abs(full["effective"] - ((1 + .049 / 12) ** 5 * 1.004 ** 5 * 1.0025 ** 2 - 1) * 100) < 1e-9 and full["months"] == 12
    assert abs(part["effective"] - (1.0025 ** 12 - 1) * 100) < 1e-9 and part["months"] == 11  # part years aren't understated
    assert balance.years(es, date(2025, 1, 31)) == []
    # December's interest lands on January 1 but belongs to the old year
    monkeypatch.setattr(balance, "today", lambda: date(2026, 1, 20))
    c.post("/balance/save", data=dict(kind="in", amount="1000", rate="12", date="2025-12-31"))
    s = balance.summary()
    assert [(y["year"], y["interest"], y["label"]) for y in s["years"]] == [(2025, 1000, "from December")]
    assert (s["balance"], s["coming"], s["due"]) == (101000, 1010, "2026-02-01")
    page = c.get("/balance/").text
    assert "Added Jan 1, 2026" in page and "12.68%" in page and "$10.10 in interest is added on Feb 1, 2026" in page
    # On the 1st, interest goes in before that day's withdrawal, so all of it can come out
    assert "Saved." in c.post("/balance/save", data=dict(kind="out", amount="1010", date="2026-01-01")).text
    assert balance.summary()["balance"] == 0


def test_balance_entries(c):
    save = lambda **d: c.post("/balance/save", data=d)  # noqa: E731
    assert save(amount="1000", date="2026-01-01").status_code == 400  # the first entry needs a rate
    assert save(kind="out", amount="5", rate="3", date="2026-01-01").status_code == 400
    assert balance.entries() == []
    save(amount="1000", rate="4.9", date="2026-01-01")
    for bad in ({"amount": "nan"}, {"amount": "0"}, {"amount": "-4"}, {"amount": "x"}, {"amount": "5", "date": "2099-01-01"},
                {"amount": "5", "date": "soon"}, {"kind": "rate", "rate": "101"}, {"kind": "rate", "rate": ""}, {"kind": "rate", "rate": "5", "date": "2026-01-01"}):
        assert save(**{"kind": "in", "date": "2026-02-10", **bad}).status_code == 400, bad
    r = save(kind="out", amount="5000", date="2026-02-10")
    assert r.status_code == 400 and "would leave you at" in r.text
    save(kind="rate", rate="4.75", date="2026-03-01")
    assert "Rate set to 4.75%" in c.get("/balance/").text
    rate, money, later = sorted(balance.entries(), key=lambda e: e["created"])
    assert 'value="4.75"' in c.get(f"/balance/?edit={later['id']}").text
    save(id=money["id"], kind="in", amount="2000", date="2026-01-01")
    assert balance.summary()["put_in"] == 200000 and len(balance.entries()) == 3
    save(kind="out", amount="1500", date="2026-02-01")
    assert c.post("/balance/delete", data={"id": money["id"]}).status_code == 400  # would overdraw
    c.post("/balance/delete", data={"id": rate["id"]})
    assert "Nothing is earned before then" in c.get("/balance/").text


def test_stocks(c, monkeypatch):
    feed = {"UP": yahoo([100.0] * 220 + [110.0]), "FLAT": yahoo([50.0, 51.0, 50.0] * 70 + [50.5])}

    def get(s):
        if s not in feed:
            raise stocks.sources.NotFound(s)
        return stocks.sources.parse(feed[s])
    monkeypatch.setattr(stocks.sources, "fetch", get)
    r = c.post("/stocks/add", data={"symbols": "up, flat NOPE <x>"})
    assert "Following UP, FLAT." in r.text and "NOPE" in r.text and "<x>" not in r.text
    rows = {x["symbol"]: x for x in stocks.table()}
    assert rows["UP"]["why"] == ["Up 10.0% in a day", "Up 10.0% over five trading days", "Highest close in a year"]
    assert rows["FLAT"]["why"] == []
    stocks.morning()
    day = stocks.today().isoformat()
    assert "Highest close" in c.get(f"/stocks/morning/{day}").text
    assert "1 worth a look" in c.get("/screen/ipad").text
    monkeypatch.setattr(stocks.sources, "fetch", lambda s: 1 / 0)
    with pytest.raises(RuntimeError):
        stocks.morning()
    assert "Last update failed" in c.get("/stocks/").text
    assert "Added LATER" in c.post("/stocks/add", data={"symbols": "LATER"}).text
    c.post("/stocks/remove", data={"symbol": "UP"})
    assert "UP" not in {x["symbol"] for x in stocks.table()}


def lme_page(rows):
    head = "<tr><th>date</th><th>LME Cash-Settlement</th><th>3-month</th><th>stock</th></tr>"
    return "<table>" + head + "".join(f"<tr><td>{d}</td><td><b>{v}</b></td><td>1.00</td><td>5</td></tr>" for d, v in rows) + "</table>"


def test_price_routes(monkeypatch):
    p = stocks.sources

    def fail(e):
        def f(*_):
            raise e
        return f
    good, busy = {"bars": [1]}, RuntimeError("429")
    for first, second, want in ((lambda *_: good, fail(busy), good), (fail(ImportError()), lambda *_: good, good),
                                (fail(p.NotFound()), fail(busy), p.NotFound), (fail(busy), fail(p.NotFound()), p.NotFound), (fail(busy), fail(busy), RuntimeError)):
        monkeypatch.setattr(p, "from_yfinance", first)
        monkeypatch.setattr(p, "from_yahoo", second)
        if want is good:
            assert p.fetch("X") is good
        else:
            with pytest.raises(want):
                p.fetch("X")


def test_metals(c, monkeypatch):
    f = metals.feeds
    assert f.parse_lme(lme_page([("24. December 2026", "2,657.00"), ("23. December 2026", "2,770.00"), ("4. May 2026", "-")])) == \
        [("2026-12-23", 2770.0), ("2026-12-24", 2657.0)]
    for t in ('/*x*/\nvar _x=([["2026-12-24","1","1","1","90400","5","5","5"]]);', 'var _x=([{"d":"2026-12-24","c":"90400"}]);'):
        assert f.parse_shanghai(t) == [("2026-12-24", 90400.0)]
    with pytest.raises(ValueError):
        f.parse_lme("<html>moved</html>")
    pts = {"cu_comex": 5.0, "al_comex": 3000, "al_midwest": .85, "al_europe": 300, "cu_lme": 11843, "al_lme": 2657, "cu_shanghai": 90400, "al_shanghai": 21000, "cny": 7.0}
    fake = {k: (n, lambda k=k: [("2026-12-23", pts[k] * .9), ("2026-12-24", pts[k])]) for k, (n, _) in f.FEEDS.items()}
    monkeypatch.setattr(f, "FEEDS", fake)
    assert metals.update() == []
    t = {m: {r["name"]: r for r in rows} for m, rows in metals.tables()}
    assert round(t["Copper"]["North America"]["value"]) == round(5 * 2204.62262)
    assert round(t["Aluminum"]["North America"]["value"]) == round(3000 + .85 * 2204.62262)
    assert t["Aluminum"]["Europe"]["value"] == 2957
    assert round(t["Copper"]["China"]["value"]) == round(90400 / 7)
    assert t["Copper"]["South America"]["value"] == 11843
    assert round(t["Copper"]["Europe"]["d1"], 4) == .1111
    assert "$11,843" in c.get("/metals/").text and "$11,843" in c.get("/screen/ipad").text
    fake["cu_lme"] = ("London copper", lambda: 1 / 0)  # one failing keeps its last figure and says so
    r = c.post("/metals/refresh")
    assert "except for: London copper" in r.text and "$11,843" in r.text
    monkeypatch.setattr(f, "FEEDS", {k: (n, lambda: 1 / 0) for k, (n, _) in fake.items()})
    with pytest.raises(RuntimeError):
        metals.update()


def test_metals_without_a_premium(c):
    with metals.app.db() as con:
        con.execute("INSERT INTO points VALUES('al_lme','2026-12-24',2657)")
    r = c.get("/metals/").text
    assert "European duty-paid premium isn&#39;t available" in r and "No price yet" in r


def test_energy(c, monkeypatch):
    v = {"wti": 60.0, "brent": 64.0, "henry": 4.0, "ttf": 30.0, "gasoline": 1.9, "eur": 1.2, "wcs": 48.5, "wti_month": 61.0}
    monkeypatch.setattr(energy.feeds, "FEEDS", {k: (n, lambda k=k: [("2026-12-23", v[k]), ("2026-12-24", v[k])]) for k, (n, _) in energy.feeds.FEEDS.items()})
    energy.update()
    t = {name: [r["value"] for r in rows] for name, _, rows in energy.tables()}
    assert t["Oil"] == [60, 64, 48.5] and t["Natural gas"][0] == 4 and round(t["Natural gas"][1], 2) == 10.55
    page = c.get("/energy/").text
    assert "$10.55" in page and "$0.50 a litre" in page and "$64.00" in c.get("/screen/ipad").text


def test_western_canadian_select(c, monkeypatch):
    f = energy.feeds
    text = json.dumps([{"Date": f"2026-{m:02d}-01T00:00:00", "Type ": t, "Unit": "USD", "Value": v}
                       for m, t, v in ((10, "WCS", 48.5), (9, "WCS", 50), (10, "WTI", 61), (11, "WCS", None))])
    assert f.parse_alberta(text, "WCS") == [("2026-09-01", 50.0), ("2026-10-01", 48.5)]
    with pytest.raises(ValueError):
        f.parse_alberta("[]", "WCS")
    monkeypatch.setattr(f, "get", lambda url, **_: text)
    monkeypatch.setattr(f, "closes", lambda s: [("2026-12-24", 60.0)])
    assert energy.update() == []
    page = c.get("/energy/").text
    assert "average for October 2026" in page and "$12.50 below WTI" in page and "−3.0%" in page
    assert "Oct 2026 average" in c.get("/screen/ipad").text


def test_inflation(c, monkeypatch):
    f = cpi.feeds
    assert f.parse_canada('{"observations":[{"d":"2026-11-01","CPI_TRIM":{"v":"1.8"}},{"d":"2026-12-01"}]}', "CPI_TRIM") == [("2026-11-01", 1.8)]
    bls = {"status": "REQUEST_SUCCEEDED", "message": [], "Results": {"series": [{"data": [
        {"year": "2026", "period": "M11", "value": "330.5"}, {"year": "2025", "period": "M13", "value": "9"}, {"year": "2025", "period": "M10", "value": "-"}]}]}}
    assert f.parse_bls(json.dumps(bls)) == [("2026-11-01", 330.5)]
    with pytest.raises(ValueError):
        f.parse_bls('{"status":"REQUEST_NOT_PROCESSED","message":["limit"]}')
    assert f.parse_fred("observation_date,CPIAUCNS\n2025-09-01,324.8\n2025-10-01,\n2025-11-01,.\n") == [("2025-09-01", 324.8)]

    def get(url):
        if "fred" in url:
            raise OSError("down")
        return json.dumps(bls)
    monkeypatch.setattr(f, "get", get)
    assert f.us("A", "B") == [("2026-11-01", 330.5)]  # one source is enough
    months = [f"{y}-{m:02d}-01" for y in (2025, 2026) for m in range(1, 13)][:23]
    ca = [(d, 160 + i * .5) for i, d in enumerate(months)]
    us = [(d, 320 + float(i)) for i, d in enumerate(months) if d != "2025-10-01"]
    monkeypatch.setattr(f, "FEEDS", {"ca": ("a", lambda: ca), "ca_trim": ("b", lambda: [("2026-11-01", 1.8)]), "ca_median": ("c", lambda: 1 / 0),
                                     "us": ("d", lambda: us), "us_core": ("e", lambda: us)})
    assert cpi.update() == ["c"]
    (canada, usa), _, rates = cpi.summary()
    assert canada["day"] == "2026-11-01" and round(canada["year"], 4) == round((171 / 165 - 1) * 100, 4)
    assert round(usa["year"], 4) == round((342 / 330 - 1) * 100, 4)
    assert rates["2026-10-01"][0] is None and rates["2026-10-01"][1] is not None  # nothing to compare October with
    page = c.get("/cpi/?all=1").text
    assert "3.6%" in page and "trimmed mean: 1.8%" in page and "3.6%" in c.get("/screen/ipad").text


def test_empty_pages(c):
    for path in ("/balance/", "/stocks/", "/portfolio/", "/metals/", "/energy/", "/cpi/", "/screen/ipad"):
        r = c.get(path)
        assert r.status_code == 200 and "hit an error" not in r.text, path


def fund(bars, currency="CAD", dividends=(), splits=(), name="Fund"):
    return dict(name=name, currency=currency, bars=[(d, v, 1) for d, v in bars], dividends=list(dividends), splits=list(splits))


def test_price_events():
    t = lambda day: int(datetime.fromisoformat(day + "T14:30:00+00:00").timestamp())  # noqa: E731
    d = json.loads(yahoo([10.0, 11.0]))
    d["chart"]["result"][0]["events"] = {"dividends": {"1": {"amount": .5, "date": t("2026-01-03")}},
                                         "splits": {"2": {"date": t("2026-01-02"), "numerator": 2, "denominator": 1}}}
    out = stocks.sources.parse(json.dumps(d))
    assert out["dividends"] == [("2026-01-03", .5)] and out["splits"] == [("2026-01-02", 2)]
    assert stocks.sources.parse(yahoo([10.0]))["dividends"] == []


def test_portfolio_maths():
    b = portfolio.book
    trade = lambda kind, sym, n, amount, day, i=0: dict(kind=kind, symbol=sym, shares=n, amount=amount, date=day, created=i)  # noqa: E731
    days = ["2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08"]
    f = lambda closes, **k: {**fund([], **k), "bars": list(zip(days, closes))}  # noqa: E731
    # A US fund: price and exchange rate both move
    r = b.run([trade("buy", "U", 10, 1400, days[0])], {"U": f([100, 100, 110, 110], currency="USD")}, [(days[0], 1.4), (days[3], 1.5)], days[3])
    assert abs(r["worth"] - 1650) < 1e-9 and abs(r["gain"] - 250) < 1e-9
    # Dividends go to shares held before the day, and a split changes nothing about the worth
    fu = {"C": f([50, 50, 50, 50], dividends=[(days[1], 1.0)], splits=[(days[2], 2.0)])}
    assert b.paid(fu["C"], [], days[0]) == (100, days[0])  # the real price before the 2-for-1
    r = b.run([trade("buy", "C", 10, 1000, days[0]), trade("buy", "C", 10, 1000, days[1], 1)], fu, [], days[3])
    assert r["worth"] == 2000 and r["dividends"] == 20 and r["gain"] == 20 and r["holdings"][0]["shares"] == 40
    # Growth doesn't care when money goes in. Worth and gain do.
    fu = {"C": f([10, 20, 20, 30])}
    a = b.run([trade("buy", "C", 1, 10, days[0])], fu, [], days[3])
    z = b.run([trade("buy", "C", 1, 10, days[0]), trade("buy", "C", 100, 2000, days[1], 1)], fu, [], days[3])
    assert abs(a["history"][-1][3] - 3) < 1e-9 and abs(z["history"][-1][3] - 3) < 1e-9
    # Selling half keeps half the cost, and selling it all leaves the gain
    r = b.run([trade("buy", "C", 10, 100, days[0]), trade("sell", "C", 5, 100, days[1], 1)], fu, [], days[3])
    assert r["worth"] == 150 and r["put_in"] == 0 and r["gain"] == 150 and r["holdings"][0]["gain"] == 150
    r = b.run([trade("buy", "C", 10, 100, days[0]), trade("sell", "C", 10, 200, days[1], 1)], fu, [], days[3])
    assert r["worth"] == 0 and r["gain"] == 100 and abs(r["history"][-1][3] - 2) < 1e-9
    assert b.oversold([trade("buy", "C", 1, 10, days[1]), trade("sell", "C", 1, 10, days[0], 1)], fu)
    # Comparing starts when both have money in
    later = b.run([trade("buy", "C", 1, 20, days[1])], fu, [], days[3])
    both = b.compare(a["history"], later["history"])
    assert both["start"] == days[1] and [round(x[-1][1], 6) for x in both["lines"]] == [50, 50]
    assert b.compare(a["history"], []) is None and b.yearly(a["history"]) is None


def test_portfolio_pages(c, monkeypatch):
    monkeypatch.setattr(portfolio, "today", lambda: date(2026, 1, 9))
    week = ["2025-12-31", "2026-01-02", "2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08"]
    feed = {"VOO": fund(list(zip(week, [500, 500, 505, 510, 515, 550])), "USD", [("2026-01-06", 2.0)]),
            "XIU.TO": fund(list(zip(week, [40, 40, 40, 41, 41, 42]))), "^GSPC": fund(list(zip(week, [5000] * 6)), "USD"),
            "LON.L": fund([(week[0], 5)], "GBp"), "CAD=X": fund([(d, 1.4) for d in week])}
    calls = []

    def get(s, start=None):
        calls.append(s)
        assert start
        if s not in feed:
            raise stocks.sources.NotFound(s)
        return feed[s]
    monkeypatch.setattr(portfolio.prices, "fetch", get)
    save = lambda **d: c.post("/portfolio/save", data=d)  # noqa: E731
    r = save(book="pretend", kind="buy", symbol="voo", amount="$7,000", date="2026-01-01")  # a holiday
    assert "bought 10 VOO for $7,000.00" in r.text and "used Dec 31, 2025" in r.text
    assert "bought 25 XIU.TO" in save(book="real", kind="buy", symbol="XIU.TO", amount="1000", date="2026-01-05").text
    assert calls == ["VOO", "CAD=X", "XIU.TO"]  # no exchange rate needed for a Canadian fund
    bs, _ = portfolio.books()
    assert abs(bs["pretend"]["worth"] - 7700) < 1e-6 and abs(bs["pretend"]["gain"] - 728) < 1e-6
    assert abs(bs["real"]["gain"] - 50) < 1e-6
    page = c.get("/portfolio/").text
    assert "Real against pretend" in page and "$28.00 in dividends" in page and "$7,700.00" in c.get("/screen/ipad").text
    for bad, why in (({"symbol": "NOPE"}, "find NOPE"), ({"symbol": "<x>"}, "Type a ticker"), ({"amount": ""}, "Either one"), ({"amount": "nan"}, "plain numbers"),
                     ({"date": "2026-01-10"}, "Pick a date"), ({"date": "2025-06-01"}, "no price"), ({"symbol": "LON.L"}, "Only Canadian and US"),
                     ({"shares": "35"}, "a share"), ({"kind": "sell", "amount": "9000"}, "selling more"), ({"book": "x"}, "Pick real")):
        r = save(**{"book": "real", "kind": "buy", "symbol": "XIU.TO", "amount": "1000", "date": "2026-01-06", **bad})
        assert r.status_code == 400 and why in r.text, bad
    # Both numbers from a receipt are kept as they are, and the fee shows up as a loss
    save(book="real", kind="buy", symbol="XIU.TO", amount="419.95", shares="10", date="2026-01-06")
    t = max(portfolio.trades("real"), key=lambda t: t["id"])
    assert (t["shares"], t["amount"]) == (10, 419.95)
    assert "sold 35 XIU.TO for $1,470.00" in save(book="real", kind="sell", symbol="XIU.TO", all="1", date="2026-01-08").text
    assert "All sold" in c.get("/portfolio/").text
    assert c.post("/portfolio/delete", data={"id": t["id"]}).status_code == 400  # it was sold later
    assert "Edit entry" in c.get(f"/portfolio/?edit={t['id']}").text
    assert save(id=t["id"], book="pretend", kind="buy", symbol="XIU.TO", amount="419.95", shares="10", date="2026-01-06").status_code == 400
    save(id=t["id"], book="real", kind="buy", symbol="XIU.TO", amount="430", shares="10", date="2026-01-06", note="<i>")
    assert "&lt;i&gt;" in c.get("/portfolio/").text and len(portfolio.trades()) == 4
    save(book="pretend", kind="buy", symbol="^GSPC", amount="700", date="2026-01-08")
    assert "leave out dividends" in c.get("/portfolio/").text
    monkeypatch.setattr(portfolio.prices, "fetch", lambda *_: 1 / 0)  # source down: keep the last prices and say so
    assert "No prices could be updated" in c.post("/portfolio/refresh").text
    assert "The last update failed for" in c.get("/portfolio/").text and portfolio.books()[0]["pretend"]["worth"] > 7000


def test_screens(c):
    c.post("/screens", data={"title": "Kitchen Tablet", "cards": ["stocks"], "seconds": "60", "theme": "light"})
    r = c.get("/screen/kitchen-tablet")
    assert 'href="/stocks/?back=kitchen-tablet"' in r.text and 'href="/balance/' not in r.text
    assert "already a screen" in c.post("/screens", data={"title": "kitchen tablet"}).text
    part = c.get("/screen/kitchen-tablet?part=1")
    assert "<html" not in part.text and part.headers["x-hub-version"] == main.VERSION
    c.post("/screens/delete", data={"slug": "kitchen-tablet"})
    assert c.get("/screen/kitchen-tablet").status_code == 404


def test_broken_card_leaves_the_rest(c, monkeypatch):
    monkeypatch.setattr(stocks.app, "_card", lambda: 1 / 0)
    r = c.get("/screen/ipad")
    assert r.status_code == 200 and "hit an error" in r.text and "Balance" in r.text


def test_failed_job_shows_on_home(c):
    def boom():
        raise RuntimeError("no network")
    main.run_job(stocks.app, boom)
    assert "no network" in c.get("/").text
    main.run_job(stocks.app, lambda: None)
    with main.connect("hub") as con:
        con.execute("DELETE FROM jobs")


def test_backup(c):
    main.backup()
    assert {f.name for f in (Path(os.environ["HUB_DATA"]) / "backups").glob("*/*")} >= {"balance.db", "cpi.db", "energy.db", "hub.db", "metals.db", "portfolio.db", "stocks.db"}


def test_template_app_works(c):
    import importlib
    a = importlib.import_module("apps._template").app
    assert isinstance(a, App)
    with a.db() as con:
        con.executescript(a.schema)
    assert "Template" in a.router.routes[0].endpoint().body.decode() and "Nothing yet" in a._card()


def test_pages_stay_readable_on_the_old_ipad():
    """iOS 9 Safari has no CSS grid, variables or flex gap, and no modern JavaScript."""
    for f in [*ROOT.glob("hub/static/*.css"), *ROOT.glob("**/templates/*.html")]:
        if "venv" in f.parts:
            continue
        text = f.read_text()
        assert not re.search(r"display:\s*grid|var\(--|[;{]\s*(row-)?gap:|=>|\b(let|const|fetch)\b\s*[\w(]", text), f
