"""Top deposit inflows and outflows on an RM's own book (svc.rm_top_movers).

daily_balance_movement is ETL-owned (managed = False), so it is created by
hand. Run against Postgres: the query uses FILTER and ``<> ALL(array)``.
"""
from datetime import datetime
from unittest import mock

from django.db import connection
from django.test import TestCase

from services import portfolio_service as svc

COLUMNS = ("cust_cif", "full_name", "rm_code", "customer_segment",
           "yester_1_bal", "yester_2_bal", "nov_26_bal", "dec_25_bal")


class TopMoversTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        with connection.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS daily_balance_movement")
            cur.execute("""CREATE TABLE daily_balance_movement (
                cust_cif integer, full_name text, rm_code text, customer_segment text,
                yester_1_bal numeric, yester_2_bal numeric, nov_26_bal numeric,
                dec_25_bal numeric)""")

    def setUp(self):
        rows = [
            # cust, name, rm, segment, y1, y2, nov, dec25
            (1, "GROWER", "EM3579 ", "MASS", 500, 450, 300, 100),     # +200 month, +400 year
            (1, "GROWER", "EM3579", "MASS", 100, 100, 100, 100),      # 2nd account, flat
            (2, "SHRINKER", "EM3579", "MASS", 50, 60, 400, 300),      # -350 month, -250 year
            (3, "NEW MONEY", "EM3579", "MASS", 80, 80, None, None),   # opened: +80 from 0
            (4, "CLOSED", "EM3579", "MASS", None, None, 90, 90),      # closed: -90 to 0
            (5, "INTERNAL", "EM3579", "INTERNAL ACCOUNTS", 9e9, 0, 0, 0),  # not customer money
            (6, "OTHER RM", "XX0001", "MASS", 9e9, 0, 0, 0),          # not this book
        ]
        with connection.cursor() as cur:
            cur.execute("TRUNCATE daily_balance_movement")
            cur.executemany(
                f"INSERT INTO daily_balance_movement ({', '.join(COLUMNS)}) "
                f"VALUES (%s,%s,%s,%s,%s,%s,%s,%s)", rows)

    def _run(self, period):
        with mock.patch.object(svc, "datetime") as dt, \
             mock.patch.object(svc, "_table_columns", return_value=set(COLUMNS)):
            dt.now.return_value = datetime(2026, 12, 11)
            return svc.rm_top_movers("EM3579", period)

    def test_month_against_the_last_closed_month_end(self):
        got = self._run("month")
        self.assertIsNone(got["problem"])
        self.assertEqual(got["base"], "30 November 2026")
        self.assertEqual(got["as_at"], "yesterday")
        self.assertEqual([(r["name"], r["movement"]) for r in got["inflows"]],
                         [("GROWER", 200.0), ("NEW MONEY", 80.0)])
        self.assertEqual([(r["name"], r["movement"]) for r in got["outflows"]],
                         [("SHRINKER", -350.0), ("CLOSED", -90.0)])
        grower = got["inflows"][0]
        self.assertEqual((grower["accounts"], grower["base_balance"], grower["balance"]),
                         (2, 400.0, 600.0))

    def test_year_against_last_december(self):
        got = self._run("year")
        self.assertEqual(got["base"], "31 December 2025")
        self.assertEqual(got["inflows"][0]["movement"], 400.0)
        self.assertEqual(got["outflows"][0]["movement"], -250.0)

    def test_day_against_the_day_before(self):
        got = self._run("day")
        self.assertEqual([(r["name"], r["movement"]) for r in got["inflows"]],
                         [("GROWER", 50.0)])
        self.assertEqual([(r["name"], r["movement"]) for r in got["outflows"]],
                         [("SHRINKER", -10.0)])

    def test_internal_accounts_and_other_books_are_left_out(self):
        names = {r["name"] for p in ("day", "month", "year")
                 for side in ("inflows", "outflows") for r in self._run(p)[side]}
        self.assertNotIn("INTERNAL", names)
        self.assertNotIn("OTHER RM", names)

    def test_no_day_movement_when_yesterday_has_not_loaded(self):
        with connection.cursor() as cur:
            cur.execute("UPDATE daily_balance_movement SET yester_1_bal = NULL")
        got = self._run("day")
        self.assertEqual(got["inflows"], [])
        self.assertIn("have not loaded", got["problem"])
        # The month still answers, from the day before.
        month = self._run("month")
        self.assertIsNone(month["problem"])
        self.assertIn("2 days ago", month["as_at"])
