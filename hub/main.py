"""The hub: finds the little apps, runs their jobs, serves the home page and the screens."""
import importlib
import json
import logging
import re
import sqlite3
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from urllib.parse import urlencode, urlsplit

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from . import auth
from .app import ROOT, TZ, App, connect, data_dir, environment, now

log = logging.getLogger("hub")
VERSION = str(int(time.time()))  # changes on restart, so screens reload themselves after an update
RETRY_MINUTES, RETRIES, KEEP_BACKUPS = 20, 3, 14
RESERVED = {"screen", "screens", "static", "health", "login", "logout", "manifest"}

env = environment()
apps, broken = {}, {}
scheduler = BackgroundScheduler(timezone=TZ, job_defaults={"coalesce": True, "misfire_grace_time": 3600})


def load_apps():
    """Every folder in apps/ with an __init__.py is an app. Names starting with _ are skipped."""
    for folder in sorted((ROOT / "apps").iterdir()):
        if not (folder / "__init__.py").exists() or folder.name[0] in "_.":
            continue
        try:
            if folder.name in RESERVED or not re.fullmatch(r"[a-z][a-z0-9_]*", folder.name):
                raise ValueError("Folder name must be lowercase letters, digits or _, and not a name the hub uses")
            a = importlib.import_module(f"apps.{folder.name}").app
            if not isinstance(a, App):
                raise TypeError("`app` must be a hub.App")
            with a.db() as con:
                con.execute("PRAGMA journal_mode=WAL")
                con.executescript(a.schema)
            apps[a.id] = a
        except Exception as e:  # one bad app must not take the others down
            log.exception("Could not load app %s", folder.name)
            broken[folder.name] = f"{type(e).__name__}: {e}"


# Jobs

def job_key(a, fn):
    return f"{a.id}.{fn.__name__}"


def run_job(a, fn, attempt=0):
    error = None
    try:
        fn()
    except Exception as e:
        log.exception("Job %s failed", job_key(a, fn))
        error = f"{type(e).__name__}: {e}"
        if attempt < RETRIES and scheduler.running:
            scheduler.add_job(run_job, "date", run_date=now() + timedelta(minutes=RETRY_MINUTES),
                              args=[a, fn, attempt + 1], id=job_key(a, fn) + ".retry", replace_existing=True)
    with connect("hub") as con:
        con.execute("INSERT INTO jobs(key, ok_at, error) VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET "
                    "ok_at=COALESCE(excluded.ok_at, ok_at), error=excluded.error",
                    (job_key(a, fn), None if error else now().isoformat(), error))


def start_jobs():
    with connect("hub") as con:
        done = {r["key"]: r["ok_at"] for r in con.execute("SELECT key, ok_at FROM jobs")}
    for a in apps.values():
        for fn, cron in a.jobs:
            trigger = CronTrigger(timezone=TZ, **cron)
            scheduler.add_job(run_job, trigger, args=[a, fn], id=job_key(a, fn))
            # If the machine was off when this should have run, run it now.
            last = done.get(job_key(a, fn))
            due = trigger.get_next_fire_time(None, datetime.fromisoformat(last)) if last else now()
            if due and due <= now():
                scheduler.add_job(run_job, args=[a, fn])
    scheduler.add_job(backup, "cron", hour=3, minute=10)
    scheduler.start()


def backup():
    """Copy every database into data/backups/<day>/ and keep the last two weeks."""
    root = data_dir() / "backups"
    dest = root / now().date().isoformat()
    dest.mkdir(parents=True, exist_ok=True)
    for f in data_dir().glob("*.db"):
        src, out = sqlite3.connect(f), sqlite3.connect(dest / f.name)
        try:
            src.backup(out)
        finally:
            src.close()
            out.close()
    for old in sorted(d for d in root.iterdir() if d.is_dir())[:-KEEP_BACKUPS]:
        for f in old.iterdir():
            f.unlink()
        old.rmdir()


# The web app

def setup():
    with connect("hub") as con:
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript("""
            CREATE TABLE IF NOT EXISTS jobs(key TEXT PRIMARY KEY, ok_at TEXT, error TEXT);
            CREATE TABLE IF NOT EXISTS screens(slug TEXT PRIMARY KEY, title TEXT, cards TEXT, seconds INTEGER, theme TEXT);
            CREATE TABLE IF NOT EXISTS flags(name TEXT PRIMARY KEY);
        """)
        # Two screens to start with, once. "*" means every app, including ones added later.
        if con.execute("INSERT OR IGNORE INTO flags VALUES('seeded')").rowcount:
            for slug, title in (("ipad", "iPad"), ("yoga", "Yoga")):
                con.execute("INSERT OR IGNORE INTO screens VALUES(?,?,?,?,?)", (slug, title, '["*"]', 300, "dark"))


setup()
auth.setup()
load_apps()


@asynccontextmanager
async def lifespan(_):
    start_jobs()
    yield
    scheduler.shutdown(wait=False)


web = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
web.mount("/static", StaticFiles(directory=ROOT / "hub/static"), name="static")
env.globals["version"] = VERSION
for _a in apps.values():
    _a._env.globals["version"] = VERSION
    web.include_router(_a.router)


PUBLIC = ("/static/", "/login", "/manifest.json", "/health")


@web.middleware("http")
async def guard(request: Request, call_next):
    path = request.url.path
    # Stop other websites from posting forms into the hub.
    origin = request.headers.get("origin")
    if request.method == "POST" and origin and urlsplit(origin).netloc != request.headers.get("host"):
        return PlainTextResponse("Forms can only be sent from the hub's own pages.", 403)
    if not path.startswith(PUBLIC) and not auth.valid(request.cookies.get(auth.COOKIE)):
        if request.method != "GET" or request.query_params.get("part"):
            return PlainTextResponse("Log in first.", 401)
        return RedirectResponse("/login?" + urlencode({"next": path}), 303)
    return await call_next(request)


def page(name, status=200, **ctx):
    return HTMLResponse(env.get_template(name).render(**ctx), status)


def ordered():
    return sorted(apps.values(), key=lambda a: (a.order, a.title))


def card_for(a):
    try:
        return a._card()
    except Exception:
        log.exception("Card for %s failed", a.id)
        return "This card hit an error. The details are in the hub's log."


@web.get("/", response_class=HTMLResponse)
def home():
    with connect("hub") as con:
        failing = [dict(r) for r in con.execute("SELECT key, error FROM jobs WHERE error IS NOT NULL")]
    failing = [f for f in failing if f["key"].split(".")[0] in apps]
    for f in failing:
        f["title"] = apps[f["key"].split(".")[0]].title
    return page("home.html", apps=ordered(), broken=broken, failing=failing)


@web.get("/health")
def health():
    return JSONResponse({"ok": not broken})


# Login

def safe_next(path):
    return path if re.fullmatch(r"/[A-Za-z0-9_-][A-Za-z0-9_/-]*", path or "") else "/"


@web.get("/login", response_class=HTMLResponse)
def login_page(next: str = "/"):
    return page("login.html", ready=auth.is_set(), next=safe_next(next))


@web.post("/login")
def login(password: str = Form(""), next: str = Form("/")):
    if auth.locked():
        return page("login.html", 429, ready=True, next=safe_next(next), error="Too many wrong tries. Wait five minutes and try again.")
    token = auth.log_in(password)
    if not token:
        return page("login.html", 401, ready=auth.is_set(), next=safe_next(next), error="That password isn't right.")
    r = RedirectResponse(safe_next(next), 303)
    # Not marked Secure because the hub is plain HTTP on the home network (the old iPad needs that).
    r.set_cookie(auth.COOKIE, token, max_age=auth.YEAR, httponly=True, samesite="lax")
    return r


@web.post("/logout")
def logout(request: Request):
    auth.log_out(request.cookies.get(auth.COOKIE))
    r = RedirectResponse("/login", 303)
    r.delete_cookie(auth.COOKIE)
    return r


@web.get("/manifest.json")
def manifest():
    return {"name": "Regattah", "short_name": "Regattah", "start_url": "/", "display": "standalone",
            "background_color": "#f2f5f7", "theme_color": "#0e2a3f",
            "icons": [{"src": "/static/icon.png", "sizes": "512x512", "type": "image/png"}]}


# Screens

def get_screens():
    with connect("hub") as con:
        out = [dict(r) for r in con.execute("SELECT * FROM screens ORDER BY title")]
    for s in out:
        s["cards"] = json.loads(s["cards"])
    return out


@web.get("/screen/{slug}", response_class=HTMLResponse)
def screen(slug: str, part: int = 0):
    s = next((s for s in get_screens() if s["slug"] == slug), None)
    if not s:
        return page("missing.html", 404, slug=slug)
    chosen = [a for a in ordered() if a._card and ("*" in s["cards"] or a.id in s["cards"])]
    t = now()
    r = page("screen_part.html" if part else "screen.html", s=s, cards=[(a, card_for(a)) for a in chosen],
             clock=f"{t.hour % 12 or 12}:{t:%M} {'am' if t.hour < 12 else 'pm'}", date=f"{t:%A, %B} {t.day}")
    r.headers["X-Hub-Version"] = VERSION
    r.headers["Cache-Control"] = "no-store"
    return r


@web.get("/screens", response_class=HTMLResponse)
def screens(request: Request, msg: str = ""):
    return page("screens.html", screens=get_screens(), apps=[a for a in ordered() if a._card], msg=msg,
                host=request.headers.get("host", ""))


@web.post("/screens")
async def save_screen(request: Request):
    f = await request.form()
    title = str(f.get("title", "")).strip()[:40]
    slug = str(f.get("slug", "")) or re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    if not title or not slug:
        return RedirectResponse("/screens?msg=Give+the+screen+a+name+with+letters+or+numbers.", 303)
    cards = ["*"] if f.get("all") else [c for c in f.getlist("cards") if c in apps]
    seconds = {"60": 60, "300": 300, "900": 900}.get(str(f.get("seconds")), 300)
    theme = "light" if f.get("theme") == "light" else "dark"
    with connect("hub") as con:
        if not f.get("slug") and con.execute("SELECT 1 FROM screens WHERE slug=?", (slug,)).fetchone():
            return RedirectResponse("/screens?msg=There+is+already+a+screen+with+that+name.", 303)
        con.execute("INSERT OR REPLACE INTO screens VALUES(?,?,?,?,?)", (slug, title, json.dumps(cards), seconds, theme))
    return RedirectResponse("/screens?msg=Saved.", 303)


@web.post("/screens/delete")
def delete_screen(slug: str = Form("")):
    with connect("hub") as con:
        con.execute("DELETE FROM screens WHERE slug=?", (slug,))
    return RedirectResponse("/screens?msg=Screen+removed.", 303)
