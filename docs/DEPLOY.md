# Deployment Guide — hf_group_backend


_Last updated: 2026-07-13._

This is the **single, authoritative** guide for deploying the new backend to production.
Read the two boxes below, then run **Part 2 (The Runbook)** top to bottom.

## What this deployment is

- **Full replace.** The old backend is **retired**; **all** users move to the new backend.
- **Same database.** The new backend runs against the **same production database** the old
  system already uses — so no user or business data is copied or lost (see Part 1).
- **Same port (9000).** The new backend starts on the **exact port the old one used**, so
  there is **no new firewall port and nothing to request from Security**.
- **Stack.** **Django 4.2.20 LTS** on **Python 3.12**. We are *not* on Django 6: prod
  PostgreSQL is **12.1**, and Django 6 requires PostgreSQL ≥ 14, so the app is pinned to the
  4.2 LTS line (supported into 2028) which fully supports PG 12. `requirements.txt` and the
  `Dockerfile` (`FROM python:3.12-slim`) are the source of truth for these versions.
- **Containerized.** The prod host is **RHEL with system Python 3.6**, which cannot run this
  app and cannot be upgraded. We run the app in a **container** (Python 3.12 inside); the
  host's Python is irrelevant. **Commands use `docker`.** Podman was tried first (it ships with
  RHEL) but did not work on this older RHEL server, so **Docker is the container runtime for
  this deployment** — every command below is `docker`.
- **No Redis, no Celery.** The cache uses Django's **DatabaseCache** (a table in the app DB,
  created automatically by the `slideshow.0002` migration), so there is no separate cache
  service to run. The two former Celery jobs run from **host cron** (see Step 8):
  `manage.py precompute_slides` (every 5 min) and `manage.py run_insights_pipeline` (every 6 h).
  DRF throttling still works — it just counts in the DB table, shared across all gunicorn workers.

> ### ⛔ The two rules you must not break
> 1. **Never run a plain `python manage.py migrate` against prod.** 46 of the new tables
>    already exist in the prod DB; a plain migrate dies on *"relation already exists"*. Use
>    the **adoption** procedure in Step 6. **Rehearse it on a clone first (Step 5).**
> 2. **Secrets live only on the server**, in `/etc/hf/prod.env` (Step 3). Never commit them,
>    never put them in the image, and **never reuse the old backend's `SECRET_KEY`** (it's
>    exposed in the old code and is the JWT signing key — reusing it lets anyone forge logins).

> ### ✍️ Fill in these two server-specific values before you start
> Everything below uses these placeholders — confirm the real values on the server once:
>
> | Placeholder | What it is | How to find it |
> |---|---|---|
> | `<PROD_DB>` | The existing prod database that holds the old system's tables (auth, business data). The old backend named it **`datawarehouse`** — confirm. | `sudo -u postgres psql -c "\l"` — pick the DB that contains `auth_user`. |
> | `<old-backend>.service` | The systemd unit currently running the old backend on :9000. | `systemctl list-units \| grep -Ei 'gunicorn\|django\|portfolio'` |

---

## Part 1 — Why no users or data are lost (read once, for confidence)

The new backend points `default` at **`<PROD_DB>`** — the *same* physical database the old
backend uses. Therefore:

- **Every existing row stays put.** `auth_user`, `auth_group`, and all business tables are the
  *same* tables. The migrations only ever **CREATE new tables** — there is not a single
  drop/rename/delete-column op in the entire migration set (verified).
- **Users keep their passwords.** Django stores PBKDF2 hashes; the new backend reads the same
  `auth_user` rows, so existing logins just work. The only visible effect of the fresh
  `SECRET_KEY` is that everyone logs in **once** after cutover (old JWTs stop validating).
- **Nothing to "copy".** Because it's the same DB, users are already present — the
  `migrate_legacy_auth` command (for a *different*-DB scenario) is **not** used here.
- **The scorecard table is safe.** The legacy `employee_monthly_performance` table is left
  untouched; the redesigned model uses a new `employee_monthly_performance_v2` table
  (see Appendix B), so historical rows are preserved.

---

## Part 2 — The Runbook (do these in order)

### Step 1 — Prerequisites on the server
- `docker` installed and the daemon running (`docker --version`, `docker info`). Podman was
  tried on this old RHEL box and did not work, so this deployment uses **Docker**.
- **No Redis needed.** The cache is DatabaseCache (app DB); the `slideshow.0002` migration
  creates the table during Step 6, so there is nothing extra to start.
- Network access from the host to the prod **PostgreSQL**.
- The app code on the host and the `<PROD_DB>` / `<old-backend>.service` values confirmed above.

### Step 2 — Get the code and build the image
```bash
git clone <repo-url> hf_group_backend && cd hf_group_backend   # or scp the folder over
docker build -t hf-backend:latest .
```
The image ships **all 18 apps** (incl. `mortgages`, `client_briefs`, `agent`, `analytics`,
`insights`, `slideshow`) with every model + migration, runs `collectstatic` at build (WhiteNoise
serves admin/DRF/Swagger CSS), and contains **no secrets**.

> **Airgapped host?** Build on a machine with internet, then move the image:
> ```bash
> docker save -o hf-backend.tar hf-backend:latest   # on the build machine
> docker load -i hf-backend.tar                      # on the server
> ```

### Step 3 — Create the prod env file `/etc/hf/prod.env`
```bash
sudo mkdir -p /etc/hf
sudo cp .env.example /etc/hf/prod.env

# Generate a FRESH SECRET_KEY (on the server, so it never transits chat/git/logs):
docker run --rm hf-backend:latest \
  python -c "from django.core.management.utils import get_random_secret_key as g; print(g())"

sudo nano /etc/hf/prod.env     # edit the values per the table below
sudo chmod 600 /etc/hf/prod.env
```
Set these values (everything else can keep template defaults):

| Key | Prod value |
|---|---|
| `SECRET_KEY` | the fresh value you just generated — **never** the old backend key |
| `DEBUG` | `False` |
| `ALLOWED_HOSTS` | the real host/domain (e.g. `ceo.hfgroup.co.ke`), not `*` |
| `DB_ENGINE` / `DB_HOST` / `DB_PORT` | `django.db.backends.postgresql` / `127.0.0.1` / `5432` |
| `DB_NAME` / `DB_USER` / `DB_PASSWORD` | **`<PROD_DB>`** and its prod credentials — this is the existing prod DB |
| `DW_HOST` / `DW_PORT` | `127.0.0.1` / `5432` |
| `DW_NAME` / `DW_USER` / `DW_PASSWORD` | **`<PROD_DB>`** and its credentials — **same physical DB** (the read-only warehouse tables live there too) |
| `EMAIL_*` | real Office365 SMTP creds — **OTP login depends on this** (Appendix C) |
| `ANTHROPIC_API_KEY` | real key if the AI agent is used, else blank |

> `--network=host` (Step 8) makes the container share the host network, so `127.0.0.1`
> reaches the host's Postgres. **Both** `DB_*` and `DW_*` point at `<PROD_DB>` — the
> router sends managed-table traffic and read-only warehouse traffic to the same database.

> ⚠️ **`DEBUG` must be `False` in prod.** With `DEBUG=True`, any unhandled error renders
> Django's technical-500 page, which dumps the **entire settings object** (DB names, hosts,
> partial secrets) to the browser. `config.settings.production` forces `False`; just make sure
> you launch with `DJANGO_SETTINGS_MODULE=config.settings.production` and don't override `DEBUG`
> in the env file.

### Step 4 — Back up the prod database (mandatory rollback point)
```bash
pg_dump -Fc -h 127.0.0.1 -U <db_user> <PROD_DB> -f hf_prod_$(date +%F_%H%M).dump

# Verify the backup actually restores before going further:
createdb -U <db_user> hf_restore_test
pg_restore -U <db_user> -d hf_restore_test hf_prod_YYYY-MM-DD_HHMM.dump
dropdb -U <db_user> hf_restore_test
```
**Do not proceed until a restore has actually succeeded.**

### Step 5 — Rehearse the migration on a clone (NOT on prod)
This is what catches surprises safely. Restore the backup into a scratch DB and run Step 6
against **it** first:
```bash
createdb -U <db_user> hf_stage
pg_restore -U <db_user> -d hf_stage hf_prod_YYYY-MM-DD_HHMM.dump
```
Temporarily point a copy of the env file at the clone (`DB_NAME=hf_stage`, `DW_NAME=hf_stage`)
and run Step 6 with `--env-file /etc/hf/stage.env`. **Write down exactly which statements you
run** so real prod matches the clone. Only when the clone is clean do you touch prod.

### Step 6 — Adopt existing tables, create only the new ones
Every command runs inside the container. Substitute the clone env file in Step 5.
```bash
# helper: run any manage.py command in the container
alias hf='docker run --rm --network=host --env-file /etc/hf/prod.env hf-backend:latest python manage.py'

hf showmigrations                     # inspect current state
hf migrate --fake-initial             # see below
```
`--fake-initial` does two things automatically:
- **All-new apps** (`mortgages`, `client_briefs`, `agent`, `analytics`, `insights`, `slideshow`):
  none of their tables exist yet → it **creates** them normally.
- **All-existing apps** (their `0001` tables are all already in prod): it marks them applied
  **without** running any DDL — i.e. it *adopts* them.

**Mixed apps error** with *"relation already exists"* — their `0001` creates *both* tables that
already exist *and* brand-new ones, so Django can't auto-fake it. **Two known cases** (adoption
stalled on both during rehearsal — expect and handle each):
- `staff_management` — existing `employee_monthly_performance` + new `scorecard_*` and `_v2`.
- `exco` — existing `exco_owners` / `exco_strategic_*` + new `exco_initiatives`.

Fix each such app like this (example uses `staff_management`; apply the same three steps to
`exco`, substituting its own new-table list — for `exco` that's just `exco_initiatives`):
```bash
# 1. Adopt the app's initial into migration state WITHOUT running DDL:
hf migrate staff_management 0001 --fake

# 2. Create ONLY the genuinely-new tables from that app. Dump its SQL and apply
#    just the CREATE statements for tables that don't exist yet:
hf sqlmigrate staff_management 0001 > /tmp/sm.sql
#    From /tmp/sm.sql copy the CREATE TABLE/INDEX blocks for ONLY these five:
#      scorecard_roles, scorecard_kpis, scorecard_role_kpi_mappings,
#      scorecard_performance_actuals, employee_monthly_performance_v2
#    into /tmp/new_tables.sql  (do NOT include employee_monthly_performance — it exists)
psql -h 127.0.0.1 -U <db_user> -d <PROD_DB> -f /tmp/new_tables.sql

# 3. Fake the app's remaining migrations (they only touch already-adopted tables,
#    incl. 0006 which "renames" to _v2 — you already created _v2 directly):
hf migrate staff_management --fake
```
Repeat that pattern for **any** other app the clone flags with *"relation already exists"*.
Idempotent data seeds (`mortgages.0002_seed_mortgage_groups`, role seeds) use `get_or_create` and
are safe to run/re-run.

Finish and confirm:
```bash
hf showmigrations        # every migration must show [X]
```
Then spot-check in psql that existing tables' **row counts are unchanged**, the legacy
`employee_monthly_performance` is intact, and `employee_monthly_performance_v2` exists and is empty.

### Step 7 — Re-seed scorecard config
The new `scorecard_*` tables are empty. Load roles / KPIs / mappings, then run the scorecard
recompute so `employee_monthly_performance_v2` fills in. (Use the scorecard config screens in the
frontend, or the seed endpoints under `staff_management/`.)

### Step 8 — Cut over: stop the old backend, start the app on :9000
```bash
# Point the frontend at this backend first (Appendix D), then flip:
sudo systemctl stop <old-backend>.service
sudo systemctl disable <old-backend>.service
```

Bring up the app with **Docker** (podman was tried on this old RHEL box and did not
work — Docker is the runtime for this deployment):
```bash
# The app on :9000, secrets injected at runtime (never baked into the image).
# PORT defaults to 9000 in the image (Dockerfile `ENV PORT=9000`), so no -e PORT
# is needed; pass `-e PORT=<n>` only to bind a different port.
docker run -d --name hf-backend --restart unless-stopped \
  --network=host \
  --env-file /etc/hf/prod.env \
  -v /data/apps/datascience/etl_requests:/app/etl_requests \
  hf-backend:latest

docker logs -f hf-backend      # watch it boot
```
> **The `-v … etl_requests` mount powers the ETL report buttons** (Trade Finance /
> Insurance / Drawdowns / Weighted Sales / HFDI "send" buttons). The report scripts
> are **owned by the data team and run on the host** (`/data/apps/datascience/etls/`
> with host `python3.6`) — they are deliberately **not** in this repo or image. The
> button just writes a request file into this shared queue directory; a host-side
> cron watcher runs the real report and it emails its own output. See **"ETL report
> triggers (host-run)"** below.
> **Code/config changes need a rebuild** — the image is a frozen snapshot. To pick up new
> commits: `docker stop hf-backend && docker rm hf-backend`, `docker build -t hf-backend:latest .`,
> then re-run the `docker run … hf-backend` command above.

**ETL report triggers (host-run).** The trigger buttons queue a request; the host
runs the report. One-time host setup:
```bash
# 1. Shared queue + logs dirs (the queue is bind-mounted into the container above)
mkdir -p /data/apps/datascience/etl_requests /data/apps/datascience/logs

# 2. Install the watcher AND the failure notifier, side by side (both shipped in
#    this repo under deploy/host/)
install -m 0755 deploy/host/etl_request_watcher.sh \
  /data/apps/datascience/etl_request_watcher.sh
install -m 0644 deploy/host/etl_failure_notify.py \
  /data/apps/datascience/etl_failure_notify.py

# 3. Run it every minute from host cron (flock prevents overlap). Failure alerts
#    go to the baked-in default list in etl_failure_notify.py; override with
#    ETL_ALERT_RECIPIENTS="a@x,b@y" on the cron line if that ever changes. This
#    replaces any existing watcher line without opening an editor:
( crontab -l 2>/dev/null | grep -v 'etl_request_watcher.sh'; \
  echo '* * * * * /data/apps/datascience/etl_request_watcher.sh >> /data/apps/datascience/logs/etl_request_watcher.log 2>&1' \
) | crontab -
```
The watcher runs the data team's `initiate_automation_report.sh <script_name>` with
host `python3.6`, exactly as the old backend did. Nothing about the reports (code,
DB drivers, SMTP creds, `.sql`/config files) lives in this backend. Requests are
marked `.done` / `.failed` in the queue dir; watcher activity is in
`etl_request_watcher.log`.

**Failure alerts.** On SUCCESS each report emails its own output. On FAILURE (the
report crashes, or the host `<script>.py` is missing) the watcher captures the
report's stdout+stderr to `logs/<request>.log` and `etl_failure_notify.py` emails
that traceback to `ETL_ALERT_RECIPIENTS` — so a "Send Report" / trigger that does
nothing is no longer silent. The notifier reuses the reports' own SMTP settings
from `app_settings` (`import app_settings as app`), so there is **no separate mail
config** and no secrets in this repo. Tunables (env): `ETL_ALERT_RECIPIENTS`
(comma-separated To:), `ETL_ALERT_MAX_LOG_BYTES` (traceback tail size, default
8000), `ETL_NOTIFY` (notifier path, defaults next to the watcher),
`ETL_NOTIFY_PYTHON` (default `python3.6`, the host's report interpreter).

**Scheduled jobs — host cron.** Add these so the slides and insights stay fresh (they were the
former Celery beat jobs; DatabaseCache and cron replace Redis/Celery entirely):
```cron
*/5 * * * *  docker exec hf-backend python manage.py precompute_slides
0  */6 * * *  docker exec hf-backend python manage.py run_insights_pipeline
0  7  7 * *  docker exec hf-backend python manage.py run_scorecard
0  7  * * *  docker exec hf-backend python manage.py run_scorecard --current
*/30 * * * *  docker exec hf-backend python manage.py load_sap_costs --if-newer
30 2  * * *  docker exec hf-backend python manage.py load_activity_from_transactions --only-last-transaction
```
**The activity line is not optional.** The branch Customer Activity tables
read `customer_last_transaction`, a per-customer last-transaction mirror.
Until it is built those tables say so and show nothing. They used to compute
it live from `transaction_diary` on every page view, which took 25 seconds
and was cancelled by the database - the same mistake
`sc_customer_monthly_activity` already warns about in its own docstring.
Run it once by hand after deploying, then nightly.
**The cost line is new, and it is a belt to the deck's own braces.** The CEO
deck reported operating costs frozen at `SAP extract of 2026-10-08` for
eighteen days, because `load_sap_costs` was documented as "the job that should
run on a schedule" and never actually put on one. The summary endpoint now
checks the lake itself on every read, so the figures no longer depend on this
line - but this line means they are current the moment a new extract lands,
rather than the moment somebody next opens the deck.

`--if-newer` asks the lake for one scalar and pulls only when it is ahead of
what is mirrored, so running it every half hour costs almost nothing. It shares
its code path with the deck's own read, so the two cannot disagree about what
the newest extract is. Needs `TRINO_HOST`, `TRINO_PORT`, `TRINO_USER` and
`TRINO_PASSWORD` in the environment file - and remember `docker --env-file`
does **not** strip quotes.
**The two scorecard lines are new.** Before them nothing generated a scorecard at
all: the engine was reachable only by POSTing to
`staff_management/employee-monthly-performance/run-scorecard/`, no scheduled job
ever sent that POST, and the table simply stopped at whichever month somebody
last triggered it by hand — which is how it ended up months stale with the
scorecard page blank.

They are two lines because they answer two different questions. The monthly one
grades **the month that has closed**, which is the figure anyone is judged on.

> **The 7th is not arbitrary — do not move it earlier.** Two host ETLs feed the
> scorecard and land first:
> ```
> 0 11 5 * *  scorecard_finance_monthly_revenue.py
> 0 11 6 * *  routine_registration_data.py
> ```
> They run on the 5th and the 6th at 11:00. A scorecard generated before them is
> computed against last month's revenue and registration figures, and because
> the run is idempotent it overwrites the correct rows with the stale ones. The
> 7th is the first safe morning. The daily one refreshes **the month in progress** so the
page is not empty for thirty days at a time — but those rows compare a partial
month's actuals against a whole month's target, so they read low by design and
are a running position, not a grade.

Both are idempotent (`update_or_create` on `sales_code` + `month`), so a re-run
or an overlap costs nothing.

> **They score zero without targets.** `_score()` returns 0 whenever the target
> is not positive, so a month with no `RmTarget` rows produces a full set of
> employees at 0.00 and grade E — which looks like a broken engine and is not.
> `manage.py scorecard_audit` tells the two apart, and
> `manage.py run_scorecard --dry-run` says so before writing anything.

**Optional — compose.** A `docker-compose.yml` exists in the repo root defining the `web` service
(`network_mode: host`, `restart: unless-stopped`, `env_file: /etc/hf/prod.env`) so
`docker compose up -d --build` brings the app up in one command — **only if the Compose plugin
is installed** on the host (`docker compose version`). On this offline box it often isn't, so the
plain `docker run` command above is the reliable path.

### Step 9 — Create the Mortgages + admin accounts
The four role groups (`mortgage_officer`, `mortgage_manager`, `mortgage_finance`,
`mortgage_admin`) are **auto-created** by migration `mortgages.0002_seed_mortgage_groups`.
Frontend nav appears purely by **group membership**.
1. **Bootstrap a system admin** if you don't already have one in the DB:
   `hf createsuperuser`. A superuser automatically sees **Administration → Users & Roles** in the
   frontend.
2. **Create each user** from that screen (it calls `POST /auth/users/`):
   ```json
   { "username": "jane.doe", "email": "jane@hfgroup.co.ke",
     "first_name": "Jane", "last_name": "Doe", "groups": ["mortgage_admin"] }
   ```
   - `groups` are by **role name** (`mortgage_admin` / `_officer` / `_manager` / `_finance`).
   - **Leave `password` blank** → the API generates one and returns it **once** as
     `generated_password`; share it, the user changes it on first login.
3. **Existing staff** who need mortgage access: just edit their user to add the group.

### Step 10 — Verify
```bash
curl -s http://127.0.0.1:9000/api/docs/ >/dev/null && echo "backend up"
hf check --deploy         # review security warnings
hf showmigrations         # all [X]
```
In a browser: log in → OTP email arrives → dashboards load → existing modules work →
Mortgages: create a Product, upload a CSV, create a Lead, approve → disburse → schedule
renders → record a payment. Confirm existing tables' row counts match the pre-deploy snapshot.

### Step 11 — Rollback (only if something is wrong)
Because the migration only **added** tables and never touched legacy data, rollback is fast:
```bash
docker stop hf-backend
sudo systemctl enable --now <old-backend>.service
```
The old backend still works against the same DB. Only if a shared table was somehow corrupted
(shouldn't happen — the new backend never rewrites legacy schema) do you restore the Step 4 backup
into a scratch DB, diff, and repair the affected rows — **never** blanket-restore over the live DB.

---

## Appendix A — The 46 tables that already exist in prod (adopted, never re-created)
```
affordable_housing_applications, affordable_housing_projects_pipeline,
affordable_housing_registrations, afh_seller_mapping, auth_otp,
branch_employee_dmc_data, branch_final_employee_dmc_data, cust_monthly_ftp,
customer_allocation_base, customer_movment_approval_list, drawdown,
employee_monthly_performance (⚠ diverged — see Appendix B), employee_role_history,
exco_owners, exco_strategic_initiatives, exco_strategic_milestones,
exco_strategic_thrust, hf_collections_feedback, hfdi_crm_projects,
hfdi_crm_sales_data, hfdi_customers_hfc_mortgages, hfdi_employee_data,
hfdi_employee_sales_data, hfdi_employee_scorecard_performance_data,
hfdi_legacy_projects, hfdi_legacy_sales_data, hfdi_manual_sales_data,
hfdi_performance_target_feedback, hfdi_sales_data, hfdi_target_feedback,
insurance_policies, loans_mom_ifrs_movement, missing_employee_actuals,
obligation_summary, portfolio_customer_transfer_history,
portfolio_management_feedback, portfolio_management_prospects, projects,
rm_allocation_list, rm_kpi_base_summary, staff_employee_data,
staff_leave_records, telesales_dormant_tills_allocation, telesales_staff_list,
trade_finance_data, weighted_dashboard_manual_sales_table
```

## Appendix B — What each table category does on migrate

| Category | Count | On migrate | Risk |
|---|---|---|---|
| **Greenfield managed** (all `mortgage_*`, `sc_*`, `scorecard_*`, `*_upload` mirrors, `agent_conversations`, `analytics_snapshots`, `client_briefs`, `portfolio_insights`, `portfolio_rm_targets`, `portfolio_customer_enrichment`, `exco_initiatives`, `hf_rights_issue_applications`, `slideshow_slides`, `employee_monthly_performance_v2`) | 24 | **Created cleanly** — additive | 🟢 Low |
| **Colliding managed** (Appendix A — names already in prod) | 46 | Must be **adopted** (Step 6) | 🔴 handled by Step 6 |
| **Unmanaged** (`managed=False`, warehouse reads) | 31 | **No DDL emitted** | 🟢 None |

**The `employee_monthly_performance` landmine (resolved).** The legacy prod table has an
*incompatible* column set to the redesigned scorecard model, which would 500 the first scorecard
query if adopted directly. Fixed: the redesigned model owns a **new** `employee_monthly_performance_v2`
table (migration `0006`). The legacy table is left untouched (rows preserved, just not read by the
new ORM); `_v2` is created empty in Step 6 and filled by the Step 7 recompute.

## Appendix C — OTP / email (login depends on it)
Login is `POST /auth/api/token/` then an OTP flow that emails a 6-digit code via Office365 SMTP.
Dev uses the console backend, so **email has never run end-to-end**. Before cutover, send a real
OTP to a test user on prod and confirm it arrives. With `DEBUG=False`, **SMTP must work** or users
cannot log in (the OTP is also stored in `auth_otp`, but users rely on the email).

## Appendix D — Point the frontend at this backend
In `portfolio-management-frontend`, set the API URL to the new backend and rebuild (Next.js reads
env at build time):
```
NEXT_PUBLIC_API_URL=https://<new-backend-host>/
```
(Trailing slash, no leading space.)

---

## Appendix E — Routine redeploy, both hosts (23 Sep 2026)

Two production servers run in parallel until the reverse proxy at `128.2.4.27`
is repointed. **`ceo.hfcb.co.ke` still reaches the OLD host**, so a change that
is only deployed to the new one has not reached any real user. Deploy to both.

Container names are identical on both machines, so always check the shell
prompt before pasting: `datawarehouseworker-node1` is old, `converter-helper`
is new.

|  | OLD — `128.2.1.25` | NEW — `10.51.181.25` |
|---|---|---|
| Hostname | `datawarehouseworker-node1` | `converter-helper` |
| Backend env | `/etc/hf/prod.env` | `/etc/hf/prod.env` (same name, verified 23 Sep) |
| Frontend dir | `portfolio-management-frontend-react` | `/data/apps/hf/portfolio-management-frontend` |
| Frontend repo | `allanaswani/Portfolio-Frontend` | same repo, different folder name |
| Frontend env | inline `-e NODE_OPTIONS=…` | `--env-file /etc/hf/portfolio-frontend.env` |
| `etl_requests` mount | **required** | not used |
| Serves the public site | yes | not yet |

### OLD host

Backend — from the backend repo directory:

```bash
git pull
docker build -t hf-backend:latest .
docker stop hf-backend && docker rm hf-backend
docker run -d --name hf-backend --restart unless-stopped --network=host --env-file /etc/hf/prod.env -v /data/apps/datascience/etl_requests:/app/etl_requests -v /data/apps/datascience/scorecard_archive:/app/scorecard_archive -v /mnt/scorecard_share:/app/scorecard_share -v /data/apps/datascience/etls/attachments:/app/etl_attachments:ro hf-backend:latest
```

No explicit gunicorn arguments here — the image's own `CMD` runs.

The `etl_attachments` mount (1 Dec 2026, read-only) is the ETL reports' Excel
output. The Ultimate CSO's and Diaspora CSM's Active Clients and Digital
Activation are read from the newest weekly Digital Mondays workbook there
(`apps/staff_management/segment_cards.py`), and a copy is kept in the
database so the NEW host, which has no ETL folder, shows the same figure.

The `scorecard_archive` mount (13 Nov 2026) is where every month's scorecards
are kept as files - the evidence copy that survives a database outage (see
`apps/staff_management/scorecard_archive.py`). Create it once, owned by the
container's user (uid 10001), and add the daily job to root's crontab:

```bash
mkdir -p /data/apps/datascience/scorecard_archive && chown 10001 /data/apps/datascience/scorecard_archive
echo "30 6 * * * root sh $PWD/scripts/archive_scorecards.sh" > /etc/cron.d/hf-scorecard-archive
```

Run it from the backend repo directory ($PWD goes into the line). It is a short
/etc/cron.d file on purpose: a long crontab line wrapped while pasting fails
with "bad minute". The log is /data/apps/datascience/logs/archive_scorecards.log.

The monthly Referrals report (20 Nov 2026) is mailed from this host only, at
07:00 on the 1st, to everybody ticked for "Referrals Report" under
Administration -> Alerts. Install it once:

```bash
echo "0 7 1 * * root docker exec hf-backend python manage.py send_referrals_report" > /etc/cron.d/hf-referrals-report
```

Never on the new host as well, or every recipient gets it twice.

The `scorecard_share` mount (13 Nov 2026) is the shared Windows folder: each run
copies to it every archived file it does not have yet (never overwriting;
`manifest.csv` refreshed), so the cards open from any PC when the portal or its
login is down. Mount the share on the host at `/mnt/scorecard_share`, owned by
uid 10001, before starting the container (without the share mounted, docker
makes an empty local folder there and the copy stays on the server):

```bash
mkdir -p /mnt/scorecard_share /etc/hf
printf 'username=<service account>\npassword=<its password>\ndomain=<DOMAIN>\n' > /etc/hf/share.cred && chmod 600 /etc/hf/share.cred
echo '//<server>/<share>/<folder> /mnt/scorecard_share cifs credentials=/etc/hf/share.cred,uid=10001,gid=10001,file_mode=0664,dir_mode=0775,vers=3.0,_netdev,nofail 0 0' >> /etc/fstab
mount /mnt/scorecard_share && findmnt /mnt/scorecard_share
docker exec hf-backend python manage.py archive_scorecards --sync-share
```

The `etl_requests` mount is not optional. It is what the Trade Finance and
scorecard "send report" buttons write into, and a host cron watcher picks the
files up. Without the mount those buttons still return 202 and nothing is ever
sent.

Frontend:

```bash
cd ../../portfolio-management-frontend-react/
git pull
docker rm -f portfolio-frontend
docker run -d --name portfolio-frontend --restart unless-stopped -e NODE_OPTIONS="--max-old-space-size=4096" -v $(pwd):/app -w /app -p 5400:3000 node:22 sh -c "npm install && npm run build && npm run start"
```

### NEW host

Backend:

```bash
cd /data/apps/hf/hf_group_backend
git pull
docker build -t hf-backend:latest .
docker rm -f hf-backend
docker run -d --name hf-backend --restart unless-stopped --network=host --env-file /etc/hf/prod.env hf-backend:latest gunicorn config.wsgi:application --bind 0.0.0.0:9000 --workers 9 --threads 4 --timeout 120 --access-logfile -
```

Frontend:

```bash
cd /data/apps/hf/portfolio-management-frontend
git pull
docker rm -f portfolio-frontend
docker run -d --name portfolio-frontend --restart unless-stopped -p 5400:3000 -v "$(pwd)":/app -w /app --env-file /etc/hf/portfolio-frontend.env node:22 sh -c "npm i && npm run build && npm start"
```

Every env file on both hosts lives in `/etc/hf/` and the backend's is
`prod.env` on each. The new host's full set, for reference:

```
c360.env  c360-frontend.env  portfolio-frontend.env  prod.env
```

Check with `ls -la /etc/hf/` rather than assuming - an `--env-file` that does
not exist fails the `docker run` outright, and if the old container was already
removed the service stays down until the path is right.

Customer 360 runs only on the new host: see `docs/CUSTOMER360-DEPLOY.md`.

### Migrations

Run them **before** starting the new container, so running code never queries a
column that does not exist yet, and run them on **one** host only — both point
at the same PostgreSQL databases on `128.2.1.25`:

```bash
docker run --rm --network=host --env-file /etc/hf/prod.env hf-backend:latest python manage.py migrate <app>
```

### Redis — required on every host that serves traffic

`REDIS_URL` in `/etc/hf/prod.env` is what selects the cache backend
(`config/settings/base.py`, the `Cache` block). Setting it **without** a Redis
listening is the worst of the three states, and it is the state the new host was
left in:

| `REDIS_URL` | Redis running | Result |
|---|---|---|
| set | yes | Redis cache. What production should look like. |
| set | **no** | `Error 111 connecting to 127.0.0.1:6379` on **every** cache touch. `IGNORE_EXCEPTIONS` turns each one into a cache miss, so you get 200s and no alarm — but **zero caching**, DRF throttling counts nothing, every KPI tile recomputes, and `DJANGO_REDIS_LOG_IGNORED_EXCEPTIONS` writes a traceback per request. |
| unset | n/a | `DatabaseCache` on `django_cache`. Slower but correct. Needs `manage.py createcachetable`. |

The middle row is silent in the only way that matters: nothing 500s, so the host
looks healthy while throttling is switched off.

**Read the working host before building the new one.** The old host runs
`hf-redis`; copy its shape rather than guessing flags:

```bash
# on the OLD host 128.2.1.25
docker inspect hf-redis --format 'image:    {{.Config.Image}}
cmd:      {{json .Config.Cmd}}
net:      {{.HostConfig.NetworkMode}}
ports:    {{json .HostConfig.PortBindings}}
restart:  {{.HostConfig.RestartPolicy.Name}}
mounts:   {{json .Mounts}}
maxmem:   {{.HostConfig.Memory}}'
```

Confirmed on the old host, 2026-10-07:

```
image:   redis:7-alpine
cmd:     ["redis-server","--save","","--maxmemory","512mb","--maxmemory-policy","allkeys-lru"]
net:     host
ports:   {}            # none published - host networking, so 6379 directly
restart: unless-stopped
mounts:  one ANONYMOUS volume on /data, created by the image's VOLUME
         declaration. Nothing writes to it: --save "" disables RDB snapshots
         and appendonly defaults to no, so this Redis has no persistence and
         the volume is an artefact, not a decision. Do not replicate it.
maxmem:  0             # no container memory cap; Redis caps itself at 512mb
```

Then on the host that needs it — the same command plus one addition:

```bash
grep -n '^REDIS_URL' /etc/hf/prod.env     # confirm host:port and db index first

docker run -d --name hf-redis --restart unless-stopped --network=host   redis:7-alpine   redis-server --save '' --maxmemory 512mb --maxmemory-policy allkeys-lru                --bind 127.0.0.1
```

`--save ''`, `--maxmemory` and `--maxmemory-policy` are the old host's values
verbatim, and they are the right ones for a cache: no persistence, because
nothing in it is worth surviving a restart, and an LRU ceiling, because every
key is reconstructible and a cache without one grows until the box reclaims it.

`--bind 127.0.0.1` is the only addition. `REDIS_URL` is loopback, so nothing
needs network access, and this stops the socket existing on the LAN at all.

**On the old host's wider bind — do not raise this as an open-Redis finding
without testing it.** It passes no `bind`, so it listens on `0.0.0.0:6379`, but
Redis `protected-mode` defaults to `yes`, and with no `bind` directive and no
`requirepass` that mode refuses every non-loopback client. So the exposure is
very probably already closed by the default. Establish which it is before
treating it as a vulnerability:

```bash
# from the OTHER host, i.e. not the one running this Redis
redis-cli -h 128.2.1.25 -p 6379 ping
```

`DENIED Redis is running in protected mode` is the safe answer and needs no
action. A `PONG` means an unauthenticated Redis really is reachable across the
LAN, and that belongs on the same ticket as the `pg_hba.conf` `trust` entries.
Either way `--bind 127.0.0.1` on new hosts costs nothing and does not rely on a
default staying put.

**No backend restart is needed** when Redis comes up: `django_redis` reconnects
on the next cache call. A restart *is* needed if you take the other route and
unset `REDIS_URL`, because the backend is chosen at import time.

**Verify — the log going quiet is not proof, confirm a round trip:**

```bash
docker exec hf-backend python manage.py shell -c "
from django.conf import settings
from django.core.cache import caches
c = caches['default']
print('configured:', settings.CACHES['default']['BACKEND'])
print('class     :', type(c).__name__)
c.set('deploy-probe', 'ok', 30)
print('readback  :', c.get('deploy-probe'))"

docker logs --since 2m hf-backend 2>&1 | grep -c 'Error 111' || echo 'no connection errors'
```

Read it as two independent facts:

- `configured:` must end in `RedisCache`. If it says `DatabaseCache` then
  `REDIS_URL` is unset and no amount of running Redis will be used.
- `readback: ok` then proves a real round trip. With `IGNORE_EXCEPTIONS` a dead
  Redis does not raise — `set` is discarded and `get` returns `None` — so
  `readback: None` against a `RedisCache` backend means Redis is not answering.

Use `caches['default']`, not the module-level `cache`: that one is a
`ConnectionProxy`, so `type(cache).__name__` reports `ConnectionProxy` and an
`isinstance` check against a backend class is always `False`.
