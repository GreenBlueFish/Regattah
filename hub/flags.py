"""International maritime signal flags. Each app flies the flag of its first letter."""
from markupsafe import Markup

R, B, Y, W, K = "#d0202e", "#1358a6", "#ffd23c", "#ffffff", "#14181c"


def _r(x, y, w, h, c):
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{c}"/>'


def _p(points, c):
    return f'<polygon points="{points}" fill="{c}"/>'


def _bg(c):
    return _r(0, 0, 60, 60, c)


def _rows(*cs):
    h = 60 / len(cs)
    return "".join(_r(0, round(i * h, 2), 60, round(h, 2), c) for i, c in enumerate(cs))


def _cols(*cs):
    w = 60 / len(cs)
    return "".join(_r(round(i * w, 2), 0, round(w, 2), 60, c) for i, c in enumerate(cs))


def _checks(n, a, b):
    s = 60 // n
    return "".join(_r(x * s, y * s, s, s, a if (x + y) % 2 == 0 else b) for x in range(n) for y in range(n))


def _saltire(c):
    return f'<path d="M0 0L60 60M60 0L0 60" stroke="{c}" stroke-width="13"/>'


FLAGS = {
    "A": _r(0, 0, 30, 60, W) + _p("30,0 60,0 45,30 60,60 30,60", B),
    "B": _p("0,0 60,0 45,30 60,60 0,60", R),
    "C": _rows(B, W, R, W, B),
    "D": _rows(Y, B, B, Y),
    "E": _rows(B, R),
    "F": _bg(W) + _p("30,0 60,30 30,60 0,30", R),
    "G": _cols(Y, B, Y, B, Y, B),
    "H": _cols(W, R),
    "I": _bg(Y) + f'<circle cx="30" cy="30" r="15" fill="{K}"/>',
    "J": _rows(B, W, B),
    "K": _cols(Y, B),
    "L": _checks(2, Y, K),
    "M": _bg(B) + _saltire(W),
    "N": _checks(4, B, W),
    "O": _p("0,0 60,0 60,60", R) + _p("0,0 60,60 0,60", Y),
    "P": _bg(B) + _r(18, 18, 24, 24, W),
    "Q": _bg(Y),
    "R": _bg(R) + _r(24, 0, 12, 60, Y) + _r(0, 24, 60, 12, Y),
    "S": _bg(W) + _r(18, 18, 24, 24, B),
    "T": _cols(R, W, B),
    "U": _checks(2, R, W),
    "V": _bg(W) + _saltire(R),
    "W": _bg(B) + _r(12, 12, 36, 36, W) + _r(22, 22, 16, 16, R),
    "X": _bg(W) + _r(24, 0, 12, 60, B) + _r(0, 24, 60, 12, B),
    "Y": _bg(Y) + "".join(_p(f"{x},0 {x + 12},0 {x - 48},60 {x - 60},60", R) for x in range(12, 120, 24)),
    "Z": _p("0,0 60,0 30,30", Y) + _p("60,0 60,60 30,30", B) + _p("0,60 60,60 30,30", R) + _p("0,0 0,60 30,30", K),
}


def flag(title, size=44):
    letter = next((c for c in title.upper() if c in FLAGS), "R")
    return Markup(f'<svg class="flag" width="{size}" height="{size}" viewBox="0 0 60 60" '
                  f'aria-hidden="true">{FLAGS[letter]}</svg>')
