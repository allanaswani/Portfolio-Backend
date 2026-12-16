#!/usr/bin/env bash
# Read-only survey before a PostgreSQL major upgrade - RUN AS ROOT ON EACH HOST.
#
#   sh deploy/host/pg_upgrade_check.sh 2>&1 | tee /root/pg_upgrade_check_$(hostname -s).txt
#
# Changes nothing, stops nothing, installs nothing. Safe in working hours.
# It collects every fact docs/PG-UPGRADE-RUNBOOK.md needs before a window can
# be set: what the OS can install, what the new cluster must match (encoding,
# locale, checksums), what must be carried over by hand (settings, pg_hba,
# the service's data directory), what could stop pg_upgrade (extensions,
# tablespaces), what could stop clients logging in afterwards (password hash
# types, the ETLs' libpq), who is connected, and when the cron jobs are quiet.
#
# Password hashes are never printed: only whether each role's is md5 or SCRAM.

set -u
cd / || exit 1

DATA_DIR_DEFAULT=/data/db_data/pgsql/12/data/data
PSQL="$(command -v psql || ls /usr/pgsql-*/bin/psql 2>/dev/null | sort -V | tail -1)"

section() { printf '\n==== %s ====\n' "$1"; }
q() { sudo -u postgres "$PSQL" -X -At -d "${2:-postgres}" -c "$1" 2>&1; }
qt() { sudo -u postgres "$PSQL" -X -P pager=off -d "${2:-postgres}" -c "$1" 2>&1; }

section "Host"
hostname
cat /etc/redhat-release 2>/dev/null || head -3 /etc/os-release
uname -r
date '+%Y-%m-%d %H:%M:%S %Z'

section "PostgreSQL now"
"$PSQL" -V
q "select version()"
q "select pg_is_in_recovery()"
DATA_DIR="$(q 'show data_directory')"
echo "data_directory: ${DATA_DIR:-$DATA_DIR_DEFAULT}"
q "show port" | sed 's/^/port: /'

section "What the new cluster must match (initdb settings)"
q "show data_checksums" | sed 's/^/data_checksums: /'
q "show server_encoding" | sed 's/^/server_encoding: /'
q "select datname || '  encoding=' || pg_encoding_to_char(encoding) || '  collate=' || datcollate || '  ctype=' || datctype from pg_database order by 1"
q "show wal_segment_size" | sed 's/^/wal_segment_size: /'

section "Databases and sizes"
q "select datname || '  ' || pg_size_pretty(pg_database_size(datname)) from pg_database where datallowconn order by pg_database_size(datname) desc"

section "Objects per database (pg_upgrade --link time grows with these, not with GB)"
for db in $(q "select datname from pg_database where datallowconn and datname <> 'template1' order by 1"); do
    echo "$db: $(q "select count(*) from pg_class" "$db") relations, $(q "select count(*) from pg_proc" "$db") functions"
done

section "Extensions per database (each needs a build for the new version)"
for db in $(q "select datname from pg_database where datallowconn and datname <> 'template1' order by 1"); do
    echo "-- $db"
    q "select extname || ' ' || extversion from pg_extension order by 1" "$db"
done

section "Tablespaces outside the data directory"
q "select spcname || '  ' || pg_tablespace_location(oid) from pg_tablespace where pg_tablespace_location(oid) <> ''"
echo "(nothing above = none)"

section "Settings from the config file (to carry over to the new cluster)"
# primary_conninfo carries the replication password: masked everywhere.
mask() { sed -E 's/password=[^ ]*/password=****/g'; }
q "select name || ' = ' || setting || coalesce(' ' || unit, '') || '   (' || sourcefile || ':' || sourceline || ')' from pg_settings where source = 'configuration file' order by name" | mask
echo "-- postgresql.auto.conf (ALTER SYSTEM):"
cat "${DATA_DIR:-$DATA_DIR_DEFAULT}/postgresql.auto.conf" 2>/dev/null | grep -v '^#' | grep -v '^$' | mask

section "pg_hba.conf rules (comments dropped)"
grep -v '^[[:space:]]*#' "${DATA_DIR:-$DATA_DIR_DEFAULT}/pg_hba.conf" 2>/dev/null | grep -v '^[[:space:]]*$'
q "show password_encryption" | sed 's/^/password_encryption: /'

section "Password hash type per login role (the hash itself is not shown)"
q "select rolname || '  ' || case when rolpassword is null then 'no password' when rolpassword like 'md5%' then 'md5' when rolpassword like 'SCRAM-SHA-256%' then 'scram' else 'other' end from pg_authid where rolcanlogin order by 1"

section "Replication"
q "select 'standby ' || client_addr || '  state=' || state || '  sent=' || sent_lsn || '  replay=' || coalesce(replay_lsn::text, '-') from pg_stat_replication"
q "select 'slot ' || slot_name || '  type=' || slot_type || '  active=' || active from pg_replication_slots"
q "select 'receiving from: ' || conninfo from pg_stat_wal_receiver" | mask
echo "(nothing above = no replication on this host)"

section "Who is connected now (by client address and program)"
qt "select coalesce(client_addr::text, 'local socket') as client, usename, datname, coalesce(nullif(application_name, ''), '-') as app, count(*) from pg_stat_activity where backend_type = 'client backend' group by 1, 2, 3, 4 order by 5 desc"
ss -tnp state established '( dport = :5432 or sport = :5432 )' 2>/dev/null | grep -o '"[^"]*",pid=[0-9]*' | sort | uniq -c | sort -rn | head -20

section "Service and its data directory"
systemctl list-unit-files --no-pager 2>/dev/null | grep -i -E 'postgres|pgsql'
systemctl cat postgresql-12 --no-pager 2>/dev/null | grep -E '^\[|PGDATA|ExecStart|Environment|^# /'
ls -d /usr/pgsql-* 2>/dev/null

section "Disk"
df -Ph /data "${DATA_DIR:-$DATA_DIR_DEFAULT}" 2>/dev/null | sort -u
du -sh "${DATA_DIR:-$DATA_DIR_DEFAULT}/pg_wal" 2>/dev/null

section "Which newer PostgreSQL versions this host can install"
yum -q repolist 2>/dev/null | grep -i -E 'pgdg|postgres' || echo "no PGDG repository configured"
for v in 13 14 15 16 17; do
    found="$(yum -q list available "postgresql${v}-server" 2>/dev/null | grep -i "postgresql${v}-server" | awk '{print $2}' | tail -1)"
    installed="$(rpm -q "postgresql${v}-server" 2>/dev/null | grep -v 'not installed')"
    echo "postgresql${v}: available=${found:-no}  installed=${installed:-no}"
done

section "Clients on this host: the ETLs' Python and libpq"
for py in python3.6 python3; do
    command -v "$py" >/dev/null 2>&1 || continue
    printf '%s: ' "$py"
    "$py" -c "import sys, psycopg2; print(sys.version.split()[0], 'psycopg2', psycopg2.__version__, 'libpq', psycopg2.__libpq_version__)" 2>&1 | tail -1
done
rpm -qa 2>/dev/null | grep -i -E '^postgresql[0-9]*-libs|^libpq' | sort

section "Metabase"
ps -eo pid,lstart,args 2>/dev/null | grep -i '[m]etabase' || echo "not running"
ls -la /data/apps/datascience/metabase.jar 2>/dev/null

section "Docker containers that may hold connections"
docker ps --format '{{.Names}}  {{.Image}}  {{.Status}}' 2>/dev/null

section "Cron jobs touching the database, by schedule (to find the quiet window)"
for f in /var/spool/cron/* /etc/cron.d/*; do
    [ -f "$f" ] || continue
    grep -v '^[[:space:]]*#' "$f" | grep -v '^[[:space:]]*$' | grep -v -E '^[A-Z_]+=' | awk -v f="$(basename "$f")" '{print $1, $2, $3, $4, $5, "  [" f "]"}'
done | sort | uniq -c | sort -k3,3n -k2,2n

section "Done"
echo "Nothing was changed. Paste this whole output back."
