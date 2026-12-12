"""Find full-load pulls in a log and run the tuning stop rules on them.

The default rules are a common "stop and back off" list for a turbo petrol tune: knock retard held
at 3 deg or more on any cylinder, lambda more than 0.03 off target at full load, low-pressure fuel
dropping under load, the high-pressure rail not reaching target, IAT climbing pull after pull, and
boost more than 150 hPa over target. The thresholds come from the active profile (profile.py), so
they can be tuned per car without touching code.
"""
from statistics import median

from . import profile


class _FromProfile(dict):
    """Read-through view of one profile section, so RULES["knock"] always reflects the active profile."""

    def __init__(self, key):
        super().__init__()
        self._key = key

    def _d(self):
        return profile.active()[self._key]

    def __getitem__(self, k):
        return self._d()[k]

    def get(self, k, default=None):
        return self._d().get(k, default)

    def __iter__(self):
        return iter(self._d())

    def __len__(self):
        return len(self._d())

    def __repr__(self):
        return repr(self._d())


PULL = _FromProfile("pull")
RULES = _FromProfile("rules")


def enabled(rule):
    return RULES.get(rule, {}).get("enabled", True)

RULE_ORDER = ["knock", "lambda", "lpfp", "hpfp", "boost_over", "boost_short", "iat"]
RULE_TITLE = {
    "knock": "Knock retard",
    "lambda": "Lambda vs target",
    "lpfp": "LPFP (low pressure) vs target",
    "hpfp": "HPFP rail vs target",
    "boost_over": "Boost overshoot",
    "boost_short": "Boost short of target",
    "iat": "IAT",
}
RANK = {"n/a": 0, "ok": 1, "warn": 2, "fail": 3}
MAX_DT = 1.0  # a gap longer than this between samples counts as 1 s at most


def _dts(t):
    if len(t) < 2:
        return [0.1] * len(t)
    d = [min(max(t[i + 1] - t[i], 0.0), MAX_DT) for i in range(len(t) - 1)]
    return d + [median(d)]


def _runs(flags, t, dt):
    """Contiguous True runs -> [(i0, i1, seconds)] (i1 inclusive)."""
    out, i, n = [], 0, len(flags)
    while i < n:
        if flags[i]:
            j = i
            while j + 1 < n and flags[j + 1]:
                j += 1
            out.append((i, j, sum(dt[i:j + 1])))
            i = j + 1
        else:
            i += 1
    return out


def find_pulls(samples):
    t = [s["t"] for s in samples]
    dt = _dts(t)
    flags = [
        (s.get("pedal") or 0) >= PULL["pedal_min"] and (s.get("rpm") or 0) >= PULL["rpm_min"]
        for s in samples
    ]
    runs = _runs(flags, t, dt)
    merged = []
    for r in runs:
        if merged and t[r[0]] - t[merged[-1][1]] <= PULL["merge_gap_s"] + dt[merged[-1][1]]:
            a = merged[-1]
            merged[-1] = (a[0], r[1], sum(dt[a[0]:r[1] + 1]))
        else:
            merged.append(r)
    return [(i0, i1) for i0, i1, secs in merged if secs >= PULL["min_s"]]


def _vals(seg, col):
    return [s.get(col) for s in seg]


def _has(seg, *cols):
    return all(any(s.get(c) is not None for s in seg) for c in cols)


def _mx(xs):
    xs = [x for x in xs if x is not None]
    return max(xs) if xs else None


def _mn(xs):
    xs = [x for x in xs if x is not None]
    return min(xs) if xs else None


def pull_stats(no, seg):
    gears = [int(s["gear"]) for s in seg if s.get("gear") is not None and 1 <= s["gear"] <= 6]
    knock = {f"knock{c}_min": _mn(_vals(seg, f"knock{c}")) for c in range(1, 5)}
    dev = [abs(s["lambda"] - s["lambda_sp"]) for s in seg
           if s.get("lambda") is not None and s.get("lambda_sp") is not None]
    boost_err = [s["map_kpa"] - s["map_sp_kpa"] for s in seg
                 if s.get("map_kpa") is not None and s.get("map_sp_kpa") is not None]
    return {
        "pull_no": no,
        "t_start": seg[0]["t"],
        "t_end": seg[-1]["t"],
        "rpm_start": seg[0].get("rpm"),
        "rpm_end": _mx(_vals(seg, "rpm")),
        "gear": max(set(gears), key=gears.count) if gears else None,
        "boost_max_bar": _mx(_vals(seg, "boost_bar")),
        "map_max_kpa": _mx(_vals(seg, "map_kpa")),
        "map_sp_max_kpa": _mx(_vals(seg, "map_sp_kpa")),
        "boost_err_max_kpa": _mx(boost_err),
        "lambda_min": _mn(_vals(seg, "lambda")),
        "lambda_dev_max": _mx(dev),
        "iat_start": seg[0].get("iat"),
        "iat_max": _mx(_vals(seg, "iat")),
        "fp_mpi_min": _mn(_vals(seg, "fp_mpi")),
        "fp_di_min": _mn(_vals(seg, "fp_di")),
        "torque_max": _mx(_vals(seg, "torque")),
        "torque_req_max": _mx(_vals(seg, "torque_req")),
        "ign_min": _mn(_vals(seg, "ign")),
        "hp_calc_max": _mx(_vals(seg, "hp_calc")),
        **knock,
    }


def _backing_off(seg, t, drop_kpa=None, window_s=None):
    """True where the ECU is pulling its boost target down (rev limiter, gear change, torque cut).

    MAP and lambda lag the target there, which reads as overshoot or lean but isn't.
    """
    bo = profile.active().get("backing_off") or {}
    drop_kpa = bo.get("drop_kpa", 10.0) if drop_kpa is None else drop_kpa
    window_s = bo.get("window_s", 0.5) if window_s is None else window_s
    out, sp = [], [s.get("map_sp_kpa") for s in seg]
    for i in range(len(seg)):
        if sp[i] is None:
            out.append(False)
            continue
        recent = [sp[j] for j in range(i, -1, -1) if t[i] - t[j] <= window_s and sp[j] is not None]
        out.append(max(recent) - sp[i] > drop_kpa)
    return out


def _f(rule, status, pull_no, t0, t1, value, threshold, detail):
    return {"rule": rule, "status": status, "pull_no": pull_no, "t_start": t0, "t_end": t1,
            "value": value, "threshold": threshold, "detail": detail}


def _check_knock(no, seg, t, dt):
    r = RULES["knock"]
    out = []
    for c in range(1, 5):
        col = f"knock{c}"
        v = _vals(seg, col)
        if all(x is None for x in v):
            continue
        bad = [x is not None and x <= r["fail_deg"] for x in v]
        runs = _runs(bad, t, dt)
        worst = _mn(v)
        steady = [x for x in runs if x[2] >= r["hold_s"]]
        if steady:
            i0, i1, secs = max(steady, key=lambda x: x[2])
            out.append(_f("knock", "fail", no, t[i0], t[i1], worst, r["fail_deg"],
                          f"cyl {c}: {worst:.2f} deg, at or past {r['fail_deg']} for {secs:.1f} s "
                          f"({seg[i0].get('rpm') or 0:.0f}-{seg[i1].get('rpm') or 0:.0f} rpm)"))
            continue
        if runs:
            i0, i1, _ = runs[0]
            out.append(_f("knock", "warn", no, t[i0], t[i1], worst, r["fail_deg"],
                          f"cyl {c}: spike to {worst:.2f} deg at {seg[i0].get('rpm') or 0:.0f} rpm (not held)"))
            continue
        ev = _runs([x is not None and x <= r["event_deg"] for x in v], t, dt)
        if len(ev) >= r["events_warn"]:
            out.append(_f("knock", "warn", no, t[ev[0][0]], t[ev[-1][1]], worst, r["event_deg"],
                          f"cyl {c}: {len(ev)} separate retard events (worst {worst:.2f} deg)"))
    return out


def _check_lambda(no, seg, t, dt):
    r = RULES["lambda"]
    t0 = t[0] + r["skip_s"]
    off_ok = _backing_off(seg, t)
    dev = [(s["lambda"] - s["lambda_sp"]) if (ti >= t0 and not b and s.get("lambda") is not None
                                              and s.get("lambda_sp") is not None) else None
           for s, ti, b in zip(seg, t, off_ok)]
    off = [d is not None and abs(d) > r["max_dev"] for d in dev]
    runs = _runs(off, t, dt)
    if not runs:
        return []
    i0, i1, secs = max(runs, key=lambda x: x[2])
    part = [d for d in dev[i0:i1 + 1] if d is not None]
    worst = max(part, key=abs)
    side = "lean" if worst > 0 else "rich"
    st = "fail" if secs >= r["hold_s"] else "warn"
    s0 = seg[i0]
    return [_f("lambda", st, no, t[i0], t[i1], round(worst, 3), r["max_dev"],
               f"{side} by {abs(worst):.3f} for {secs:.1f} s (lambda {s0.get('lambda') or 0:.3f} vs "
               f"target {s0.get('lambda_sp') or 0:.3f} at {s0.get('rpm') or 0:.0f} rpm)")]


def _check_pressure(rule, act, sp, label, no, seg, t, dt):
    r = RULES[rule]
    frac = [((s[sp] - s[act]) / s[sp]) if (s.get(act) is not None and s.get(sp)) else None for s in seg]
    for status, lim, hold in (("fail", r["fail_frac"], r["hold_s"]), ("warn", r["warn_frac"], r["warn_hold_s"])):
        runs = [x for x in _runs([f is not None and f > lim for f in frac], t, dt) if x[2] >= hold]
        if runs:
            i0, i1, secs = max(runs, key=lambda x: x[2])
            worst = max(f for f in frac[i0:i1 + 1] if f is not None)
            k = max(range(i0, i1 + 1), key=lambda i: frac[i] or 0)
            return [_f(rule, status, no, t[i0], t[i1], round(worst * 100, 1), lim * 100,
                       f"{label} {worst * 100:.0f}% under target for {secs:.1f} s "
                       f"({seg[k][act]:.2f} vs {seg[k][sp]:.2f} bar at {seg[k].get('rpm') or 0:.0f} rpm)")]
    return []


def _check_boost(no, seg, t, dt):
    out = []
    r = RULES["boost_over"]
    err = [(s["map_kpa"] - s["map_sp_kpa"]) if (s.get("map_kpa") is not None and s.get("map_sp_kpa") is not None)
           else None for s in seg]
    falling = _backing_off(seg, t)
    runs = _runs([e is not None and e > r["max_kpa"] and not f for e, f in zip(err, falling)], t, dt)
    if runs:
        i0, i1, secs = max(runs, key=lambda x: x[2])
        worst = max(e for e in err[i0:i1 + 1] if e is not None)
        st = "fail" if secs >= r["hold_s"] else "warn"
        out.append(_f("boost_over", st, no, t[i0], t[i1], round(worst * 10), r["max_kpa"] * 10,
                      f"{worst * 10:.0f} hPa over target for {secs:.1f} s at {seg[i0].get('rpm') or 0:.0f} rpm"))
    r = RULES["boost_short"]
    short = [e is not None and -e > r["max_kpa"] and (s.get("rpm") or 0) >= r["rpm_min"]
             for e, s in zip(err, seg)]
    runs = [x for x in _runs(short, t, dt) if x[2] >= r["hold_s"]]
    if runs:
        i0, i1, secs = max(runs, key=lambda x: x[2])
        worst = min(e for e in err[i0:i1 + 1] if e is not None)
        out.append(_f("boost_short", "warn", no, t[i0], t[i1], round(worst * 10), -r["max_kpa"] * 10,
                      f"{-worst * 10:.0f} hPa under target for {secs:.1f} s above {r['rpm_min']:.0f} rpm"))
    return out


def _check_iat_pull(no, seg, t):
    r = RULES["iat"]
    v = _vals(seg, "iat")
    mx = _mx(v)
    if mx is not None and mx > r["max_c"]:
        k = v.index(mx)
        return [_f("iat", "warn", no, t[k], t[k], mx, r["max_c"], f"IAT {mx:.1f} °C (limit {r['max_c']:.0f})")]
    return []


NEEDS = {
    "knock": ["knock1"], "lambda": ["lambda", "lambda_sp"], "lpfp": ["fp_mpi", "fp_mpi_sp"],
    "hpfp": ["fp_di", "fp_di_sp"], "boost_over": ["map_kpa", "map_sp_kpa"],
    "boost_short": ["map_kpa", "map_sp_kpa"], "iat": ["iat"],
}


def evaluate(samples):
    """-> (pulls, findings, summary). summary = {rule: (status, detail)} for this log alone."""
    pulls, findings = [], []
    for no, (i0, i1) in enumerate(find_pulls(samples), start=1):
        seg = samples[i0:i1 + 1]
        t = [s["t"] for s in seg]
        dt = _dts(t)
        pulls.append(pull_stats(no, seg))
        found = []
        found += _check_knock(no, seg, t, dt)
        found += _check_lambda(no, seg, t, dt)
        found += _check_pressure("lpfp", "fp_mpi", "fp_mpi_sp", "LPFP", no, seg, t, dt)
        found += _check_pressure("hpfp", "fp_di", "fp_di_sp", "Rail", no, seg, t, dt)
        found += _check_boost(no, seg, t, dt)
        found += _check_iat_pull(no, seg, t)
        findings += [f for f in found if enabled(f["rule"])]
    return pulls, findings, summarise(samples, pulls, findings)


def summarise(samples, pulls, findings):
    summary = {}
    for rule in RULE_ORDER:
        if not enabled(rule):
            summary[rule] = ("n/a", "switched off in the profile")
            continue
        if not pulls:
            summary[rule] = ("n/a", "no full-load pull in this log")
            continue
        if not _has(samples, *NEEDS[rule]):
            summary[rule] = ("n/a", f"not logged ({', '.join(NEEDS[rule])})")
            continue
        mine = [f for f in findings if f["rule"] == rule]
        if not mine:
            summary[rule] = ("ok", f"clean over {len(pulls)} pull(s)")
            continue
        worst = max(mine, key=lambda f: RANK[f["status"]])
        summary[rule] = (worst["status"], f"pull {worst['pull_no']}: {worst['detail']}"
                         + (f" (+{len(mine) - 1} more)" if len(mine) > 1 else ""))
    return summary


def iat_creep(session_pulls):
    """session_pulls: [(log_id, pull_no, abs_time, iat_start)] in time order.

    Returns [(log_id, pull_no, first_iat, last_iat, n)] for each run of >= creep_pulls pulls
    whose start IAT never falls and rises by >= creep_deg overall (reported on the last pull).
    """
    if not enabled("iat"):
        return []
    r = RULES["iat"]
    pts = [p for p in session_pulls if p[3] is not None]
    out, start = [], 0
    for i in range(1, len(pts) + 1):
        if i == len(pts) or pts[i][3] < pts[i - 1][3] - 0.5:
            run = pts[start:i]
            if len(run) >= r["creep_pulls"] and run[-1][3] - run[0][3] >= r["creep_deg"]:
                out.append((run[-1][0], run[-1][1], run[0][3], run[-1][3], len(run)))
            start = i
    return out
