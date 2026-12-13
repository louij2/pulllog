# PullLog

**Tuning-log checks and Grafana dashboards for car datalogs.** Upload a CSV log from your phone or
laptop. PullLog finds every full-throttle pull and checks it against the stop rules a tuner uses
(knock, lambda vs target, fuel pressure, boost vs target, intake temps). Then you open it in
Grafana, where logs line up from 00:00 so you can lay one run over another.

It's self-hosted: your logs stay on your own server.

![Map grid: the demo log binned onto the Simos18 spark map axes, cycling through timing, knock, lambda error, boost error and sample count](docs/screens/map-grid.gif)

| Logs page | One log: checks, map grid, pulls by rpm |
|---|---|
| [![Logs page](docs/screens/logs.png)](docs/screens/logs.png) | [![Knock demo log](docs/screens/log-knock.png)](docs/screens/log-knock.png) |

The screenshots use the bundled demo logs (set `PULLLOG_DEMO=1`). The knock and lean faults in the demo copies are made up.

> Status: early (0.1). It's built for the VW/Audi Simos18 world (SimosTools and DashDeck logs)
> first, with a generic OBD-II profile for everything else. Profiles for more ECUs and loggers are
> welcome.

## What it does

- **Pull detection:** a pull is pedal ≥ 80 % and rpm ≥ 2,000 for at least 1 s (per profile).
- **Stop-rule checks on every pull.** Each check gives OK / WARN / FAIL, and an alert fires on a FAIL.
  | Check | Default |
  |---|---|
  | Knock retard | held at −3° or worse |
  | Lambda | more than 0.03 off target |
  | Low-pressure fuel / rail | more than 10 % under target |
  | Boost | more than 150 hPa over target, or short of target at high rpm |
  | IAT | too hot, or climbing pull after pull in one session |

  PullLog ignores the moments where the ECU is pulling its own boost target down (rev limiter,
  shifts), so those don't read as overshoot or lean.
- **Grafana dashboard:**
  - every log starts at 00:00, so "compare with" overlays two runs;
  - pick several logs and they're laid end to end;
  - check results and pull tables, linked to the original CSV.
- **Map grid:** the log binned onto your map's rpm × load axes, TunerPro-style: timing, worst knock,
  lambda error, boost error and rail, per cell. It can pool every pull of a session or of a tune.
- **Ways in:**
  - drag and drop on the web page, or the share sheet (installable PWA);
  - a WebDAV folder for sync apps;
  - an inbox folder;
  - an HTTP API with per-device tokens (6-digit pairing code).

## Quick start

**Everything in one go (docker compose):** PullLog, PostgreSQL and Grafana, with the datasource,
dashboard and FAIL alert already set up.

```sh
git clone https://github.com/louij2/pulllog && cd pulllog
cp .env.example .env        # set the three passwords; PULLLOG_DEMO=true to start with demo logs
docker compose up -d
```

PullLog is then on http://localhost:8080, and Grafana on http://localhost:3000 (user admin, with
`GRAFANA_ADMIN_PASSWORD`). Open **PullLog** in Grafana's dashboard list.

If your browser reaches PullLog at a different address, edit the dashboard (Settings › Variables)
and set `pulllog_url`. Set `tz` there to your time zone.

Grafana alerts go to its default contact point. Point that at Discord, Telegram, email or wherever
you like (Alerting › Contact points).

**Demo data:** `PULLLOG_DEMO=true` imports four logs into an empty database:
- one real Simos18 third-gear pull as it was logged (it trips a few checks);
- a "healthy" copy of it;
- two copies with a fault each (knock, lean).

The three changed copies are made up, and their filenames say so.

**Just the app,** next to a PostgreSQL and Grafana you already run:

```sh
docker run -d --name pulllog -p 8080:8080 -v pulllog:/data \
  -e DATABASE_URL=postgresql://USER:PASS@your-postgres:5432/pulllog \
  -e GRAFANA_URL=http://your-grafana:3000 -e GRAFANA_RO_ROLE=pulllog_ro \
  louij2/pulllog
```

Then import `grafana/dashboard.json`, using a PostgreSQL datasource with uid `pulllog` that reads as
the read-only role. You can also copy `deploy/grafana/provisioning` into your Grafana.

**Unraid:** a Community Applications template is in [`unraid/pulllog.xml`](unraid/pulllog.xml).
Use it with the postgresql17 app. Create the database once, in that container's console
(`psql -U postgres`), with your own passwords:

```sql
CREATE ROLE pulllog LOGIN PASSWORD 'change-me';
CREATE DATABASE pulllog OWNER pulllog;
CREATE ROLE pulllog_ro LOGIN PASSWORD 'change-me-too';  -- only if you use Grafana
```

Then set `DATABASE_URL=postgresql://pulllog:change-me@<postgres host>:5432/pulllog` and, for
Grafana, `GRAFANA_RO_ROLE=pulllog_ro`. PullLog makes its own tables on first start.

### Settings (environment)

| Variable | Default | What |
|---|---|---|
| `DATABASE_URL` | (required) | PostgreSQL connection string |
| `PULLLOG_PROFILE` | `vag-simos18` | a built-in profile name, or the path to your own `.yaml` |
| `GRAFANA_URL` | `http://localhost:3000` | where "open in Grafana" links point |
| `TZ` | `UTC` | the time zone of your logging phone's clock (log filenames are local time) |
| `WEB_PASSWORD` / `WEB_USER` | off / `pulllog` | Basic-auth login for the web pages (and WebDAV) |
| `DAV_USER` / `DAV_PASSWORD` | the web login | a separate login for the WebDAV drop |
| `PULLLOG_OPEN_UPLOAD` | `false` | `true` lets `/api/upload` take files without a device token |
| `GRAFANA_RO_ROLE` | | a read-only DB role to grant SELECT to (for Grafana's datasource) |
| `PULLLOG_DEMO` | `false` | `true` imports the bundled demo logs into an empty database |
| `DASH_UID` | `pulllog` | the Grafana dashboard uid that links open |
| `INBOX_INTERVAL`, `INBOX_TUNE`, `INBOX_NOTIFY`, `MAX_UPLOAD_MB`, `TUNES` | | inbox and upload details |

**Don't expose PullLog to the internet without `WEB_PASSWORD` and HTTPS in front of it.** A VPN
(Tailscale, WireGuard) is the easy way to upload from the car.

## Profiles

A profile says which columns mean what, what counts as a pull, the check thresholds, and the
map-grid axes. Built-in profiles:

- `vag-simos18`: SimosTools and DashDeck logs, with grid axes from a Simos18 spark map.
- `generic-obd`: plain OBD-II exports with a `Time` column. Standard OBD-II has no knock or
  targets, so those checks show n/a. Boost is worked out from MAP and baro, and the grid uses
  rpm × boost. Every profile reads the standard OBD-II column names; this one also tunes the
  pull detection and the grid for them.

Your own profile starts from one of these and changes only what differs:

```yaml
# /data/my-car.yaml  ->  PULLLOG_PROFILE=/data/my-car.yaml
extends: vag-simos18
title: My car, E30 tune
rules:
  iat: {max_c: 50}
  boost_over: {max_kpa: 10}
aliases:
  map_kpa: ["Manifold Pressure"]
grid:
  rpm_axis: [1000, 2000, 3000, 4000, 5000, 6000, 7000]
```

All keys are in [`pulllog/profiles/base.yaml`](pulllog/profiles/base.yaml). `aliases` add to the parent's names; every other value replaces it. Any column PullLog
doesn't know is kept, in the sample's `extra` data.

## Log formats

- **SimosTools** CSV: header cells `Name (unit)`, first column `Time` in seconds; psi/kPa/hPa, °F
  and mph are converted. CAN dumps are refused.
- **DashDeck** CSV: `time_ms` plus DashDeck's column keys.
- **Any CSV** whose first column is `Time` (seconds) or `Time (ms)`, with `Name (unit)` headers;
  map the names with profile `aliases`.

More importers (Torque Pro, OBDLink, TunerStudio `.msl`, HP Tuners / COBB exports) are on the list.

## API

| Call | What |
|---|---|
| `POST /api/pair` `{"code", "device"}` | trade a pairing code from **/devices** for a device token |
| `POST /api/upload` (multipart `file`, optional `tune`, `notes`, `notify=false`) | store and check a log; Bearer token |
| `GET /api/logs?limit=50` | recent logs, for replay on a device; Bearer token |
| `GET /logs/<id>/csv` | the original file |
| `POST /api/scans` | fault-memory scans from DashDeck |
| `GET /healthz` | health and version |

## Grafana

`grafana/build_dashboard.py` writes `grafana/dashboard.json`, and `grafana/alert-rule.json` is the
FAIL alert. Both expect a PostgreSQL datasource with uid `pulllog`. After importing, set the
dashboard variables `pulllog_url` (PullLog's address as your browser sees it) and `tz`.

## Development

```sh
pip install -r requirements.txt pytest
python -m pytest tests
python grafana/build_dashboard.py      # dashboard.json + the alert provisioning file
python scripts/make_demo.py <a SimosTools log>   # rebuilds pulllog/demo/
```

Releases: bump `pulllog/__version__`, then tag `v<version>`. CI tests it and publishes
`louij2/pulllog:<version>` + `latest` for amd64 and arm64.

## Credits and licence

MIT, see [LICENSE](LICENSE). The SimosTools log format comes from the SimosTools project. PullLog
only reads its CSV files. PullLog isn't affiliated with Grafana Labs, SimosTools or any car maker.
