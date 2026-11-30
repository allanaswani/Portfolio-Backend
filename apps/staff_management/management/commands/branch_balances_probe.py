"""Branch deposit and loan balances at a month end from Postgres, under each
candidate branch grouping and filter - to be set beside Finance's Branch
Accounts "Published Amounts EOM" (Deposit_Branch / Loan_Branch 2026).

    python manage.py branch_balances_probe --month 2026-10

Read-only; prints totals per branch only.
"""
import datetime

from django.core.management.base import BaseCommand
from django.db import connection, transaction

MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


def _columns(table):
    with connection.cursor() as cur:
        cur.execute("SELECT column_name FROM information_schema.columns WHERE table_name = %s",
                    [table])
        return [r[0] for r in cur.fetchall()]


def _rows(sql, params=None):
    with transaction.atomic(), connection.cursor() as cur:
        cur.execute("SET LOCAL statement_timeout = 300000")
        cur.execute(sql, params or [])
        return cur.fetchall()


class Command(BaseCommand):
    help = "Branch balances at a month end from Postgres, per candidate grouping."

    def add_arguments(self, parser):
        parser.add_argument("--month", default="2026-10")

    def handle(self, *args, **opts):
        y, m = (int(x) for x in opts["month"].split("-"))
        col = f"{MONTHS[m - 1]}_{y % 100:02d}_bal"
        w = self.stdout.write
        for table in ("daily_balance_movement", "loan_daily_balance_movement"):
            cols = _columns(table)
            if col not in cols:
                w(f"\n{table}: no column {col} (columns: {', '.join(c for c in cols if 'bal' in c)[:300]})")
                continue
            n = _rows(f"SELECT COUNT(*), COUNT({col}) FROM {table}")[0]
            w(f"\n=== {table}.{col}: {n[0]:,} rows, {n[1]:,} with a figure")
            groupings = []
            for c in ("brn_code", "branch_code", "branch", "branch_name", "unit_code",
                      "monitoring_unit", "account_branch", "opening_branch"):
                if c in cols:
                    groupings.append((f"{table}.{c}", f"t.{c}::text", ""))
            groupings.append(("hf_customer.branch (the branch pages' rule)", "h.branch::text",
                              "JOIN hf_customer h ON h.cust_id = t.cust_cif"))
            for label, key, join in groupings:
                for filt, where in (
                        ("all rows", "TRUE"),
                        ("internal/virtual out, positive only",
                         "COALESCE(t.customer_segment,'') NOT IN ('INTERNAL ACCOUNTS','VIRTUAL') "
                         f"AND t.{col} > 0" if "customer_segment" in cols else f"t.{col} > 0")):
                    try:
                        rows = _rows(f"SELECT {key}, SUM(ABS(t.{col})) FROM {table} t {join} "
                                     f"WHERE {where} GROUP BY 1 ORDER BY 1")
                    except Exception as exc:  # noqa: BLE001
                        w(f"  [{label} | {filt}] not read ({type(exc).__name__})")
                        continue
                    w(f"  [{label} | {filt}]")
                    for k, v in rows:
                        w(f"    {str(k)[:30]:30} {float(v or 0):>20,.0f}")
