"""Copper and aluminum prices by region, all shown in US dollars per tonne and per pound."""
import logging

from hub import App, now

from . import feeds

log = logging.getLogger("metals")
app = App(__name__, "Metals", "Copper and aluminum around the world", order=30)
app.schema = """
CREATE TABLE IF NOT EXISTS points(feed TEXT, day TEXT, value REAL, PRIMARY KEY(feed, day));
CREATE TABLE IF NOT EXISTS status(feed TEXT PRIMARY KEY, updated TEXT, error TEXT);
"""
LB = 2204.62262  # pounds in a tonne


def pct(n):
    return ("−" if round(n, 3) < 0 else "+" if round(n, 3) > 0 else "") + f"{abs(n) * 100:.1f}%"


app._env.filters.update(pct=pct, tonne=lambda n: f"${n:,.0f}", pound=lambda n: f"${n / LB:,.2f}")


@app.job(day_of_week="mon-fri", hour="7,10,13,16,19", minute=20)
def update():
    """Fetch every feed. One failing leaves the others alone and keeps its last figures."""
    bad = []
    for feed, (name, fetch) in feeds.FEEDS.items():
        error = None
        try:
            points = fetch()
        except Exception as e:
            log.warning("Could not update %s: %s", name, e)
            error, points = str(e)[:200] or type(e).__name__, []
            bad.append(name)
        with app.db() as con:
            con.executemany("INSERT OR REPLACE INTO points VALUES(?,?,?)", [(feed, d, v) for d, v in points])
            con.execute("INSERT INTO status VALUES(?,?,?) ON CONFLICT(feed) DO UPDATE SET "
                        "updated=COALESCE(excluded.updated, updated), error=excluded.error",
                        (feed, None if error else now().isoformat(), error))
    if len(bad) == len(feeds.FEEDS):
        raise RuntimeError("None of the metal price sources answered")
    return bad


def series(feed, scale=1):
    with app.db() as con:
        rows = con.execute("SELECT day, value FROM points WHERE feed=? ORDER BY day DESC LIMIT 260", (feed,)).fetchall()
    return [(r["day"], r["value"] * scale) for r in reversed(rows)]


def carry(base, other, fn):
    """Pair each day of base with the most recent value of other, up to that day."""
    out, i, last = [], 0, None
    for day, v in base:
        while i < len(other) and other[i][0] <= day:
            last, i = other[i][1], i + 1
        if last is not None:
            out.append((day, fn(v, last)))
    return out


def row(region, points, note, parts=()):
    if not points:
        return dict(region=region, value=None, note=note)
    vals = [v for _, v in points]
    back = lambda n: vals[-1] / vals[-1 - n] - 1 if len(vals) > n else None  # noqa: E731
    line = vals[-64:]
    lo, hi = min(line), max(line)
    return dict(region=region, value=vals[-1], day=points[-1][0], d1=back(1), d21=back(21), note=note, parts=parts,
                spark=" ".join(f"{i * 100 / max(1, len(line) - 1):.1f},{27 - (v - lo) / ((hi - lo) or 1) * 24:.1f}" for i, v in enumerate(line)))


def delivered(region, base, premium, base_name, premium_name):
    """Exchange price plus the regional premium, which is about what buyers there pay."""
    both = carry(base, premium, lambda a, b: a + b)
    if not both:
        return row(region, base, f"{base_name} only. The {premium_name} isn't available right now.")
    return row(region, both, f"{base_name} plus the {premium_name}",
               [(base_name, base[-1][1], base[-1][0]), (premium_name, premium[-1][1], premium[-1][0])])


def tables():
    cny = series("cny")
    yuan = lambda feed: carry(series(feed), cny, lambda v, rate: v / rate)  # noqa: E731
    cu, al = series("cu_lme"), series("al_lme")
    china = "Shanghai futures, turned into US dollars. Includes China's 13% sales tax."
    south = "The London price, which contracts there are usually based on. Local premiums aren't published free."
    return [
        ("Copper", [
            row("North America", series("cu_comex", LB), "New York (COMEX) futures"),
            row("Europe", cu, "London (LME) cash price"),
            row("China", yuan("cu_shanghai"), china),
            row("South America", cu, south)]),
        ("Aluminum", [
            delivered("North America", series("al_comex"), series("al_midwest", LB), "New York (COMEX) futures", "US Midwest premium"),
            delivered("Europe", al, series("al_europe"), "London (LME) cash price", "European duty-paid premium"),
            row("China", yuan("al_shanghai"), china),
            row("South America", al, south)]),
    ]


@app.page()
def index(msg: str = ""):
    with app.db() as con:
        failed = [feeds.FEEDS[r["feed"]][0] for r in con.execute("SELECT feed FROM status WHERE error IS NOT NULL") if r["feed"] in feeds.FEEDS]
    return app.render("metals.html", msg=msg, tables=tables(), failed=failed)


@app.action("/refresh")
def refresh():
    try:
        bad = update()
    except RuntimeError as e:
        return app.back(f"{e}. Showing the last figures.")
    return app.back(f"Updated, except for: {', '.join(bad)}." if bad else "Prices updated.")


@app.card
def card():
    return app.card_html("metals_card.html", tables=[(name, rows[:2]) for name, rows in tables()])
