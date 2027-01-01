"""Where prices come from. To use another source, change fetch() to return the same thing.

Prices are Yahoo's. They are free and need no key, but it isn't an official service and can change.
yfinance goes first, because Yahoo often turns plain requests away with "429 Too Many Requests".
The plain request is the fallback, for machines that can't install yfinance.
"""
import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

URL = "https://query1.finance.yahoo.com/v8/finance/chart/{}?interval=1d&events=div%2Csplit&"
AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"


class NotFound(Exception):
    """The source answered, and has no such ticker."""


def get(url, **headers):
    """Fetch a page as text, the way a browser would ask for it."""
    req = urllib.request.Request(url, headers={"User-Agent": AGENT, **headers})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read().decode("utf-8", "replace")


def parse(text):
    r = json.loads(text)["chart"]["result"][0]
    meta, q = r["meta"], r["indicators"]["quote"][0]
    offset = meta.get("gmtoffset", 0)
    bars = {}
    for t, close, vol in zip(r.get("timestamp", []), q.get("close", []), q.get("volume", [])):
        if close:  # days without trading come through as null
            bars[datetime.fromtimestamp(t + offset, timezone.utc).date().isoformat()] = (float(close), int(vol or 0))
    if not bars:
        raise NotFound("no prices")
    events = r.get("events") or {}
    day = lambda e: datetime.fromtimestamp(e["date"] + offset, timezone.utc).date().isoformat()  # noqa: E731
    return dict(name=meta.get("longName") or meta.get("shortName") or meta["symbol"], currency=meta.get("currency") or "",
                bars=[(d, *bars[d]) for d in sorted(bars)],
                dividends=sorted((day(e), float(e["amount"])) for e in (events.get("dividends") or {}).values()),
                splits=sorted((day(e), e["numerator"] / e["denominator"]) for e in (events.get("splits") or {}).values()))


def from_yahoo(symbol, start=None):
    span = "range=1y"
    if start:
        first = datetime.fromisoformat(start).replace(tzinfo=timezone.utc)
        span = f"period1={int(first.timestamp())}&period2={int(datetime.now(timezone.utc).timestamp())}"
    req = urllib.request.Request(URL.format(urllib.parse.quote(symbol)) + span, headers={"User-Agent": AGENT})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return parse(r.read().decode())
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise NotFound(symbol) from None
        raise


def from_yfinance(symbol, start=None):
    import yfinance
    t = yfinance.Ticker(symbol)
    h = t.history(auto_adjust=False, **({"start": start} if start else {"period": "1y"}))
    if h.empty:
        raise NotFound(f"no prices for {symbol}")
    m = t.history_metadata or {}

    def events(h, column):
        return [(d.date().isoformat(), float(v)) for d, v in zip(h.index, h[column]) if v > 0] if column in h else []
    bars = [(d.date().isoformat(), float(c), int(v or 0)) for d, c, v in zip(h.index, h["Close"], h["Volume"]) if c == c]
    return dict(name=m.get("longName") or m.get("shortName") or symbol, currency=m.get("currency") or "", bars=bars,
                dividends=events(h, "Dividends"), splits=events(h, "Stock Splits"))


def fetch(symbol, start=None):
    """The last year, or everything since start (an ISO day).

    -> {"name", "currency", "bars": [(day, close, volume), ...], "dividends": [(day, per share), ...],
        "splits": [(day, new shares for each old one), ...]}, all oldest first.
    Closes and dividends are in today's shares: a split rewrites the older ones.
    """
    try:
        return from_yfinance(symbol, start)
    except Exception as e:
        first = e
    try:
        return from_yahoo(symbol, start)
    except NotFound:
        raise
    except Exception:
        raise first from None


def closes(symbol):
    """Just [(day, close), ...]."""
    return [(b[0], b[1]) for b in fetch(symbol)["bars"]]
