"""Synthetic logs in the SimosTools format (header 'Name (unit)', Time in seconds)."""
from pulllog.checks import evaluate, iat_creep
from pulllog.parser import NotALog, parse, started_from_name

COLS = ["Engine Speed (rpm)", "Pedal Pos (%)", "Boost (psi)", "MAP (kpa)", "MAP SP (kpa)",
        "Knock Cyl 1 (°)", "Knock Cyl 2 (°)", "Knock Cyl 3 (°)", "Knock Cyl 4 (°)",
        "Lambda (l)", "Lambda SP (l)", "FP MPI (bar)", "FP MPI SP (bar)", "FP DI (bar)", "FP DI SP (bar)",
        "IAT (°C)", "Clutch Temp (C)"]


def make(rows, hz=10):
    """rows: list of dicts of overrides for a 2 s idle + pull + idle log."""
    out = ["Time," + ",".join(COLS) + ",SimosTools [R1.67:2000_0_0:00 00 00 ff]"]
    for i, r in enumerate(rows):
        base = {"Engine Speed (rpm)": 3000 + i * 40, "Pedal Pos (%)": 100, "Boost (psi)": 20,
                "MAP (kpa)": 250, "MAP SP (kpa)": 250, "Lambda (l)": 0.83, "Lambda SP (l)": 0.83,
                "FP MPI (bar)": 7.0, "FP MPI SP (bar)": 7.0, "FP DI (bar)": 200, "FP DI SP (bar)": 200,
                "IAT (°C)": 30, "Clutch Temp (C)": 40}
        for c in range(1, 5):
            base[f"Knock Cyl {c} (°)"] = 0.0
        base.update(r)
        out.append(f"{100 + i / hz:.3f}," + ",".join(str(base.get(c, "")) for c in COLS) + ",0")
    return "\n".join(out).encode()


def run(rows):
    p = parse(make(rows), "simostools-2026_11_12-10_00_00.csv")
    return p, evaluate(p["samples"])


def test_parse_units_and_extra():
    p, _ = run([{}] * 30)
    s = p["samples"][0]
    assert abs(s["boost_bar"] - 20 * 0.0689476) < 1e-4  # psi -> bar
    assert s["t"] == 0.0
    assert s["extra"] == {"Clutch Temp (C)": 40.0}
    assert p["app_version"].startswith("SimosTools")


def test_filename_time():
    from zoneinfo import ZoneInfo
    # the filename is the phone's local time; TZ (default UTC) says which zone that is
    assert started_from_name("simostools-2025_08_31-12_13_52.csv").isoformat() == "2025-08-31T12:13:52+00:00"
    bst = started_from_name("simostools-2025_08_31-12_13_52.csv", ZoneInfo("Europe/Berlin"))
    assert bst.isoformat() == "2025-08-31T12:13:52+02:00"


def test_clean_pull_is_ok():
    _, (pulls, findings, summ) = run([{}] * 30)
    assert len(pulls) == 1 and findings == []
    assert {v[0] for v in summ.values()} == {"ok"}


def test_no_pull_is_na():
    _, (pulls, _, summ) = run([{"Pedal Pos (%)": 20}] * 30)
    assert pulls == [] and summ["knock"][0] == "n/a"


def test_knock_held_fails_spike_warns():
    held = [{}] * 10 + [{"Knock Cyl 3 (°)": -3.4}] * 6 + [{}] * 14
    _, (_, f, summ) = run(held)
    assert summ["knock"][0] == "fail" and "cyl 3" in summ["knock"][1]
    spike = [{}] * 10 + [{"Knock Cyl 2 (°)": -4.0}] * 2 + [{}] * 18
    _, (_, f, summ) = run(spike)
    assert summ["knock"][0] == "warn"


def test_lambda_lean_fails():
    rows = [{}] * 10 + [{"Lambda (l)": 0.88}] * 8 + [{}] * 12
    _, (_, _, summ) = run(rows)
    assert summ["lambda"][0] == "fail" and "lean" in summ["lambda"][1]


def test_boost_overshoot_and_ramp_down_ignored():
    over = [{}] * 10 + [{"MAP (kpa)": 270}] * 4 + [{}] * 16
    _, (_, _, summ) = run(over)
    assert summ["boost_over"][0] == "fail"
    # target dropping at the limiter: MAP lags, not an overshoot
    ramp = [{}] * 20 + [{"MAP SP (kpa)": 250 - 30 * k, "MAP (kpa)": 250 - 5 * k} for k in range(1, 6)] + [{}] * 5
    _, (_, _, summ) = run(ramp)
    assert summ["boost_over"][0] == "ok"


def test_fuel_pressure():
    rows = [{}] * 10 + [{"FP MPI (bar)": 5.9, "FP DI (bar)": 175}] * 8 + [{}] * 12
    _, (_, _, summ) = run(rows)
    assert summ["lpfp"][0] == "fail" and summ["hpfp"][0] == "fail"


def test_iat_creep():
    pts = [(1, 1, 0, 30.0), (2, 1, 1, 33.0), (3, 1, 2, 36.5), (4, 1, 3, 31.0)]
    assert iat_creep(pts) == [(3, 1, 30.0, 36.5, 3)]


def test_can_dump_rejected():
    import pytest
    with pytest.raises(NotALog):
        parse(b"Time Stamp,ID,Extended\n1,2,3\n", "simostools-CAN-x.csv")


def test_overlay_bins_on_profile_axes():
    from pulllog.overlay import grid
    p, _ = run([{}] * 30)
    for s in p["samples"]:
        s["airmass"] = 1000.0
        s["ign"] = 10.0
    g = grid(p["samples"], "ign", "airmass")
    yi = g["y"].index(1050)
    assert any(v == 10.0 for v in g["z"][yi])
    assert sum(sum(r) for r in g["n"]) == 30
    # no airmass logged -> falls back to boost axis
    p, _ = run([{}] * 30)
    assert grid(p["samples"], "count", "airmass")["load_label"].startswith("boost")


def test_dashdeck_format():
    raw = ("time_ms,rpm,boost,map,mapSp,ambient,knock1,knock2,knock3,knock4,timing,lambda,lambdaSp,"
           "fpDi,fpDiSp,fpMpi,fpMpiSp,pedal,iat,hxClutchTemp\n")
    rows = []
    for i in range(30):
        rows.append(f"{i * 100},{3000 + i * 40},1.5,250,250,101,0,0,{-3.5 if 10 <= i < 17 else 0},0,"
                    f"10,0.83,0.83,200,200,7,7,100,30,45")
    p = parse((raw + "\n".join(rows)).encode(), "dashdeck_2026-11-12_22-40-00.csv")
    s = p["samples"][5]
    assert s["t"] == 0.5 and s["map_sp_kpa"] == 250 and s["ign"] == 10
    assert s["extra"] == {"hxClutchTemp": 45.0}
    assert p["app_version"] == "DashDeck"
    assert started_from_name("dashdeck_2026-11-12_22-40-00.csv").hour == 22
    pulls, _, summ = evaluate(p["samples"])
    assert len(pulls) == 1 and summ["knock"][0] == "fail"


def test_overlay_pull_no_filter():
    from pulllog.overlay import grid
    ss = [{"t": 0.0, "pull_no": None, "rpm": 3000, "airmass": 500, "ign": 5.0},
          {"t": 0.0, "pull_no": 1, "rpm": 3000, "airmass": 500, "ign": 9.0}]
    g = grid(ss, "ign", "airmass", only_pulls=True)
    assert [v for r in g["z"] for v in r if v is not None] == [9.0]
