#!/bin/sh
# First start only: a read-only role for Grafana. PullLog grants it SELECT on its tables (GRAFANA_RO_ROLE).
set -e
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v pw="$PULLLOG_RO_PASSWORD" <<'SQL'
CREATE ROLE pulllog_ro LOGIN PASSWORD :'pw';
GRANT CONNECT ON DATABASE pulllog TO pulllog_ro;
GRANT USAGE ON SCHEMA public TO pulllog_ro;
ALTER DEFAULT PRIVILEGES FOR ROLE pulllog IN SCHEMA public GRANT SELECT ON TABLES TO pulllog_ro;
SQL
