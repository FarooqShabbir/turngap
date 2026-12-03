#!/usr/bin/env bash
# Local Postgres for tests and the fake Supabase server.
#   dev/db.sh start   start (creating the cluster the first time)
#   dev/db.sh reset   drop and recreate the turngap database with the shim + migrations
#   dev/db.sh stop
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"; root="$(dirname "$here")"
PGBIN="${PGBIN:-$(ls -d /usr/lib/postgresql/*/bin 2>/dev/null | sort -V | tail -1)}"
DATA="${TG_PGDATA:-/tmp/turngap-pg}"; PORT="${TG_PGPORT:-54329}"
as_pg() { if [ "$(id -u)" = 0 ]; then runuser -u postgres -- "$@"; else "$@"; fi; }

case "${1:-start}" in
  start)
    if [ ! -d "$DATA" ]; then
      mkdir -p "$DATA"; [ "$(id -u)" = 0 ] && chown postgres "$DATA"
      as_pg "$PGBIN/initdb" -D "$DATA" -U postgres -A trust -E UTF8 --locale=C.UTF-8 >/dev/null
    fi
    as_pg "$PGBIN/pg_ctl" -D "$DATA" -o "-p $PORT -k /tmp -c listen_addresses=127.0.0.1" -l "$DATA/log" -w status >/dev/null 2>&1 \
      || as_pg "$PGBIN/pg_ctl" -D "$DATA" -o "-p $PORT -k /tmp -c listen_addresses=127.0.0.1" -l "$DATA/log" -w start >/dev/null
    echo "postgres on 127.0.0.1:$PORT";;
  reset)
    "$0" start >/dev/null
    psql -h 127.0.0.1 -p "$PORT" -U postgres -qX -c "drop database if exists turngap with (force)" -c "create database turngap"
    psql -h 127.0.0.1 -p "$PORT" -U postgres -d turngap -qX -v ON_ERROR_STOP=1 -f "$here/supabase_shim.sql"
    for f in "$root"/supabase/migrations/*.sql; do
      psql -h 127.0.0.1 -p "$PORT" -U postgres -d turngap -qX -v ON_ERROR_STOP=1 -f "$f"
    done
    echo "database turngap ready";;
  stop) as_pg "$PGBIN/pg_ctl" -D "$DATA" -w stop >/dev/null; echo stopped;;
  *) echo "usage: $0 start|reset|stop" >&2; exit 2;;
esac
