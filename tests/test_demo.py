"""The bundled demo logs parse and show what they are meant to show."""
from pathlib import Path

from pulllog.checks import evaluate
from pulllog.parser import parse

DEMO = Path(__file__).resolve().parent.parent / "pulllog" / "demo"


def verdicts(name):
    p = parse((DEMO / name).read_bytes(), name)
    pulls, _, summ = evaluate(p["samples"])
    return len(pulls), {k: v[0] for k, v in summ.items()}


def test_four_demo_logs():
    assert len(list(DEMO.glob("*.csv"))) == 4


def test_as_logged_trips_checks():
    n, v = verdicts("simostools-2026_01_10-14_00_00-demo-as-logged.csv")
    assert n >= 1 and "fail" in v.values()


def test_healthy_passes_everything_logged():
    n, v = verdicts("simostools-2026_01_10-14_05_00-demo-healthy.csv")
    assert n >= 1 and set(v.values()) <= {"ok", "n/a"}, v


def test_knock_copy_fails_knock_only():
    n, v = verdicts("simostools-2026_01_10-14_10_00-demo-knock.csv")
    assert n >= 1 and v["knock"] == "fail" and v["lambda"] == "ok"


def test_lean_copy_fails_lambda_only():
    n, v = verdicts("simostools-2026_01_10-14_15_00-demo-lean.csv")
    assert n >= 1 and v["lambda"] == "fail" and v["knock"] == "ok"
