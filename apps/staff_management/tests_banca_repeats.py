"""insurance_policies: a second premium on one policy counts; only an exact repeat is dropped.

Every bancassurance reader kept one row per R-number + start date. On 2 Dec 2026 that dropped 17 rows of 2026
business worth 7,051,516 paid, none of them repeats: life policies with a second premium on the same policy and
day (life251 Imarika 300,000 + 700,000). The readers now drop a row only when R-number, start date, policy,
product, premiums, paid, seller and code all match.
"""

import datetime

from django.db import connection
from django.test import TestCase

from . import banca_live_feeds


def _insert(r_number, policy, product, premium, seller="Edwin Nyakundi Ombati", code="EO4183"):
    with connection.cursor() as cur:
        cur.execute(
            "INSERT INTO insurance_policies "
            "(r_number, policy_no, product, premiums, paid, sales_person, code, insured, year, month, "
            " starting_date, updated_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())",
            [r_number, policy, product, premium, premium, seller, code, "A Customer", "2026", "Oct",
             datetime.date(2026, 10, 6)])


class RepeatTests(TestCase):

    def test_a_second_premium_counts_and_an_exact_repeat_does_not(self):
        _insert("life251", "1035146578", "IMARIKA", 300_000)
        _insert("life251", "1035146578", "IMARIKA", 700_000)    # a second premium: counts
        _insert("life9", "100242800", "NAWIRI", 5_000)
        _insert("life9", "100242800", "NAWIRI", 5_000)          # loaded twice: counted once
        frame = banca_live_feeds._policies(datetime.date(2026, 11, 30))
        self.assertEqual(len(frame), 3)
        self.assertEqual(sorted(frame["paid_premiums"].tolist()), [5_000, 300_000, 700_000])
