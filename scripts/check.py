"""Asks the live sources for data and says whether the hub can read the answers. Changes nothing.

Run from the repo folder: venv/bin/python scripts/check.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from apps.inflation import cpi  # noqa: E402
from apps.metals import feeds  # noqa: E402
from hub import prices as sources  # noqa: E402

bad = 0


def check(name, fn):
    global bad
    try:
        print(f"OK      {name}: {fn()}")
    except Exception as e:
        bad += 1
        print(f"FAILED  {name}: {type(e).__name__}: {e}")


def inflation():
    c = cpi.download()
    return f"latest is {max(c)}, index {c[max(c)]}"


def stock(get, symbol):
    d = get(symbol)
    return f"{d['name']}, {d['bars'][-1][1]:.2f} {d['currency']} on {d['bars'][-1][0]}, {len(d['bars'])} days"


check("Bank of Canada", inflation)
check("Yahoo direct (fallback), AAPL", lambda: stock(sources.from_yahoo, "AAPL"))
check("Yahoo direct (fallback), SHOP.TO", lambda: stock(sources.from_yahoo, "SHOP.TO"))
check("yfinance, AAPL", lambda: stock(sources.from_yfinance, "AAPL"))
for name, fetch in feeds.FEEDS.values():
    check(name, lambda: "{1:,.2f} on {0}".format(*fetch()[-1]))
print("\nIf yfinance is OK, a failed Yahoo direct line doesn't matter." if bad else "\nEverything answered.")
sys.exit(bool(bad))
