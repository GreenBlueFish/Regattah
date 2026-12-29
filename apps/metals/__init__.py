"""Copper and aluminum prices by region, all shown in US dollars per tonne and per pound."""
from hub import App
from hub.watch import Watch, carry, row

from . import feeds

app = App(__name__, "Metals", "Copper and aluminum around the world", order=30)
watch = Watch(app, feeds)
series = watch.series
LB = 2204.62262  # pounds in a tonne


app._env.filters.update(tonne=lambda n: f"${n:,.0f}", pound=lambda n: f"${n / LB:,.2f}")


@app.job(day_of_week="mon-fri", hour="7,10,13,16,19", minute=20)
def update():
    return watch.update()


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
    return app.render("metals.html", msg=msg, tables=tables(), failed=watch.failed())


@app.action("/refresh")
def refresh():
    return watch.refresh()


@app.card
def card():
    return app.card_html("metals_card.html", tables=[(name, rows[:2]) for name, rows in tables()])
