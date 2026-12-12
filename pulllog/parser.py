"""Parse a CSV log (SimosTools, DashDeck, or any CSV with a Time first column) into canonical samples."""
import csv
import hashlib
import io
import math
import os
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from .columns import CANON_COLS, DASH_MAP, resolve, split_header

# simostools-2025_08_31-12_13_52.csv  and  dashdeck_2026-11-12_22-40-00.csv
FNAME_RE = re.compile(r"(\d{4})[_-](\d{2})[_-](\d{2})[-_ T](\d{2})[_\-:](\d{2})[_\-:](\d{2})")
# the logging phone's clock is local time; the filename has no zone
LOCAL_TZ = ZoneInfo(os.environ.get("TZ") or "UTC")
STD_ATM_KPA = 101.3


class NotALog(ValueError):
    pass


def started_from_name(filename, tz=LOCAL_TZ):
    """simostools-2025_08_31-12_13_52.csv -> aware datetime (phone local time), or None."""
    m = FNAME_RE.search(filename or "")
    if not m:
        return None
    y, mo, d, h, mi, s = map(int, m.groups())
    return datetime(y, mo, d, h, mi, s, tzinfo=tz)


def _num(v):
    if v is None:
        return None
    v = v.strip()
    if not v:
        return None
    try:
        f = float(v)
    except ValueError:
        return None
    return f if math.isfinite(f) else None


def parse(raw: bytes, filename: str = ""):
    """Return dict(sha256, app_version, columns, warnings, samples=[{t, <canon>..., extra}]).

    ``t`` is seconds since the first sample.
    """
    sha = hashlib.sha256(raw).hexdigest()
    text = raw.decode("utf-8-sig", errors="replace")
    rows = csv.reader(io.StringIO(text))
    try:
        header = next(rows)
    except StopIteration:
        raise NotALog("empty file")
    first_name, first_unit = split_header(header[0]) if header else ("", "")
    first, first_unit = first_name.lower(), first_unit.lower()
    time_scale = 1.0
    dash = first == "time_ms"  # DashDeck logger
    if dash:
        time_scale = 0.001
    elif first == "time stamp":
        raise NotALog("this is a SimosTools CAN dump, not a PID log")
    elif first != "time" or first_unit not in ("", "s", "sec", "ms"):
        raise NotALog(f"first column is '{header[0] if header else ''}', expected 'Time' (seconds) or 'time_ms'")
    elif first_unit == "ms":
        time_scale = 0.001

    app_version = None
    plan = []  # per column index: ('canon', col, conv) | ('extra', name) | ('skip',)
    warnings = []
    seen = set()
    for cell in header[1:]:
        if cell.startswith("SimosTools"):
            app_version = cell.strip()
            plan.append(("skip",))
            continue
        if dash:
            col, conv, why = DASH_MAP.get(cell.strip()), (lambda v: v), None
            if col in seen:
                col = None
        else:
            col, conv, why = resolve(cell)
        if col and col not in seen:
            seen.add(col)
            plan.append(("canon", col, conv))
        else:
            if why:
                warnings.append(why)
            plan.append(("extra", cell.strip()))

    samples = []
    t0 = None
    for r in rows:
        if not r:
            continue
        t = _num(r[0])
        if t is None:
            continue
        t *= time_scale
        if t0 is None:
            t0 = t
        s = {"t": round(t - t0, 4)}
        extra = {}
        for i, p in enumerate(plan, start=1):
            if i >= len(r) or p[0] == "skip":
                continue
            v = _num(r[i])
            if p[0] == "canon":
                s[p[1]] = None if v is None else p[2](v)
            elif v is not None:
                extra[p[1]] = v
        s["extra"] = extra
        samples.append(s)
    if not samples:
        raise NotALog("no samples")
    if "boost_bar" not in seen and "map_kpa" in seen:  # plain OBD-II: boost from MAP and baro
        seen.add("boost_bar")
        for s in samples:
            m = s.get("map_kpa")
            s["boost_bar"] = None if m is None else round((m - (s.get("amb_kpa") or STD_ATM_KPA)) / 100.0, 4)
    # SimosTools time can step back after a reconnect; keep the order of the file but make t monotonic
    last = -1.0
    for s in samples:
        if s["t"] <= last:
            s["t"] = round(last + 0.001, 4)
        last = s["t"]
    return {
        "sha256": sha,
        "app_version": "DashDeck" if dash else app_version,
        "columns": [c for c in CANON_COLS if c in seen],
        "raw_columns": header,
        "warnings": warnings,
        "samples": samples,
    }
