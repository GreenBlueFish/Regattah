"""Copy this folder to apps/<your_app> (lowercase letters, digits, _), change it, and restart the hub.

It gets a tile on the home page, a card on the screens, and its own database file, data/<your_app>.db.
"""
from fastapi import Form

from hub import App, now

app = App(__name__, "Template", "One line about what it does", order=50)
app.schema = "CREATE TABLE IF NOT EXISTS notes(id INTEGER PRIMARY KEY, text TEXT, at TEXT);"


def notes():
    with app.db() as con:
        return con.execute("SELECT * FROM notes ORDER BY id DESC").fetchall()


@app.page()                      # GET /<your_app>/
def index(msg: str = ""):
    return app.render("page.html", msg=msg, notes=notes())


@app.action("/add")              # POST /<your_app>/add
def add(text: str = Form("")):
    if text.strip():
        with app.db() as con:
            con.execute("INSERT INTO notes(text, at) VALUES(?,?)", (text.strip(), now().isoformat()))
    return app.back("Added.")


@app.card                        # what the screens show. Leave it out if you don't want a card.
def card():
    return app.card_html("card.html", notes=notes())


@app.job(hour=6, minute=0)       # runs every day at 6:00. Leave it out if you don't need one.
def tidy():
    with app.db() as con:
        con.execute("DELETE FROM notes WHERE id NOT IN (SELECT id FROM notes ORDER BY id DESC LIMIT 100)")
