"""Bin log samples onto ECU map axes (rpm x load), like a TunerPro histogram overlay.

The axes come from the active profile's ``grid`` section; set them to the breakpoints of the map
you edit and a cell in the overlay is the same cell as in your editor. Each value is the mean (or
worst, for knock) of the samples that fall nearest to that breakpoint. When the profile's load
column isn't logged, boost is used instead.
"""
from bisect import bisect_left

from . import profile


def axes():
    g = profile.active()["grid"]
    return g["rpm_axis"], g.get("load_col", "airmass"), g["load_axis"], g["boost_axis"], g.get("load_label", "load")


def _nearest(axis, v):
    i = bisect_left(axis, v)
    if i <= 0:
        return 0
    if i >= len(axis):
        return len(axis) - 1
    return i if axis[i] - v < v - axis[i - 1] else i - 1


# value name -> (function(sample) -> value or None, aggregate, unit, colour scale, reversed)
def _knock(s):
    ks = [s.get(f"knock{c}") for c in range(1, 5)]
    ks = [k for k in ks if k is not None]
    return min(ks) if ks else None


def _lam_err(s):
    if s.get("lambda") is None or s.get("lambda_sp") is None or s["lambda"] > 1.5:
        return None
    return s["lambda"] - s["lambda_sp"]


def _boost_err(s):
    if s.get("map_kpa") is None or s.get("map_sp_kpa") is None:
        return None
    return (s["map_kpa"] - s["map_sp_kpa"]) * 10  # hPa


def _rail_pct(s):
    if s.get("fp_di") is None or not s.get("fp_di_sp"):
        return None
    return (s["fp_di"] - s["fp_di_sp"]) / s["fp_di_sp"] * 100


VALUES = {
    "ign": (lambda s: s.get("ign"), "mean", "° timing", "RdYlGn", False),
    "knock": (_knock, "min", "° worst knock retard", "Reds", True),
    "lambda": (lambda s: s.get("lambda") if (s.get("lambda") or 9) < 1.5 else None, "mean", "lambda", "RdBu", False),
    "lambda_err": (_lam_err, "mean", "lambda − target (+ = lean)", "RdBu", True),
    "boost_err": (_boost_err, "mean", "hPa over boost target", "RdBu", True),
    "rail_pct": (_rail_pct, "mean", "% rail vs target", "RdBu", False),
    "iat": (lambda s: s.get("iat"), "mean", "°C IAT", "YlOrRd", False),
    "count": (lambda s: 1.0, "count", "samples", "Blues", False),
}


def grid(samples, value="ign", load="airmass", only_pulls=False, pull_spans=None):
    """-> dict(x, y, z, n, unit, colorscale, reversescale, load_label). z[y][x] = None where empty.

    only_pulls uses each sample's pull_no when present (works across several logs), else pull_spans.
    """
    fn, agg, unit, cs, rev = VALUES[value]
    rpm_axis, load_col, load_axis, boost_axis, load_label = axes()
    if load_col == "boost_bar":
        load_axis = boost_axis
    use_boost = load == "boost" or not any(s.get(load_col) for s in samples)
    yaxis = boost_axis if use_boost else load_axis
    acc = [[[] for _ in rpm_axis] for _ in yaxis]
    for s in samples:
        if only_pulls:
            if "pull_no" in s:
                if s["pull_no"] is None:
                    continue
            elif pull_spans and not any(a <= s["t"] <= b for a, b in pull_spans):
                continue
        rpm = s.get("rpm")
        ld = s.get("boost_bar") if use_boost else s.get(load_col)
        if rpm is None or ld is None or rpm < 600:
            continue
        v = fn(s)
        if v is None:
            continue
        acc[_nearest(yaxis, ld)][_nearest(rpm_axis, rpm)].append(v)
    z, n = [], []
    for row in acc:
        zr, nr = [], []
        for cell in row:
            nr.append(len(cell))
            if not cell:
                zr.append(None)
            elif agg == "min":
                zr.append(round(min(cell), 3))
            elif agg == "count":
                zr.append(float(len(cell)))
            else:
                zr.append(round(sum(cell) / len(cell), 3))
        z.append(zr)
        n.append(nr)
    return {"x": rpm_axis, "y": yaxis, "z": z, "n": n, "unit": unit, "colorscale": cs, "reversescale": rev,
            "load_label": "boost (bar)" if use_boost else load_label}
