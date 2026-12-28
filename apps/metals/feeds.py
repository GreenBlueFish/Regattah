"""Free sources for metal prices. Every feed returns [(day, value), ...] oldest first."""
import json
import re
import urllib.request
from datetime import date
from html.parser import HTMLParser

from hub import prices, today

MONTHS = "January February March April May June July August September October November December".split()


def get(url, **headers):
    req = urllib.request.Request(url, headers={"User-Agent": prices.AGENT, **headers})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read().decode("utf-8", "replace")


def yahoo(symbol):
    return [(b[0], b[1]) for b in prices.fetch(symbol)["bars"]]


class _Rows(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows, self.cell = [], False

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.rows.append([])
        elif tag in ("td", "th") and self.rows:
            self.rows[-1].append("")
            self.cell = True

    def handle_endtag(self, tag):
        if tag in ("td", "th"):
            self.cell = False

    def handle_data(self, data):
        if self.cell:
            self.rows[-1][-1] += data


def parse_lme(html):
    """Westmetall's table: 24. December 2026 | 2,657.00 (cash settlement) | 3 months | stock"""
    p = _Rows()
    p.feed(html)
    out = {}
    for r in p.rows:
        d = re.fullmatch(r"\s*(\d{1,2})\.\s*([A-Z][a-z]+)\s+(\d{4})\s*", r[0]) if len(r) > 1 else None
        v = r[1].strip().replace(",", "") if d else ""
        if d and d[2] in MONTHS and re.fullmatch(r"\d+(\.\d+)?", v) and float(v) > 0:  # "-" on holidays
            out[date(int(d[3]), MONTHS.index(d[2]) + 1, int(d[1])).isoformat()] = float(v)
    if not out:
        raise ValueError("The London price page has changed and couldn't be read")
    return sorted(out.items())


def lme(field):
    return parse_lme(get(f"https://www.westmetall.com/en/markdaten.php?action=table&field={field}"))


def parse_shanghai(text):
    """Sina's reply is JSON wrapped in a script. Rows are lists or {"d": day, "c": close}."""
    m = re.search(r"=\s*\((\[.*\])\)", text, re.S)
    out = []
    for r in json.loads(m[1]) if m else []:
        day, close = (r["d"], r["c"]) if isinstance(r, dict) else (r[0], r[4])
        if float(close) > 0:
            out.append((day[:10], float(close)))
    if not out:
        raise ValueError("Shanghai prices couldn't be read")
    return sorted(out)[-300:]


def shanghai(symbol):
    return parse_shanghai(get(
        "https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20_x=/InnerFuturesNewService.getDailyKLine"
        f"?symbol={symbol}&type={today():%Y_%m_%d}", Referer="https://finance.sina.com.cn"))


FEEDS = {
    "cu_comex": ("New York copper futures", lambda: yahoo("HG=F")),                # US$ per lb
    "al_comex": ("New York aluminum futures", lambda: yahoo("ALI=F")),             # US$ per tonne
    "al_midwest": ("US Midwest aluminum premium", lambda: yahoo("AUP=F")),         # US$ per lb
    "al_europe": ("European duty-paid aluminum premium", lambda: yahoo("EDP=F")),  # US$ per tonne
    "cu_lme": ("London copper", lambda: lme("LME_Cu_cash")),                       # US$ per tonne
    "al_lme": ("London aluminum", lambda: lme("LME_Al_cash")),                     # US$ per tonne
    "cu_shanghai": ("Shanghai copper", lambda: shanghai("CU0")),                   # yuan per tonne, with VAT
    "al_shanghai": ("Shanghai aluminum", lambda: shanghai("AL0")),                 # yuan per tonne, with VAT
    "cny": ("Yuan per US dollar", lambda: yahoo("CNY=X")),
}
