"""Contact check: which of the segment's customers each RM contacted, and which not.

Team leaders asked (Dec 2026) to verify the contact reports RMs send them: pick
an RM and a period, see every customer allocated to that RM, contacted or not,
latest contact first.

A contact is a Feedback row logged by the customer's OWN allocated RM in the
period - the rule the RM's own Not Contacted list uses: another RM's call does
not make the customer contacted for this RM. The period defaults to this year,
as the Engagement report and the RM list count it.
"""
from __future__ import annotations

import csv
import datetime
import io

from django.http import HttpResponse
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.portfolio.models import Feedback

from . import legacy_queries as lq

MAX_PAGE = 500
COLUMNS = ("cust_id", "customer_name", "rm_name", "sales_code", "status",
           "last_contact_date", "contacts_in_period", "last_category", "last_lead",
           "last_product_type", "last_feedback", "total_deposit_balance", "total_loans")


def _day(value):
    if value is None:
        return None
    return value.date() if isinstance(value, datetime.datetime) else value


def _parse(value):
    try:
        return datetime.date.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


# Each RM's WHOLE book - the customers allocated to them now (latest allocation
# wins, as the RM's KPI tiles count it), whatever segment the customer itself
# carries. Filtering the book by the customer's own segment dropped most of an
# RM's customers: Faith Minoo (3950) logged contacts with 1,379 of her own
# customers this year, all in her book, and the check showed only a handful.
TEAM_BOOK_SQL = """
    SELECT b.cust_id AS id, b.cust_id, COALESCE(b.customer_name, pn.latin_surname) AS customer_name,
           b.sales_code, b.rm_name, pn.total_depost_balance, pn.total_loans
    FROM (
        SELECT DISTINCT ON (cust_id) cust_id, customer_name, sales_code, rm_name
        FROM retail_allocated_portfolio
        WHERE cust_id IS NOT NULL
        ORDER BY cust_id, updated_at DESC NULLS LAST, ctid DESC
    ) b
    LEFT JOIN hf_customer pn ON pn.cust_id = b.cust_id
    WHERE UPPER(TRIM(b.sales_code)) = ANY(%s)
"""


def team_codes(profile, segment):
    """The TL's RMs: those whose profile carries the TL's segment (as the RM
    Summary on the Feedback page counts them) plus any RM holding a customer of
    the segment, so nobody drops off the list."""
    from apps.portfolio.models import Profile

    codes = {c for c in Profile.objects.filter(segment=segment)
             .values_list("sales_code", flat=True) if c}
    codes |= {c.sales_code for c in lq.segment_customers_allocated(segment) if c.sales_code}
    return sorted({c.strip().upper() for c in codes if c.strip()})


def team_books(codes):
    from apps.portfolio.models import HfCustomer

    if not codes:
        return []
    return list(HfCustomer.objects.raw(TEAM_BOOK_SQL, [list(codes)]))


def build(book, feedback, date_from, date_to):
    """``book``: allocated customers (cust_id, customer_name, sales_code, rm_name,
    balances). ``feedback``: rows (cust_id, sales_code, date, category, lead,
    product_type, verbatim, id). Returns one row per customer."""
    latest, counts = {}, {}
    for f in feedback:
        day = _day(f["date"])
        if day is None or day < date_from or day > date_to:
            continue
        key = (int(f["cust_id"]), (f["sales_code"] or "").strip().upper())
        counts[key] = counts.get(key, 0) + 1
        best = latest.get(key)
        if best is None or (day, f["id"]) > (best[0], best[1]["id"]):
            latest[key] = (day, f)
    rows = []
    for c in book:
        code = (c.sales_code or "").strip().upper()
        key = (int(c.cust_id), code)
        hit = latest.get(key)
        f = hit[1] if hit else {}
        rows.append({
            "cust_id": c.cust_id, "customer_name": c.customer_name,
            "rm_name": c.rm_name, "sales_code": c.sales_code,
            "status": "Contacted" if hit else "Not contacted",
            "last_contact_date": hit[0].isoformat() if hit else None,
            "contacts_in_period": counts.get(key, 0),
            "last_category": f.get("category"), "last_lead": f.get("lead"),
            "last_product_type": f.get("product_type"), "last_feedback": f.get("verbatim"),
            "total_deposit_balance": getattr(c, "total_depost_balance", None),
            "total_loans": getattr(c, "total_loans", None),
        })
    # Latest contacts first; the not contacted after, biggest balances first.
    rows.sort(key=lambda r: -(r["total_deposit_balance"] or 0))
    rows.sort(key=lambda r: r["last_contact_date"] or "", reverse=True)  # stable
    return rows


def summarise(rows):
    by_rm = {}
    for r in rows:
        s = by_rm.setdefault(r["sales_code"] or "", {
            "sales_code": r["sales_code"], "rm_name": r["rm_name"],
            "customers": 0, "contacted": 0, "not_contacted": 0, "contacts": 0})
        s["customers"] += 1
        s["contacted" if r["status"] == "Contacted" else "not_contacted"] += 1
        s["contacts"] += r["contacts_in_period"]
    out = sorted(by_rm.values(), key=lambda s: (s["rm_name"] or "", s["sales_code"] or ""))
    for s in out:
        s["percent_contacted"] = round(s["contacted"] / s["customers"] * 100, 1) if s["customers"] else 0
    return out


def _download(rows, kind, name):
    """The whole filtered list, as the table's Export button asks for it."""
    heads = [c.replace("_", " ").title() for c in COLUMNS]
    if kind == "csv":
        out = io.StringIO()
        out.write("﻿")                      # Excel reads it as UTF-8
        w = csv.writer(out)
        w.writerow(heads)
        for r in rows:
            w.writerow(["" if r.get(c) is None else r.get(c) for c in COLUMNS])
        resp = HttpResponse(out.getvalue(), content_type="text/csv; charset=utf-8")
    else:
        from openpyxl import Workbook

        book = Workbook()
        sheet = book.active
        sheet.title = "Contact check"
        sheet.append(heads)
        for r in rows:
            sheet.append([r.get(c) for c in COLUMNS])
        buf = io.BytesIO()
        book.save(buf)
        resp = HttpResponse(buf.getvalue(), content_type=(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))
    resp["Content-Disposition"] = f'attachment; filename="{name}.{kind}"'
    return resp


@extend_schema(tags=["TL Portfolio — Feedback"])
class TlContactCheckView(APIView):
    """GET ``?rm=<sales_code>&status=contacted|not_contacted&date_from=&date_to=
    &search=&page=&page_size=`` (``download=csv|xlsx`` downloads the whole filtered list)."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        from .views import _get_profile, _segment

        profile = _get_profile(request.user)
        q = request.query_params
        today = timezone.localdate()
        date_from = _parse(q.get("date_from")) or today.replace(month=1, day=1)
        date_to = _parse(q.get("date_to")) or today
        if date_from > date_to:
            return Response({"detail": "The start date is after the end date."}, status=400)

        book = team_books(team_codes(profile, _segment(profile)))
        codes = {(c.sales_code or "").strip() for c in book if c.sales_code}
        feedback = list(Feedback.objects.filter(
            sales_code__in=codes, date__gte=date_from, date__lte=date_to,
        ).values("id", "cust_id", "sales_code", "date", "category", "lead",
                 "product_type", "verbatim"))
        rows = build(book, feedback, date_from, date_to)
        rms = summarise(rows)

        rm = (q.get("rm") or "").strip().upper()
        if rm:
            rows = [r for r in rows if (r["sales_code"] or "").strip().upper() == rm]
        status = (q.get("status") or "").strip().lower()
        if status == "contacted":
            rows = [r for r in rows if r["status"] == "Contacted"]
        elif status == "not_contacted":
            rows = [r for r in rows if r["status"] != "Contacted"]
        search = (q.get("search") or "").strip().lower()
        if search:
            rows = [r for r in rows if search in str(r["cust_id"])
                    or search in (r["customer_name"] or "").lower()]

        kind = (q.get("download") or q.get("export") or "").lower()
        if kind in ("csv", "xlsx"):
            return _download(rows, kind, f"contact_check_{rm or 'all'}_{date_from}_{date_to}")

        try:
            size = max(1, min(MAX_PAGE, int(q.get("page_size") or 50)))
            page = max(1, int(q.get("page") or 1))
        except ValueError:
            size, page = 50, 1
        shown = [s for s in rms if not rm or (s["sales_code"] or "").strip().upper() == rm]
        return Response({
            "date_from": date_from, "date_to": date_to,
            "count": len(rows),
            "contacted": sum(s["contacted"] for s in shown),
            "not_contacted": sum(s["not_contacted"] for s in shown),
            "rms": rms,
            "results": rows[(page - 1) * size: page * size],
        })
