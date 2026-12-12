"""WEB_PASSWORD puts Basic auth on the pages; the device API, health check and token CSV downloads stay open."""
import base64
import importlib

import pytest


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("WEB_PASSWORD", "s3cret")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from pulllog import app as appmod
    appmod = importlib.reload(appmod)
    a = appmod.create_app()

    @a.get("/probe")          # a page route that needs no database
    def probe():
        return "page"
    yield a.test_client()
    monkeypatch.delenv("WEB_PASSWORD")
    importlib.reload(appmod)


def basic(u, p):
    return {"Authorization": "Basic " + base64.b64encode(f"{u}:{p}".encode()).decode()}


def test_pages_need_the_login(client):
    assert client.get("/probe").status_code == 401
    assert client.get("/probe", headers=basic("pulllog", "wrong")).status_code == 401
    assert client.get("/probe", headers=basic("pulllog", "s3cret")).data == b"page"
    assert client.get("/devices").status_code == 401


def test_device_api_is_not_behind_the_login(client):
    r = client.get("/api/logs")
    assert r.status_code == 401 and r.json["error"].startswith("device token needed")   # the API's own answer


def test_bearer_only_skips_the_login_on_the_csv_route(client):
    h = {"Authorization": "Bearer nope"}
    assert client.get("/logs/1/csv", headers=h).json == {"error": "unknown device token"}
    assert client.get("/probe", headers=h).status_code == 401
