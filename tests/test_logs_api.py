"""Logs for devices: GET /api/logs and the CSV download with a device token, on a bare Flask app."""
import re
from datetime import datetime, timezone

from flask import Flask

from pulllog import devices, logs_api

SHA = "ab" * 32
ROWS = [
    {"id": 7, "filename": "dashdeck_2026-12-01_10-00-00.csv", "started_at": datetime(2026, 12, 1, 10, tzinfo=timezone.utc),
     "duration_s": 612.345, "n_pulls": 3, "tune": "stage 1", "device": "tbox", "source": "api"},
    {"id": 6, "filename": "simostools-2026_11_30-09_00_00.csv", "started_at": None,
     "duration_s": 90.0, "n_pulls": 0, "tune": None, "device": None, "source": "upload"},
]


def setup(tmp_path):
    a = Flask(__name__)
    devices.register(a, str(tmp_path))
    asked = []

    def recent(limit):
        asked.append(limit)
        return ROWS[:limit]

    logs_api.register(a, str(tmp_path), recent=recent,
                      get=lambda i: ("dashdeck_2026-12-01_10-00-00.csv", SHA) if i == 7 else None)
    (tmp_path / "csv").mkdir()
    (tmp_path / "csv" / f"{SHA}.csv").write_text("time_ms,rpm\n0,800\n")
    c = a.test_client()
    code = re.search(r"code=(\d{6})", c.post("/devices/pair").headers["Location"]).group(1)
    tok = c.post("/api/pair", json={"code": code, "device": "tbox"}).get_json()["token"]
    return c, {"Authorization": "Bearer " + tok}, asked


def test_list_needs_a_device_token(tmp_path):
    c, _, _ = setup(tmp_path)
    assert c.get("/api/logs").status_code == 401
    assert c.get("/api/logs", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_list_fields_and_limit(tmp_path):
    c, h, asked = setup(tmp_path)
    r = c.get("/api/logs?limit=5", headers=h)
    assert r.status_code == 200
    logs = r.get_json()["logs"]
    assert [x["id"] for x in logs] == [7, 6]
    assert logs[0]["started_at"].startswith("2026-12-01T10:00:00")
    assert logs[0]["duration_s"] == 612.3 and logs[0]["n_pulls"] == 3 and logs[0]["tune"] == "stage 1"
    assert logs[0]["device"] == "tbox" and logs[0]["source"] == "api" and logs[0]["csv"] == "/logs/7/csv"
    assert logs[1]["started_at"] is None
    c.get("/api/logs?limit=100000", headers=h)
    c.get("/api/logs?limit=0", headers=h)
    assert asked == [5, logs_api.MAX_LIMIT, 1]
    assert c.get("/api/logs?limit=x", headers=h).status_code == 400


def test_csv_for_website_and_device(tmp_path):
    c, h, _ = setup(tmp_path)
    r = c.get("/logs/7/csv")                      # website: as before
    assert r.status_code == 200 and r.data.startswith(b"time_ms,rpm")
    r = c.get("/logs/7/csv", headers=h)           # paired device
    assert r.status_code == 200 and r.data.startswith(b"time_ms,rpm")
    assert "dashdeck_2026-12-01_10-00-00.csv" in r.headers["Content-Disposition"]
    assert c.get("/logs/7/csv", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert c.get("/logs/8/csv", headers=h).status_code == 404
