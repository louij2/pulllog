"""Device pairing and tokens for /api/upload, on a bare Flask app."""
import re

from flask import Flask, jsonify, request

from pulllog import devices


def app(tmp_path):
    a = Flask(__name__)
    devices.register(a, str(tmp_path))

    @a.post("/api/upload")
    def up():
        ok, dev = devices.upload_device(a, request)
        return (jsonify(device=dev), 201) if ok else (jsonify(error="no"), 401)
    return a.test_client()


def code_from(c):
    r = c.post("/devices/pair")
    return re.search(r"code=(\d{6})", r.headers["Location"]).group(1)


def test_pair_then_upload(tmp_path):
    c = app(tmp_path)
    assert c.post("/api/upload").status_code == 401
    code = code_from(c)
    r = c.post("/api/pair", json={"code": code, "device": "tbox"})
    assert r.status_code == 201
    tok = r.get_json()["token"]
    assert c.get("/api/whoami", headers={"Authorization": "Bearer " + tok}).get_json() == {"device": "tbox"}
    r = c.post("/api/upload", headers={"Authorization": "Bearer " + tok})
    assert r.status_code == 201 and r.get_json()["device"] == "tbox"
    assert tok not in (tmp_path / "devices.json").read_text()


def test_code_works_once_and_wrong_codes_lock_out(tmp_path):
    c = app(tmp_path)
    code = code_from(c)
    assert c.post("/api/pair", json={"code": code, "device": "a"}).status_code == 201
    assert c.post("/api/pair", json={"code": code, "device": "b"}).status_code == 403
    for _ in range(4):
        c.post("/api/pair", json={"code": "000000", "device": "x"})
    assert c.post("/api/pair", json={"code": code_from(c), "device": "y"}).status_code == 429
    devices._fails.clear()


def test_remove_revokes(tmp_path):
    c = app(tmp_path)
    tok = c.post("/api/pair", json={"code": code_from(c), "device": "tbox"}).get_json()["token"]
    c.post("/devices/tbox/remove")
    assert c.get("/api/whoami", headers={"Authorization": "Bearer " + tok}).status_code == 401
