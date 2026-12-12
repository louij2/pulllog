"""Timestamps sent by devices: ISO 8601 or epoch seconds/milliseconds, sanity-checked."""
import math
import re
import time
from datetime import datetime, timezone

MAX_FUTURE_S = 300          # a clock a little ahead is fine; a day ahead is a broken clock
MIN_TS = datetime(2020, 1, 1, tzinfo=timezone.utc)


class Bad(ValueError):
    pass


def parse_ts(v, now=None):
    """ISO 8601, or epoch seconds / milliseconds -> aware UTC datetime."""
    now = now or time.time()
    if v is None or v == "":
        raise Bad("ts missing")
    if isinstance(v, str) and not re.fullmatch(r"\s*-?\d+(\.\d+)?\s*", v):
        try:
            d = datetime.fromisoformat(v.strip().replace("Z", "+00:00"))
        except ValueError:
            raise Bad(f"ts: can't read {v!r}")
        d = d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    else:
        try:
            f = float(v)
        except (TypeError, ValueError):
            raise Bad(f"ts: not a number: {v!r}")
        if not math.isfinite(f):
            raise Bad("ts: not a number")
        if f > 1e11:          # milliseconds
            f /= 1000
        d = datetime.fromtimestamp(f, timezone.utc)
    if d < MIN_TS or d.timestamp() > now + MAX_FUTURE_S:
        raise Bad(f"ts {d.isoformat()} is not believable")
    return d
