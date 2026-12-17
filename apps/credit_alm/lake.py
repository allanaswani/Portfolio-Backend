"""Reading the lake, and running an analysis behind the page.

Every analysis reads delta.gold_db month-end snapshots through the same
TRINO_* connection as the cost and large-cash modules
(apps/staff_management/cost_ingest._connect). A run is started in a thread
and recorded as an AlmRun row; the page never waits on it.
"""
from __future__ import annotations

import datetime
import logging
import threading
import traceback

import pandas as pd

log = logging.getLogger(__name__)

#: Trino stops a query that runs longer, and the run reports it.
MAX_QUERY_TIME = "30m"
#: A run still marked running after this is taken to have died with its
#: worker (a restart) and is marked failed, so a new one can start.
STALE_AFTER = datetime.timedelta(hours=3)
#: The page starts a new run of an analysis whose last good run is older -
#: the fallback for when the lake's dates cannot be read. Normally a run
#: starts as soon as the lake holds a newer day than the good run read.
AUTO_REFRESH_AFTER = datetime.timedelta(days=7)
#: ...but not straight after a failure.
RETRY_FAILED_AFTER = datetime.timedelta(hours=1)
#: How often the page asks the lake which day it holds (in the background).
LAKE_CHECK_EVERY = datetime.timedelta(minutes=10)
LAKE_CACHE_KEY = "credit_alm:lake_dates"
LAKE_LOCK_KEY = "credit_alm:lake_dates:checking"

#: The newest day each analysis reads. Loans (portfolio and restructured
#: vintages): the newest daily loan snapshot up to the bank's previous
#: business date. Deposits: the newest complete month-end, and the newest
#: Treasury rates file. Restructure postings load with the daily snapshot.
LAKE_DATES_SQL = """
SELECT
  (SELECT MAX(eom_date) FROM delta.gold_db.eom_loans
    WHERE partition_year >= year(current_date) - 1
      AND eom_date <= (SELECT previous_date FROM delta.gold_db.bank_parameters)) AS loans,
  (SELECT MAX(eom_date) FROM delta.gold_db.eom_deposits
    WHERE partition_year >= year(current_date) - 1
      AND eom_date < date_trunc('month', (SELECT previous_date FROM delta.gold_db.bank_parameters))) AS deposits,
  (SELECT MAX(report_date) FROM delta.gold_db.kes_and_sofr_rates) AS treasury
"""


def _connect():
    from apps.staff_management.cost_ingest import _connect as connect

    return connect()


def fetch(sql):
    """Run one query on the lake -> DataFrame (columns as Trino names them)."""
    cur = _connect().cursor()
    cur.execute(f"SET SESSION query_max_run_time = '{MAX_QUERY_TIME}'")
    cur.fetchall()
    cur.execute(sql)
    rows = cur.fetchall()
    return pd.DataFrame(rows, columns=[c[0] for c in cur.description])


def compute(kind, params, listing=None, fetch_fn=None):
    """Run one analysis now -> result dict. ``fetch_fn`` replaces the lake
    (tests, and laptop checks)."""
    from . import deposits, portfolio, vintage
    from .models import AlmRun
    from .sheets import clean

    f = fetch_fn or fetch
    profits = params.get("source", "profits") == "profits"
    codes = tuple(params.get("codes") or vintage.DEFAULT_PROFITS_CODES)
    if kind == AlmRun.DEPOSITS:
        return clean(deposits.run(f, months=int(params.get("months") or 60), rates=deposits.saved_rates()))
    if kind == AlmRun.PORTFOLIO:
        if profits:
            accounts = sorted(set(vintage.profits_events(f, codes).events["account"].astype(str)))
        else:
            accounts = vintage.listing_accounts(listing) if listing else []
        return clean(portfolio.run(f, restructured_accounts=accounts))
    if kind == AlmRun.RESTRUCTURED:
        return clean(vintage.run(f, listing, codes=codes if profits else None))
    raise ValueError(kind)


def read_lake_dates(fetch_fn=None):
    """{"loans", "deposits", "treasury"}: ISO dates (or None) the lake holds now."""
    t = (fetch_fn or fetch)(LAKE_DATES_SQL)
    row = t.iloc[0] if len(t) else {}
    out = {}
    for k in ("loans", "deposits", "treasury"):
        v = row.get(k) if hasattr(row, "get") else None
        out[k] = None if v is None or (not isinstance(v, str) and pd.isna(v)) else str(pd.Timestamp(v).date())
    return out


def _check_lake():
    from django.core.cache import cache
    from django.db import connection
    from django.utils import timezone

    try:
        dates = read_lake_dates()
        cache.set(LAKE_CACHE_KEY, {"dates": dates, "checked_at": timezone.now().isoformat(), "error": ""}, None)
    except Exception as exc:  # noqa: BLE001 - the page carries on with the last dates read
        log.warning("credit/alm: could not read the lake's dates: %s", exc)
        old = cache.get(LAKE_CACHE_KEY) or {}
        cache.set(LAKE_CACHE_KEY, {**old, "error": f"{type(exc).__name__}: {exc}"[:300],
                                   "failed_at": timezone.now().isoformat()}, None)
    finally:
        cache.delete(LAKE_LOCK_KEY)
        connection.close()


def lake_latest(check=True):
    """The lake's dates as last read: {"dates", "checked_at", "error"} or None.
    When the last read is older than LAKE_CHECK_EVERY a new one starts behind
    the page; the page never waits on it."""
    from django.core.cache import cache
    from django.utils import timezone

    info = cache.get(LAKE_CACHE_KEY)
    if check:
        last = (info or {}).get("failed_at") or (info or {}).get("checked_at")
        due = last is None or timezone.now() - datetime.datetime.fromisoformat(last) > LAKE_CHECK_EVERY
        if due and cache.add(LAKE_LOCK_KEY, 1, 300):
            threading.Thread(target=_check_lake, name="credit-alm-lake-dates", daemon=True).start()
    return info


def input_key(kind, dates):
    """What a run of ``kind`` read, as the lake's dates name it; None if unknown."""
    from django.db.models import Count, Max

    from .models import AlmRun, MarketRate

    if not dates:
        return None
    if kind == AlmRun.DEPOSITS:
        if not dates.get("deposits"):
            return None
        # typed market rates are an input too: saving one recomputes
        typed = MarketRate.objects.aggregate(n=Count("id"), at=Max("updated_at"))
        at = typed["at"].isoformat() if typed["at"] else "-"
        return f"deposits {dates.get('deposits')} treasury {dates.get('treasury')} typed {typed['n']} {at}"
    return f"loans {dates.get('loans')}" if dates.get("loans") else None


def source_params():
    """The restructure setting a run records: {"source", "codes"}."""
    from .models import RestructureSource

    source, codes = RestructureSource.current()
    return {"source": source, "codes": list(codes)}


def _expire_stale(kind):
    from django.utils import timezone

    from .models import AlmRun

    cutoff = timezone.now() - STALE_AFTER
    AlmRun.objects.filter(kind=kind, status=AlmRun.RUNNING, started_at__lt=cutoff).update(
        status=AlmRun.FAILED, finished_at=timezone.now(),
        error="Did not finish within 3 hours - stopped with its worker (a restart). Run it again.")


def running(kind=None):
    from .models import AlmRun

    qs = AlmRun.objects.filter(status=AlmRun.RUNNING)
    if kind:
        _expire_stale(kind)
        qs = qs.filter(kind=kind)
    return qs.order_by("-started_at").first()


def start(kind, requested_by="", params=None, synchronous=False):
    """Start a run of ``kind`` unless one is already running -> AlmRun."""
    from django.db import connection
    from django.utils import timezone

    from .models import AlmRun, RestructureListing

    current = running(kind)
    if current is not None:
        return current
    listing = RestructureListing.objects.order_by("-uploaded_at").first() \
        if kind in (AlmRun.RESTRUCTURED, AlmRun.PORTFOLIO) else None
    params = dict(params or {})
    if kind in (AlmRun.RESTRUCTURED, AlmRun.PORTFOLIO):
        params.update(source_params())
    key = input_key(kind, (lake_latest(check=False) or {}).get("dates"))
    if key:
        params["lake"] = key
    run = AlmRun.objects.create(kind=kind, requested_by=requested_by[:150],
                                params=params, listing=listing)

    def work():
        try:
            result = compute(kind, run.params, listing=listing)
            AlmRun.objects.filter(pk=run.pk).update(
                status=AlmRun.DONE, result=result, finished_at=timezone.now(), error="")
        except Exception as exc:  # noqa: BLE001 - recorded on the run, shown on the page
            log.exception("credit/alm %s run failed", kind)
            AlmRun.objects.filter(pk=run.pk).update(
                status=AlmRun.FAILED, finished_at=timezone.now(),
                error=f"{type(exc).__name__}: {exc}"[:2000] + "\n" + traceback.format_exc()[-3000:])
        finally:
            if not synchronous:
                connection.close()

    if synchronous:
        work()
        run.refresh_from_db()
        return run
    threading.Thread(target=work, name=f"credit-alm-{kind}", daemon=True).start()
    return run


def auto_refresh(requested_by="auto-refresh"):
    """Start at most one run behind the page: the first analysis whose good run
    read an older day than the lake now holds (or, when the lake's dates cannot
    be read, none in AUTO_REFRESH_AFTER), or - for the restructured vintage -
    another restructure setting or listing. Nothing starts while any run is
    going -> kind or None."""
    from django.utils import timezone

    from .models import AlmRun, RestructureListing

    for k, _ in AlmRun.KINDS:
        _expire_stale(k)
    dates = (lake_latest() or {}).get("dates")
    if running() is not None:
        return None
    now = timezone.now()
    listing = RestructureListing.objects.order_by("-uploaded_at").first()
    setting = source_params()
    for kind in (AlmRun.DEPOSITS, AlmRun.PORTFOLIO, AlmRun.RESTRUCTURED):
        if kind == AlmRun.RESTRUCTURED and setting["source"] == "listing" and listing is None:
            continue
        last = AlmRun.objects.filter(kind=kind).order_by("-started_at").first()
        if last and last.status == AlmRun.FAILED and now - last.started_at < RETRY_FAILED_AFTER:
            continue
        good = AlmRun.objects.filter(kind=kind, status=AlmRun.DONE).order_by("-started_at").first()
        stale = good is None or now - good.started_at > AUTO_REFRESH_AFTER
        key = input_key(kind, dates)
        if good is not None and key and (good.params or {}).get("lake") != key:
            stale = True    # the lake holds a newer day than this run read
        if kind == AlmRun.RESTRUCTURED and good is not None:
            ran = {"source": good.params.get("source", "listing"),
                   "codes": list(good.params.get("codes") or [])}
            if setting["source"] == "listing":
                stale = stale or ran["source"] != "listing" or (listing is not None and good.listing_id != listing.pk)
            else:
                stale = stale or ran != setting or (listing is not None and good.listing_id != listing.pk)
        if stale:
            start(kind, requested_by=requested_by)
            return kind
    return None
