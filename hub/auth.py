"""One password for the whole hub. Each device logs in once and stays logged in for a year.

Set or change it with:  venv/bin/python -m hub.auth
Changing it logs every device out.
"""
import getpass
import hashlib
import hmac
import secrets
import sys
import time

from .app import connect

COOKIE, YEAR = "hub_session", 365 * 86400
MIN_LENGTH, MAX_FAILS, WINDOW = 10, 8, 300
_fails = []  # times of recent wrong passwords, from any device


def setup():
    with connect("hub") as con:
        con.executescript("""CREATE TABLE IF NOT EXISTS login(id INTEGER PRIMARY KEY CHECK(id=1), salt BLOB, hash BLOB);
                             CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, expires REAL);""")


def _hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2 ** 14, r=8, p=1)


def _digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def is_set():
    with connect("hub") as con:
        return con.execute("SELECT 1 FROM login").fetchone() is not None


def set_password(password):
    if len(password) < MIN_LENGTH:
        raise ValueError(f"Use at least {MIN_LENGTH} characters.")
    salt = secrets.token_bytes(16)
    with connect("hub") as con:
        con.execute("INSERT OR REPLACE INTO login VALUES(1,?,?)", (salt, _hash(password, salt)))
        con.execute("DELETE FROM sessions")


def locked():
    _fails[:] = [t for t in _fails if t > time.time() - WINDOW]
    return len(_fails) >= MAX_FAILS


def log_in(password):
    """Returns a session token, or None if the password is wrong."""
    with connect("hub") as con:
        row = con.execute("SELECT salt, hash FROM login").fetchone()
    if not row or len(password) > 1000 or not hmac.compare_digest(_hash(password, row["salt"]), row["hash"]):
        _fails.append(time.time())
        return None
    token = secrets.token_urlsafe(32)
    with connect("hub") as con:
        con.execute("DELETE FROM sessions WHERE expires<?", (time.time(),))
        con.execute("INSERT INTO sessions VALUES(?,?)", (_digest(token), time.time() + YEAR))
    return token


def valid(token):
    if not token:
        return False
    with connect("hub") as con:
        return con.execute("SELECT 1 FROM sessions WHERE token=? AND expires>?",
                           (_digest(token), time.time())).fetchone() is not None


def log_out(token):
    with connect("hub") as con:
        con.execute("DELETE FROM sessions WHERE token=?", (_digest(token or ""),))


if __name__ == "__main__":
    setup()
    if "--if-missing" in sys.argv and is_set():
        sys.exit()
    while True:
        first = getpass.getpass(f"Choose a password for the hub ({MIN_LENGTH} or more characters): ")
        if first != getpass.getpass("Type it again: "):
            print("Those didn't match.")
            continue
        try:
            set_password(first)
        except ValueError as e:
            print(e)
            continue
        print("Password saved.")
        break
