"""Fault scan API on a bare Flask app with a fake insert that keeps the unique key."""
import re
import time

from flask import Flask

from pulllog import devices, scans


class FakeDB:
    def __init__(self):
        self.rows, self.keys = [], set()

    def __call__(self, rows):
        n = 0
        for r in rows:
            k = (r["device"], r["ts"], r["kind"], r["module"])
            if k not in self.keys:
                self.keys.add(k)
                self.rows.append(r)
                n += 1
        return n


def setup(tmp_path):
    a = Flask(__name__)
    devices.register(a, str(tmp_path))
    db = FakeDB()
    scans.register(a, insert=db, latest=lambda n: db.rows[-n:])
    c = a.test_client()
    code = re.search(r"code=(\d{6})", c.post("/devices/pair").headers["Location"]).group(1)
    tok = c.post("/api/pair", json={"code": code, "device": "tbox"}).get_json()["token"]
    return c, db, {"Authorization": "Bearer " + tok}


SCAN = {"ts": 1796900000000, "kind": "scan", "modules": [
    {"addr": "03", "name": "ABS / ESC", "state": "faults", "count": 1, "dtcs": [{"code": "C0040-00", "raw": "404000", "status": 8, "active": False, "confirmed": True}]},
    {"addr": "15", "name": "Airbag", "state": "ok", "count": 0, "dtcs": []},
    {"addr": "44", "name": "Power steering", "state": "noreply", "count": -1}]}


def test_needs_token(tmp_path):
    c, _, _ = setup(tmp_path)
    assert c.post("/api/scans", json={"scans": [SCAN]}).status_code == 401
    assert c.get("/api/scans").status_code == 401


def test_stores_once(tmp_path):
    c, db, h = setup(tmp_path)
    r = c.post("/api/scans", json={"scans": [SCAN]}, headers=h)
    assert r.status_code == 201 and r.get_json()["stored"] == 3
    assert {x["module"]: x["n_codes"] for x in db.rows} == {"03": 1, "15": 0, "44": None}
    assert db.rows[0]["dtcs"][0]["code"] == "C0040-00" and db.rows[0]["device"] == "tbox"
    r = c.post("/api/scans", json={"scans": [SCAN]}, headers=h)
    assert r.status_code == 200 and r.get_json()["stored"] == 0
    assert len(c.get("/api/scans?limit=10", headers=h).get_json()) == 3


def test_clear_and_bad_rows(tmp_path):
    c, db, h = setup(tmp_path)
    clear = {"ts": time.time(), "kind": "clear", "modules": [{"addr": "03", "state": "ok", "cleared": True, "dtcs": []}]}
    bad = {"ts": time.time(), "kind": "erase", "modules": []}
    r = c.post("/api/scans", json={"scans": [clear, bad]}, headers=h).get_json()
    assert r["stored"] == 1 and r["rejected"][0]["index"] == 1
    assert db.rows[0]["cleared"] is True and db.rows[0]["kind"] == "clear"
