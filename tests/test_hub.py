import json
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ["HUB_DATA"] = tempfile.mkdtemp()

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from apps import inflation, metals, stocks  # noqa: E402
from apps.inflation import cpi  # noqa: E402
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
    for a, tables in ((inflation.app, ("entries", "cpi")), (stocks.app, ("tickers", "bars", "mornings")), (metals.app, ("points", "status"))):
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
    for path in ("/", "/inflation/", "/stocks/", "/screens", "/screen/ipad", "/inflation/export.csv"):
        r = out.get(path)
        assert r.status_code == 303 and r.headers["location"].startswith("/login"), path
        assert c.get(path).status_code == 200, path
    assert out.get("/screen/ipad?part=1").status_code == 401
    assert out.post("/inflation/save", data={"amount": "5"}).status_code == 401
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
    assert c.post("/inflation/save", data={"amount": "5"}, headers={"origin": "http://evil.example"}).status_code == 403
    assert c.post("/inflation/save", data={"amount": "5", "date": "2026-01-02"}, headers={"origin": "http://testserver"}).status_code == 200


def test_inflation_flow(c):
    r = c.post("/inflation/save", data={"kind": "in", "amount": "$1,000", "date": "2026-01-10", "note": "<b>start</b>"})
    assert "Saved." in r.text and "&lt;b&gt;start" in r.text
    # January's full change applies to money put in during January: 165.0 -> 165.0, then on to November's 169.3
    assert "$1,026.0" in r.text
    r = c.post("/inflation/save", data={"kind": "out", "amount": "5000", "date": "2026-02-10"})
    assert r.status_code == 400 and "would leave you at" in r.text
    for bad in ({"amount": "nan"}, {"amount": "inf"}, {"amount": "-4"}, {"amount": "x"}, {"amount": "5", "date": "2030-01-01"}, {"amount": "5", "date": "2015-01-01"}):
        assert c.post("/inflation/save", data={"date": "2026-02-10", **bad}).status_code == 400, bad
    e = inflation.entries()[0]
    c.post("/inflation/save", data={"id": e["id"], "kind": "in", "amount": "2000", "date": "2026-01-10"})
    assert [x["amount"] for x in inflation.entries()] == [2000]
    c.post("/inflation/delete", data={"id": e["id"]})
    assert inflation.entries() == []


def test_csv_round_trip(c):
    for d in ({"kind": "in", "amount": "100", "date": "2026-01-10", "note": "=a, \"b\""}, {"kind": "in", "amount": "100", "date": "2026-01-10", "note": "=a, \"b\""},
              {"kind": "out", "amount": "20.5", "date": "2026-03-10"}, {"kind": "set", "amount": "500", "date": "2026-04-10"}):
        c.post("/inflation/save", data=d)
    text, before = c.get("/inflation/export.csv").text, inflation.summary()["balance"]
    assert "Imported 0 entries. 4 already here." in c.post("/inflation/import", data={"text": text}).text
    r = c.post("/inflation/import", data={"text": text, "replace": "1"})
    assert "Imported 4 entries." in r.text and inflation.summary()["balance"] == before
    assert c.post("/inflation/import", data={"text": "hello"}).status_code == 400
    assert len(inflation.entries()) == 4


def test_new_cpi_figure_updates_balance(c, monkeypatch):
    c.post("/inflation/save", data={"kind": "in", "amount": "1000", "date": "2026-11-10"})
    before = inflation.summary()["balance"]
    obs = [{"d": m + "-01", "V41690973": {"v": str(v)}} for m, v in {**cpi.built_in(), "2026-12": 171.0}.items()]
    monkeypatch.setattr(cpi, "download", lambda: cpi.parse(json.dumps({"observations": obs})))
    r = c.post("/inflation/check")
    assert "December 2026 inflation is in." in r.text
    assert inflation.summary()["balance"] == inflation.r2(before + inflation.r2(before * (171.0 / 169.3 - 1)))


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
        def f(_):
            raise e
        return f
    good, busy = {"bars": [1]}, RuntimeError("429")
    for first, second, want in ((lambda s: good, fail(busy), good), (fail(ImportError()), lambda s: good, good),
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
    t = {m: {r["region"]: r for r in rows} for m, rows in metals.tables()}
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


def test_screens(c):
    c.post("/screens", data={"title": "Kitchen Tablet", "cards": ["stocks"], "seconds": "60", "theme": "light"})
    r = c.get("/screen/kitchen-tablet")
    assert 'href="/stocks/?back=kitchen-tablet"' in r.text and 'href="/inflation/' not in r.text
    assert "already a screen" in c.post("/screens", data={"title": "kitchen tablet"}).text
    part = c.get("/screen/kitchen-tablet?part=1")
    assert "<html" not in part.text and part.headers["x-hub-version"] == main.VERSION
    c.post("/screens/delete", data={"slug": "kitchen-tablet"})
    assert c.get("/screen/kitchen-tablet").status_code == 404


def test_broken_card_leaves_the_rest(c, monkeypatch):
    monkeypatch.setattr(stocks.app, "_card", lambda: 1 / 0)
    r = c.get("/screen/ipad")
    assert r.status_code == 200 and "hit an error" in r.text and "Inflation balance" in r.text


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
    assert {f.name for f in (Path(os.environ["HUB_DATA"]) / "backups").glob("*/*")} >= {"hub.db", "inflation.db", "metals.db", "stocks.db"}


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
