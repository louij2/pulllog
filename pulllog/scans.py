"""Fault memory scans from DashDeck: every module's fault codes, per scan or clear.

POST /api/scans with the device token: {"scans": [{"ts": <epoch ms>, "kind": "scan"|"clear",
"modules": [{"addr": "03", "name": "ABS / ESC", "state": "faults", "count": 1, "cleared": false,
"dtcs": [{"code": "C0040-00", "raw": "404000", "status": 8, ...}]}]}]}. A batch sent twice is stored
once ((device, ts, kind, module) is unique). GET /api/scans?limit=N gives the latest rows back.
"""
import json
from datetime import datetime, timezone

from flask import jsonify, request

from . import devices
from .timeparse import Bad, parse_ts

MAX_SCANS = 500
KINDS = {"scan", "clear"}
STATES = {"ok", "faults", "noreply", "refused", "notfound"}


def normalize(scan, dev):
    """One posted scan -> rows (one per module)."""
    if not isinstance(scan, dict):
        raise Bad("a scan must be an object")
    ts = parse_ts(scan.get("ts"))
    kind = scan.get("kind") or "scan"
    if kind not in KINDS:
        raise Bad(f"kind: {kind!r}")
    mods = scan.get("modules")
    if not isinstance(mods, list):
        raise Bad("modules: a list is needed")
    rows = []
    for m in mods:
        if not isinstance(m, dict) or not str(m.get("addr", "")).strip():
            raise Bad("each module needs addr")
        addr = str(m["addr"]).strip().upper()[:4]
        state = m.get("state") or None
        if state is not None and state not in STATES:
            raise Bad(f"{addr}: state {state!r}")
        dtcs = m.get("dtcs") or []
        if not isinstance(dtcs, list):
            raise Bad(f"{addr}: dtcs must be a list")
        dtcs = [{k: d.get(k) for k in ("code", "raw", "status", "active", "confirmed")} for d in dtcs if isinstance(d, dict)]
        rows.append({"device": dev, "ts": ts, "kind": kind, "module": addr, "name": (m.get("name") or "")[:60] or None,
                     "state": state, "n_codes": len(dtcs) if state in ("ok", "faults") else None,
                     "cleared": bool(m["cleared"]) if "cleared" in m else None, "dtcs": dtcs})
    return rows


def db_insert(rows):
    from . import store
    n = 0
    with store.connect() as c:
        for r in rows:
            cur = c.execute(
                "INSERT INTO fault_scans (device, ts, kind, module, name, state, n_codes, cleared, dtcs)"
                " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                (r["device"], r["ts"], r["kind"], r["module"], r["name"], r["state"], r["n_codes"], r["cleared"], json.dumps(r["dtcs"])))
            n += cur.rowcount
        c.commit()
    return n


def db_latest(limit):
    from . import store
    with store.connect() as c:
        rows = c.execute("SELECT device, ts, kind, module, name, state, n_codes, cleared, dtcs FROM fault_scans"
                         " ORDER BY ts DESC, module LIMIT %s", (limit,)).fetchall()
    return [{"device": r[0], "ts": r[1].astimezone(timezone.utc).isoformat(), "kind": r[2], "module": r[3], "name": r[4],
             "state": r[5], "n_codes": r[6], "cleared": r[7], "dtcs": r[8]} for r in rows]


def register(app, insert=db_insert, latest=db_latest):
    def who(token):
        return app.extensions["pulllog_devices"].who(token)

    @app.post("/api/scans")
    def api_scans():
        dev = who(devices.bearer(request))
        if not dev:
            return jsonify(error="device token needed: pair this device on /devices"), 401
        body = request.get_json(silent=True)
        scans = body.get("scans") if isinstance(body, dict) and "scans" in body else body if isinstance(body, list) else [body] if isinstance(body, dict) else None
        if not isinstance(scans, list):
            return jsonify(error="send JSON: {\"scans\": [...]}"), 400
        if len(scans) > MAX_SCANS:
            return jsonify(error=f"at most {MAX_SCANS} per request"), 413
        rows, errors = [], []
        for i, s in enumerate(scans):
            try:
                rows.extend(normalize(s, dev))
            except Bad as e:
                errors.append({"index": i, "error": str(e)})
        new = insert(rows) if rows else 0
        return jsonify(device=dev, scans=len(scans), rows=len(rows), stored=new, rejected=errors), (201 if new else 200)

    @app.get("/api/scans")
    def api_scans_latest():
        if not who(devices.bearer(request)):
            return jsonify(error="device token needed"), 401
        try:
            limit = max(1, min(1000, int(request.args.get("limit", 200))))
        except ValueError:
            limit = 200
        return jsonify(latest(limit))
