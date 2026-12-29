"""For apps that follow numbers from the web: fetches feeds, keeps their history, works out changes.

An app gives it a module with FEEDS = {"key": ("Name people read", function returning [(day, value), ...])}.
"""
import logging
from datetime import date

from .app import now

log = logging.getLogger("hub.watch")
SCHEMA = """
CREATE TABLE IF NOT EXISTS points(feed TEXT, day TEXT, value REAL, PRIMARY KEY(feed, day));
CREATE TABLE IF NOT EXISTS status(feed TEXT PRIMARY KEY, updated TEXT, error TEXT);
"""


def pct(n):
    return ("−" if round(n, 3) < 0 else "+" if round(n, 3) > 0 else "") + f"{abs(n) * 100:.1f}%"


class Watch:
    def __init__(self, app, feeds):
        self.app, self.feeds = app, feeds
        app.schema = SCHEMA
        app._env.filters.update(pct=pct, month=month_name)

    def update(self):
        """Fetch every feed. One failing leaves the others alone and keeps its last figures."""
        bad = []
        for feed, (name, fetch) in self.feeds.FEEDS.items():
            error = None
            try:
                points = fetch()
            except Exception as e:
                log.warning("Could not update %s: %s", name, e)
                error, points = str(e)[:200] or type(e).__name__, []
                bad.append(name)
            with self.app.db() as con:
                con.executemany("INSERT OR REPLACE INTO points VALUES(?,?,?)", [(feed, d, v) for d, v in points])
                con.execute("INSERT INTO status VALUES(?,?,?) ON CONFLICT(feed) DO UPDATE SET "
                            "updated=COALESCE(excluded.updated, updated), error=excluded.error",
                            (feed, None if error else now().isoformat(), error))
        if len(bad) == len(self.feeds.FEEDS):
            raise RuntimeError("None of the sources answered")
        return bad

    def refresh(self):
        """Update because someone pressed the button, then go back to the page and say how it went."""
        try:
            bad = self.update()
        except RuntimeError as e:
            return self.app.back(f"{e}. Showing the last figures.")
        return self.app.back(f"Updated, except for: {', '.join(bad)}." if bad else "Updated.")

    def failed(self):
        with self.app.db() as con:
            return [self.feeds.FEEDS[r["feed"]][0] for r in con.execute("SELECT feed FROM status WHERE error IS NOT NULL")
                    if r["feed"] in self.feeds.FEEDS]

    def series(self, feed, scale=1):
        with self.app.db() as con:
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


def row(name, points, note, parts=()):
    """What a table needs for one price: the latest, the changes, and a small line for the last 3 months."""
    if not points:
        return dict(name=name, value=None, note=note)
    vals = [v for _, v in points]
    back = lambda n: vals[-1] / vals[-1 - n] - 1 if len(vals) > n and vals[-1 - n] > 0 else None  # noqa: E731
    line = vals[-64:]
    lo, hi = min(line), max(line)
    return dict(name=name, value=vals[-1], day=points[-1][0], d1=back(1), d21=back(21), note=note, parts=parts,
                spark=" ".join(f"{i * 100 / max(1, len(line) - 1):.1f},{27 - (v - lo) / ((hi - lo) or 1) * 24:.1f}" for i, v in enumerate(line)))


def month_name(day, short=False):
    return date.fromisoformat(day).strftime("%b %Y" if short else "%B %Y")
