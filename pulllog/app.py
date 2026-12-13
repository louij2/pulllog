"""PullLog web app: upload CSV logs, check them, open them in Grafana; inbox import."""
import base64
import hmac
import logging
import math
import os
import re
import threading
import time
from pathlib import Path

from werkzeug.middleware.proxy_fix import ProxyFix
from flask import Flask, abort, jsonify, redirect, render_template, request, url_for

from . import __version__, checks, devices, extra, logs_api, profile, scans, store
from .parser import NotALog

log = logging.getLogger("pulllog")
DATA_DIR = os.environ.get("DATA_DIR", "/data")
GRAFANA_URL = os.environ.get("GRAFANA_URL", "http://localhost:3000").rstrip("/")
DASH_UID = os.environ.get("DASH_UID", "pulllog")
DEFAULT_TUNES = [t.strip() for t in os.environ.get("TUNES", "").split(",") if t.strip()]
INBOX_TUNE = os.environ.get("INBOX_TUNE") or None
INBOX_NOTIFY = os.environ.get("INBOX_NOTIFY", "true").lower() == "true"
INBOX_INTERVAL = int(os.environ.get("INBOX_INTERVAL", "30"))
# PULLLOG_DEMO=true: import the bundled demo logs at start when the database has no logs yet
DEMO = os.environ.get("PULLLOG_DEMO", "false").lower() == "true"
DEMO_DIR = Path(__file__).parent / "demo"
MAX_MB = int(os.environ.get("MAX_UPLOAD_MB", "64"))
# Optional login for the web pages (Basic auth). The device API (/api/*, token) and /healthz don't use it.
WEB_USER = os.environ.get("WEB_USER", "pulllog")
WEB_PASSWORD = os.environ.get("WEB_PASSWORD", "")
CSV_PATH = re.compile(r"^/logs/\d+/csv$")
OPEN_PATHS = ("/healthz", "/api/", "/dav", "/static/", "/manifest.webmanifest", "/sw.js")


def dash_url(log_id, duration_s):
    to = int(math.ceil((duration_s or 60) + 1)) * 1000
    return f"{GRAFANA_URL}/d/{DASH_UID}/pulllog?var-log={log_id}&var-ref=0&from=0&to={to}&timezone=utc"


def _ingest(raw, filename, **kw):
    """-> dict for the API / page."""
    try:
        lid = store.ingest(raw, filename, DATA_DIR, **kw)
        dup = False
    except store.Duplicate as d:
        lid, dup = d.log_id, True
    row = store.get_log(lid)
    return {
        "id": lid, "filename": filename, "duplicate": dup, "status": row[4],
        "dashboard": dash_url(lid, row[3]), "csv": url_for("download", log_id=lid, _external=True),
        "charts": url_for("charts", log_id=lid, _external=True),
        "checks": [{"rule": r, "status": s, "detail": d} for r, s, d in store.summary_rows(lid)],
    }


def create_app():
    app = Flask(__name__)
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    app.config["MAX_CONTENT_LENGTH"] = MAX_MB * 1024 * 1024

    @app.before_request
    def web_login():
        if not WEB_PASSWORD or request.path.startswith(OPEN_PATHS):
            return None
        if CSV_PATH.match(request.path) and devices.bearer(request):
            return None  # DashDeck replay download: the route itself checks the device token
        h = request.headers.get("Authorization", "")
        if h.startswith("Basic "):
            try:
                u, _, p = base64.b64decode(h[6:]).decode().partition(":")
            except Exception:
                u, p = "", ""
            if hmac.compare_digest(u, WEB_USER) and hmac.compare_digest(p, WEB_PASSWORD):
                return None
        return ("login required", 401, {"WWW-Authenticate": 'Basic realm="PullLog"'})

    @app.get("/healthz")
    def healthz():
        with store.connect() as c:
            c.execute("SELECT 1")
        return {"ok": True, "version": __version__}

    @app.get("/")
    def index():
        tunes = sorted(set(DEFAULT_TUNES) | set(store.tunes()))
        rows = [dict(zip(["id", "filename", "started_at", "duration_s", "n_pulls", "tune", "notes", "status",
                          "source", "ingested_at"], r)) for r in store.recent(100)]
        for r in rows:
            r["dash"] = dash_url(r["id"], r["duration_s"])
        return render_template("index.html", rows=rows, tunes=tunes, version=__version__,
                               results=None, titles=checks.RULE_TITLE, profile=profile.active(),
                               dav_auth=bool(os.environ.get('DAV_PASSWORD')))

    @app.post("/upload")
    def upload():
        files = [f for f in request.files.getlist("files") if f and f.filename]
        if not files:
            return redirect(url_for("index"))
        tune = request.form.get("tune_new") or request.form.get("tune") or None
        notes = request.form.get("notes") or None
        results = []
        for f in files:
            name = Path(f.filename).name
            try:
                results.append(_ingest(f.read(), name, source="upload", tune=tune, notes=notes))
            except NotALog as e:
                results.append({"filename": name, "error": str(e)})
        good = [r for r in results if "id" in r]
        if len(results) == 1 and good and request.form.get("open", "1") == "1":
            return redirect(good[0]["dashboard"])
        tunes = sorted(set(DEFAULT_TUNES) | set(store.tunes()))
        rows = [dict(zip(["id", "filename", "started_at", "duration_s", "n_pulls", "tune", "notes", "status",
                          "source", "ingested_at"], r)) for r in store.recent(100)]
        for r in rows:
            r["dash"] = dash_url(r["id"], r["duration_s"])
        return render_template("index.html", rows=rows, tunes=tunes, version=__version__,
                               results=results, titles=checks.RULE_TITLE, profile=profile.active(),
                               dav_auth=bool(os.environ.get('DAV_PASSWORD')))

    @app.post("/api/upload")
    def api_upload():
        ok, dev = devices.upload_device(app, request)
        if not ok:
            return jsonify(error="device token needed: pair this device on /devices"), 401
        f = request.files.get("file")
        if not f:
            return jsonify(error="multipart field 'file' missing"), 400
        notify = request.form.get("notify", "true").lower() != "false"
        try:
            res = _ingest(f.read(), Path(f.filename or "upload.csv").name, source="api",
                          tune=request.form.get("tune"), notes=request.form.get("notes"), notify=notify,
                          device=dev or request.form.get("device"))
        except NotALog as e:
            return jsonify(error=str(e)), 422
        return jsonify(res), (200 if res["duplicate"] else 201)

    @app.get("/logs/<int:log_id>")
    def open_log(log_id):
        row = store.get_log(log_id)
        if not row:
            abort(404)
        return redirect(dash_url(log_id, row[3]))

    @app.post("/logs/<int:log_id>/edit")
    def edit(log_id):
        if not store.get_log(log_id):
            abort(404)
        store.update_meta(log_id, request.form.get("tune"), request.form.get("notes"))
        return redirect(url_for("index"))

    extra.register(app, _ingest, dash_url, DATA_DIR)
    devices.register(app, DATA_DIR)
    logs_api.register(app, DATA_DIR)  # GET /api/logs, /logs/<id>/csv (DashDeck replay)
    scans.register(app)                # fault memory scans from DashDeck
    return app


def inbox_loop():
    """Import anything dropped into DATA_DIR/inbox (ADB pulls, folder sync) every INBOX_INTERVAL s."""
    inbox = Path(DATA_DIR) / "inbox"
    for sub in ("done", "failed"):
        (inbox / sub).mkdir(parents=True, exist_ok=True)
    while True:
        try:
            now = time.time()
            for p in sorted(inbox.glob("*.csv")):
                if now - p.stat().st_mtime < 10:  # still being written
                    continue
                try:
                    res = _ingest_inbox(p)
                    log.info("inbox %s -> log %s (%s)", p.name, res, "imported")
                    p.rename(inbox / "done" / p.name)
                except NotALog as e:
                    log.warning("inbox %s skipped: %s", p.name, e)
                    p.rename(inbox / "failed" / p.name)
        except Exception:  # keep the loop alive; the DB may be restarting
            log.exception("inbox scan failed")
        time.sleep(INBOX_INTERVAL)


def _ingest_inbox(p):
    try:
        return store.ingest(p.read_bytes(), p.name, DATA_DIR, source="inbox", tune=INBOX_TUNE, notify=INBOX_NOTIFY)
    except store.Duplicate as d:
        return d.log_id


def load_demo():
    """Import pulllog/demo/*.csv once, into an empty database, tagged as demo data."""
    try:
        if store.recent(1):
            return
        for p in sorted(DEMO_DIR.glob("*.csv")):
            try:
                store.ingest(p.read_bytes(), p.name, DATA_DIR, source="demo", tune="demo", notify=False,
                             notes="bundled demo log (faults in the knock/lean copies are made up)")
            except store.Duplicate:
                pass
        log.info("demo logs imported")
    except Exception:
        log.exception("demo import failed")


def main_app():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    for _ in range(30):
        try:
            store.init_db()
            break
        except Exception as e:  # postgres not up yet after a reboot
            log.warning("db not ready: %s", e)
            time.sleep(5)
    if DEMO:
        load_demo()
    prof = profile.active()  # fail at start, not on the first upload, if PULLLOG_PROFILE is wrong
    log.info("profile %s (%s)", prof["name"], prof.get("title", ""))
    threading.Thread(target=inbox_loop, daemon=True, name="inbox").start()
    return create_app()
