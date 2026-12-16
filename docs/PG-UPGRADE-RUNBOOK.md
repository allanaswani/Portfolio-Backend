# PostgreSQL 12 → new major version, both hosts — the runbook

**Every command is labelled `[OLD]` or `[NEW]`. Check the shell prompt before
you paste: `datawarehouseworker-node1` is OLD (128.2.1.25, the primary),
`converter-helper` is NEW (10.51.181.25, the streaming standby).**

Both run PostgreSQL 12.1 with the data directory
`/data/db_data/pgsql/12/data/data` (see `DB-MIGRATION-RUNBOOK.md`). Every
`psql` here is `sudo -u postgres`, run from `/` (peer authentication).

## The shape of it

| Phase | Downtime | What happens |
|---|---|---|
| 0 Survey | none | `deploy/host/pg_upgrade_check.sh` on both hosts |
| 1 Prepare | none | new binaries installed beside 12, new cluster created, `pg_upgrade --check` against the LIVE 12 |
| 2 Window | **yes, all clients** | OLD upgraded in place with `pg_upgrade --link` |
| 3 Verify | none (statistics rebuilding, queries slower) | analyze, smoke tests, clients back |
| 4 Standby | none | NEW rebuilt on the new version with `pg_basebackup` |

**Why the standby is rebuilt rather than upgraded fast.** The PostgreSQL docs
upgrade a standby with `rsync --hard-links` from the primary, and that only
works *after `pg_upgrade` and before the new primary is first started*. Doing
that would leave no untouched copy of version 12 anywhere. Instead the NEW host
is left exactly as it is through the window: it is the way back (phase 2,
rollback). It is rebuilt afterwards with a base backup, which takes hours but
no downtime - the primary keeps serving while it copies.

**Why `--link`.** It hard-links the existing data files into the new cluster
instead of copying 460+ GB. Its run time grows with the number of tables and
functions (the survey counts them), not with the gigabytes. The new data
directory must be on the same filesystem as the old (`/data`), which it is.

---

## Phase 0 — survey (no downtime, do now)

**[OLD]** and then **[NEW]**, from the backend repo directory after `git pull`:

```bash
sh deploy/host/pg_upgrade_check.sh 2>&1 | tee /root/pg_upgrade_check_$(hostname -s).txt
```

It changes nothing. Paste both outputs back. They decide:

- **the target version** — the highest one the "can install" section offers on
  BOTH hosts. Django 5.2 (and the 12 open advisories behind it) needs 14 or later;
- **initdb's settings** — encoding, locale and checksums must match exactly or
  `pg_upgrade` refuses;
- **the extensions** — each must exist for the new version;
- **what is carried over by hand** — the config-file settings (including
  `max_connections = 300` and `wal_log_hints = on`), `pg_hba.conf`, and the
  systemd override that points the service at `/data`;
- **logins** — `pg_upgrade` keeps every stored hash, so md5 roles keep working
  provided `pg_hba.conf` is carried over unchanged and `password_encryption`
  stays `md5` until every client is known to speak SCRAM;
- **the window** — the cron section shows when the ETLs are quiet.

The commands for phases 1-4 below use the version as `$V`. Each shell session
starts with the line that sets it, e.g. `export V=16` — **the number is fixed
only after phase 0.**

## Phase 1 — prepare (no downtime)

**[OLD]** Install the new server beside 12 (PGDG packages install side by side;
nothing running is touched):

```bash
yum install -y postgresql${V}-server postgresql${V}-contrib
```

**[OLD]** Create the empty new cluster on `/data`, matching phase 0's encoding,
locale and checksums. `<ENC>`, `<LOCALE>` and `--data-checksums` (only if 12
has them) are filled from the survey before this is run:

```bash
mkdir -p /data/db_data/pgsql/${V}/data && chown -R postgres:postgres /data/db_data/pgsql/${V}
```
```bash
sudo -u postgres /usr/pgsql-${V}/bin/initdb -D /data/db_data/pgsql/${V}/data/data --encoding=<ENC> --locale=<LOCALE> --auth-local=peer --auth-host=md5
```

**[OLD]** Carry the settings over: copy `pg_hba.conf` as is, and append the
phase 0 config-file settings to the new `postgresql.conf` (written out
explicitly once the survey is in - never a blind copy of the old file, whose
removed parameters would stop the new server starting). Add
`password_encryption = md5`.

**[OLD]** Point the new service at `/data` the way 12's is (the survey shows
how 12 does it):

```bash
mkdir -p /etc/systemd/system/postgresql-${V}.service.d && printf '[Service]\nEnvironment=PGDATA=/data/db_data/pgsql/%s/data/data\n' "$V" > /etc/systemd/system/postgresql-${V}.service.d/override.conf && systemctl daemon-reload
```

**[OLD]** The dry run, against the LIVE version 12. Allowed with the old server
running; it changes nothing:

```bash
cd /tmp && sudo -u postgres /usr/pgsql-${V}/bin/pg_upgrade --check -b /usr/pgsql-12/bin -B /usr/pgsql-${V}/bin -d /data/db_data/pgsql/12/data/data -D /data/db_data/pgsql/${V}/data/data --link
```

It must end `*Clusters are compatible*`. Anything else is fixed in phase 1, not
in the window.

## Phase 2 — the window

Announce it to users first (the app, Metabase and every report are down for
its length). Pick the time from phase 0's cron section. Run under `screen`.

### Stop every client

**[NEW]** the app tier there connects to OLD's database:
```bash
docker stop hf-backend
```
**[OLD]** the app, the ETL cron jobs (crond pauses every job, disk_guard
included), Metabase:
```bash
docker stop hf-backend; systemctl stop crond; pkill -f 'metabase.jar'
```
**[OLD]** confirm nobody is left (expect 0):
```bash
sudo -u postgres psql -X -At -c "select count(*) from pg_stat_activity where backend_type = 'client backend' and pid <> pg_backend_pid()"
```
Anything left is named by the survey's "who is connected" query; stop it at
its source.

### Make the standby identical, then upgrade

**[OLD]** stop 12 cleanly:
```bash
systemctl stop postgresql-12
```
**[NEW]** let it replay the final WAL, then stop it and **leave it stopped and
untouched** until phase 4:
```bash
sleep 30; systemctl stop postgresql-12
```
**[OLD]** and **[NEW]** both lines must show the same location, which proves
NEW holds every last write as version 12:
```bash
sudo -u postgres /usr/pgsql-12/bin/pg_controldata /data/db_data/pgsql/12/data/data | grep -E 'Latest checkpoint location'
```

**[OLD]** the upgrade:
```bash
cd /tmp && sudo -u postgres /usr/pgsql-${V}/bin/pg_upgrade -b /usr/pgsql-12/bin -B /usr/pgsql-${V}/bin -d /data/db_data/pgsql/12/data/data -D /data/db_data/pgsql/${V}/data/data --link
```

**[OLD]** start the new server, and keep 12 from ever starting on its old
directory again (its files are now shared with the new cluster):
```bash
systemctl disable postgresql-12; systemctl enable --now postgresql-${V}
```

### Rollback

- **`pg_upgrade` failed, or the new server was never started:** the old
  cluster is intact. If `pg_upgrade` completed, rename
  `/data/db_data/pgsql/12/data/data/global/pg_control.old` back to `pg_control`,
  then `systemctl start postgresql-12` and restart the clients.
- **The new server was started and is wrong:** 12 on OLD can no longer be used.
  Promote NEW (`sudo -u postgres /usr/pgsql-12/bin/pg_ctl promote -D /data/db_data/pgsql/12/data/data`)
  and point the clients at 10.51.181.25. It holds every write up to the
  window, proved by the checkpoint check above. Writes made to the new server
  after it started are lost.

## Phase 3 — verify and reopen

**[OLD]** statistics (the database is usable while it runs; the first stage is
fast, later stages refine):
```bash
sudo -u postgres /usr/pgsql-${V}/bin/vacuumdb --all --analyze-in-stages
```
**[OLD]** version and a real read:
```bash
sudo -u postgres psql -X -At -d datawarehouse -c "select version(), (select count(*) from pg_stat_user_tables)"
```
**[OLD]** clients back - cron, the app, Metabase:
```bash
systemctl start crond; docker start hf-backend; cd /data/apps/datascience && sh start_metabase.sh
```
**[NEW]**
```bash
docker start hf-backend
```
Then: log in to the portal, open a scorecard, open Metabase
(`curl -s -m 10 http://localhost:3000/api/health` on OLD), and watch the next
ETL run's log.

## Phase 4 — rebuild the standby (no downtime)

`pg_upgrade` does not carry replication slots, so the slot is created again on
the new server. Then NEW is rebuilt the same way it was first built
(`DB-MIGRATION-RUNBOOK.md`, "Take the base backup"), on the new version.
**Watch the slot daily while the copy runs** - an unconsumed slot filled OLD's
disk at ~15 GB a day in September.

**[OLD]**
```bash
sudo -u postgres psql -X -c "select pg_create_physical_replication_slot('converter_helper')"
```
**[NEW]** install the same version, then move 12's directory aside (it stops
being the fallback the moment this starts - only after phase 3 has passed):
```bash
yum install -y postgresql${V}-server postgresql${V}-contrib; systemctl disable postgresql-12
```
```bash
mv /data/db_data/pgsql/12/data/data /data/db_data/pgsql/12/data/data.v12-fallback && mkdir -p /data/db_data/pgsql/${V}/data && chown -R postgres:postgres /data/db_data/pgsql/${V}
```
**[NEW]** under `screen`; hours:
```bash
sudo -u postgres /usr/pgsql-${V}/bin/pg_basebackup -h 128.2.1.25 -U postgres -D /data/db_data/pgsql/${V}/data/data -S converter_helper -X stream -c fast -P -R
```
**[NEW]** the same one-line systemd override as OLD (phase 1), then:
```bash
systemctl enable --now postgresql-${V}
```
**Space on NEW.** In October NEW had 108 GB free on `/data` and the cluster is
463 GB, so version 12's copy and the new one cannot both sit there. Check
`df -Ph /data` on NEW; unless it shows room for a second full cluster, delete
`data.v12-fallback` before the `pg_basebackup` (by then phase 3 has passed and
the new primary is the record).
