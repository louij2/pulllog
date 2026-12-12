"""Routes: map-grid / 3D charts, WebDAV drop for sync apps, PWA share target."""
import base64
import hmac
import logging
import os
from email.utils import formatdate
from pathlib import Path
from xml.sax.saxutils import escape

from flask import Response, abort, jsonify, redirect, render_template, request, send_file, url_for

from . import __version__, overlay, profile, store
from .parser import NotALog

log = logging.getLogger("pulllog")
# WebDAV login; falls back to the web login (WEB_USER/WEB_PASSWORD) so setting that one protects both
DAV_USER = os.environ.get("DAV_USER") or os.environ.get("WEB_USER", "pulllog")
DAV_PASSWORD = os.environ.get("DAV_PASSWORD") or os.environ.get("WEB_PASSWORD", "")
DAV_TUNE = os.environ.get("DAV_TUNE") or None


def register(app, ingest, dash_url, data_dir):

    # ---------------- 3D / colour charts ----------------
    @app.get("/logs/<int:log_id>/charts")
    def charts(log_id):
        meta = store.log_meta(log_id)
        if not meta:
            abort(404)
        return render_template("charts.html", m=meta, dash=dash_url(log_id, meta["duration_s"]),
                               values=overlay.VALUES, version=__version__,
                               profile=profile.active())

    @app.get("/logs/<int:log_id>/data.json")
    def chart_data(log_id):
        meta = store.log_meta(log_id)
        if not meta:
            abort(404)
        samples, pulls = store.chart_samples(log_id)
        spans = [(p["t_start"], p["t_end"]) for p in pulls]
        grids, pooled = {}, {}
        sets = {"pulls": (samples, True), "all": (samples, False)}
        for across in ("session", "tune"):
            ps, n = store.pooled_samples(log_id, across)
            sets[across] = (ps, True)
            pooled[across] = n
        for load in ("airmass", "boost"):
            for scope, (ss, only) in sets.items():
                for v in overlay.VALUES:
                    grids[f"{v}|{load}|{scope}"] = overlay.grid(ss, v, load, only, spans)
        cols = {k: [s[k] for s in samples] for k in (list(samples[0]) if samples else store.CHART_COLS)}
        return jsonify(meta={k: (str(v) if k == "started_at" and v else v) for k, v in meta.items()},
                       cols=cols, pulls=pulls, grids=grids, pooled=pooled, checks=store.checks_for(log_id))

    # ---------------- PWA: install the page, share CSVs to it ----------------
    @app.get("/manifest.webmanifest")
    def manifest():
        return jsonify({
            "name": "PullLog", "short_name": "PullLog", "start_url": "/", "display": "standalone",
            "background_color": "#111318", "theme_color": "#c8102e",
            "icons": [{"src": url_for("static", filename="icon.png"), "sizes": "72x72", "type": "image/png"},
                      {"src": url_for("static", filename="icon.svg"), "sizes": "any", "type": "image/svg+xml"}],
            "share_target": {"action": "/share", "method": "POST", "enctype": "multipart/form-data",
                             "params": {"title": "title", "text": "text",
                                        "files": [{"name": "files", "accept": ["text/csv", ".csv", "text/plain",
                                                                               "application/octet-stream"]}]}},
        })

    @app.get("/sw.js")
    def sw():
        js = "self.addEventListener('install',e=>self.skipWaiting());self.addEventListener('fetch',()=>{});"
        return Response(js, mimetype="application/javascript", headers={"Cache-Control": "no-cache"})

    @app.post("/share")
    def share():
        files = [f for f in request.files.getlist("files") if f and f.filename]
        done = []
        for f in files:
            try:
                done.append(ingest(f.read(), Path(f.filename).name, source="share"))
            except NotALog as e:
                done.append({"filename": f.filename, "error": str(e)})
        good = [d for d in done if "id" in d]
        if len(done) == 1 and good:
            return redirect(url_for("charts", log_id=good[0]["id"]))
        return redirect(url_for("index"))

    # ---------------- WebDAV drop (FolderSync, Round Sync, any WebDAV sync app) ----------------
    def _auth_ok():
        if not DAV_PASSWORD:
            return True
        h = request.headers.get("Authorization", "")
        if not h.startswith("Basic "):
            return False
        try:
            u, _, p = base64.b64decode(h[6:]).decode().partition(":")
        except Exception:
            return False
        return hmac.compare_digest(u, DAV_USER) and hmac.compare_digest(p, DAV_PASSWORD)

    def _need_auth():
        return Response("auth required", 401, {"WWW-Authenticate": 'Basic realm="pulllog"'})

    DAV_METHODS = ["OPTIONS", "PROPFIND", "PUT", "GET", "HEAD", "MKCOL", "DELETE", "MOVE", "LOCK", "UNLOCK"]

    def _prop(href, name, size=None, mtime=None, collection=False):
        rt = "<D:resourcetype><D:collection/></D:resourcetype>" if collection else "<D:resourcetype/>"
        extra = ""
        if size is not None:
            extra += f"<D:getcontentlength>{size}</D:getcontentlength><D:getcontenttype>text/csv</D:getcontenttype>"
        if mtime is not None:
            extra += f"<D:getlastmodified>{formatdate(mtime, usegmt=True)}</D:getlastmodified>"
        return (f"<D:response><D:href>{escape(href)}</D:href><D:propstat><D:prop><D:displayname>{escape(name)}"
                f"</D:displayname>{rt}{extra}</D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response>")

    @app.route("/dav/", defaults={"name": ""}, methods=DAV_METHODS)
    @app.route("/dav/<path:name>", methods=DAV_METHODS)
    def dav(name):
        if request.method == "OPTIONS":
            return Response("", 200, {"DAV": "1", "Allow": ", ".join(DAV_METHODS), "MS-Author-Via": "DAV"})
        if not _auth_ok():
            return _need_auth()
        # every sub-folder maps to the same flat store, so a sync app can keep its own folder layout
        base = Path(name).name
        is_dir = name == "" or name.endswith("/") or "." not in base
        if request.method == "MKCOL":
            return Response("", 201)
        if request.method in ("LOCK", "UNLOCK"):
            return Response("", 200 if request.method == "UNLOCK" else 501)
        if request.method in ("DELETE", "MOVE"):
            return Response("logs are kept; delete them on the PullLog page", 403)
        if request.method == "PROPFIND":
            depth = request.headers.get("Depth", "1")
            body = ['<?xml version="1.0" encoding="utf-8"?><D:multistatus xmlns:D="DAV:">']
            if is_dir:
                body.append(_prop(request.path if request.path.endswith("/") else request.path + "/",
                                  base or "dav", collection=True))
                if depth != "0":
                    prefix = request.path if request.path.endswith("/") else request.path + "/"
                    for fn, sha, ing in store.dav_listing():
                        p = Path(data_dir) / "csv" / f"{sha}.csv"
                        if p.exists():
                            body.append(_prop(prefix + fn, fn, p.stat().st_size, ing.timestamp()))
            else:
                row = store.by_filename(base)
                p = Path(data_dir) / "csv" / f"{row[1]}.csv" if row else None
                if not p or not p.exists():
                    return Response("", 404)
                body.append(_prop(request.path, base, p.stat().st_size, p.stat().st_mtime))
            body.append("</D:multistatus>")
            return Response("".join(body), 207, mimetype='application/xml; charset="utf-8"')
        if request.method in ("GET", "HEAD"):
            if is_dir:
                return Response("PullLog WebDAV drop: PUT CSV logs here\n", 200, mimetype="text/plain")
            row = store.by_filename(base)
            if not row:
                abort(404)
            return send_file(Path(data_dir) / "csv" / f"{row[1]}.csv", mimetype="text/csv")
        if request.method == "PUT":
            if not base.lower().endswith(".csv") or base.startswith("."):
                return Response("only .csv files are imported", 201)  # accept + ignore so sync apps don't loop
            raw = request.get_data()
            if not raw:
                return Response("", 201)  # some clients create an empty file first
            try:
                res = ingest(raw, base, source="dav", tune=DAV_TUNE,
                             device=request.headers.get("User-Agent", "")[:60] or None)
                log.info("dav PUT %s -> log %s%s", base, res["id"], " (dup)" if res["duplicate"] else "")
            except NotALog as e:
                log.info("dav PUT %s ignored: %s", base, e)  # e.g. simostools-CAN-*.csv
            return Response("", 201)
        abort(405)
