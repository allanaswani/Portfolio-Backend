import environ
from datetime import timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent.parent

env = environ.Env()
environ.Env.read_env(BASE_DIR / ".env")

SECRET_KEY = env("SECRET_KEY")
DEBUG = env.bool("DEBUG", default=False)
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=["*"])

DJANGO_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
]

THIRD_PARTY_APPS = [
    "rest_framework",
    "rest_framework_simplejwt",
    "rest_framework_simplejwt.token_blacklist",
    "drf_spectacular",
    "corsheaders",
    "django_filters",
    "simple_history",
    "django_rest_passwordreset",
]

LOCAL_APPS = [
    # Mirrored from old backend
    "apps.portfolio",
    "apps.gceo_dashboard",
    "apps.authentication",
    "apps.tl_portfolio",
    "apps.branch_portfolio",
    "apps.hf_collections",
    "apps.hfdi",
    "apps.collections_team_leaders",
    "apps.staff_management",
    "apps.exco_innitiatives",
    "apps.hf_rights_issue",
    "apps.portfolio_management_enrichment",
    # New feature apps
    "apps.analytics",
    "apps.insights",
    "apps.agent",
    "apps.slideshow",
    "apps.mortgages",
    "apps.client_briefs",
    "apps.rm_notes",
    "apps.trade_register",
    "apps.business_performance",
    "apps.surfaces",
    "apps.commercial_pipeline",
    "apps.referrals",
    "apps.observability",
    "apps.large_cash",
    "apps.credit_alm",
    "apps.asset_finance",
    "apps.service_desk",
    "apps.design_briefs",
    "apps.finance",
]

INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    # Refuses the two unauthenticated DRF 3.17 denial-of-service requests
    # (huge Accept header, compression-codec charset). See core/request_guard.py.
    "core.request_guard.RequestGuardMiddleware",
    # WhiteNoise serves collected static (admin / DRF / Swagger CSS) straight from
    # the app process so the container needs no separate static server. Must sit
    # immediately after SecurityMiddleware (WhiteNoise docs).
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    # Accept a proxy-stripped missing trailing slash without a 301 (breaks POSTs).
    "core.append_slash_middleware.ProxyAppendSlashMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "simple_history.middleware.HistoryRequestMiddleware",
    # Times every request into observability_request_metric (buffered per
    # worker, flushed in batches) so the Data Health dashboard has real
    # latency, throughput and error-rate numbers to draw. Last in the list:
    # it measures the whole stack below it, including auth.
    "apps.observability.middleware.RequestMetricsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "core" / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

# How long a worker keeps a database connection open between requests.
#
# Configurable because it is the only lever on this side of the wire when the
# server runs out of connection slots, and it must not need a code change at
# 09:34 on a Tuesday. At 60s each of the N worker threads holds a slot for a
# minute after it finishes with it; at 0 the slot is handed back immediately and
# the cost is one connect per request. Across two app tiers, Customer 360,
# Metabase and the ETL crontab that difference decides whether a stock
# max_connections = 100 is survivable.
#
# On 2026-10-06 it was not: the warehouse refused connections and users got 500s
# on /ceo/employees. Raising the server's ceiling is the real fix — this is the
# lever that does not need a database restart.
CONN_MAX_AGE = env.int("DB_CONN_MAX_AGE", default=60)

DATABASES = {
    # New application DB — all managed models and Django system tables live here
    "default": {
        "ENGINE": env("DB_ENGINE", default="django.db.backends.postgresql"),
        "NAME": env("DB_NAME", default="hf_group_app"),
        "USER": env("DB_USER", default="hf_group_app"),
        "PASSWORD": env("DB_PASSWORD", default=""),
        "HOST": env("DB_HOST", default="127.0.0.1"),
        "PORT": env("DB_PORT", default="5432"),
        "CONN_MAX_AGE": CONN_MAX_AGE,
        # Django hands a pooled connection straight back to the next request. If
        # the server closed it in the meantime that request dies on a connection
        # it never opened, which is a 500 nobody can explain from the view code.
        # This checks it is alive first and reconnects if not.
        "CONN_HEALTH_CHECKS": True,
    },
    # Legacy data warehouse — unmanaged (read-only) models point here
    "datawarehouse": {
        "ENGINE": env("DW_ENGINE", default="django.db.backends.postgresql"),
        "NAME": env("DW_NAME", default="datawarehouse1"),
        "USER": env("DW_USER", default="postgres"),
        "PASSWORD": env("DW_PASSWORD", default=""),
        "HOST": env("DW_HOST", default="127.0.0.1"),
        "PORT": env("DW_PORT", default="5432"),
        "CONN_MAX_AGE": CONN_MAX_AGE,
        "CONN_HEALTH_CHECKS": True,
        "TEST": {
            "MIRROR": "datawarehouse",  # Don't create a test DB for this one
        },
    },
}

DATABASE_ROUTERS = ["core.db_router.HFGroupRouter"]

# ── Uploads ──────────────────────────────────────────────────────────────────
# The CSV/Excel importers take whole-base files: the customer allocation base is
# ~365k rows, which is roughly 30 MB. Django's defaults are far below that.
#
# FILE_UPLOAD_MAX_MEMORY_SIZE is NOT the cap -- it is the point at which an
# upload stops being buffered in RAM and is spooled to a temp file. It stays
# small deliberately: with 9 gunicorn workers, buffering 30 MB each in memory is
# how the box runs out of RAM. Anything larger streams through disk instead.
FILE_UPLOAD_MAX_MEMORY_SIZE = env.int("FILE_UPLOAD_MAX_MEMORY_SIZE", default=5 * 1024 * 1024)

# DATA_UPLOAD_MAX_MEMORY_SIZE caps the request body EXCLUDING file content, so it
# never rejected a big CSV on its own. Raised anyway for the endpoints that POST
# large JSON bodies (bulk reallocation) rather than a multipart file.
DATA_UPLOAD_MAX_MEMORY_SIZE = env.int("DATA_UPLOAD_MAX_MEMORY_SIZE", default=64 * 1024 * 1024)

# A wide scorecard CSV turns into a lot of form fields; the default 1000 is thin.
DATA_UPLOAD_MAX_NUMBER_FIELDS = env.int("DATA_UPLOAD_MAX_NUMBER_FIELDS", default=10_000)

# Cache — chosen at runtime. Backs DRF throttling + the KPI cache, so it's on the
# hot path of most requests. Two backends, selected by whether REDIS_URL is set:
#
#   REDIS_URL set   -> Redis (fast, off-Postgres). IGNORE_EXCEPTIONS makes a Redis
#                      outage degrade to cache-misses, NOT 500s — so if Redis
#                      misbehaves you simply unset REDIS_URL and restart to fall
#                      back to the DB cache; no rebuild, no code change.
#   REDIS_URL unset -> Django's DatabaseCache, shared across gunicorn workers.
#                      MAX_ENTRIES lifted from its 300 default: throttling writes a
#                      key per active user/IP and the KPI cache shares this table,
#                      so at 300 the table culled on nearly every write (a
#                      SELECT COUNT(*) + DELETE on django_cache, on the request
#                      path) — that storm made every request, login included, slow.
#                      A high ceiling effectively never culls at this scale. Create
#                      the table with `manage.py createcachetable` (also created by
#                      the slideshow.0002 migration on deploy).
REDIS_URL = env("REDIS_URL", default="")
if REDIS_URL:
    CACHES = {
        "default": {
            "BACKEND": "django_redis.cache.RedisCache",
            "LOCATION": REDIS_URL,
            "KEY_PREFIX": "hf",
            "OPTIONS": {
                "CLIENT_CLASS": "django_redis.client.DefaultClient",
                # Redis down -> treat as a cache miss instead of raising. Keeps the
                # app serving (throttle just won't count that request) if Redis dies.
                "IGNORE_EXCEPTIONS": True,
                "SOCKET_CONNECT_TIMEOUT": 2,
                "SOCKET_TIMEOUT": 2,
            },
        }
    }
    # Log ignored Redis errors rather than swallowing them silently.
    DJANGO_REDIS_LOG_IGNORED_EXCEPTIONS = True
else:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.db.DatabaseCache",
            "LOCATION": "django_cache",
            "OPTIONS": {"MAX_ENTRIES": 1_000_000},
        }
    }

# Scheduled jobs (formerly Celery beat) now run from host cron:
#   */5 * * * *  manage.py precompute_slides
#   0 */6 * * *  manage.py run_insights_pipeline
#   */30 * * * *  manage.py load_sap_costs --if-newer

# ── Operating costs: how live the CEO deck's figures are ─────────────────────
#
# The deck reported costs frozen at whatever date somebody last ran
# `load_sap_costs` by hand, because the command was never put on cron and the
# deck had no way to know the lake had moved on. The cost summary now checks
# `delta.gold_db.sap_cost_data` for a newer extract on its own read path.
#
# COST_LAKE_AUTOREFRESH   off  -> the deck serves whatever was last loaded,
#                                 which is the old behaviour. For a host that
#                                 cannot reach the lake at all.
# COST_LAKE_PROBE_SECONDS      how long an answer from the lake is reused
#                              across viewers. The probe is one scalar; this
#                              stops twenty people opening the deck at 09:00
#                              producing twenty of them.
# COST_SNAPSHOT_KEEP           how many extracts to keep once this refreshes
#                              daily (~45,000 rows each). 0 keeps every one.
#                              Deleting one is irreversible: the Finance query
#                              returns only the newest, so an old extract
#                              cannot be pulled back from the lake.
COST_LAKE_AUTOREFRESH = env.bool("COST_LAKE_AUTOREFRESH", default=True)
COST_LAKE_PROBE_SECONDS = env.int("COST_LAKE_PROBE_SECONDS", default=600)
COST_SNAPSHOT_KEEP = env.int("COST_SNAPSHOT_KEEP", default=12)

# REST Framework
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        # JWT is the app's auth. BasicAuthentication was dropped — it added an
        # extra credential-checking surface the SPA never uses. SessionAuth stays
        # only for the browsable API / Django admin.
        # JWT, plus: a token from the password alone opens only the OTP step once
        # LOGIN_MFA_ENFORCED is on. See core/authentication.py.
        "core.authentication.SecondFactorJWTAuthentication",
        # Session auth, with the partner-account rule (core/partner_access.py).
        "core.authentication.PartnerAwareSessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    "DEFAULT_PAGINATION_CLASS": "core.pagination.StandardPagination",
    "DEFAULT_FILTER_BACKENDS": [
        "django_filters.rest_framework.DjangoFilterBackend",
    ],
    # Only AnonRateThrottle runs globally — it guards the unauthenticated surface
    # (login / token) against brute-force and sees little traffic, so its cache
    # read/write per request is cheap. UserRateThrottle was REMOVED from the
    # defaults: it fired on EVERY authenticated request (~30 per dashboard load),
    # and each hit did a cache read + a rewrite of that user's whole timestamp list
    # — a heavy per-request tax (crippling on the DB cache). The `user` rate is
    # kept below so any view that genuinely needs a per-user cap can opt in with
    # `throttle_classes = [UserRateThrottle]`; the OTP throttles already do this.
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        # Retained for views that opt into UserRateThrottle explicitly (not global).
        "user": env("USER_THROTTLE_RATE", default="20000/hour"),
        # Anonymous cap protects the unauthenticated surface (login / token) from
        # credential brute-force. Keyed by IP, so kept generous for office NAT.
        "anon": env("ANON_THROTTLE_RATE", default="300/hour"),
        "otp_request": "50/hour",
        "otp_verify": env("OTP_VERIFY_THROTTLE_RATE", default="10/hour"),
        # Per account named at sign-in, whichever address it comes from.
        "login_account": env("LOGIN_ACCOUNT_THROTTLE_RATE", default="20/hour"),
    },
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "PAGE_SIZE": 10,
}

# Off until the frontend that swaps tokens at verify-otp/ is live on BOTH hosts:
# the earlier frontend would be signed out straight after its code. Then set
# LOGIN_MFA_ENFORCED=1 in /etc/hf/prod.env and recreate the container.
LOGIN_MFA_ENFORCED = env.bool("LOGIN_MFA_ENFORCED", default=False)

# Simple JWT — mirrors old backend settings
SIMPLE_JWT = {
    # Short-lived access token (minutes) + a longer refresh token the SPA silently
    # exchanges on 401. Rotation + blacklist means a refreshed session issues a new
    # refresh token and invalidates the old one, so a leaked token has a small window.
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=env.int("ACCESS_TOKEN_LIFETIME_MINUTES", default=30)),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=env.int("REFRESH_TOKEN_LIFETIME_DAYS", default=7)),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    # Stamp auth_user.last_login on every token issue so the Administration
    # "Usage Analytics" screen can show each user's true last login.
    "UPDATE_LAST_LOGIN": True,
    "ALGORITHM": "HS256",
    "SIGNING_KEY": SECRET_KEY,
    "AUTH_HEADER_TYPES": ("Bearer",),
    "AUTH_HEADER_NAME": "HTTP_AUTHORIZATION",
    "USER_ID_FIELD": "id",
    "USER_ID_CLAIM": "user_id",
    "AUTH_TOKEN_CLASSES": ("rest_framework_simplejwt.tokens.AccessToken",),
    "TOKEN_TYPE_CLAIM": "token_type",
    "JTI_CLAIM": "jti",
}

# drf-spectacular
SPECTACULAR_SETTINGS = {
    "TITLE": "HF Group Portfolio Management API",
    "DESCRIPTION": "Full backend API for HF Group portfolio management and analytics",
    "VERSION": "2.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    # The list of every endpoint is not for the public.
    "SERVE_PERMISSIONS": ["rest_framework.permissions.IsAdminUser"],
}

# CORS — mirrors old backend
CORS_ORIGIN_ALLOW_ALL = env.bool("CORS_ORIGIN_ALLOW_ALL", default=True)
# When ALLOW_ALL is off (production), the frontend origin(s) must be allowlisted
# here or the browser blocks the real request after the preflight. Comma-separated,
# full scheme+host, e.g. CORS_ALLOWED_ORIGINS=https://ceo.hfgroup.co.ke
CORS_ALLOWED_ORIGINS = env.list("CORS_ALLOWED_ORIGINS", default=[])
CORS_ALLOW_CREDENTIALS = env.bool("CORS_ALLOW_CREDENTIALS", default=True)
# CSRF trusts these origins for unsafe methods (needed for the Django admin / any
# cookie-auth POST from the frontend domain).
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=[])

# Password validation
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 8},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
    {"NAME": "apps.portfolio.validators.CustomPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "Africa/Nairobi"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
# Compress static without manifest-hashing (avoids strict "missing file" errors
# from third-party apps); WhiteNoise serves the result. `collectstatic` writes here.
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Email — mirrors old backend
EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
EMAIL_HOST = env("EMAIL_HOST", default="smtp.office365.com")
EMAIL_PORT = env.int("EMAIL_PORT", default=587)
EMAIL_USE_TLS = env.bool("EMAIL_USE_TLS", default=True)
EMAIL_HOST_USER = env("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", default="")
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", default="reports.analytics@hfgroup.co.ke")

# Password reset for accounts with no usable password too. 229 active users
# (16 Nov 2026) - created by the legacy migration without one - got no reset
# mail at all: django-rest-passwordreset skips them by default, silently. The
# link still goes only to the address on the account; following it sets one.
DJANGO_REST_MULTITOKENAUTH_REQUIRE_USABLE_PASSWORD = False
SERVER_EMAIL = DEFAULT_FROM_EMAIL

# Branding + access links baked into outgoing emails (OTP, password reset,
# account provisioning). Env-driven so a rename or a new host never needs a code
# change. FRONTEND_PUBLIC_URL = off-LAN/internet, FRONTEND_LAN_URL = office LAN.
APP_BRAND_NAME = env("APP_BRAND_NAME", default="HFCB")
FRONTEND_PUBLIC_URL = env("FRONTEND_PUBLIC_URL", default="https://ceo.hfcb.co.ke")
# Both URLs are in real use - roughly 65/35 by request count - so emails keep
# offering both, labelled. Pointing FRONTEND_LAN_URL at a different app tier
# is also how LAN users get moved to a new host without a code change.
FRONTEND_LAN_URL = env("FRONTEND_LAN_URL", default="http://128.2.1.25:5400")

# ETL report trigger (Trade Finance / Insurance / Drawdowns / Weighted Sales /
# HFDI buttons). The report scripts are owned by the data team and run on the
# HOST — they are NOT in this repo/image. core.script_trigger.ScriptTriggerAPIView
# drops a request file into this queue directory; a host-side cron watcher
# (deploy/host/etl_request_watcher.sh) runs the real report with the host's
# python3.6. In the container, bind-mount the host's
# /data/apps/datascience/etl_requests onto this path (see docs/DEPLOY.md).
ETL_REQUEST_DIR = env("ETL_REQUEST_DIR", default=str(BASE_DIR / "etl_requests"))
# The ETL reports' Excel outputs (the host's /data/apps/datascience/etls/
# attachments, mounted read-only). The scorecards read the weekly Digital
# Mondays workbook from here (staff_management.segment_cards).
ETL_ATTACHMENTS_DIR = env("ETL_ATTACHMENTS_DIR", default=str(BASE_DIR / "etl_attachments"))

# The ONLY scripts a button may queue. The host watcher runs whatever .py it is
# named, as root, so without this list any signed-in user could run any ETL in
# the folder. These are the nine the frontend's Send Report / Refresh buttons
# send (hooks/useAnalytics.ts). A new button: add its script here, or set
# ETL_TRIGGER_SCRIPTS (comma-separated) in the env file.
ETL_TRIGGER_SCRIPTS = env.list("ETL_TRIGGER_SCRIPTS", default=[
    "bancassurance_report",
    "drawdown_report_correct",
    "trade_finance_report",
    "weighted_sales_daily_report",
    "daily_balance_movement",
    "billable_transaction",
    "hfcb_properties_reports/crm_projects_inventory_table_update",
    "hfcb_properties_reports/afh_applications",
    "hfcb_properties_reports/project_titan_daily_collections_report",
])

# OpenAI
OPENAI_API_KEY = env("OPENAI_API_KEY", default="")

# TinyFish — public web search and page fetch for the assistant (apps.agent).
#
# ABSENT BY DEFAULT, and absent means the two external tools are never offered
# to the model. Setting this turns on a path that sends a query OUTSIDE the
# bank to a third party, so it is a deliberate act needing whatever sign-off
# Compliance and Security require — not a default. See apps/agent/web_lookup.py.
TINYFISH_API_KEY = env("TINYFISH_API_KEY", default="")

# Trino data lake — curated live reads for the assistant (apps.agent).
#
# ABSENT BY DEFAULT. No host means the lake tools are never offered to the
# model, so it cannot try and fail. The ETLs already reach this lake; the app
# tier never has, so confirm the route before setting these:
#     nc -vz $TRINO_HOST $TRINO_PORT
# The account used here should be read-only. See apps/agent/trino_tools.py.
TRINO_HOST = env("TRINO_HOST", default="")
TRINO_PORT = env("TRINO_PORT", default="8443")
TRINO_USER = env("TRINO_USER", default="")
TRINO_PASSWORD = env("TRINO_PASSWORD", default="")
TRINO_CATALOG = env("TRINO_CATALOG", default="delta")
TRINO_SCHEMA = env("TRINO_SCHEMA", default="gold_db")
# TLS for the Trino gateway. Verification is ON by default. The LAN gateway
# (10.21.18.65:8443) presents a self-signed certificate: point
# TRINO_CA_BUNDLE at that certificate (PEM) so it is trusted and still checked.
TRINO_CA_BUNDLE = env("TRINO_CA_BUNDLE", default="")
# Certificate checking for the Trino gateway: ON unless the server's env file
# sets TRINO_VERIFY_SSL=false. Set false on 3 Dec 2026 by the system owner's
# decision, as Customer 360 runs, because the gateway's self-signed
# certificate expired on 12 Aug 2026. Renew it and remove the line.
TRINO_VERIFY_SSL = env.bool("TRINO_VERIFY_SSL", default=True)

# Anthropic (Claude) — powers the data-grounded AI agent (apps.agent)
ANTHROPIC_API_KEY = env("ANTHROPIC_API_KEY", default="")

# Structlog
import structlog

structlog.configure(
    processors=[
        structlog.stdlib.filter_by_level,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.stdlib.PositionalArgumentsFormatter(),
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
        structlog.processors.UnicodeDecoder(),
        structlog.processors.JSONRenderer(),
    ],
    context_class=dict,
    logger_factory=structlog.stdlib.LoggerFactory(),
    wrapper_class=structlog.stdlib.BoundLogger,
    cache_logger_on_first_use=True,
)
