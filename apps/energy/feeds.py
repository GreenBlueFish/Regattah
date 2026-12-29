"""Oil and gas futures from Yahoo, and Alberta's monthly average for Western Canadian Select."""
import json
import re

from hub.prices import closes, get

ALBERTA = "https://api.economicdata.alberta.ca/data?table=OilPrices&Type=WCS;WTI"


def parse_alberta(text, kind):
    """Records like {"Date": "2026-10-01T00:00:00", "Type ": "WCS", "Unit": ..., "Value": 55.2}, spaces and all."""
    out = {}
    for r in json.loads(text):
        r = {k.strip().lower(): v for k, v in r.items()}
        day = str(r.get("date", ""))
        if str(r.get("type", "")).strip().upper() == kind and re.match(r"\d{4}-\d\d", day) and r.get("value") not in (None, ""):
            if day[:4] >= "2015":
                out[day[:7] + "-01"] = float(r["value"])
    if not out:
        raise ValueError("Alberta's oil price data couldn't be read")
    return sorted(out.items())


def alberta(kind):
    return parse_alberta(get(ALBERTA, Accept="application/json"), kind)


FEEDS = {
    "wti": ("US crude oil (WTI)", lambda: closes("CL=F")),            # US$ a barrel
    "brent": ("Brent crude oil", lambda: closes("BZ=F")),             # US$ a barrel
    "wcs": ("Western Canadian Select, monthly", lambda: alberta("WCS")),   # US$ a barrel
    "wti_month": ("WTI, monthly", lambda: alberta("WTI")),                 # US$ a barrel, to compare WCS with
    "henry": ("US natural gas", lambda: closes("NG=F")),              # US$ per million BTU
    "ttf": ("European natural gas", lambda: closes("TTF=F")),         # euros per megawatt hour
    "gasoline": ("US wholesale gasoline", lambda: closes("RB=F")),    # US$ a gallon
    "eur": ("US dollars per euro", lambda: closes("EURUSD=X")),
}
