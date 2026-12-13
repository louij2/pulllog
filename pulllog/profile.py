"""Car/ECU profiles: which log columns mean what, what counts as a pull, the check thresholds and
the map-grid axes. One profile is active per instance.

PULLLOG_PROFILE is the name of a built-in profile (pulllog/profiles/<name>.yaml) or a path to your
own YAML file. A profile can start from another with ``extends:``; nested keys are merged, so a
custom profile only needs the values it changes.
"""
import os
from functools import lru_cache
from pathlib import Path

import yaml

BUILTIN = Path(__file__).parent / "profiles"
DEFAULT = "vag-simos18"


def _merge(base, over):
    out = dict(base)
    for k, v in (over or {}).items():
        if k == "aliases" and isinstance(v, dict) and isinstance(out.get(k), dict):
            # aliases add up: a profile's names for a column come on top of its parent's
            merged = {c: list(n) for c, n in out[k].items()}
            for c, n in v.items():
                merged[c] = list(dict.fromkeys(merged.get(c, []) + list(n)))
            out[k] = merged
        else:
            out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def _read(ref):
    p = Path(ref)
    if not p.suffix:
        p = BUILTIN / f"{ref}.yaml"
    if not p.is_file():
        names = ", ".join(sorted(x.stem for x in BUILTIN.glob("*.yaml") if x.stem != "base"))
        raise ValueError(f"profile '{ref}' not found (built in: {names}; or give a path to a .yaml file)")
    data = yaml.safe_load(p.read_text()) or {}
    parent = data.pop("extends", None if p.stem == "base" else "base")
    return _merge(_read(parent), data) if parent else data


def load(ref=None):
    """Return the merged profile dict for ``ref`` (name or path)."""
    prof = _read(ref or DEFAULT)
    prof.setdefault("name", Path(ref or DEFAULT).stem)
    return prof


@lru_cache(maxsize=1)
def active():
    return load(os.environ.get("PULLLOG_PROFILE") or DEFAULT)
