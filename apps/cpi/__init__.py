"""Inflation in Canada and the United States."""
from hub import App
from hub.watch import Watch, month_name

from . import feeds

app = App(__name__, "Inflation", "Consumer prices in Canada and the US", order=15)
watch = Watch(app, feeds)
app._env.filters.update(month=month_name, rate=lambda n: "–" if n is None else ("−" if round(n, 1) < 0 else "") + f"{abs(n):.1f}%")


# Both countries publish at 8:30 in the morning, Toronto time.
@app.job(hour="8,10,13,18", minute=45)
def update():
    return watch.update()


def before(day, months):
    y, m = divmod(int(day[:4]) * 12 + int(day[5:7]) - 1 - months, 12)
    return f"{y}-{m + 1:02d}-01"


def changes(index):
    """{day: (12-month %, 1-month %)}. None where the month to compare with was never published."""
    v = dict(index)

    def change(day, n):
        old = v.get(before(day, n))
        return (v[day] / old - 1) * 100 if old else None
    return {day: (change(day, 12), change(day, 1)) for day in v}


def summary():
    ca, us, core = (changes(watch.series(k)) for k in ("ca", "us", "us_core"))
    trim, median = (dict(watch.series(k)) for k in ("ca_trim", "ca_median"))
    out = []
    for name, c, cores in (("Canada", ca, (("Core, trimmed mean", trim), ("Core, median", median))),
                           ("United States", us, (("Core, without food and energy", {d: y for d, (y, _) in core.items()}),))):
        day = max(c, default=None)
        out.append(dict(name=name, day=day, year=c[day][0] if day else None, month=c[day][1] if day else None,
                        cores=[(label, r[max(r)], max(r)) for label, r in cores if r]))
    return out, ca, us


def chart(ca, us):
    """The 12-month rates over the last five years, drawn here so the browser has nothing to do."""
    days = sorted(set(ca) | set(us))[-60:]
    lines = [[(i, c[d][0]) for i, d in enumerate(days) if d in c and c[d][0] is not None] for c in (ca, us)]
    vals = [v for line in lines for _, v in line]
    if len(days) < 3 or not vals:
        return None
    top, low = int(max(vals)) + 1, min(0, int(min(vals)) - 1)
    x = lambda i: round(i * 800 / (len(days) - 1), 1)  # noqa: E731
    y = lambda v: round(200 - (v - low) / (top - low) * 200, 1)  # noqa: E731
    step = 1 if top - low <= 5 else 2
    return dict(ca=" ".join(f"{x(i)},{y(v)}" for i, v in lines[0]), us=" ".join(f"{x(i)},{y(v)}" for i, v in lines[1]),
                grid=[(v, y(v)) for v in range(low, top + 1, step)], start=days[0], end=days[-1], target=y(2))


@app.page()
def index(msg: str = "", all: int = 0):
    places, ca, us = summary()
    days = sorted(set(ca) | set(us), reverse=True)
    days = [d for d in days if (ca.get(d) or (None,))[0] is not None or (us.get(d) or (None,))[0] is not None]
    none = (None, None)
    table = [(d, ca.get(d, none), us.get(d, none)) for d in (days if all else days[:13])]
    return app.render("cpi.html", msg=msg, places=places, table=table, more=len(days) > len(table),
                      chart=chart(ca, us), failed=watch.failed())


@app.action("/refresh")
def refresh():
    return watch.refresh()


@app.card
def card():
    return app.card_html("cpi_card.html", places=summary()[0])
