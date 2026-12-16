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

from apps.gceo_dashboard.views import DIGITAL_CHANNELS, DIGITAL_WHERE_SQL

DIGITAL = ", ".join("'{}'".format(c) for c in DIGITAL_CHANNELS)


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

            w("\nWhat the chart counts (its exact filter), per month and channel, since 1 Jun 2026:")
            w(f"  {'month':12}{'channel':42}{'customers':>11}")
            cur.execute(f"""
                SELECT date_trunc('month', t.tmstamp)::date, t.chanel_description,
                       count(DISTINCT t.fk_customercust_id)
                FROM transaction_diary t
                WHERE t.tmstamp >= '2026-06-01' AND {DIGITAL_WHERE_SQL}
                GROUP BY 1, 2 ORDER BY 1, 2""")
            for m, ch, n in cur.fetchall():
                w(f"  {str(m):12}{ch[:40]:42}{n:>11,}")
            cur.execute(f"""
                SELECT date_trunc('month', t.tmstamp)::date, count(DISTINCT t.fk_customercust_id)
                FROM transaction_diary t
                WHERE t.tmstamp >= '2026-06-01' AND {DIGITAL_WHERE_SQL}
                GROUP BY 1 ORDER BY 1""")
            w("  The chart's bar (customers on any of the channels, once each):")
            for m, n in cur.fetchall():
                w(f"    {str(m):12}{n:>11,}")

            w("\nDigital-channel rows missing a column the chart requires, per month and channel:")
            w(f"  {'month':12}{'channel':42}{'rows':>11}{'no value_date':>15}{'no account':>12}"
              f"{'no product':>12}")
            cur.execute(f"""
                SELECT date_trunc('month', tmstamp)::date, chanel_description, count(*),
                       count(*) FILTER (WHERE value_date IS NULL),
                       count(*) FILTER (WHERE account_number IS NULL),
                       count(*) FILTER (WHERE product_description IS NULL)
                FROM transaction_diary
                WHERE tmstamp >= '2026-06-01' AND chanel_description IN ({DIGITAL})
                GROUP BY 1, 2 ORDER BY 1, 2""")
            for m, ch, n, nv, na, np_ in cur.fetchall():
                w(f"  {str(m):12}{ch[:40]:42}{n:>11,}{nv:>15,}{na:>12,}{np_:>12,}")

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
