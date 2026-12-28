"""Canadian all-items CPI, 2002 = 100, not seasonally adjusted (Bank of Canada series V41690973)."""
import json
import re
import urllib.request
from datetime import date

from .ledger import add_month

URL = "https://www.bankofcanada.ca/valet/observations/V41690973/json?start_date=2016-01-01"

# January 2016 to November 2026, one year per row, so the app works before its first download.
BASE = """
    126.8 127.1 127.9 128.3 128.8 129.1 128.9 128.7 128.8 129.1 128.6 128.4
    129.5 129.7 129.9 130.4 130.5 130.4 130.4 130.5 130.8 130.9 131.3 130.8
    131.7 132.5 132.9 133.3 133.4 133.6 134.3 134.2 133.7 134.1 133.5 133.4
    133.6 134.5 135.4 136.0 136.6 136.3 137.0 136.8 136.2 136.6 136.4 136.4
    136.8 137.4 136.6 135.7 136.1 137.2 137.2 137.0 136.9 137.5 137.7 137.4
    138.2 138.9 139.6 140.3 141.0 141.4 142.3 142.6 142.9 143.9 144.2 144.0
    145.3 146.8 148.9 149.8 151.9 152.9 153.1 152.6 152.7 153.8 154.0 153.1
    153.9 154.5 155.3 156.4 157.0 157.2 158.1 158.7 158.5 158.6 158.8 158.3
    158.3 158.8 159.8 160.6 161.5 161.4 162.1 161.8 161.1 161.8 161.8 161.2
    161.3 163.0 163.5 163.4 164.3 164.4 164.9 164.8 164.9 165.3 165.4 165.0
    165.0 165.9 167.4 168.0 169.6 169.0 169.9 169.8 170.0 170.4 169.3
"""

# Statistics Canada release dates, keyed by the month the figure is for.
RELEASES = {
    "2026-12": "2027-01-18",
    "2027-01": "2027-02-16",
    "2027-02": "2027-03-15",
    "2027-03": "2027-04-19",
    "2027-04": "2027-05-17",
    "2027-05": "2027-06-21",
    "2027-06": "2027-07-19",
    "2027-07": "2027-08-16",
    "2027-08": "2027-09-20",
    "2027-09": "2027-10-18",
    "2027-10": "2027-11-15",
    "2027-11": "2027-12-20",
}


def built_in():
    return {add_month("2016-01", i): float(v) for i, v in enumerate(BASE.split())}


def is_day(s):
    try:
        return date.fromisoformat(s).isoformat() == s
    except ValueError:
        return False


def parse(text):
    out = {}
    for r in json.loads(text)["observations"]:
        try:
            m, v = r["d"][:7], float(r["V41690973"]["v"])
        except (KeyError, TypeError, ValueError):
            continue
        if re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", m) and m >= "2016-01" and 50 < v < 1000:
            out[m] = v
    if len(out) < 100:
        raise ValueError("The Bank of Canada sent back something unexpected")
    return out


def download():
    req = urllib.request.Request(URL, headers={"User-Agent": "regattah-hub"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return parse(r.read().decode())
