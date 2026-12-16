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
#: The page starts a new run of an analysis whose last good run is older.
AUTO_REFRESH_AFTER = datetime.timedelta(days=7)
#: ...but not straight after a failure.
RETRY_FAILED_AFTER = datetime.timedelta(hours=1)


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
    """Start at most one run behind the page: the first analysis with no good
    run in AUTO_REFRESH_AFTER (and, for the restructured vintage, none on the
    newest listing). Nothing starts while any run is going -> kind or None."""
    from django.utils import timezone

    from .models import AlmRun, RestructureListing

    for k, _ in AlmRun.KINDS:
        _expire_stale(k)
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
