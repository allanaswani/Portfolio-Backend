"""How much of Credit's restructured listing iApply already holds - read only.

iApply's status trail (iapply_loan_tat, loaded from the iApply SQL Server) has
"DCR/MRC Processing  Restructure for approval" steps with the application, the
customer and the loan account. This lists those applications and matches them
to Credit's listing, by loan account and by customer, within 3 months of the
listed restructure month. Nothing is written.

    python manage.py restructure_sources
    python manage.py restructure_sources --file /app/etl_attachments/restructured_listing/<file>.ods

The listing is the newest one uploaded on the page; else --file; else the
newest file in <ETL_ATTACHMENTS_DIR>/restructured_listing/.
"""
import datetime as dt
import os
import re
from collections import Counter, defaultdict

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import connection, transaction

WINDOW_DAYS = 92
TS = "~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}'"
TRAIL_SQL = """
SELECT "ApplicationId"::text AS app,
       MAX(TRIM(COALESCE("Customerid"::text, ''))) AS cust,
       MAX(TRIM(COALESCE("LoanAccount"::text, ''))) AS loan_account,
       MAX(TRIM(COALESCE("Product"::text, ''))) AS product,
       MIN(CASE WHEN ("StatusFrom" ILIKE '%%restructur%%' OR "StatusTo" ILIKE '%%restructur%%')
                 AND "ActionDate"::text {ts} THEN "ActionDate"::text::timestamp END) AS first_step,
       (ARRAY_AGG("StatusTo" ORDER BY "ActionDate"::text DESC))[1] AS last_status
FROM iapply_loan_tat
WHERE "ApplicationId" IN (SELECT "ApplicationId" FROM iapply_loan_tat
                          WHERE "StatusFrom" ILIKE '%%restructur%%' OR "StatusTo" ILIKE '%%restructur%%')
GROUP BY "ApplicationId"
""".format(ts=TS)
STEPS_SQL = """
SELECT TRIM("StatusFrom") AS step, COUNT(*) AS n, COUNT(DISTINCT "ApplicationId") AS apps
FROM iapply_loan_tat WHERE "StatusFrom" ILIKE '%%restructur%%' OR "StatusTo" ILIKE '%%restructur%%'
GROUP BY 1 ORDER BY 2 DESC LIMIT 15
"""


def digits(value):
    """'0040012345', 40012345.0, ' 40012345 ' -> '40012345'."""
    text = str(value or "").strip()
    if re.fullmatch(r"\d+\.0+", text):
        text = text.split(".")[0]
    return re.sub(r"\D", "", text).lstrip("0")


class Command(BaseCommand):
    help = "Measure how much of Credit's restructured listing iApply's trail holds (read only)."

    def add_arguments(self, parser):
        parser.add_argument("--file", help="a listing file, when none has been uploaded on the page")

    def listing(self, path):
        from apps.credit_alm import vintage
        from apps.credit_alm.models import RestructureListing

        if path:
            ev, _ = vintage.read_listing_file(path)
            return ev, path
        up = RestructureListing.objects.order_by("-uploaded_at").first()
        if up:
            return vintage.listing_data(up).events, "uploaded on the page: " + up.file_name
        folder = os.path.join(getattr(settings, "ETL_ATTACHMENTS_DIR", ""), "restructured_listing")
        files = sorted((os.path.join(folder, f) for f in os.listdir(folder)
                        if f.lower().endswith((".ods", ".xlsx", ".csv"))),
                       key=os.path.getmtime) if os.path.isdir(folder) else []
        if files:
            ev, _ = vintage.read_listing_file(files[-1])
            return ev, files[-1]
        return None, "none found (not uploaded, no --file, nothing in {})".format(folder)

    def handle(self, *args, **opts):
        out = self.stdout.write
        with transaction.atomic(), connection.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout = 120000")
            cur.execute(STEPS_SQL)
            steps = cur.fetchall()
            cur.execute(TRAIL_SQL)
            apps = cur.fetchall()
        out("iApply trail steps naming a restructure:")
        for step, n, a in steps:
            out("  {} | {} rows | {} applications".format(step, n, a))
        apps = [dict(zip(("app", "cust", "loan_account", "product", "first_step", "last_status"), r)) for r in apps]
        dated = [a for a in apps if a["first_step"]]
        out("restructure applications in iApply: {} ({} with a date, {} with a loan account)".format(
            len(apps), len(dated), sum(1 for a in apps if digits(a["loan_account"]))))
        out("  by year of the restructure step: {}".format(
            sorted(Counter(a["first_step"].year for a in dated).items())))
        out("  latest status: {}".format(Counter((a["last_status"] or "").strip() for a in apps).most_common(8)))
        if dated:
            out("  first {} / last {}".format(min(a["first_step"] for a in dated).date(),
                                              max(a["first_step"] for a in dated).date()))

        ev, source = self.listing(opts.get("file"))
        out("Credit's listing: {}".format(source))
        if ev is None:
            return
        events = [(str(r.account), r.restructure_month) for r in ev.itertuples()]
        out("  {} events on {} accounts".format(len(events), len({a for a, _ in events})))

        # listed account -> customer, from the lake's month-end loans
        from apps.credit_alm import lake, vintage

        accts = ", ".join("'{}'".format(a) for a in sorted({a for a, _ in events}))
        y0 = min(m for _, m in events).year - 1
        cust = vintage._lower(lake.fetch(vintage.CUSTOMERS_SQL.format(y0=y0, accounts=accts)))
        cust_of = {str(r.account): digits(r.cust_id) for r in cust.itertuples() if digits(r.cust_id)}
        out("  listed accounts with a customer in eom_loans: {}".format(len(cust_of)))

        by_acc, by_cust = defaultdict(list), defaultdict(list)
        for a in dated:
            day = a["first_step"].date()
            if digits(a["loan_account"]):
                by_acc[digits(a["loan_account"])].append((day, a["app"]))
            if digits(a["cust"]):
                by_cust[digits(a["cust"])].append((day, a["app"]))

        def near(rows, month):
            return {app for day, app in rows if abs((day - month).days) <= WINDOW_DAYS}

        hit_acc = hit_cust = hit_any = 0
        used = set()
        per_year = defaultdict(lambda: [0, 0])
        for acc, month in events:
            a = near(by_acc.get(acc, []), month)
            c = near(by_cust.get(cust_of.get(acc, ""), []), month)
            hit_acc += bool(a)
            hit_cust += bool(c)
            hit_any += bool(a or c)
            used |= a | c
            per_year[month.year][0] += 1
            per_year[month.year][1] += bool(a or c)
        n = len(events) or 1
        out("Matched within {} days of the listed month:".format(WINDOW_DAYS))
        out("  by loan account: {} of {} ({:.1%})".format(hit_acc, len(events), hit_acc / n))
        out("  by customer:     {} of {} ({:.1%})".format(hit_cust, len(events), hit_cust / n))
        out("  either:          {} of {} ({:.1%})".format(hit_any, len(events), hit_any / n))
        for y in sorted(per_year):
            t, h = per_year[y]
            out("    {}: {} of {}".format(y, h, t))
        first = min(m for _, m in events)
        extra = [a for a in dated if a["app"] not in used and a["first_step"].date() >= first]
        out("iApply restructure applications from {} NOT matched to the listing: {}".format(first, len(extra)))
        out("  their latest status: {}".format(Counter((a["last_status"] or "").strip() for a in extra).most_common(8)))
