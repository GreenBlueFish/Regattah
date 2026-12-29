"""Consumer prices. Each feed is monthly, dated the first of the month."""
import csv
import io
import json
import re

from hub.prices import get

START = "2015-01"


def parse_canada(text, series):
    out = []
    for r in json.loads(text)["observations"]:
        v = r.get(series, {}).get("v")
        if v not in (None, "") and r["d"][:7] >= START:
            out.append((r["d"][:7] + "-01", float(v)))
    if not out:
        raise ValueError("The Bank of Canada sent back something unexpected")
    return sorted(out)


def canada(series):
    return parse_canada(get(f"https://www.bankofcanada.ca/valet/observations/{series}/json?start_date={START}-01"), series)


def parse_bls(text):
    """The US Bureau of Labor Statistics' own feed: the last 3 years, up to date the minute it's published."""
    d = json.loads(text)
    if d.get("status") != "REQUEST_SUCCEEDED":
        raise ValueError(" ".join(d.get("message", [])) or "The US statistics bureau turned the request away")
    out = []
    for r in d["Results"]["series"][0]["data"]:
        # M13 is a yearly average. "-" is a month that was never published, like October 2025.
        if re.fullmatch(r"M(0[1-9]|1[0-2])", r["period"]) and re.fullmatch(r"\d+(\.\d+)?", r["value"]):
            out.append((f"{r['year']}-{r['period'][1:]}-01", float(r["value"])))
    return sorted(out)


def parse_fred(text):
    """The St. Louis Fed's copy of the same numbers: the full history, sometimes a little later."""
    out = [(r[0], float(r[1])) for r in csv.reader(io.StringIO(text))
           if len(r) == 2 and re.fullmatch(r"\d{4}-\d\d-01", r[0]) and re.fullmatch(r"\d+(\.\d+)?", r[1]) and r[0][:7] >= START]
    if not out:
        raise ValueError("The St. Louis Fed sent back something unexpected")
    return out


def us(bls, fred):
    """Take whatever either one gives. Only fail when both do."""
    got, error = {}, None
    for fetch in (lambda: parse_fred(get(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={fred}")),
                  lambda: parse_bls(get(f"https://api.bls.gov/publicAPI/v1/timeseries/data/{bls}"))):
        try:
            got.update(fetch())
        except Exception as e:
            error = e
    if not got:
        raise error or ValueError("No US figures")
    return sorted(got.items())


FEEDS = {
    "ca": ("Canadian inflation", lambda: canada("V41690973")),                         # index, 2002 = 100
    "ca_trim": ("Canadian core inflation (trim)", lambda: canada("CPI_TRIM")),         # already a 12-month %
    "ca_median": ("Canadian core inflation (median)", lambda: canada("CPI_MEDIAN")),   # already a 12-month %
    "us": ("US inflation", lambda: us("CUUR0000SA0", "CPIAUCNS")),                     # index, 1982-84 = 100
    "us_core": ("US core inflation", lambda: us("CUUR0000SA0L1E", "CPILFENS")),        # index, 1982-84 = 100
}
