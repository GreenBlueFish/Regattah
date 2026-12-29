"""Oil and gas futures, all from Yahoo."""
from hub.prices import closes

FEEDS = {
    "wti": ("US crude oil (WTI)", lambda: closes("CL=F")),            # US$ a barrel
    "brent": ("Brent crude oil", lambda: closes("BZ=F")),             # US$ a barrel
    "henry": ("US natural gas", lambda: closes("NG=F")),              # US$ per million BTU
    "ttf": ("European natural gas", lambda: closes("TTF=F")),         # euros per megawatt hour
    "gasoline": ("US wholesale gasoline", lambda: closes("RB=F")),    # US$ a gallon
    "eur": ("US dollars per euro", lambda: closes("EURUSD=X")),
}
