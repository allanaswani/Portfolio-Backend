"""Read-only: what the CEO dashboard's Total Deposit Portfolio is made of.

    manage.py deposit_check

The CEO page's figure is the newest point of /ceo/monthly_movement/: for the
month in progress, the sum of ``yester_1_bal`` over every segment except
INTERNAL ACCOUNTS (left out by the endpoint) and VIRTUAL (left out by the
page), positive balances only (the endpoint's ``FILTER (WHERE > 0)``).

This prints that figure exactly as the endpoint computes it, then checks the
table under it for what would make it wrong:
  - rows with no segment (25 Nov 2026 the whole table loaded unsegmented),
  - an account on more than one row (counted twice),
  - accounts with a November balance and no yesterday balance (missing from
    the latest load rather than closed),
  - what each exclusion takes out (internal, virtual, overdrawn).

Changes nothing.
"""
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import connection

BN = Decimal("1e9")


def bn(v):
    return f"{(Decimal(v or 0) / BN):,.3f} bn"


class Command(BaseCommand):
    help = "Read-only breakdown of the CEO dashboard's Total Deposit Portfolio."

    def q(self, sql):
        with connection.cursor() as cur:
            cur.execute(sql)
            return cur.fetchall()

    def handle(self, *args, **opts):
        from apps.gceo_dashboard.views import _monthly_movement_sql

        w = self.stdout.write
        w("== 1. The figure, as /ceo/monthly_movement/ and the CEO page compute it ==")
        with connection.cursor() as cur:
            cur.execute(_monthly_movement_sql("daily_balance_movement"))
            cols = [c[0] for c in cur.description]
            rows = [dict(zip(cols, r)) for r in cur.fetchall()]
        total = Decimal(0)
        nov = Decimal(0)
        w(f"{'segment':32} {'yesterday (yester_1)':>22} {'Nov-26 month end':>20}")
        for r in sorted(rows, key=lambda r: -(r.get("yester_1_bal") or 0)):
            seg = r["customer_segment"]
            y1 = r.get("yester_1_bal") or 0
            n = r.get("nov_26") or 0
            mark = "  (left out by the page)" if seg == "VIRTUAL" else ""
            w(f"{seg:32} {bn(y1):>22} {bn(n):>20}{mark}")
            if seg != "VIRTUAL":
                total += Decimal(y1)
                nov += Decimal(n)
        w(f"{'TOTAL DEPOSIT PORTFOLIO':32} {bn(total):>22} {bn(nov):>20}")

        w("\n== 2. The table under it: daily_balance_movement ==")
        (n_rows, n_acc, n_null_acc), = self.q(
            "select count(*), count(distinct acc_num), count(*) filter (where acc_num is null) "
            "from daily_balance_movement")
        w(f"rows {n_rows:,}   distinct accounts {n_acc:,}   rows with no account number {n_null_acc:,}")

        (dup_acc, dup_rows, dup_bal), = self.q("""
            select count(*), coalesce(sum(n), 0), coalesce(sum(extra), 0) from (
                select acc_num, count(*) n,
                       sum(greatest(yester_1_bal, 0)) - max(greatest(yester_1_bal, 0)) extra
                from daily_balance_movement where acc_num is not null
                group by acc_num having count(*) > 1) d""")
        w(f"accounts on more than one row: {dup_acc:,} ({dup_rows:,} rows); "
          f"balance counted more than once: {bn(dup_bal)}")

        (null_rows, null_bal, all_bal), = self.q("""
            select count(*) filter (where segment_code is null),
                   coalesce(sum(yester_1_bal) filter (where segment_code is null and yester_1_bal > 0), 0),
                   coalesce(sum(yester_1_bal) filter (where yester_1_bal > 0), 0)
            from daily_balance_movement""")
        share = (Decimal(null_bal) / Decimal(all_bal) * 100) if all_bal else Decimal(0)
        w(f"rows with no segment_code: {null_rows:,}, holding {bn(null_bal)} "
          f"({share:.2f}% of all positive balances; the load refuses above 5%)")

        w("\nWhat each exclusion takes out of yesterday's balances:")
        for label, where in (
                ("INTERNAL ACCOUNTS (endpoint)", "customer_segment = 'INTERNAL ACCOUNTS' and yester_1_bal > 0"),
                ("VIRTUAL (page)", "customer_segment = 'VIRTUAL' and yester_1_bal > 0"),
                ("overdrawn, below zero (endpoint)", "yester_1_bal < 0")):
            (cnt, s), = self.q(f"select count(*), coalesce(sum(yester_1_bal), 0) "
                               f"from daily_balance_movement where {where}")
            w(f"  {label:34} {cnt:>9,} accounts  {bn(s):>14}")

        (gone, gone_bal), = self.q("""
            select count(*), coalesce(sum(nov_26_bal), 0) from daily_balance_movement
            where nov_26_bal > 0 and coalesce(yester_1_bal, 0) = 0
              and coalesce(customer_segment, '') not in ('INTERNAL ACCOUNTS', 'VIRTUAL')""")
        w(f"\naccounts with a Nov-26 balance and none yesterday: {gone:,}, "
          f"Nov-26 balance {bn(gone_bal)} (closed, emptied, or missing from the load)")
        (new_acc, new_bal), = self.q("""
            select count(*), coalesce(sum(yester_1_bal), 0) from daily_balance_movement
            where yester_1_bal > 0 and coalesce(nov_26_bal, 0) = 0
              and coalesce(customer_segment, '') not in ('INTERNAL ACCOUNTS', 'VIRTUAL')""")
        w(f"accounts with a balance yesterday and none at Nov-26: {new_acc:,}, {bn(new_bal)}")

        (y2,), = self.q("select coalesce(sum(yester_2_bal) filter (where yester_2_bal > 0 "
                        "and coalesce(customer_segment, '') not in ('INTERNAL ACCOUNTS', 'VIRTUAL')), 0) "
                        "from daily_balance_movement")
        w(f"\nthe day before (yester_2) on the same rules: {bn(y2)}; "
          f"day-on-day change {bn(total - Decimal(y2))}")
        w("\nNothing was changed.")
