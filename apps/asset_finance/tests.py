import datetime as dt
import io
from unittest import mock

import pandas as pd
from django.contrib.auth.models import Group, User
from django.core.cache import cache
from django.test import TestCase
from rest_framework.test import APIClient

from . import desk, lake, pipeline, snapshot

D = dt.date
TODAY = D(2026, 12, 17)


def book_frame():
    base = dict(cust_id=1, prod_id=40005, product_desc="ASSET FINANCE", brn_code=100, branch="HEAD OFFICE",
                ccy="LCY", segment="SMALL ENTERPRISES", grade_name="Performing", loan_status=1, next_due=None,
                first_drawdown=D(2026, 3, 1), first_drawdown_amount=1e6, collector="A",
                d_ye=D(2025, 12, 31), d_mon=D(2026, 11, 30), d_now=D(2026, 12, 15))
    rows = [
        dict(base, account="1", customer_name="One", bal_ye=900.0, bal_mon=1000.0, bal_now=1100.0, dpd=0, grade=1),
        dict(base, account="2", customer_name="Two", bal_ye=0.0, bal_mon=500.0, bal_now=400.0, dpd=45, grade=2),
        dict(base, account="3", customer_name="Three", bal_ye=300.0, bal_mon=300.0, bal_now=300.0, dpd=200, grade=4,
             prod_id=40076, product_desc="ASSET FINANCE - LOG BOOK LOAN", collector=None),
        dict(base, account="4", customer_name="Gone", bal_ye=50.0, bal_mon=20.0, bal_now=0.0, dpd=None, grade=None),
    ]
    return pd.DataFrame(rows)


def trail_frame():
    t = lambda d: pd.Timestamp(d)  # noqa: E731
    rows = [
        # open, at CAOO, customer 9 - its older open application is superseded
        ("AF2", "100", "40005", "9", "Nine", "S1", 1000, 900, None, "CAOO Credit review", "jdoe", t("2026-12-10"), t("2026-12-01")),
        ("AF1", "100", "40005", "9", "Nine", "S1", 800, None, None, "RM Capture", "jdoe", t("2026-11-02"), t("2026-11-01")),
        # disbursed in March
        ("AF3", "100", "40075", "7", "Seven", "S2", 500, 500, 500, "STORED Disbursed", "STORED", t("2026-03-05"), t("2026-02-01")),
        # cancelled
        ("AF4", "200", "40005", "8", "Eight", "S2", 300, None, None, "RM Capture", "Cancel user", t("2026-06-01"), t("2026-05-01")),
    ]
    cols = ["ApplicationId", "Branch", "Product", "Customerid", "FullName", "SellerCode", "RequestedAmount",
            "ApprovedAmount", "DisbursementAmount", "StatusTo", "ActionUser", "ActionDate", "CreationDate"]
    return pd.DataFrame(rows, columns=cols)


class BookTests(TestCase):

    def test_views_buckets_and_headline(self):
        book = desk.prepare_book(book_frame())
        acc = desk.accounts(book)
        self.assertEqual(list(acc["account"]), ["1", "2", "3"])             # the repaid account is not live
        self.assertEqual(list(acc["bucket"]), ["Current", "31-60 days", "Over 180 days"])
        rows = desk.book_view(book, "product_desc")
        af = next(r for r in rows if r["name"] == "ASSET FINANCE")
        self.assertEqual((af["bal_now"], af["bal_mon"], af["accounts"]), (1500.0, 1520.0, 2))
        self.assertAlmostEqual(af["mom_pct"], -20 / 1520)
        arr = desk.arrears(acc)
        self.assertEqual([b["bucket"] for b in arr["buckets"]],
                         ["Current", "1-30 days", "31-60 days", "61-90 days", "91-180 days", "Over 180 days"])
        self.assertEqual(arr["buckets"][5]["balance"], 300.0)
        self.assertIn("No collector", [r["name"] for r in arr["by_collector"]])
        k = {x["key"]: x for x in desk.kpis(rows, acc, [], {"ytd_amount": 1e6, "ytd_accounts": 1}, None)}
        self.assertEqual(k["book"]["value"], 1800.0)
        self.assertAlmostEqual(k["arrears"]["value"], 700 / 1800)            # accounts 2 and 3
        self.assertAlmostEqual(k["dpd90"]["value"], 300 / 1800)
        self.assertAlmostEqual(k["npl"]["value"], 300 / 1800)                # grade 4 only
        self.assertNotIn("pipeline", k)                                       # pipeline unread: no tile

    def test_trend_and_new_loans(self):
        t = desk.trend(pd.DataFrame({"day": [D(2026, 11, 30), D(2026, 11, 30), D(2026, 12, 15)],
                                     "prod_id": [40005, 40076, 40005], "accounts": [2, 1, 2],
                                     "balance": [100.0, 50.0, 120.0], "in_arrears": [10.0, 50.0, 0.0],
                                     "dpd30": [0.0, 50.0, 0.0], "dpd90": [0.0, 50.0, 0.0], "npl": [0.0, 50.0, 0.0]}))
        self.assertEqual([r["day"] for r in t], ["2026-11-30", "2026-12-15"])
        self.assertAlmostEqual(t[0]["npl_ratio"], 50 / 150)
        self.assertEqual(t[0]["by_product"], {"ASSET FINANCE": 100.0, "ASSET FINANCE - LOG BOOK LOAN": 50.0})
        n = desk.new_loans(pd.DataFrame({"account": ["1", "2"], "prod_id": [40005, 40075], "branch": ["X", "Y"],
                                         "first_drawdown": [D(2025, 12, 3), D(2026, 2, 9)],
                                         "amount": [5.0, 7.0]}), TODAY)
        self.assertEqual((n["ytd_accounts"], n["ytd_amount"]), (1, 7.0))
        self.assertEqual([m["month"] for m in n["months"]], ["2025-12", "2026-02"])


class PipelineTests(TestCase):

    def test_open_superseded_disbursed(self):
        apps = pipeline.applications(trail_frame(), {100: "HEAD OFFICE"}, {"S1": "Jane RM"}, TODAY)
        s = pipeline.summary(apps, TODAY)
        self.assertEqual((s["open_count"], s["superseded_count"]), (1, 1))
        self.assertEqual(s["open"][0]["ApplicationId"], "AF2")
        self.assertEqual(s["open"][0]["stage"], "CAOO")
        self.assertEqual(s["open"][0]["rm_name"], "Jane RM")
        self.assertEqual(s["open"][0]["branch"], "HEAD OFFICE")
        self.assertEqual(s["open_value"], 900.0)                               # approved, else requested
        self.assertEqual(s["disbursed_months"], [{"month": "2026-03", "applications": 1, "approved": 500.0,
                                                  "disbursed": 500.0}])
        self.assertEqual(s["by_stage"][0]["name"], "CAOO")

    def test_assets_carry_the_pipeline_status(self):
        apps = pipeline.applications(trail_frame(), today=TODAY)
        a = desk.assets(pd.DataFrame({
            "application": ["AF2", "AF3", "AF9"], "applied_on": [D(2026, 12, 1), D(2026, 2, 1), D(2025, 1, 1)],
            "prod_id": [40005, 40075, 40005], "brn_code": [100.0, 100.0, None], "asset": ["TOYOTA HILUX", None, "KCX 604F"],
            "asset_price": [1000.0, None, 2000.0], "requested": [900.0, 500.0, 1600.0], "approved": [900.0, 500.0, None],
            "disbursed": [None, 500.0, None], "agent": [None, "AGT013", None], "loan_account": [None, "005", None],
            "loaded_at": [pd.Timestamp("2026-12-17 02:18", tz="UTC")] * 3}), apps, {100: "HEAD OFFICE"}, TODAY)
        rows = {r["application"]: r for r in a["rows"]}
        self.assertEqual(rows["AF2"]["status"], "Open - CAOO")
        self.assertEqual(rows["AF3"]["status"], "Disbursed")
        self.assertEqual(rows["AF9"]["status"], "")
        self.assertAlmostEqual(rows["AF2"]["financed_share"], 0.9)
        self.assertAlmostEqual(rows["AF9"]["financed_share"], 0.8)                # requested when not approved
        self.assertEqual(a["coverage"]["this_year"], 2)
        self.assertEqual(a["coverage"]["this_year_with_asset"], 1)


def fake_fetch(sql):
    if sql == lake.BOOK_SQL:
        return book_frame()
    if sql == lake.TREND_SQL:
        return pd.DataFrame({"day": [D(2026, 12, 15)], "prod_id": [40005], "accounts": [3], "balance": [1800.0],
                             "in_arrears": [700.0], "dpd30": [700.0], "dpd90": [300.0], "npl": [300.0]})
    if sql == lake.DRAWDOWNS_SQL:
        return pd.DataFrame({"account": ["1"], "prod_id": [40005], "branch": ["X"],
                             "first_drawdown": [D(2026, 3, 1)], "amount": [1e6]})
    if sql == lake.ASSETS_SQL:
        raise RuntimeError("bronze not readable")
    raise AssertionError(sql[:60])


class SnapshotAndViewTests(TestCase):

    def setUp(self):
        cache.delete(snapshot.CACHE_KEY)
        cache.delete(snapshot.LOCK_KEY)
        self.client = APIClient()
        self.admin = User.objects.create_superuser("a", "a@a", "x")
        real = snapshot.compute
        p = mock.patch.object(snapshot, "compute", side_effect=lambda: real(
            fetch=fake_fetch, read_trail=trail_frame, read_rm_names=lambda: {}, today=TODAY))
        p.start()
        self.addCleanup(p.stop)

    def test_only_administrators_and_the_group(self):
        u = User.objects.create_user("rm", password="x")
        self.client.force_authenticate(u)
        self.assertEqual(self.client.get("/asset_finance/summary/").status_code, 403)
        u.groups.add(Group.objects.get_or_create(name="asset_finance")[0])
        self.assertEqual(self.client.get("/asset_finance/summary/").status_code, 200)

    def test_summary_lists_export_and_a_section_that_failed(self):
        self.client.force_authenticate(self.admin)
        s = self.client.get("/asset_finance/summary/").json()
        self.assertEqual(s["dates"]["latest"], "2026-12-15")
        self.assertIn("assets", s["errors"])                               # reported, the rest still shown
        self.assertTrue(s["pipeline"]["ok"])
        self.assertNotIn("open", s["pipeline"])                            # long lists come separately
        self.assertEqual(self.client.get("/asset_finance/list/open/").json()["rows"][0]["ApplicationId"], "AF2")
        self.assertEqual(len(self.client.get("/asset_finance/list/accounts/").json()["rows"]), 3)
        self.assertEqual(self.client.get("/asset_finance/list/nothing/").status_code, 404)
        x = self.client.get("/asset_finance/export/")
        from openpyxl import load_workbook

        wb = load_workbook(io.BytesIO(x.content))
        self.assertIn("Accounts", wb.sheetnames)
        self.assertIn("Open applications", wb.sheetnames)

    def test_a_stale_read_is_served_while_a_new_one_runs(self):
        self.client.force_authenticate(self.admin)
        self.client.get("/asset_finance/summary/")
        data = cache.get(snapshot.CACHE_KEY)
        old = (dt.datetime.fromisoformat(data["computed_at"]) - dt.timedelta(minutes=30)).isoformat()
        cache.set(snapshot.CACHE_KEY, {**data, "computed_at": old}, None)
        with mock.patch.object(snapshot.threading, "Thread") as thread:
            s = self.client.get("/asset_finance/summary/").json()
        self.assertTrue(s["refreshing"])
        self.assertEqual(s["computed_at"], old)
        thread.assert_called_once()
