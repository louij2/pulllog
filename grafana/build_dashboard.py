#!/usr/bin/env python3
"""Build grafana/dashboard.json ("PullLog") from code. Run: python3 grafana/build_dashboard.py

Time axis = seconds since the log started, stored as 1970-01-01 + t (dashboard timezone UTC),
so every log starts at 00:00:00 and two logs overlay for compare.
"""
import json
from pathlib import Path

DS = {"type": "grafana-postgresql-datasource", "uid": "pulllog"}
# Where PullLog's own pages are, as seen from the browser. A dashboard variable, so each install sets
# its own address once (Dashboard settings > Variables > pulllog_url, or provision it).
UPLOAD = "${pulllog_url}"
W = "log_id IN (${log:csv})"
# Several logs can be picked: they are laid end to end, oldest first, with a 2 s gap ("runs").
# sel = one row per picked log with its offset (seconds) on the shared time axis and its run number.
SEL = ("WITH sel AS (SELECT id AS sid, filename AS sfile, tune AS stune, started_at AS sstart, "
       "coalesce(sum(duration_s + 2) OVER (ORDER BY started_at NULLS LAST, id "
       "ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING), 0) AS off, "
       "row_number() OVER (ORDER BY started_at NULLS LAST, id) AS run FROM logs WHERE id IN (${log:csv})) ")
BOOST = "(map_kpa - coalesce(amb_kpa, 101.3)) / 100.0"
BOOST_SP = "(map_sp_kpa - coalesce(amb_kpa, 101.3)) / 100.0"

_id = 0


def nid():
    global _id
    _id += 1
    return _id


def target(sql, fmt="time_series", ref="A"):
    return {"refId": ref, "datasource": DS, "editorMode": "code", "format": fmt, "rawQuery": True, "rawSql": sql}


def ts(title, sql, x, y, w=12, h=8, unit=None, overrides=None, desc=None, extra_targets=None, fill=0, decimals=None):
    p = {
        "id": nid(), "type": "timeseries", "title": title, "datasource": DS,
        "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "targets": [target(sql)] + (extra_targets or []),
        "fieldConfig": {"defaults": {"custom": {"lineWidth": 1, "fillOpacity": fill, "showPoints": "never",
                                                "spanNulls": 1000, "axisSoftMin": None},
                                     "unit": unit or "none", **({"decimals": decimals} if decimals is not None else {})},
                        "overrides": overrides or []},
        "options": {"tooltip": {"mode": "multi", "sort": "none"},
                    "legend": {"displayMode": "list", "placement": "bottom", "showLegend": True}},
    }
    if desc:
        p["description"] = desc
    return p


def ov(name, **props):
    return {"matcher": {"id": "byName", "options": name},
            "properties": [{"id": k.replace("__", "."), "value": v} for k, v in props.items()]}


def right(name, unit=None):
    props = [{"id": "custom.axisPlacement", "value": "right"}]
    if unit:
        props.append({"id": "unit", "value": unit})
    return {"matcher": {"id": "byName", "options": name}, "properties": props}


def dashed(name, color=None):
    props = [{"id": "custom.lineStyle", "value": {"fill": "dash", "dash": [6, 4]}}]
    if color:
        props.append({"id": "color", "value": {"mode": "fixed", "fixedColor": color}})
    return {"matcher": {"id": "byName", "options": name}, "properties": props}


def color(name, c):
    return {"matcher": {"id": "byName", "options": name}, "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": c}}]}


STATUS_MAP = [{"type": "value", "options": {
    "ok": {"color": "green", "text": "OK", "index": 0},
    "warn": {"color": "orange", "text": "WARN", "index": 1},
    "fail": {"color": "red", "text": "FAIL", "index": 2},
    "n/a": {"color": "text", "text": "n/a", "index": 3}}}]


def status_col(name="status"):
    return {"matcher": {"id": "byName", "options": name},
            "properties": [{"id": "mappings", "value": STATUS_MAP},
                           {"id": "custom.cellOptions", "value": {"type": "color-background", "mode": "basic"}},
                           {"id": "custom.width", "value": 80}]}


def table(title, sql, x, y, w, h, overrides=None, desc=None):
    p = {"id": nid(), "type": "table", "title": title, "datasource": DS,
         "gridPos": {"x": x, "y": y, "w": w, "h": h},
         "targets": [target(sql, "table")],
         "fieldConfig": {"defaults": {"custom": {"align": "auto", "cellOptions": {"type": "auto"}, "inspect": True}},
                         "overrides": overrides or []},
         "options": {"showHeader": True, "cellHeight": "sm", "footer": {"show": False}}}
    if desc:
        p["description"] = desc
    return p


def row(title, y, collapsed=False, panels=None):
    return {"id": nid(), "type": "row", "title": title, "gridPos": {"x": 0, "y": y, "w": 24, "h": 1},
            "collapsed": collapsed, "panels": panels or []}


def xy(title, sql, x, y, w, h, yunit="none", desc=None):
    p = {"id": nid(), "type": "xychart", "title": title, "datasource": DS,
         "gridPos": {"x": x, "y": y, "w": w, "h": h},
         "targets": [target(sql, "table")],
         "fieldConfig": {"defaults": {"custom": {"show": "points", "pointSize": {"fixed": 4},
                                                 "axisPlacement": "auto"}, "unit": yunit}, "overrides": []},
         "options": {"mapping": "auto", "series": [{"x": {"matcher": {"id": "byName", "options": "rpm"}}}],
                     "tooltip": {"mode": "multi"},
                     "legend": {"showLegend": True, "displayMode": "list", "placement": "bottom"}}}
    if desc:
        p["description"] = desc
    return p


panels = []
y = 0
# ---- header: this log + its check results
panels.append(table(
    "Selected logs (runs, oldest first)",
    f"""SELECT row_number() OVER (ORDER BY started_at NULLS LAST, id) AS "run", filename AS "file", to_char(started_at AT TIME ZONE '${{tz}}','YYYY-MM-DD HH24:MI:SS') AS "started",
       round(duration_s::numeric,1) AS "length s", n_pulls AS "pulls", tune, notes, status,
       '{UPLOAD}/logs/' || id || '/csv' AS "csv", '{UPLOAD}/logs/' || id || '/charts' AS "3d",
       app_version AS "app", array_to_string(warnings, '; ') AS "parser warnings"
       FROM logs WHERE id IN (${{log:csv}}) ORDER BY started_at NULLS LAST, id""",
    0, y, 24, 4,
    overrides=[status_col(),
               {"matcher": {"id": "byName", "options": "csv"},
                "properties": [{"id": "links", "value": [{"title": "Download the original CSV", "url": "${__value.raw}"}]},
                               {"id": "mappings", "value": [{"type": "regex", "options": {"pattern": ".*", "result": {"text": "⬇ download"}}}]},
                               {"id": "custom.width", "value": 110}]},
               {"matcher": {"id": "byName", "options": "3d"},
                "properties": [{"id": "links", "value": [{"title": "3D colour charts", "url": "${__value.raw}", "targetBlank": True}]},
                               {"id": "mappings", "value": [{"type": "regex", "options": {"pattern": ".*", "result": {"text": "◆ 3D charts"}}}]},
                               {"id": "custom.width", "value": 110}]}]))
y += 4
panels.append(table(
    "Checks (stop rules)",
    SEL + """SELECT sel.run AS "run", CASE c.rule WHEN 'knock' THEN 'Knock retard (≥3° held = FAIL)'
                       WHEN 'lambda' THEN 'Lambda vs target (±0.03)'
                       WHEN 'lpfp' THEN 'LPFP vs target'
                       WHEN 'hpfp' THEN 'HPFP rail vs target'
                       WHEN 'boost_over' THEN 'Boost overshoot (>150 hPa)'
                       WHEN 'boost_short' THEN 'Boost short of target'
                       WHEN 'iat' THEN 'IAT (max / creep over the session)' ELSE c.rule END AS "check",
              c.status, c.detail
       FROM checks c JOIN sel ON sel.sid = c.log_id WHERE c.pull_no IS NULL ORDER BY sel.run, c.id""",
    0, y, 12, 8, overrides=[status_col(), {"matcher": {"id": "byName", "options": "check"},
                                           "properties": [{"id": "custom.width", "value": 230}]}],
    desc="One row per rule per picked log (run = its place on the time axis). Findings per pull are in the table on the right and as annotations on the graphs."))
panels.append(table(
    "Findings per pull",
    SEL + """SELECT sel.run AS "run", c.pull_no AS "pull", c.rule, c.status,
              to_char(make_interval(secs => sel.off + c.t_start), 'HH24:MI:SS') AS "at", c.detail
       FROM checks c JOIN sel ON sel.sid = c.log_id WHERE c.pull_no IS NOT NULL
       ORDER BY CASE c.status WHEN 'fail' THEN 0 WHEN 'warn' THEN 1 ELSE 2 END, sel.run, c.pull_no, c.t_start""",
    12, y, 12, 8, overrides=[status_col(), {"matcher": {"id": "byName", "options": "pull"},
                                            "properties": [{"id": "custom.width", "value": 50}]}]))
y += 8

# ---- the graphs (one shared crosshair)
panels.append(row("Graphs", y)); y += 1
panels.append(ts("RPM, pedal, throttle",
                 f"SELECT ts AS time, rpm AS \"RPM\", pedal AS \"Pedal %\", tps AS \"Throttle %\" FROM samples WHERE {W} ORDER BY ts",
                 0, y, overrides=[right("Pedal %", "percent"), right("Throttle %", "percent"), color("RPM", "red")]))
panels.append(ts("Boost actual vs target (bar, gauge)",
                 f"SELECT ts AS time, {BOOST} AS \"Boost\", {BOOST_SP} AS \"Boost target\", "
                 f"(put_kpa - coalesce(amb_kpa,101.3))/100.0 AS \"PUT (pre-throttle)\", (put_sp_kpa - coalesce(amb_kpa,101.3))/100.0 AS \"PUT target\" "
                 f"FROM samples WHERE {W} ORDER BY ts",
                 12, y, unit="bar", decimals=2,
                 overrides=[color("Boost", "blue"), dashed("Boost target", "blue"), color("PUT (pre-throttle)", "purple"),
                            dashed("PUT target", "purple")],
                 desc="MAP minus ambient. FAIL if MAP is more than 150 hPa over target (ignoring the moments the ECU is pulling its target down)."))
y += 8
panels.append(ts("Knock retard per cylinder (°)",
                 f"SELECT ts AS time, knock1 AS \"Cyl 1\", knock2 AS \"Cyl 2\", knock3 AS \"Cyl 3\", knock4 AS \"Cyl 4\" FROM samples WHERE {W} ORDER BY ts",
                 0, y, decimals=2,
                 desc="Negative = timing pulled. Stop rule: steady -3° or worse on any cylinder.",
                 overrides=[]))
panels[-1]["fieldConfig"]["defaults"]["custom"]["thresholdsStyle"] = {"mode": "line+area"}
panels[-1]["fieldConfig"]["defaults"]["thresholds"] = {"mode": "absolute", "steps": [
    {"color": "transparent", "value": None}, {"color": "orange", "value": -3}, {"color": "transparent", "value": -1.5}]}
panels[-1]["fieldConfig"]["defaults"]["min"] = -8
panels[-1]["fieldConfig"]["defaults"]["max"] = 0.5
panels.append(ts("Ignition timing (avg, °)",
                 f"SELECT ts AS time, ign AS \"Ignition avg\" FROM samples WHERE {W} ORDER BY ts", 12, y, decimals=1))
y += 8
panels.append(ts("Lambda actual vs target",
                 f"SELECT ts AS time, lambda AS \"Lambda\", lambda_sp AS \"Lambda target\" FROM samples WHERE {W} ORDER BY ts",
                 0, y, decimals=3, overrides=[color("Lambda", "green"), dashed("Lambda target", "green")],
                 desc="Overrun fuel cut reads lambda 2-17; the axis is capped at 1.3."))
panels[-1]["fieldConfig"]["defaults"]["max"] = 1.3
panels[-1]["fieldConfig"]["defaults"]["min"] = 0.7
panels.append(ts("Intake temps (°C)",
                 f"SELECT ts AS time, iat AS \"IAT\", tat AS \"Turbo air temp\", coolant AS \"Coolant\", oil AS \"Oil\" FROM samples WHERE {W} ORDER BY ts",
                 12, y, unit="celsius", decimals=1))
y += 8
panels.append(ts("LPFP (low pressure) actual vs target",
                 f"SELECT ts AS time, fp_mpi AS \"LPFP\", fp_mpi_sp AS \"LPFP target\", lpfp_duty AS \"LPFP duty %\" FROM samples WHERE {W} ORDER BY ts",
                 0, y, unit="bar", decimals=2,
                 overrides=[color("LPFP", "yellow"), dashed("LPFP target", "yellow"), right("LPFP duty %", "percent")]))
panels.append(ts("HPFP rail actual vs target",
                 f"SELECT ts AS time, fp_di AS \"Rail\", fp_di_sp AS \"Rail target\", hpfp_eff AS \"HPFP eff vol %\" FROM samples WHERE {W} ORDER BY ts",
                 12, y, unit="bar", decimals=0,
                 overrides=[color("Rail", "orange"), dashed("Rail target", "orange"), right("HPFP eff vol %", "percent")]))
y += 8
panels.append(ts("Torque requested vs actual (Nm)",
                 f"SELECT ts AS time, torque AS \"Torque\", torque_req AS \"Torque requested\", tq_calc AS \"Calc TQ (accel)\" FROM samples WHERE {W} ORDER BY ts",
                 0, y, decimals=0, overrides=[color("Torque", "red"), dashed("Torque requested", "red")]))
panels.append(ts("Wastegate actual vs target (%)",
                 f"SELECT ts AS time, wg AS \"Wastegate\", wg_sp AS \"Wastegate target\" FROM samples WHERE {W} ORDER BY ts",
                 12, y, unit="percent", decimals=1, overrides=[dashed("Wastegate target")]))
y += 8
panels.append(ts("Gear and speed",
                 f"SELECT ts AS time, CASE WHEN gear BETWEEN 1 AND 6 THEN gear END AS \"Gear\", speed_kmh AS \"Speed km/h\", gps_speed AS \"GPS speed\" FROM samples WHERE {W} ORDER BY ts",
                 0, y, overrides=[right("Speed km/h", "velocitykmh"), right("GPS speed", "velocitykmh")],
                 desc="Some ECUs report gear 0-based or with a neutral code; values above 6 are hidden."))
panels.append(ts("Airflow, turbo speed, injector times",
                 f"SELECT ts AS time, airmass AS \"Airmass mg/stk\", turbo_speed AS \"Turbo krpm\", inj_di_ms AS \"Inj DI ms\" FROM samples WHERE {W} ORDER BY ts",
                 12, y, overrides=[right("Inj DI ms", "ms")]))
y += 8

# ---- pull view (rpm on X)
panels.append(row("Pull view (rpm on X, full-load samples only)", y)); y += 1
PULLS = f"FROM samples WHERE {W} AND pull_no IS NOT NULL ORDER BY pull_no, t"
panels.append(xy("Boost vs rpm", f"SELECT rpm, {BOOST} AS \"Boost\", {BOOST_SP} AS \"Boost target\" {PULLS}", 0, y, 8, 9, "bar"))
panels.append(xy("Lambda vs rpm", f"SELECT rpm, lambda AS \"Lambda\", lambda_sp AS \"Lambda target\" {PULLS}", 8, y, 8, 9))
panels.append(xy("Knock + ignition vs rpm",
                 f"SELECT rpm, knock1 AS \"Cyl 1\", knock2 AS \"Cyl 2\", knock3 AS \"Cyl 3\", knock4 AS \"Cyl 4\", ign AS \"Ignition\" {PULLS}",
                 16, y, 8, 9))
y += 9
panels.append(table(
    "Pulls in this log",
    SEL + """SELECT sel.run AS "run", pull_no AS "pull", status, gear,
              to_char(make_interval(secs => sel.off + t_start), 'HH24:MI:SS') AS "at",
              round(rpm_start) AS "rpm from", round(rpm_end) AS "rpm to",
              round(boost_max_bar::numeric, 2) AS "boost max bar",
              round((boost_err_max_kpa*10)::numeric) AS "max over target hPa",
              round(lambda_min::numeric, 3) AS "lambda min", round(lambda_dev_max::numeric, 3) AS "max |λ-target|",
              round(least(knock1_min, knock2_min, knock3_min, knock4_min)::numeric, 2) AS "worst knock °",
              round(knock1_min::numeric,2) AS "k1", round(knock2_min::numeric,2) AS "k2",
              round(knock3_min::numeric,2) AS "k3", round(knock4_min::numeric,2) AS "k4",
              round(iat_start::numeric,1) AS "IAT start", round(iat_max::numeric,1) AS "IAT max",
              round(fp_mpi_min::numeric,2) AS "LPFP min", round(fp_di_min::numeric) AS "rail min",
              round(torque_req_max) AS "tq req max", round(torque_max) AS "tq max"
       FROM pulls JOIN sel ON sel.sid = pulls.log_id ORDER BY sel.run, pull_no""",
    0, y, 24, 6, overrides=[status_col()]))
y += 6

# ---- compare
panels.append(row("Compare with another log (pick “compare with”)", y)); y += 1
for i, (title, expr, unit) in enumerate([
        ("Compare: boost (bar)", BOOST, "bar"), ("Compare: RPM", "rpm", "none"),
        ("Compare: worst knock (°)", "least(knock1, knock2, knock3, knock4)", "none"),
        ("Compare: lambda", "lambda", "none")]):
    sql = (f"SELECT ts AS time, {expr} AS \"this log\" FROM samples WHERE {W} ORDER BY ts")
    sql_ref = (f"SELECT ts AS time, {expr} AS \"compare\" FROM samples WHERE log_id = $ref AND $ref <> 0 ORDER BY ts")
    p = ts(title, sql, (i % 2) * 12, y + (i // 2) * 8, unit=unit, decimals=2,
           extra_targets=[target(sql_ref, ref="B")], overrides=[color("this log", "red"), dashed("compare", "blue")])
    if expr == "lambda":
        p["fieldConfig"]["defaults"].update({"min": 0.7, "max": 1.3})
    panels.append(p)
y += 16

# ---- all logs
panels.append(row("All logs", y)); y += 1
panels.append(table(
    "Logs (click a name to open it, ⬇ for the original CSV)",
    f"""SELECT id, filename AS "log", to_char(started_at AT TIME ZONE '${{tz}}','YYYY-MM-DD HH24:MI') AS "started",
       round(duration_s::numeric) AS "s", n_pulls AS "pulls", tune, status, notes, source,
       '{UPLOAD}/logs/' || id || '/charts' AS "3d",
       '{UPLOAD}/logs/' || id || '/csv' AS "csv", (ceil(duration_s + 1) * 1000)::bigint AS to_ms
       FROM logs ORDER BY coalesce(started_at, ingested_at) DESC""",
    0, y, 24, 10,
    overrides=[status_col(),
               {"matcher": {"id": "byName", "options": "log"},
                "properties": [{"id": "links", "value": [{"title": "Open this log",
                    "url": "/d/pulllog/pulllog?var-log=${__data.fields.id}&var-ref=${ref}&from=0&to=${__data.fields.to_ms}&timezone=utc"}]}]},
               {"matcher": {"id": "byName", "options": "csv"},
                "properties": [{"id": "links", "value": [{"title": "Download the original CSV", "url": "${__value.raw}"}]},
                               {"id": "mappings", "value": [{"type": "regex", "options": {"pattern": ".*", "result": {"text": "⬇ CSV"}}}]},
                               {"id": "custom.width", "value": 80}]},
               {"matcher": {"id": "byName", "options": "3d"},
                "properties": [{"id": "links", "value": [{"title": "3D colour charts", "url": "${__value.raw}", "targetBlank": True}]},
                               {"id": "mappings", "value": [{"type": "regex", "options": {"pattern": ".*", "result": {"text": "◆ 3D"}}}]},
                               {"id": "custom.width", "value": 70}]},
               {"matcher": {"id": "byName", "options": "to_ms"}, "properties": [{"id": "custom.hidden", "value": True}]},
               {"matcher": {"id": "byName", "options": "id"}, "properties": [{"id": "custom.width", "value": 50}]}]))

LOG_LABEL = ("to_char(started_at AT TIME ZONE '${tz}','YYYY-MM-DD HH24:MI') || '  ' || coalesce(tune,'-') "
             "|| '  ' || upper(status) || '  #' || id")
dashboard = {
    "uid": "pulllog",
    "title": "PullLog",
    "tags": ["pulllog", "car", "tuning"],
    "timezone": "utc",
    "editable": True,
    "graphTooltip": 1,
    "schemaVersion": 41,
    "time": {"from": "1970-01-01T00:00:00.000Z", "to": "1970-01-01T00:03:00.000Z"},
    "timepicker": {"refresh_intervals": []},
    "description": "Tuning logs from PullLog. Time axis = time since the log started, so a second log overlays for compare.",
    "links": [
        {"title": "Fit time to the selected runs", "type": "link", "icon": "dashboard", "targetBlank": False,
         "url": "/d/pulllog/pulllog?${log:queryparam}&${ref:queryparam}&from=0&to=${log_to}&timezone=utc"},
        {"title": "Upload a log", "type": "link", "icon": "external link", "targetBlank": True, "url": UPLOAD},
    ],
    "templating": {"list": [
        {"name": "pulllog_url", "label": "PullLog address", "type": "textbox", "hide": 2,
         "query": "http://localhost:8080", "current": {"text": "http://localhost:8080", "value": "http://localhost:8080"}},
        {"name": "tz", "label": "Time zone", "type": "custom", "hide": 2, "query": "UTC",
         "current": {"text": "UTC", "value": "UTC"}, "options": [{"text": "UTC", "value": "UTC", "selected": True}]},
        {"name": "log", "label": "Log", "type": "query", "datasource": DS, "refresh": 1, "sort": 0,
         "query": f"SELECT id AS __value, {LOG_LABEL} AS __text FROM logs ORDER BY coalesce(started_at, ingested_at) DESC",
         "definition": "logs", "includeAll": False, "multi": True},
        {"name": "ref", "label": "Compare with", "type": "query", "datasource": DS, "refresh": 1, "sort": 0,
         "query": f"SELECT v AS __value, t AS __text FROM (SELECT 0 AS v, '(none)' AS t, now() + interval '100 years' AS o "
                  f"UNION ALL SELECT id, {LOG_LABEL}, coalesce(started_at, ingested_at) FROM logs) x ORDER BY o DESC",
         "definition": "logs + none", "includeAll": False, "multi": False,
         "current": {"text": "(none)", "value": "0"}},
        {"name": "log_to", "type": "query", "datasource": DS, "refresh": 1, "hide": 2,
         "query": "SELECT (ceil(sum(duration_s + 2)) * 1000)::bigint FROM logs WHERE id IN (${log:csv})", "definition": "runs length ms"},
    ]},
    "annotations": {"list": [
        {"builtIn": 1, "datasource": {"type": "grafana", "uid": "-- Grafana --"}, "enable": True, "hide": True,
         "iconColor": "rgba(0, 211, 255, 1)", "name": "Annotations & Alerts", "type": "dashboard"},
        {"name": "Check failures", "enable": True, "iconColor": "red", "datasource": DS,
         "target": target(SEL + """SELECT to_timestamp(sel.off + t_start) AS time, to_timestamp(sel.off + greatest(t_end, t_start)) AS timeend,
                 'FAIL run ' || sel.run || ' ' || rule || ' (pull ' || pull_no || '): ' || detail AS text, rule AS tags
                 FROM checks JOIN sel ON sel.sid = checks.log_id WHERE pull_no IS NOT NULL AND status = 'fail'""", "table")},
        {"name": "Check warnings", "enable": True, "iconColor": "orange", "datasource": DS,
         "target": target(SEL + """SELECT to_timestamp(sel.off + t_start) AS time, to_timestamp(sel.off + greatest(t_end, t_start)) AS timeend,
                 'WARN run ' || sel.run || ' ' || rule || ' (pull ' || pull_no || '): ' || detail AS text, rule AS tags
                 FROM checks JOIN sel ON sel.sid = checks.log_id WHERE pull_no IS NOT NULL AND status = 'warn'""", "table")},
        {"name": "Pulls", "enable": True, "iconColor": "rgba(120,120,120,0.35)", "datasource": DS,
         "target": target(SEL + """SELECT to_timestamp(sel.off + t_start) AS time, to_timestamp(sel.off + t_end) AS timeend,
                 'Run ' || sel.run || ' pull ' || pull_no || ' (' || status || ')' AS text, 'pull' AS tags
                 FROM pulls JOIN sel ON sel.sid = pulls.log_id""", "table")},
        {"name": "Run starts", "enable": True, "iconColor": "purple", "datasource": DS,
         "target": target(SEL + """SELECT to_timestamp(off) AS time,
                 'Run ' || run || ': ' || sfile || coalesce(' · ' || stune, '') ||
                 coalesce(' · ' || to_char(sstart AT TIME ZONE '${tz}', 'YYYY-MM-DD HH24:MI'), '') AS text,
                 'run' AS tags FROM sel""", "table")},
    ]},
    "panels": panels,
}

# lay picked logs end to end: every time series reads samples through `sel`
TS_PREFIX, TS_SUFFIX = "SELECT ts AS time,", f"FROM samples WHERE {W} ORDER BY ts"
for p in panels:
    for t in p.get("targets", []):
        q = t["rawSql"].strip()
        if q.startswith(TS_PREFIX) and q.endswith(TS_SUFFIX):
            cols = q[len(TS_PREFIX):-len(TS_SUFFIX)]
            t["rawSql"] = (SEL + "SELECT s.ts + make_interval(secs => sel.off) AS time," + cols
                           + "FROM samples s JOIN sel ON sel.sid = s.log_id ORDER BY 1")

out = Path(__file__).with_name("dashboard.json")
out.write_text(json.dumps(dashboard, indent=1, ensure_ascii=False))
print(f"wrote {out} ({len(panels)} panels)")


# Grafana file provisioning for the FAIL alert (docker-compose): same rule as alert-rule.json (API format),
# wrapped in a rule group. JSON is valid YAML, so it is written as JSON.
rule = json.loads(Path(__file__).with_name("alert-rule.json").read_text())
group_name = rule.pop("ruleGroup")
prov = {"apiVersion": 1, "groups": [{"orgId": 1, "name": group_name, "folder": "PullLog", "interval": "1m",
                                     "rules": [rule]}]}
alert_out = Path(__file__).resolve().parent.parent / "deploy" / "grafana" / "provisioning" / "alerting" / "pulllog.yaml"
alert_out.write_text("# generated by grafana/build_dashboard.py from grafana/alert-rule.json\n" + json.dumps(prov, indent=1, ensure_ascii=False) + "\n")
print(f"wrote {alert_out}")
