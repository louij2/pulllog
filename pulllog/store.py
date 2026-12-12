"""Postgres storage: ingest a parsed log, its pulls and check results."""
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg

from . import checks, profile
from .columns import CANON_COLS
from .parser import parse, started_from_name

EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
SESSION_GAP = timedelta(minutes=20)
SCHEMA = (Path(__file__).parent / "schema.sql").read_text()


def connect():
    return psycopg.connect(os.environ["DATABASE_URL"], autocommit=False)


def init_db():
    with connect() as c:
        c.execute(SCHEMA)
        ro = os.environ.get("GRAFANA_RO_ROLE")
        if ro:
            # the role itself is created by the DB admin; we only (re)grant on our tables
            c.execute(f'GRANT SELECT ON ALL TABLES IN SCHEMA public TO "{ro}"')


def _worst(statuses):
    return max(statuses, key=lambda s: checks.RANK.get(s, 0), default="n/a")


class Duplicate(Exception):
    def __init__(self, log_id):
        super().__init__(log_id)
        self.log_id = log_id


def ingest(raw: bytes, filename: str, data_dir: str, source="upload", tune=None, notes=None,
           notify=True, device=None, started_at=None):
    """Store one log. Returns log id. Raises Duplicate(id) if the same bytes were stored before."""
    p = parse(raw, filename)
    samples = p["samples"]
    pulls, findings, summary = checks.evaluate(samples)
    started_at = started_at or started_from_name(filename)
    duration = samples[-1]["t"] if samples else 0.0

    with connect() as c:
        row = c.execute("SELECT id FROM logs WHERE sha256=%s", (p["sha256"],)).fetchone()
        if row:
            raise Duplicate(row[0])
        log_id = c.execute(
            """INSERT INTO logs (sha256, filename, source, device, started_at, duration_s, n_samples, n_pulls,
                                 tune, notes, app_version, columns, raw_columns, warnings, notify)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
            (p["sha256"], filename, source, device, started_at, duration, len(samples), len(pulls),
             tune or None, notes or None, p["app_version"], p["columns"], p["raw_columns"], p["warnings"], notify),
        ).fetchone()[0]

        # pull number per sample
        spans = [(pl["t_start"], pl["t_end"], pl["pull_no"]) for pl in pulls]
        cols = ["log_id", "t", "ts", "pull_no"] + CANON_COLS + ["extra"]
        with c.cursor().copy(f"COPY samples ({','.join(cols)}) FROM STDIN") as cp:
            for s in samples:
                pn = next((n for a, b, n in spans if a <= s["t"] <= b), None)
                cp.write_row([log_id, s["t"], EPOCH + timedelta(seconds=s["t"]), pn]
                             + [s.get(k) for k in CANON_COLS]
                             + [json.dumps(s["extra"]) if s["extra"] else None])

        for pl in pulls:
            pl = dict(pl, status=_worst(["ok"] + [f["status"] for f in findings if f["pull_no"] == pl["pull_no"]]))
            keys = list(pl)
            c.execute(f"INSERT INTO pulls (log_id,{','.join(keys)}) VALUES (%s,{','.join(['%s'] * len(keys))})",
                      [log_id] + [pl[k] for k in keys])
        _insert_findings(c, log_id, findings)
        for rule in checks.RULE_ORDER:
            st, detail = summary[rule]
            c.execute("INSERT INTO checks (log_id, rule, status, detail) VALUES (%s,%s,%s,%s)",
                      (log_id, rule, st, detail))
        c.commit()

        # keep the original next to the DB row
        dest = Path(data_dir) / "csv" / f"{p['sha256']}.csv"
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not dest.exists():
            tmp = dest.with_suffix(".tmp")
            tmp.write_bytes(raw)
            tmp.rename(dest)

        if started_at:
            refresh_sessions(c, started_at)
        refresh_status(c, [log_id])
        c.commit()
    return log_id


def _insert_findings(c, log_id, findings):
    for f in findings:
        c.execute("""INSERT INTO checks (log_id, rule, status, pull_no, t_start, t_end, value, threshold, detail)
                     VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                  (log_id, f["rule"], f["status"], f["pull_no"], f["t_start"], f["t_end"],
                   f["value"], f["threshold"], f["detail"]))


def refresh_sessions(c, around):
    """Re-chain logs within a day of `around` into sessions (gap <= 20 min) and redo the IAT creep check."""
    rows = c.execute(
        """SELECT id, started_at, started_at + make_interval(secs => duration_s) FROM logs
           WHERE started_at BETWEEN %s AND %s ORDER BY started_at, id""",
        (around - timedelta(days=1), around + timedelta(days=1)),
    ).fetchall()
    sessions, cur, end = [], [], None
    for lid, st, en in rows:
        if cur and st - end > SESSION_GAP:
            sessions.append(cur)
            cur = []
        cur.append((lid, st))
        end = max(end, en) if cur[:-1] else en
    if cur:
        sessions.append(cur)
    touched = []
    for sess in sessions:
        sid = sess[0][0]
        ids = [lid for lid, _ in sess]
        c.execute("UPDATE logs SET session_id=%s WHERE id = ANY(%s)", (sid, ids))
        pts = c.execute(
            """SELECT p.log_id, p.pull_no, l.started_at + make_interval(secs => p.t_start), p.iat_start
               FROM pulls p JOIN logs l ON l.id = p.log_id WHERE p.log_id = ANY(%s) ORDER BY 3""",
            (ids,),
        ).fetchall()
        c.execute("DELETE FROM checks WHERE log_id = ANY(%s) AND rule='iat' AND detail LIKE 'IAT climbing%%'", (ids,))
        for lid, pn, first, last, n in checks.iat_creep(pts):
            t0 = c.execute("SELECT t_start FROM pulls WHERE log_id=%s AND pull_no=%s", (lid, pn)).fetchone()[0]
            _insert_findings(c, lid, [{
                "rule": "iat", "status": "warn", "pull_no": pn, "t_start": t0, "t_end": t0,
                "value": last, "threshold": checks.RULES["iat"]["creep_deg"],
                "detail": f"IAT climbing pull after pull: {first:.1f} -> {last:.1f} °C at pull start over {n} pulls",
            }])
        touched += ids
    refresh_status(c, touched)


def refresh_status(c, log_ids):
    """Recompute the IAT summary row (it depends on the session) and each log's worst status."""
    for lid in log_ids:
        summ = c.execute("SELECT id, status FROM checks WHERE log_id=%s AND rule='iat' AND pull_no IS NULL",
                         (lid,)).fetchone()
        if summ and summ[1] != "n/a":
            f = c.execute("""SELECT status, pull_no, detail FROM checks WHERE log_id=%s AND rule='iat'
                             AND pull_no IS NOT NULL ORDER BY CASE status WHEN 'fail' THEN 0 ELSE 1 END, id""",
                          (lid,)).fetchall()
            if f:
                more = f" (+{len(f) - 1} more)" if len(f) > 1 else ""
                c.execute("UPDATE checks SET status=%s, detail=%s WHERE id=%s",
                          (f[0][0], f"pull {f[0][1]}: {f[0][2]}{more}", summ[0]))
            else:
                n = c.execute("SELECT n_pulls FROM logs WHERE id=%s", (lid,)).fetchone()[0]
                c.execute("UPDATE checks SET status='ok', detail=%s WHERE id=%s",
                          (f"clean over {n} pull(s)", summ[0]))
        sts = [r[0] for r in c.execute("SELECT status FROM checks WHERE log_id=%s AND pull_no IS NULL", (lid,))]
        c.execute("UPDATE logs SET status=%s WHERE id=%s", (_worst(sts), lid))
        for pn, in c.execute("SELECT pull_no FROM pulls WHERE log_id=%s", (lid,)).fetchall():
            st = [r[0] for r in c.execute("SELECT status FROM checks WHERE log_id=%s AND pull_no=%s", (lid, pn))]
            c.execute("UPDATE pulls SET status=%s WHERE log_id=%s AND pull_no=%s", (_worst(["ok"] + st), lid, pn))


def recent(limit=50):
    with connect() as c:
        return c.execute(
            """SELECT id, filename, started_at, duration_s, n_pulls, tune, notes, status, source, ingested_at
               FROM logs ORDER BY coalesce(started_at, ingested_at) DESC LIMIT %s""", (limit,)).fetchall()


def get_log(log_id):
    with connect() as c:
        return c.execute("SELECT id, filename, sha256, duration_s, status, tune, notes FROM logs WHERE id=%s",
                         (log_id,)).fetchone()


def summary_rows(log_id):
    with connect() as c:
        return c.execute("SELECT rule, status, detail FROM checks WHERE log_id=%s AND pull_no IS NULL ORDER BY id",
                         (log_id,)).fetchall()


def update_meta(log_id, tune, notes):
    with connect() as c:
        c.execute("UPDATE logs SET tune=%s, notes=%s WHERE id=%s", (tune or None, notes or None, log_id))
        c.commit()


def tunes():
    with connect() as c:
        return [r[0] for r in c.execute("SELECT DISTINCT tune FROM logs WHERE tune IS NOT NULL ORDER BY 1")]


def log_meta(log_id):
    with connect() as c:
        r = c.execute("""SELECT id, filename, sha256, duration_s, status, tune, notes, started_at, n_pulls,
                                device, source FROM logs WHERE id=%s""", (log_id,)).fetchone()
    if not r:
        return None
    return dict(zip(["id", "filename", "sha256", "duration_s", "status", "tune", "notes", "started_at", "n_pulls",
                     "device", "source"], r))


CHART_COLS = ["t", "pull_no", "rpm", "pedal", "boost_bar", "map_kpa", "map_sp_kpa", "airmass", "ign",
              "knock1", "knock2", "knock3", "knock4", "lambda", "lambda_sp", "iat", "fp_di", "fp_di_sp",
              "fp_mpi", "fp_mpi_sp", "torque", "torque_req", "gear"]


def _with_load(cols):
    """Add the profile's grid load column when it isn't one of ours already."""
    lc = profile.active()["grid"].get("load_col", "airmass")
    return cols + [lc] if lc in CANON_COLS and lc not in cols else cols


def chart_samples(log_id):
    cols = _with_load(CHART_COLS)
    with connect() as c:
        rows = c.execute(f"SELECT {','.join(cols)} FROM samples WHERE log_id=%s ORDER BY t", (log_id,)).fetchall()
        pulls = c.execute("SELECT pull_no, t_start, t_end, status, gear FROM pulls WHERE log_id=%s ORDER BY pull_no",
                          (log_id,)).fetchall()
    return [dict(zip(cols, r)) for r in rows], [dict(zip(["pull_no", "t_start", "t_end", "status", "gear"], p))
                                                       for p in pulls]


def checks_for(log_id):
    with connect() as c:
        return [dict(zip(["rule", "status", "pull_no", "t_start", "detail"], r)) for r in c.execute(
            """SELECT rule, status, pull_no, t_start, detail FROM checks WHERE log_id=%s
               ORDER BY pull_no NULLS FIRST, id""", (log_id,))]


def dav_listing():
    """[(filename, sha256, ingested_at)] for the WebDAV view (newest first, one row per filename)."""
    with connect() as c:
        return c.execute("""SELECT DISTINCT ON (filename) filename, sha256, ingested_at FROM logs
                            ORDER BY filename, ingested_at DESC""").fetchall()


def by_filename(name):
    with connect() as c:
        return c.execute("SELECT id, sha256 FROM logs WHERE filename=%s ORDER BY ingested_at DESC LIMIT 1",
                         (name,)).fetchone()


def pooled_samples(log_id, across):
    """Samples of every log in the same session or with the same tune as log_id -> (samples, n_logs)."""
    col = {"session": "session_id", "tune": "tune"}[across]
    cols = ["pull_no", "rpm", "boost_bar", "airmass", "ign", "knock1", "knock2", "knock3", "knock4",
            "lambda", "lambda_sp", "map_kpa", "map_sp_kpa", "fp_di", "fp_di_sp", "iat"]
    cols = _with_load(cols)
    with connect() as c:
        ids = [r[0] for r in c.execute(
            f"SELECT id FROM logs WHERE {col} IS NOT NULL AND {col} = (SELECT {col} FROM logs WHERE id=%s)", (log_id,))]
        if not ids:
            ids = [log_id]
        rows = c.execute(f"SELECT {','.join(cols)} FROM samples WHERE log_id = ANY(%s)", (ids,)).fetchall()
    return [dict(zip(cols, r), t=0.0) for r in rows], len(ids)
