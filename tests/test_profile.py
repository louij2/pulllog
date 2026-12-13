"""Profiles: built-ins, extends/merge, custom files, switched-off rules, generic OBD-II logs."""
import pytest

from pulllog import profile
from pulllog.checks import evaluate
from pulllog.overlay import grid
from pulllog.parser import NotALog, parse


def test_builtins_load_and_extend_base():
    for name in ("vag-simos18", "generic-obd"):
        p = profile.load(name)
        assert p["name"] == name
        assert p["rules"]["knock"]["fail_deg"] == -3.0      # from base
        assert p["pull"]["rpm_min"] == 2000.0
    assert profile.load("generic-obd")["pull"]["pedal_min"] == 90.0   # overridden, rest of pull kept
    assert profile.load("vag-simos18")["grid"]["load_axis"][-1] == 1400


def test_unknown_profile_names_the_builtins():
    with pytest.raises(ValueError, match="vag-simos18"):
        profile.load("nope")


def test_custom_file_extends_a_builtin(tmp_path, use_profile):
    f = tmp_path / "mine.yaml"
    f.write_text("extends: vag-simos18\nrules:\n  knock: {enabled: false}\n  iat: {max_c: 45}\n")
    p = use_profile(f)
    assert p["name"] == "mine" and p["rules"]["iat"]["creep_pulls"] == 3 and p["rules"]["iat"]["max_c"] == 45
    from tests.test_checks import run
    _, (_, findings, summ) = run([{}] * 10 + [{"Knock Cyl 1 (°)": -5}] * 10 + [{}] * 5)
    assert summ["knock"] == ("n/a", "switched off in the profile")
    assert not [f for f in findings if f["rule"] == "knock"]


def test_alias_for_unknown_column_is_an_error(tmp_path, use_profile):
    f = tmp_path / "bad.yaml"
    f.write_text("aliases:\n  turbo_wobble: [Wobble]\n")
    use_profile(f)
    with pytest.raises(ValueError, match="turbo_wobble"):
        parse(b"Time,Wobble (x)\n0,1\n", "x.csv")


def obd_log(n=40):
    head = ("Time (ms),Engine RPM (rpm),Accelerator Pedal Position D (%),Intake Manifold Absolute Pressure (psi),"
            "Barometric Pressure (kPa),Intake Air Temperature (°F),Vehicle Speed (mph)")
    rows = [f"{i * 100},{2500 + i * 50},100,{29.0 if i > 5 else 14.5},100,{86 + i * 0.1:.1f},{40 + i}" for i in range(n)]
    return (head + "\n" + "\n".join(rows)).encode()


def test_generic_obd_log(use_profile):
    use_profile("generic-obd")
    p = parse(obd_log(), "car-scanner 2026-11-12 10-00-00.csv")
    s = p["samples"][10]
    assert s["t"] == 1.0
    assert s["iat"] == pytest.approx(30.5, abs=0.1)              # °F -> °C
    assert s["speed_kmh"] == pytest.approx(50 * 1.609344)        # mph -> km/h
    assert s["map_kpa"] == pytest.approx(29.0 * 6.89475729)      # psi -> kPa
    assert s["boost_bar"] == pytest.approx((29.0 * 6.89475729 - 100) / 100, abs=1e-3)   # worked out from MAP
    pulls, _, summ = evaluate(p["samples"])
    assert len(pulls) == 1
    assert summ["knock"][0] == "n/a" and summ["iat"][0] == "ok"
    g = grid(p["samples"], "count", "airmass")                   # profile load = boost
    assert g["load_label"] == "boost (bar)" and sum(sum(r) for r in g["n"]) == 40


def test_time_column_must_be_seconds_or_ms():
    with pytest.raises(NotALog, match="expected 'Time'"):
        parse(b"Time (min),RPM (rpm)\n0,1000\n", "x.csv")
    assert parse(b"Time (s),RPM (rpm)\n0,1000\n0.5,1100\n", "x.csv")["samples"][1]["t"] == 0.5


def test_aliases_add_to_the_parent(tmp_path, use_profile):
    f = tmp_path / "mine.yaml"
    f.write_text("extends: vag-simos18\naliases:\n  map_kpa: [Manifold Pressure]\n")
    p = use_profile(f)
    assert p["aliases"]["map_kpa"] == ["Intake Manifold Absolute Pressure", "Intake Manifold Pressure", "Manifold Pressure"]
    assert p["aliases"]["rpm"] == ["Engine RPM"]


def test_obd_names_work_on_the_default_profile():
    p = parse(obd_log(), "x.csv")
    assert {"rpm", "pedal", "map_kpa", "iat"} <= set(p["columns"])
