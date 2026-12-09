"""Why an RM's "Total Revenue" tile reads what it does: the five parts the
tile adds up (TotalSummaryView = portfolio_rm_revenue + YTD FTP + YTD loan
loss), and the customers behind the biggest negatives.

    manage.py rm_revenue_breakdown SMW1234
    manage.py rm_revenue_breakdown "stephen mwenda"
"""
from django.core.management.base import BaseCommand, CommandError
from django.db import connection


class Command(BaseCommand):
    help = "Break an RM's Total Revenue tile into its parts. Reads only."

    def add_arguments(self, parser):
        parser.add_argument("who", help="Sales code, or a name on the RM roster.")
        parser.add_argument("--top", type=int, default=5)

    def handle(self, **o):
        from services import portfolio_service as svc

        who = o["who"].strip()
        code = who.replace(" ", "").upper()
        with connection.cursor() as cur:
            cur.execute("SELECT 1 FROM portfolio_rm_revenue WHERE UPPER(TRIM(sales_code)) = %s LIMIT 1",
                        [code])
            if cur.fetchone() is None:
                cur.execute("""SELECT DISTINCT sales_code, staff_name FROM branch_final_employee_dmc_data
                               WHERE LOWER(staff_name) LIKE %s""", [f"%{who.lower()}%"])
                found = cur.fetchall()
                if len(found) != 1:
                    lines = "\n".join(f"  {c}  {n}" for c, n in found[:12]) or "  (nobody)"
                    raise CommandError(f"{who!r}: give one sales code.\n{lines}")
                code = found[0][0].strip().upper()

        rows = svc.rm_revenue(code)
        parts = {}
        for r in rows:
            k = str(r.get("income_category"))
            parts[k] = parts.get(k, 0.0) + float(r.get("value") or 0)
        total = sum(parts.values())
        w = self.stdout.write
        w(f"{code}  Total Revenue tile = {total:,.0f}")
        for k, v in sorted(parts.items(), key=lambda kv: kv[1]):
            w(f"  {k:<20} {v:>16,.0f}")

        # The customers behind the two computed parts, worst first.
        top = o["top"]
        with connection.cursor() as cur:
            cur.execute(f"""
                WITH vp AS ({svc.RM_BOOK})
                SELECT ftp.cust_cif, SUM(ftp.total_ftp) v FROM cust_monthly_ftp ftp
                JOIN vp ON ftp.cust_cif = vp.cust_id
                WHERE ftp.current_year = EXTRACT(YEAR FROM CURRENT_DATE)
                GROUP BY 1 ORDER BY 2 LIMIT %s""", [code, top])
            ftp = cur.fetchall()
            cur.execute(f"""
                WITH vp AS ({svc.RM_BOOK})
                SELECT l.cust_code_strategy, -SUM(COALESCE(l.pl_charge,0)-COALESCE(l.int_adj,0)) v
                FROM loans_mom_ifrs_movement l JOIN vp ON l.cust_code_strategy::int = vp.cust_id
                WHERE EXTRACT(YEAR FROM eom_date) = EXTRACT(YEAR FROM CURRENT_DATE)
                  AND l.cust_code_strategy ~ '^[0-9]+$'
                GROUP BY 1 ORDER BY 2 LIMIT %s""", [code, top])
            ll = cur.fetchall()
        w(f"  most negative FTP customers: " + ", ".join(f"{c} {float(v or 0):,.0f}" for c, v in ftp))
        w(f"  most negative loan-loss customers: " + ", ".join(f"{c} {float(v or 0):,.0f}" for c, v in ll))
