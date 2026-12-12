-- PullLog schema. Applied by the app at start (idempotent).
CREATE TABLE IF NOT EXISTS logs (
    id           serial PRIMARY KEY,
    sha256       text UNIQUE NOT NULL,
    filename     text NOT NULL,
    source       text NOT NULL DEFAULT 'upload',      -- upload | inbox | api | dash
    device       text,
    started_at   timestamptz,                          -- wall clock (from the filename)
    duration_s   real NOT NULL DEFAULT 0,
    n_samples    integer NOT NULL DEFAULT 0,
    n_pulls      integer NOT NULL DEFAULT 0,
    tune         text,
    notes        text,
    app_version  text,
    columns      text[] NOT NULL DEFAULT '{}',
    raw_columns  text[] NOT NULL DEFAULT '{}',
    warnings     text[] NOT NULL DEFAULT '{}',
    session_id   integer,
    status       text NOT NULL DEFAULT 'ok',           -- worst check: n/a | ok | warn | fail
    notify       boolean NOT NULL DEFAULT true,        -- false for backfills: no Grafana alert
    ingested_at  timestamptz NOT NULL DEFAULT now()
);

-- One row per sample. ts = 1970-01-01 + seconds since the log started, so every log starts at
-- 00:00 on the dashboard (datazap style) and two logs overlay for compare. Real time = logs.started_at.
CREATE TABLE IF NOT EXISTS samples (
    log_id      integer NOT NULL REFERENCES logs(id) ON DELETE CASCADE,
    t           real NOT NULL,
    ts          timestamptz NOT NULL,
    pull_no     smallint,
    rpm real, pedal real, tps real, boost_bar real,
    map_kpa real, map_sp_kpa real, put_kpa real, put_sp_kpa real, amb_kpa real,
    knock1 real, knock2 real, knock3 real, knock4 real, ign real,
    lambda real, lambda_sp real,
    iat real, tat real, coolant real, oil real, amb_temp real,
    fp_mpi real, fp_mpi_sp real, fp_di real, fp_di_sp real, lpfp_duty real, hpfp_eff real,
    inj_di_ms real, inj_mpi_ms real,
    torque real, torque_req real, wg real, wg_sp real,
    gear real, speed_kmh real, airmass real, airflow real, stft real, ltft real,
    turbo_speed real, hp_calc real, tq_calc real, misfires real, battery_v real, eth real,
    cam_int real, cam_exh real, gps_speed real, gps_lat real, gps_lon real,
    extra jsonb
);
CREATE INDEX IF NOT EXISTS samples_log_ts ON samples (log_id, ts);

CREATE TABLE IF NOT EXISTS pulls (
    log_id integer NOT NULL REFERENCES logs(id) ON DELETE CASCADE,
    pull_no smallint NOT NULL,
    t_start real, t_end real, rpm_start real, rpm_end real, gear smallint,
    boost_max_bar real, map_max_kpa real, map_sp_max_kpa real, boost_err_max_kpa real,
    lambda_min real, lambda_dev_max real, iat_start real, iat_max real,
    fp_mpi_min real, fp_di_min real, torque_max real, torque_req_max real, ign_min real, hp_calc_max real,
    knock1_min real, knock2_min real, knock3_min real, knock4_min real,
    status text NOT NULL DEFAULT 'ok',
    PRIMARY KEY (log_id, pull_no)
);

-- Findings (pull_no set) and one summary row per rule per log (pull_no NULL).
CREATE TABLE IF NOT EXISTS checks (
    id        serial PRIMARY KEY,
    log_id    integer NOT NULL REFERENCES logs(id) ON DELETE CASCADE,
    rule      text NOT NULL,
    status    text NOT NULL,
    pull_no   smallint,
    t_start   real,
    t_end     real,
    value     real,
    threshold real,
    detail    text
);
CREATE INDEX IF NOT EXISTS checks_log ON checks (log_id);

-- Fault memory scans sent by DashDeck, one row per module per scan or clear. kind: scan | clear.
-- state: ok | faults | noreply | refused. dtcs: [{code, raw, status, active, confirmed}].
CREATE TABLE IF NOT EXISTS fault_scans (
    id          bigserial PRIMARY KEY,
    device      text NOT NULL,
    ts          timestamptz NOT NULL,
    kind        text NOT NULL,
    module      text NOT NULL,
    name        text,
    state       text,
    n_codes     integer,
    cleared     boolean,
    dtcs        jsonb,
    received_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS fault_scans_key ON fault_scans (device, ts, kind, module);
CREATE INDEX IF NOT EXISTS fault_scans_ts ON fault_scans (ts);
