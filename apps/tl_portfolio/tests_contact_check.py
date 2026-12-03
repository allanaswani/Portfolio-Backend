"""Team leaders verify RMs' contact reports: per customer, contacted by their own
RM in the period or not, latest first."""
import datetime
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.portfolio.models import Feedback

from . import contact_check, views

D = datetime.date


def cust(cid, code, bal=0):
    return SimpleNamespace(cust_id=cid, customer_name=f"C{cid}", sales_code=code,
                           rm_name=f"RM {code}", total_depost_balance=bal, total_loans=0)


BOOK = [cust(1, "AAA", 10), cust(2, "AAA", 50), cust(3, "BBB", 5), cust(4, "BBB", 99)]


class ContactCheckTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(get_user_model().objects.create_user("tl", password="x"))

    def fb(self, cid, code, day, cat="Sales"):
        Feedback.objects.create(cust_id=cid, sales_code=code, date=day, category=cat,
                                product_type="Deposit", lead="Active", verbatim=f"note {cid} {day}")

    def get(self, **params):
        with patch.object(views, "_get_profile", return_value=SimpleNamespace(segment="X")), \
                patch.object(contact_check, "team_codes", return_value=["AAA", "BBB"]),                 patch.object(contact_check, "team_books", return_value=BOOK):
            return self.client.get("/tl_portfolio/contact_check/", params)

    def test_own_rm_in_period_counts_latest_first_with_latest_note(self):
        self.fb(1, "AAA", D(2026, 3, 1))
        self.fb(1, "AAA", D(2026, 11, 20), cat="NPS")
        self.fb(3, "BBB", D(2026, 6, 1))
        self.fb(2, "BBB", D(2026, 7, 1))        # another RM's call: not contacted for AAA
        self.fb(4, "BBB", D(2025, 12, 31))      # before the period
        r = self.get(date_from="2026-01-01", date_to="2026-12-31").data
        got = [(x["cust_id"], x["status"], x["last_contact_date"]) for x in r["results"]]
        self.assertEqual(got, [(1, "Contacted", "2026-11-20"), (3, "Contacted", "2026-06-01"),
                               (4, "Not contacted", None), (2, "Not contacted", None)])
        self.assertEqual(r["results"][0]["last_category"], "NPS")
        self.assertEqual(r["results"][0]["contacts_in_period"], 2)
        self.assertEqual((r["contacted"], r["not_contacted"]), (2, 2))

    def test_filters_by_rm_and_status_and_downloads(self):
        self.fb(1, "AAA", D(2026, 3, 1))
        r = self.get(rm="aaa", status="not_contacted", date_from="2026-01-01",
                     date_to="2026-12-31").data
        self.assertEqual([x["cust_id"] for x in r["results"]], [2])
        self.assertEqual((r["contacted"], r["not_contacted"]), (1, 1))
        csv_ = self.get(rm="AAA", download="csv", date_from="2026-01-01", date_to="2026-12-31")
        self.assertEqual(len(csv_.content.decode("utf-8-sig").strip().splitlines()), 3)
        xlsx = self.get(rm="AAA", download="xlsx", date_from="2026-01-01", date_to="2026-12-31")
        self.assertTrue(xlsx.content.startswith(b"PK"))

    def test_bad_range_is_refused(self):
        self.assertEqual(self.get(date_from="2026-05-01", date_to="2026-04-01").status_code, 400)


class TeamCodesTests(TestCase):
    def test_profiles_of_the_segment_and_holders_of_its_customers_both_count(self):
        from apps.portfolio.models import Profile
        u = get_user_model().objects.create_user("rm1", password="x")
        Profile.objects.filter(user=u).update(segment="X", sales_code=" fm4424 ") or             Profile.objects.get_or_create(user=u, defaults={"segment": "X", "sales_code": " fm4424 "})
        with patch.object(contact_check.lq, "segment_customers_allocated",
                          return_value=[cust(1, "3950"), cust(2, None)]):
            got = contact_check.team_codes(None, "X")
        self.assertEqual(got, ["3950", "FM4424"])
