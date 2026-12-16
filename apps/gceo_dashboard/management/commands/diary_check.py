"""Read-only: why "Digital Banking Activity" on the CEO page stops where it does.

    manage.py diary_check

The chart is /ceo/customers_active_digital_channles_month_on_month/: distinct
customers per month of ``tmstamp`` in transaction_diary, over the last 366
days, on three digital channels and a list of transaction types, the month in
progress left out. This prints, per month, what transaction_diary holds and
what survives each of those filters, plus any rows dated in year 0026 or other
impossible years (the 19:00 Oracle job wrote trx_date as year 0026 from
mid-September 2026).

Changes nothing.
"""
from django.core.management.base import BaseCommand
from django.db import connection

DIGITAL = ("'ESB - ENTERPRISE SERVICE BUS','KOCELA - SUBSCRIBER AND PAYMENT CHANNEL','INTERNET'")


class Command(BaseCommand):
    help = "Read-only month-by-month check of transaction_diary behind the CEO digital chart."

    def handle(self, *args, **opts):
        w = self.stdout.write
        with connection.cursor() as cur:
            # transaction_diary is ~92 GB: every query is bounded to rows stamped
            # since 1 Jun 2026, the window the chart's months come from.
            cur.execute("SELECT max(tmstamp) FROM transaction_diary WHERE tmstamp >= '2026-06-01'")
            w(f"newest tmstamp: {cur.fetchone()[0]}")

            w("\nPer month of tmstamp, since 1 Jun 2026:")
            w(f"{'month':10}{'rows':>12}{'digital rows':>14}{'digital, all filters but types':>32}"
              f"{'digital customers':>19}")
            cur.execute(f"""
                SELECT date_trunc('month', tmstamp)::date AS m,
                       count(*),
                       count(*) FILTER (WHERE chanel_description IN ({DIGITAL})),
                       count(*) FILTER (WHERE chanel_description IN ({DIGITAL})
                                          AND value_date IS NOT NULL AND account_number IS NOT NULL
                                          AND product_description IS NOT NULL),
                       count(DISTINCT fk_customercust_id) FILTER (WHERE chanel_description IN ({DIGITAL}))
                FROM transaction_diary
                WHERE tmstamp >= '2026-06-01'
                GROUP BY 1 ORDER BY 1""")
            for m, n, dig, dig_f, cust in cur.fetchall():
                w(f"{str(m):10}{n:>12,}{dig:>14,}{dig_f:>32,}{cust:>19,}")

            w("\nThe same rows by month of tmstamp x month of trx_date (a year 0026 shows here):")
            cur.execute("""
                SELECT date_trunc('month', tmstamp)::date, date_trunc('month', trx_date)::date, count(*)
                FROM transaction_diary
                WHERE tmstamp >= '2026-06-01'
                GROUP BY 1, 2 ORDER BY 1, 2""")
            for m, t, n in cur.fetchall():
                w(f"  tmstamp {str(m):12} trx_date {str(t):12}{n:>12,}")

            w("\nChannel names, rows stamped since 1 Oct 2026:")
            cur.execute("""
                SELECT coalesce(chanel_description, '(null)'), count(*)
                FROM transaction_diary
                WHERE tmstamp >= '2026-10-01'
                GROUP BY 1 ORDER BY 2 DESC LIMIT 15""")
            for name, n in cur.fetchall():
                w(f"  {name[:60]:60}{n:>12,}")
        w("\nNothing was changed.")
