"""Oil, natural gas and gasoline prices for North America and Europe, in US dollars."""
from hub import App
from hub.watch import Watch, carry, month_name, row

from . import feeds

app = App(__name__, "Energy", "Oil, natural gas and gasoline", order=40)
watch = Watch(app, feeds)
MMBTU_PER_MWH = 3.412142
LITRES_PER_GALLON = 3.785412
app._env.filters["usd"] = lambda n: ("−" if n < 0 else "") + f"${abs(n):,.2f}"


@app.job(day_of_week="mon-fri", hour="7,10,13,16,19", minute=25)
def update():
    return watch.update()


def western_canada():
    """Monthly, so it has no daily change and its line wouldn't match the others."""
    s = watch.series("wcs")
    note = "Western Canadian Select (WCS)"
    if s:
        day, price = s[-1]
        note += f", average for {month_name(day)}"
        wti = dict(watch.series("wti_month")).get(day)
        if wti:
            note += f". That's ${abs(wti - price):,.2f} {'below' if price <= wti else 'above'} WTI's average that month"
    r = row("Western Canada", s, note + ".")
    if s:
        r.update(d21=r["d1"], d1=None, spark="", monthly=True)
    return r


def tables():
    s = watch.series
    ttf = carry(s("ttf"), s("eur"), lambda v, rate: v * rate / MMBTU_PER_MWH)
    gasoline = s("gasoline")
    litre = f"New York Harbor futures. That's ${gasoline[-1][1] / LITRES_PER_GALLON:.2f} a litre." if gasoline else "New York Harbor futures"
    return [
        ("Oil", "US$ a barrel", [
            row("North America", s("wti"), "West Texas Intermediate (WTI) futures"),
            row("Europe", s("brent"), "Brent futures, the benchmark for much of the world"),
            western_canada()]),
        ("Natural gas", "US$ per million BTU", [
            row("North America", s("henry"), "Henry Hub futures, Louisiana"),
            row("Europe", ttf, "Dutch TTF futures, turned into US dollars and BTU")]),
        ("Gasoline, wholesale", "US$ a gallon", [
            row("North America", gasoline, litre + " Before taxes, so pumps charge more.")]),
    ]


@app.page()
def index(msg: str = ""):
    return app.render("energy.html", msg=msg, tables=tables(), failed=watch.failed())


@app.action("/refresh")
def refresh():
    return watch.refresh()


@app.card
def card():
    return app.card_html("energy_card.html", tables=tables())
