"""Read every source now and shape the desk's figures, kept for a few minutes.

The page always shows the latest read: one younger than FRESH is served as
is; an older one is served once while a new read runs behind it, so the page
never waits on the lake twice. "Refresh" reads again on the spot.
"""
from __future__ import annotations

import datetime as dt
import logging
import threading
import time
import traceback

log = logging.getLogger(__name__)

FRESH = dt.timedelta(minutes=10)
CACHE_KEY = "asset_finance:snapshot"
LOCK_KEY = "asset_finance:snapshot:reading"


def _err(exc):
    return f"{type(exc).__name__}: {exc}"[:400]


def compute(fetch=None, read_trail=None, read_rm_names=None, today=None):
    """Every figure the pages show -> dict (JSON-safe). The book must read; any
    other source that fails is reported on its own section."""
    from django.utils import timezone

    from . import desk, lake, pipeline

    fetch = fetch or lake.fetch
    read_trail = read_trail or pipeline.read_trail
    read_rm_names = read_rm_names or pipeline.read_rm_names
    t0 = time.time()
    errors = {}

    book = desk.prepare_book(fetch(lake.BOOK_SQL))
    if book.empty:
        raise RuntimeError("The lake returned no Asset Finance accounts.")
    dates = desk.book_dates(book)
    acc = desk.accounts(book)
    branch_names = {int(c): n for c, n in zip(book["brn_code"], book["branch"])
                    if c == c and n and n != "Unknown"}

    def part(name, fn, empty):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001 - shown on that section of the page
            log.warning("asset finance: %s could not be read\n%s", name, traceback.format_exc())
            errors[name] = _err(exc)
            return empty

    trend = part("trend", lambda: desk.trend(fetch(lake.TREND_SQL)), [])
    loans = part("new_loans", lambda: desk.new_loans(fetch(lake.DRAWDOWNS_SQL), today),
                 {"months": [], "ytd_accounts": 0, "ytd_amount": 0.0, "accounts": []})
    apps = part("pipeline", lambda: pipeline.applications(read_trail(), branch_names, read_rm_names(), today), None)
    pipe = part("pipeline", lambda: pipeline.summary(apps, today), None) if apps is not None else None
    if pipe is None:
        pipe = {"ok": False, "error": errors.get("pipeline", "")}
    assets = part("assets", lambda: desk.assets(fetch(lake.ASSETS_SQL), apps, branch_names, today),
                  {"rows": [], "coverage": {}, "years": []})

    book_rows = {"by_product": desk.book_view(book, "product_desc"),
                 "by_segment": desk.book_view(book, "segment"),
                 "by_branch": desk.book_view(book, "branch")}
    return {
        "computed_at": timezone.now().isoformat(),
        "seconds": round(time.time() - t0, 1),
        "dates": dates,
        "sources": {
            "book": f"Core banking (Profits) daily loan snapshot of {dates['latest']}",
            "pipeline": ("iApply trail (iapply_loan_tat), newest action " + (pipe.get("newest_action") or "?")[:16]
                         .replace("T", " ")) if pipe.get("ok") else "iApply trail (iapply_loan_tat)",
            "assets": "iApply application master in the lake (b_cr_lamast)",
        },
        "errors": errors,
        "kpis": desk.kpis(book_rows["by_product"], acc, trend, loans, pipe),
        "book": book_rows,
        "accounts": desk.records(acc, desk.ACCOUNT_COLUMNS),
        "arrears": desk.arrears(acc),
        "trend": trend,
        "new_loans": loans,
        "pipeline": pipe,
        "assets": assets,
    }


def _read_and_keep():
    from django.core.cache import cache
    from django.db import connection

    try:
        data = compute()
        cache.set(CACHE_KEY, data, None)
        return data
    finally:
        cache.delete(LOCK_KEY)
        connection.close()


def _background():
    try:
        _read_and_keep()
    except Exception:  # noqa: BLE001 - the page keeps the last good read and says so
        log.exception("asset finance: background read failed")
        from django.core.cache import cache

        old = cache.get(CACHE_KEY)
        if old:
            cache.set(CACHE_KEY, {**old, "refresh_error": traceback.format_exc().strip().splitlines()[-1][:400]}, None)


def get(force=False):
    """The latest read -> (data, refreshing). Reads synchronously when there is
    none yet or ``force``; otherwise starts a read behind the page when stale."""
    from django.core.cache import cache
    from django.utils import timezone

    data = cache.get(CACHE_KEY)
    if force or data is None:
        cache.add(LOCK_KEY, 1, 600)
        try:
            data = compute()
        finally:
            cache.delete(LOCK_KEY)
        cache.set(CACHE_KEY, data, None)
        return data, False
    age = timezone.now() - dt.datetime.fromisoformat(data["computed_at"])
    if age > FRESH and cache.add(LOCK_KEY, 1, 600):
        threading.Thread(target=_background, name="asset-finance-read", daemon=True).start()
        return data, True
    return data, bool(cache.get(LOCK_KEY))
