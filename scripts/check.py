"""Asks the live sources for data and says whether the hub can read the answers. Changes nothing.

Run from the repo folder: venv/bin/python scripts/check.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from apps.cpi import feeds as inflation  # noqa: E402
from apps.energy import feeds as energy  # noqa: E402
from apps.metals import feeds as metals  # noqa: E402
from hub import prices as sources  # noqa: E402

bad = 0


def check(name, fn):
    global bad
    try:
        print(f"OK      {name}: {fn()}")
    except Exception as e:
        bad += 1
        print(f"FAILED  {name}: {type(e).__name__}: {e}")


def stock(get, symbol):
    d = get(symbol)
    return f"{d['name']}, {d['bars'][-1][1]:.2f} {d['currency']} on {d['bars'][-1][0]}, {len(d['bars'])} days"


check("Yahoo direct (fallback), AAPL", lambda: stock(sources.from_yahoo, "AAPL"))
check("Yahoo direct (fallback), SHOP.TO", lambda: stock(sources.from_yahoo, "SHOP.TO"))
check("yfinance, AAPL", lambda: stock(sources.from_yfinance, "AAPL"))
for name, fetch in [*inflation.FEEDS.values(), *metals.FEEDS.values(), *energy.FEEDS.values()]:
    check(name, lambda: "{1:,.2f} on {0}".format(*fetch()[-1]))
def history(symbol):
    d = sources.fetch(symbol, "2010-01-01")
    return f"{d['bars'][0][0]} to {d['bars'][-1][0]}, {len(d['dividends'])} dividends, {d['currency']}"


for symbol in ("VOO", "XIU.TO", "CAD=X"):
    check(f"Portfolio history, {symbol}", lambda: history(symbol))
print("\nIf yfinance is OK, a failed Yahoo direct line doesn't matter." if bad else "\nEverything answered.")
sys.exit(bool(bad))
