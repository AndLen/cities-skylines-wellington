"""A point's node key, its plan position rounded to the centimetre, made fast.

Every script keys points by (round(x, 2), round(z, 2)), tens of millions of times a build. Python's
round(x, 2) of a float finds the decimal digits exactly, which makes it slow. Rounding x * 100 to a
whole number and dividing by 100 gives the same float wherever x * 100 is not within a hair of a
half (the product's own rounding can't then cross the half), and the division, like round, gives
the float nearest the decimal answer. Near a half, and where the answer is zero (round keeps the
sign of -0.0), it falls back to round itself. A numpy number keeps numpy's round, as netbuild._r2
does. Checked against round on five million values, halves and zeros included (7 December 2026).
"""
from math import floor


def r2(v):
    """round(v, 2)."""
    if type(v) is float:
        y = v * 100.0
        f = floor(y)
        d = y - f
        if d < 0.4999999:
            if f:
                return f / 100
        elif d > 0.5000001:
            if f != -1:
                return (f + 1) / 100
        return round(v, 2)
    return round(float(v) * 100.0) / 100.0


def key(p):
    """(round(x, 2), round(z, 2)) of a point (x, z)."""
    return (r2(p[0]), r2(p[1]))
