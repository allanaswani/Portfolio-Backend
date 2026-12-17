"""Why are Portfolio Coverage, NPS and Weighted TAT blank on this card?

    manage.py card_gaps SM1234
    manage.py card_gaps SM1234 --month 2026-11

Those three lines are not read from the warehouse, so card_doctor does not
cover them:

* Portfolio Coverage (engagement) and NPS come from the CX survey
  (cx_rm_metric), keyed on the RM's NAME as CX spell it. A blank line is an RM
  CX did not survey, or a name that matched nobody on the roster.
* Weighted TAT comes from weighted_tat_scores, written every morning by the
  ETL weighted_tat_dashboard.py. It writes a row for every code on
  branch_employee_dmc_data whose staff_role is in its role list, so a blank
  line is a month the ETL did not save, a code missing from that roster, or a
  role the ETL does not score.

This prints the facts that tell those apart. Read-only.
"""
import calendar
import datetime

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

#: weighted_tat_dashboard.py TABLES keys, verbatim (ETL master, Dec 2026). A
#: role not here gets no Weighted TAT row at all.
ETL_ROLES = {
    "DIASPORA RM", "DIASPORA ARM", "CLIENT SERVICE MANAGER",
    "MORTGAGE ARM", "MORTGAGE RM",
    "BB RM", "BB ARM", "BB BBC", "SME RM", "SME ARM", "SME BBC",
    "ULTI RM", "ULTIMATE RM", "PB RM", "PB ARM", "PB BBC",
}


def _key(value):
    return str(value or "").replace(" ", "").upper()


def _digits(value):
    return "".join(ch for ch in str(value or "") if ch.isdigit())


class Command(BaseCommand):
    help = "Why the CX and Weighted TAT lines on one card are blank."

    def add_arguments(self, parser):
        parser.add_argument("sales_code")
        parser.add_argument("--month", help="YYYY-MM, the card's month; default last month")

    def handle(self, *args, **opts):
        from apps.staff_management import cx_metrics, weighted_tat
        from apps.staff_management.models import BranchEmployeeDmcData, CxRmMetric

        today = datetime.date.today()
        if opts["month"]:
            try:
                first = datetime.datetime.strptime(opts["month"], "%Y-%m").date()
            except ValueError:
                raise CommandError("--month is YYYY-MM")
        else:
            first = (today.replace(day=1) - datetime.timedelta(days=1)).replace(day=1)
        last = first.replace(day=calendar.monthrange(first.year, first.month)[1])
        code = _key(opts["sales_code"])
        w = self.stdout.write

        # ── roster ─────────────────────────────────────────────────────────
        w(f"\n{code}  -  card for {first:%B %Y}")
        w("\nROSTER (branch_employee_dmc_data, what the Weighted TAT ETL reads)")
        rows = [r for r in BranchEmployeeDmcData.objects.values(
                    "sales_code", "staff_name", "staff_role", "staff_branch", "active")
                if _key(r["sales_code"]) == code]
        names = set()
        if rows:
            for r in sorted(rows, key=lambda r: -(r["active"] or 0)):
                role = str(r["staff_role"] or "").strip().upper()
                names.add(r["staff_name"] or "")
                w(f"  {r['staff_name']} · role {role!r} · {r['staff_branch']} · active {r['active']}"
                  f"  -> Weighted TAT ETL scores this role: {'YES' if role in ETL_ROLES else 'NO'}")
        else:
            w("  not on this roster, so the Weighted TAT ETL writes no row for this code")
            near = sorted({(r["sales_code"], r["staff_name"], r["staff_role"])
                           for r in BranchEmployeeDmcData.objects.values(
                               "sales_code", "staff_name", "staff_role")
                           if _digits(code) and _digits(r["sales_code"]) == _digits(code)})
            for c, n, role in near:
                w(f"    same digits: {c} {n} ({role})")
                names.add(n or "")

        # ── CX survey ──────────────────────────────────────────────────────
        w("\nCX SURVEY (Portfolio Coverage and NPS)")
        cov = cx_metrics.coverage()
        w(f"  periods loaded: {', '.join(cov['periods']) or 'none'}")
        period = cx_metrics.latest_period(as_at=last)
        w(f"  period this card reads: {period or 'none had closed by ' + f'{last:%d %b %Y}'}")
        mine = list(CxRmMetric.objects.filter(sales_code__iexact=code)
                    .order_by("period").values_list("period", "rm_name", "contactability",
                                                    "csat", "full_marks"))
        if mine:
            for p, n, c, s, f in mine:
                w(f"  {p}: {n!r} contactability {c} csat {s}{' full marks' if f else ''}")
        else:
            w("  this code is on no CX row in any period")
        if period:
            words = {part for n in names for part in cx_metrics.fold_name(n).split() if len(part) > 2}
            found = cx_metrics.coverage(period)
            w(f"  {period}: {found['rm_rows']} RM rows, {found['matched']} matched to a code, "
              f"{len(found['unmatched'])} unmatched")
            like = [(n, c) for n, c in CxRmMetric.objects.filter(period=period)
                    .values_list("rm_name", "sales_code")
                    if words & set(cx_metrics.fold_name(n).split())]
            for n, c in like:
                w(f"    name sharing a word with the roster name: {n!r} -> {c or 'NO CODE'}")
            if not like:
                w("    no name in this period shares a word with the roster name")
            for n in found["unmatched"]:
                w(f"    unmatched in {period}: {n!r}")

        # ── Weighted TAT ───────────────────────────────────────────────────
        w("\nWEIGHTED TAT (weighted_tat_scores, written by the ETL)")
        try:
            with transaction.atomic(), connection.cursor() as cur:
                cur.execute("SELECT report_month, COUNT(*), MAX(computed_at) FROM weighted_tat_scores "
                            "WHERE kind = 'person' GROUP BY report_month "
                            "ORDER BY report_month DESC LIMIT 4")
                months = cur.fetchall()
                cur.execute("SELECT report_month, role, weighted_score FROM weighted_tat_scores "
                            "WHERE kind = 'person' AND key = %s ORDER BY report_month DESC LIMIT 4",
                            [code])
                theirs = cur.fetchall()
        except Exception as exc:  # noqa: BLE001 - the reason is the answer
            w(f"  table not readable: {exc}")
            months, theirs = [], []
        for m, n, at in months:
            w(f"  {m:%b %Y}: {n} people, last written {at}")
        if not months:
            w("  no months saved")
        for m, role, s in theirs:
            w(f"  this code, {m:%b %Y}: {role} -> {s}")
        if months and not theirs:
            w("  this code has no row in any saved month")
        w(f"  card's figure for {first:%b %Y}: {weighted_tat.score(first, code=code)}")
        w("")
