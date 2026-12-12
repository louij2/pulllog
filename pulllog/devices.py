"""Per-device upload tokens for /api/upload, handed out with a short pairing code.

The PullLog page makes a 6-digit code (valid 10 minutes, used once). DashDeck sends the code with
its name to /api/pair and gets its own token back, so nobody types a long token on a car screen.
Only a SHA-256 of each token is kept, in DATA_DIR/devices.json. A device can be removed on /devices.
"""
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from pathlib import Path

from flask import abort, jsonify, redirect, render_template_string, request, url_for

CODE_TTL = 600
_lock = threading.Lock()
_codes = {}          # code -> expiry
_fails = []          # times of wrong codes, for the lockout
OPEN_UPLOAD = os.environ.get("PULLLOG_OPEN_UPLOAD", "false").lower() == "true"


def _sha(token):
    return hashlib.sha256(token.encode()).hexdigest()


class Devices:
    def __init__(self, data_dir):
        self.path = Path(data_dir) / "devices.json"

    def load(self):
        try:
            return json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {}

    def save(self, d):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=2, sort_keys=True))
        os.chmod(tmp, 0o600)
        tmp.replace(self.path)

    def add(self, name):
        token = secrets.token_urlsafe(32)
        with _lock:
            d = self.load()
            d[name] = {"sha": _sha(token), "created": int(time.time()), "last_seen": None}
            self.save(d)
        return token

    def remove(self, name):
        with _lock:
            d = self.load()
            d.pop(name, None)
            self.save(d)

    def who(self, token):
        """The device name for a token, or None. Marks it seen."""
        if not token:
            return None
        h = _sha(token)
        with _lock:
            d = self.load()
            for name, v in d.items():
                if hmac.compare_digest(v.get("sha", ""), h):
                    if not v.get("last_seen") or time.time() - v["last_seen"] > 60:
                        v["last_seen"] = int(time.time())
                        self.save(d)
                    return name
        return None


def bearer(req):
    a = req.headers.get("Authorization", "")
    return a[7:].strip() if a.lower().startswith("bearer ") else req.headers.get("X-Upload-Token", "").strip()


def _clean_name(s):
    s = "".join(ch for ch in (s or "") if ch.isalnum() or ch in "-_ .")[:40].strip()
    return s or "device"


PAGE = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>PullLog devices</title><style>body{font:16px system-ui,sans-serif;background:#111;color:#eee;margin:0;padding:24px;max-width:720px}
a{color:#8ab4ff}table{border-collapse:collapse;width:100%}td,th{padding:8px;border-bottom:1px solid #333;text-align:left}
.code{font:600 48px ui-monospace,monospace;letter-spacing:.2em;background:#1d1f22;padding:16px 24px;display:inline-block;border-radius:6px}
button{font:inherit;padding:8px 16px;background:#222;color:#eee;border:1px solid #555;border-radius:4px;cursor:pointer}small{color:#999}</style></head>
<body><p><a href="/">← PullLog</a></p><h1>Devices that upload logs</h1>
{% if code %}<p>Type this code in DashDeck (Settings › Logs &amp; upload › Pair). It works once, for 10 minutes:</p>
<p class="code">{{ code }}</p>{% endif %}
<form method="post" action="{{ url_for('devices_pair') }}"><button>Pair a device</button></form>
<table><tr><th>Device</th><th>Paired</th><th>Last upload</th><th></th></tr>
{% for n, v in devices %}<tr><td>{{ n }}</td><td>{{ v.created|ts }}</td><td>{{ v.last_seen|ts if v.last_seen else 'never' }}</td>
<td><form method="post" action="{{ url_for('devices_remove', name=n) }}" onsubmit="return confirm('Remove {{ n }}? It can pair again.')"><button>Remove</button></form></td></tr>
{% else %}<tr><td colspan="4"><small>None yet.</small></td></tr>{% endfor %}</table>
<p><small>/api/upload needs a device token{% if open %} (switched off: PULLLOG_OPEN_UPLOAD=true){% endif %}. Uploads from this website don't.</small></p></body></html>"""


def register(app, data_dir):
    devs = Devices(data_dir)
    app.extensions["pulllog_devices"] = devs
    app.jinja_env.filters.setdefault("ts", lambda t: time.strftime("%Y-%m-%d %H:%M", time.localtime(t)) if t else "")

    @app.get("/devices")
    def devices_page():
        code = request.args.get("code")
        if code and _codes.get(code, 0) < time.time():
            code = None
        return render_template_string(PAGE, code=code, devices=sorted(devs.load().items()), open=OPEN_UPLOAD)

    @app.post("/devices/pair")
    def devices_pair():
        now = time.time()
        with _lock:
            for c in [c for c, t in _codes.items() if t < now]:
                del _codes[c]
            code = f"{secrets.randbelow(1_000_000):06d}"
            _codes[code] = now + CODE_TTL
        return redirect(url_for("devices_page", code=code))

    @app.post("/devices/<name>/remove")
    def devices_remove(name):
        devs.remove(name)
        return redirect(url_for("devices_page"))

    @app.post("/api/pair")
    def api_pair():
        body = request.get_json(silent=True) or request.form
        code, name = str(body.get("code", "")).strip(), _clean_name(body.get("device"))
        now = time.time()
        with _lock:
            _fails[:] = [t for t in _fails if now - t < 60]
            if len(_fails) >= 5:
                return jsonify(error="too many wrong codes, wait a minute"), 429
            ok = _codes.get(code, 0) >= now
            if ok:
                del _codes[code]
            else:
                _fails.append(now)
        if not ok:
            return jsonify(error="wrong or expired code"), 403
        return jsonify(device=name, token=devs.add(name)), 201

    @app.get("/api/whoami")
    def api_whoami():
        name = devs.who(bearer(request))
        if not name:
            return jsonify(error="unknown token"), 401
        return jsonify(device=name)


def upload_device(app, req):
    """(allowed, device name) for an /api/upload request."""
    name = app.extensions["pulllog_devices"].who(bearer(req))
    return (bool(name) or OPEN_UPLOAD), name
