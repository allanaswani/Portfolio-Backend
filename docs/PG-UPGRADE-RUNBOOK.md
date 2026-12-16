# PostgreSQL 12 → 15, both hosts, staying on RHEL 7 — the runbook

**Every command is labelled `[OLD]` or `[NEW]`. Check the shell prompt before
you paste: `datawarehouseworker-node1` is OLD (128.2.1.25, the primary),
`converter-helper` is NEW (10.51.181.25, the streaming standby).**

Both run PostgreSQL 12.1 on RHEL 7.7 with the data directory
`/data/db_data/pgsql/12/data/data`. Commands that use `deploy/host/...` are run
from the backend repo directory after `git pull`.

## Why 15, decided 16 Dec 2026

- PGDG stopped adding RHEL 7 packages in Aug 2023
  (yum.postgresql.org/news/rhel7-postgresql-rpms-end-of-life/). For RHEL 7
  x86_64 it still publishes 14 and 15; 16 and later have no RHEL 7 x86_64
  build. 15 is the highest version these hosts can run.
- A RHEL 8/9 move is not possible today: OLD is not registered with Red Hat
  (`subscription-manager status`: Unknown; no subscription repos), so it has
  no Red Hat repos and no Leapp. It would also change glibc's sort order,
  forcing a rebuild of every text index (PostgreSQL wiki, "Locale data
  changes"). Staying on RHEL 7 keeps the OS, glibc and the sort order as they
  are, so `pg_upgrade --link` needs no reindex.

## What phase 0 established (pg_upgrade_check.sh, 16 Dec 2026)

| | OLD | NEW |
|---|---|---|
| encoding / locale, every database | UTF8 / en_US.UTF-8 | same |
| data checksums | off | off |
| extensions | plpgsql only | same |
| tablespaces outside the data directory | none | none |
| largest database | datawarehouse 482 GB | same (standby) |
| relations (all databases) | ~6,150 | same |
| `/data` free | 195 GB | **84 GB** |
| login hashes | all md5 | same |
| ETL client | Python 3.6.8, psycopg2 2.8.4, libpq 11 | same |
| PGDATA set by | `Environment=` in the vendor unit file | same |

Settings carried over are in `deploy/host/pg15/old-host.conf` (OLD's values)
and `deploy/host/pg15/new-host.conf` (where NEW's differ). `pg_hba.conf` is
copied file for file on each host; nothing about who may log in changes.

Quiet cron window on OLD: 20:30–23:30 **by OLD's own clock** (only the
every-few-minutes jobs run; crond is stopped for the window anyway). OLD's OS
clock is UTC+05:45 (the survey's `date` printed `+0545`; initdb picked
Asia/Kathmandu), and cron runs on it - so that is 17:45–20:45 Nairobi time.
Confirm with `timedatectl` on OLD before announcing a time.

## The shape of it

| Phase | Downtime | What happens |
|---|---|---|
| 1 Prepare | none | 15 installed beside 12, new cluster created, `pg_upgrade --check` against the LIVE 12 |
| 2 Window | **yes, all clients** | OLD upgraded in place with `pg_upgrade --link` |
| 3 Verify | none (statistics rebuilding, queries slower) | analyze, smoke tests, clients back |
| 4 Standby | none | NEW rebuilt on 15 with `pg_basebackup` |

**Why the standby is rebuilt rather than upgraded fast.** The PostgreSQL docs
upgrade a standby with `rsync --hard-links`, which only works *after
`pg_upgrade` and before the new primary is first started*. That would leave no
untouched copy of 12 anywhere. Instead NEW is left exactly as it is through the
window: it is the way back (phase 2, rollback). It is rebuilt afterwards with a
base backup - hours, but no downtime.

**NEW's role (16 Dec 2026).** NEW's app tier is the QA test environment, not
used by staff; only its streaming copy of the database matters. Streaming is
physical replication, which needs the same major version on both ends, so
NEW's 12 cannot follow OLD's 15: replication stops at phase 2's "stop 12" and
resumes when phase 4 finishes. Phase 4 can start the same night, as soon as
phase 3 has passed, to keep that gap short - at the cost of losing NEW's
untouched 12 as the way back for anything found the next day.

**Why `--link`.** It hard-links the existing data files instead of copying
480+ GB. Its run time grows with the number of tables and functions, not with
the gigabytes. The new directory is on the same filesystem (`/data`).

---

## Phase 1 — prepare OLD (no downtime, any day before the window)

**[OLD]** Add the PostgreSQL 15 repo (the host's old pgdg repos point at paths
that now return 404/410):
```bash
cp deploy/host/pg15/hf-pgdg15.repo /etc/yum.repos.d/hf-pgdg15.repo
```

**[OLD]** Dry run of the install - answers "no" at the end, installs nothing.
The host has no Red Hat repos, so every library 15 needs must already be on
it. **Paste the output back before going further.** It must end at the
"Is this ok" prompt with no line starting `Requires:` / `Error:`:
```bash
yum --assumeno install postgresql15-server postgresql15-contrib
```

**[OLD]** The install (beside 12; nothing running is touched). yum asks to
import the PGDG key the first time; `-y` accepts it, and yum still refuses
any package the key does not sign:
```bash
yum install -y postgresql15-server postgresql15-contrib
```

**[OLD]** The empty new cluster, matching 12 (UTF8, en_US.UTF-8, no checksums):
```bash
mkdir -p /data/db_data/pgsql/15/data && chown -R postgres:postgres /data/db_data/pgsql/15
```
```bash
(cd / && sudo -u postgres /usr/pgsql-15/bin/initdb -D /data/db_data/pgsql/15/data/data --encoding=UTF8 --locale=en_US.UTF-8 --auth-local=peer --auth-host=md5)
```

**[OLD]** Settings and logins carried over - 12's `pg_hba.conf` copied as is,
OLD's settings appended (back in the backend repo directory):
```bash
cp /data/db_data/pgsql/12/data/data/pg_hba.conf /data/db_data/pgsql/15/data/data/pg_hba.conf && chown postgres:postgres /data/db_data/pgsql/15/data/data/pg_hba.conf
```
```bash
cat deploy/host/pg15/old-host.conf >> /data/db_data/pgsql/15/data/data/postgresql.conf
```
Prove it took (reads the config, does not start a server). Expect `300`,
`Africa/Nairobi`, `md5`, `16384` (`-C` prints shared_buffers in 8kB pages:
128MB) - initdb's own defaults are 100, Asia/Kathmandu (OLD's OS clock),
scram-sha-256. Passed on OLD 16 Dec 2026:
```bash
for p in max_connections timezone password_encryption shared_buffers; do sudo -u postgres /usr/pgsql-15/bin/postgres -D /data/db_data/pgsql/15/data/data -C $p; done
```

**[OLD]** Point the 15 service at `/data` (a drop-in, so package updates keep it):
```bash
mkdir -p /etc/systemd/system/postgresql-15.service.d && printf '[Service]\nEnvironment=PGDATA=/data/db_data/pgsql/15/data/data/\n' > /etc/systemd/system/postgresql-15.service.d/override.conf && systemctl daemon-reload
```

**[OLD]** The compatibility check against the LIVE 12. Allowed with 12
running; changes nothing:
```bash
(cd /tmp && sudo -u postgres /usr/pgsql-15/bin/pg_upgrade --check -b /usr/pgsql-12/bin -B /usr/pgsql-15/bin -d /data/db_data/pgsql/12/data/data -D /data/db_data/pgsql/15/data/data --link)
```
It must end `*Clusters are compatible*`. Anything else is fixed in phase 1,
not in the window. **Paste it back.**

## Phase 2 — the window

Announce it first: the portal (both URLs), Customer 360, Metabase and every
report are down for its length. Run under `screen`.

### Stop every client

**[NEW]** the QA app there uses OLD's database (stopped so the zero-clients
check below is clean; no staff use it):
```bash
docker stop hf-backend
```
**[OLD]** the app, every cron job (disk_guard included), Metabase:
```bash
docker stop hf-backend; systemctl stop crond; pkill -f 'metabase.jar'
```
**[OLD]** confirm nobody is left (expect 0):
```bash
sudo -u postgres psql -X -At -c "select count(*) from pg_stat_activity where backend_type = 'client backend' and pid <> pg_backend_pid()"
```
Anything left: `sudo -u postgres psql -X -c "select client_addr, usename, datname, application_name from pg_stat_activity where backend_type = 'client backend'"`,
and stop it at its source.

### Make the standby identical, then upgrade

**[OLD]** stop 12 cleanly:
```bash
systemctl stop postgresql-12
```
**[NEW]** let it replay the last WAL, then stop it and **leave it stopped and
untouched** until phase 4:
```bash
sleep 30; systemctl stop postgresql-12
```
**[OLD]** and **[NEW]** - both must print the same location, which proves NEW
holds every last write:
```bash
sudo -u postgres /usr/pgsql-12/bin/pg_controldata /data/db_data/pgsql/12/data/data | grep -E 'Latest checkpoint location'
```

**[OLD]** the upgrade:
```bash
(cd /tmp && sudo -u postgres /usr/pgsql-15/bin/pg_upgrade -b /usr/pgsql-12/bin -B /usr/pgsql-15/bin -d /data/db_data/pgsql/12/data/data -D /data/db_data/pgsql/15/data/data --link)
```

**[OLD]** start 15, and keep 12 from ever starting on its old directory again
(its files are now shared with 15):
```bash
systemctl disable postgresql-12; systemctl enable --now postgresql-15
```

`pg_upgrade` leaves `/tmp/delete_old_cluster.sh`. **Do not run it** until
phase 4 has finished.

### Rollback

- **`pg_upgrade` failed, or 15 was never started:** 12 is intact. If
  `pg_upgrade` got as far as linking, rename
  `/data/db_data/pgsql/12/data/data/global/pg_control.old` back to
  `pg_control`. Then `systemctl enable --now postgresql-12` and restart the
  clients (phase 3's client lines).
- **15 was started and is wrong:** 12 on OLD can no longer be used. Promote NEW
  (`sudo -u postgres /usr/pgsql-12/bin/pg_ctl promote -D /data/db_data/pgsql/12/data/data`
  after `systemctl start postgresql-12` on NEW) and point the clients at
  10.51.181.25. It holds every write up to the window (the checkpoint check
  above). Writes made to 15 after it started are lost.

## Phase 3 — verify and reopen

**[OLD]** statistics (the database is usable while it runs):
```bash
sudo -u postgres /usr/pgsql-15/bin/vacuumdb --all --analyze-in-stages
```
**[OLD]** version, a real read, and the carried settings:
```bash
sudo -u postgres psql -X -At -d datawarehouse -c "select version(), (select count(*) from pg_stat_user_tables), current_setting('max_connections'), current_setting('password_encryption'), current_setting('idle_in_transaction_session_timeout')"
```
Expect `PostgreSQL 15.x`, `300`, `md5`, `2min`.

**[OLD]** clients back - cron, the app, Metabase:
```bash
systemctl start crond; docker start hf-backend; cd /data/apps/datascience && sh start_metabase.sh
```
**[NEW]**
```bash
docker start hf-backend
```
Then: log in to the portal on both URLs, open a scorecard and the CEO page,
`curl -s -m 10 http://localhost:3000/api/health` on OLD (Metabase), and watch
the next ETL run's log.

## Phase 4 — rebuild the standby on 15 (no downtime)

Until this finishes **there is no standby and no streaming**. Start it as soon
as phase 3 has passed - the same night if the streaming gap matters more than
keeping 12 on NEW as the way back. `pg_upgrade` does not carry replication slots, so the slot is made
again.

**[OLD]**
```bash
sudo -u postgres psql -X -c "select pg_create_physical_replication_slot('converter_helper')"
```
**[NEW]** in the backend repo directory, after `git pull`: the repo, the
install (same dry-run rule as phase 1 - `yum --assumeno install postgresql15-server postgresql15-contrib` first), and keep NEW's own `pg_hba.conf`
(it has the `DWH` 10.21.18.x lines OLD's has not):
```bash
cp deploy/host/pg15/hf-pgdg15.repo /etc/yum.repos.d/hf-pgdg15.repo && yum install -y postgresql15-server postgresql15-contrib && systemctl disable postgresql-12
```
```bash
cp /data/db_data/pgsql/12/data/data/pg_hba.conf /root/pg_hba.converter-helper.v12
```

**Space on NEW: 84 GB free, the cluster is 482 GB** - 12's copy and 15's
cannot both sit on `/data`. 12's copy is deleted, so this is the point of no
return for the fallback; phase 3 must have passed:
```bash
rm -rf /data/db_data/pgsql/12/data/data && mkdir -p /data/db_data/pgsql/15/data && chown -R postgres:postgres /data/db_data/pgsql/15
```
**[NEW]** under `screen`; hours. As `datawarehouse`, the role OLD's
`pg_hba.conf` allows to replicate from 10.51.181.25 (it asks for that role's
password):
```bash
(cd / && sudo -u postgres /usr/pgsql-15/bin/pg_basebackup -h 128.2.1.25 -U datawarehouse -D /data/db_data/pgsql/15/data/data -S converter_helper -X stream -c fast -P -R)
```
**[NEW]** NEW's own logins and tuning back (the copy brought OLD's):
```bash
cp /root/pg_hba.converter-helper.v12 /data/db_data/pgsql/15/data/data/pg_hba.conf && chown postgres:postgres /data/db_data/pgsql/15/data/data/pg_hba.conf && cat deploy/host/pg15/new-host.conf >> /data/db_data/pgsql/15/data/data/postgresql.conf
```
**[NEW]** the service, as on OLD:
```bash
mkdir -p /etc/systemd/system/postgresql-15.service.d && printf '[Service]\nEnvironment=PGDATA=/data/db_data/pgsql/15/data/data/\n' > /etc/systemd/system/postgresql-15.service.d/override.conf && systemctl daemon-reload && systemctl enable --now postgresql-15
```
**[OLD]** streaming again (`streaming`, sent = replay within seconds):
```bash
sudo -u postgres psql -X -c "select client_addr, state, sent_lsn, replay_lsn from pg_stat_replication"
```
**[OLD]** only now, the old 12 files:
```bash
sh /tmp/delete_old_cluster.sh
```

**Watch the slot daily while the copy runs** - an unconsumed slot filled
OLD's disk at ~15 GB a day in September.
