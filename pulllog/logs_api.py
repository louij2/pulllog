"""Logs for devices: DashDeck lists recent logs and downloads one to replay it on the car screen.

- ``GET /api/logs?limit=50`` (device token): newest first, id, filename, started_at, duration_s, n_pulls,
  tune, device, source and the csv path.
- ``GET /logs/<id>/csv``: the original file. The website gets it as before (no header). A request that sends
  ``Authorization: Bearer <device token>`` (or X-Upload-Token) must carry a paired token, else 401.

The DB calls are passed in so the tests run on a bare Flask app without Postgres.
"""
from pathlib import Path

from flask import abort, jsonify, request, send_file

from . import devices

MAX_LIMIT = 200


def db_recent(limit):
    from . import store
    with store.connect() as c:
        rows = c.execute(
            """SELECT id, filename, started_at, duration_s, n_pulls, tune, device, source
               FROM logs ORDER BY coalesce(started_at, ingested_at) DESC LIMIT %s""", (limit,)).fetchall()
    return [dict(zip(["id", "filename", "started_at", "duration_s", "n_pulls", "tune", "device", "source"], r))
            for r in rows]


def db_get(log_id):
    """(filename, sha256) or None."""
    from . import store
    row = store.get_log(log_id)
    return (row[1], row[2]) if row else None


def _iso(v):
    return v.isoformat() if hasattr(v, "isoformat") else v


def register(app, data_dir, recent=db_recent, get=db_get):
    def who():
        return app.extensions["pulllog_devices"].who(devices.bearer(request))

    @app.get("/api/logs")
    def api_logs():
        if not who():
            return jsonify(error="device token needed: pair this device on /devices"), 401
        try:
            limit = int(request.args.get("limit", 50))
        except ValueError:
            return jsonify(error="limit must be a number"), 400
        limit = max(1, min(limit, MAX_LIMIT))
        out = []
        for r in recent(limit):
            r = dict(r)
            r["started_at"] = _iso(r.get("started_at"))
            r["duration_s"] = None if r.get("duration_s") is None else round(float(r["duration_s"]), 1)
            r["csv"] = f"/logs/{r['id']}/csv"
            out.append(r)
        return jsonify(logs=out)

    @app.get("/logs/<int:log_id>/csv")
    def download(log_id):
        if devices.bearer(request) and not who():
            return jsonify(error="unknown device token"), 401
        row = get(log_id)
        if not row:
            abort(404)
        filename, sha = row
        path = Path(data_dir) / "csv" / f"{sha}.csv"
        if not path.exists():
            abort(410)
        return send_file(path, mimetype="text/csv", as_attachment=True, download_name=filename)
