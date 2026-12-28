"""The one class a little app needs. See apps/_template for a working example."""
import os
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from fastapi import APIRouter
from fastapi.responses import HTMLResponse, RedirectResponse
from jinja2 import Environment, FileSystemLoader
from markupsafe import Markup

from .flags import flag

ROOT = Path(__file__).resolve().parent.parent
TZ = ZoneInfo(os.environ.get("HUB_TZ", "America/Toronto"))


def data_dir():
    d = Path(os.environ.get("HUB_DATA", ROOT / "data"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def now():
    return datetime.now(TZ)


def today():
    return now().date()


def fmt_day(d):
    """2026-12-28 -> Dec 28, 2026. Takes a date or an ISO string."""
    if isinstance(d, str):
        d = date.fromisoformat(d[:10])
    return f"{d:%b} {d.day}, {d.year}"


@contextmanager
def connect(name):
    """Open data/<name>.db. Commits on success, rolls back on an error."""
    con = sqlite3.connect(data_dir() / f"{name}.db", timeout=15)
    con.row_factory = sqlite3.Row
    try:
        with con:
            yield con
    finally:
        con.close()


def environment(*folders):
    env = Environment(
        loader=FileSystemLoader([str(f) for f in folders] + [str(ROOT / "hub/templates")]),
        autoescape=True, trim_blocks=True, lstrip_blocks=True)
    env.globals["flag"] = flag
    env.filters["day"] = fmt_day
    return env


class App:
    def __init__(self, module, title, blurb="", order=50):
        self.id = module.split(".")[-1]
        self.title, self.blurb, self.order = title, blurb, order
        self.router = APIRouter(prefix=f"/{self.id}")
        self.jobs = []
        self.schema = ""
        self._card = None
        self._env = environment(ROOT / "apps" / self.id / "templates")

    # Pages
    def page(self, path="/"):
        return self.router.get(path, response_class=HTMLResponse)

    def action(self, path):
        return self.router.post(path)

    def render(self, template, status=200, **ctx):
        return HTMLResponse(self._env.get_template(template).render(app=self, **ctx), status)

    def back(self, msg="", path="/"):
        """Go back to a page after an action, with a short message at the top."""
        q = "?" + urlencode({"msg": msg}) if msg else ""
        return RedirectResponse(f"/{self.id}{path}{q}", 303)

    # Dashboard card
    def card(self, fn):
        self._card = fn
        return fn

    def card_html(self, template, **ctx):
        return Markup(self._env.get_template(template).render(app=self, **ctx))

    # Storage: every app gets its own database file
    def db(self):
        return connect(self.id)

    # Scheduled work. Takes APScheduler cron fields, e.g. hour=7, minute=30, day_of_week="mon-fri"
    def job(self, **cron):
        def wrap(fn):
            self.jobs.append((fn, cron))
            return fn
        return wrap
