"""The branch P&L read from the lake by Finance's GL Mapping."""
import datetime
from unittest import mock

from django.contrib.auth.models import Group, User
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from . import branch_live as bl


class MapTests(SimpleTestCase):
    def test_finance_mapping_is_shipped(self):
        mp = bl.gl_map()
        self.assertEqual(len(mp["branches"]), 22)
        self.assertEqual(mp["branches"]["19"], ["19", "210"])        # Hurlingham takes 210
        rows = {ln["row"]: ln for ln in mp["lines"]}
        self.assertEqual(rows[8]["line"], "Normal Interest")
        self.assertEqual(rows[8]["sign"], -1)
        self.assertIn("600110001", rows[15]["gls"])                  # customer deposits

    def test_bseg_file_dates_and_pick(self):
        self.assertEqual(bl.bseg_date("BSEG_04-11-26"), datetime.date(2026, 11, 4))
        self.assertIsNone(bl.bseg_date("other"))
        names = ["BSEG_28-10-26", "BSEG_04-11-26", "BSEG_26-11-26"]
        self.assertEqual(bl.pick_file(names, datetime.date(2026, 10, 31)), "BSEG_28-10-26")
        self.assertEqual(bl.pick_file(names, datetime.date(2026, 12, 31)), "BSEG_26-11-26")
        self.assertIsNone(bl.pick_file(names, datetime.date(2026, 9, 30)))


class BuildTests(SimpleTestCase):
    def test_signs_groups_and_unknown_costs(self):
        # Kitengela: 100,000 normal interest (feed credit +), 40,000 deposit
        # interest (feed -), salaries 30,000 debit in BSEG.
        revenue = {("16", "400010001", 11): 60_000.0, ("16", "400010001", 12): 40_000.0,
                   ("16", "600110001", 12): -40_000.0}
        costs = {("16", "700010001"): 30_000.0}
        b = bl.build("2026-12", revenue, costs, None)
        kit = next(x for x in b["branches"] if x["code"] == "16")
        g = kit["groups"]
        self.assertEqual(g["interest_income"]["ytd"], 100.0)
        self.assertEqual(g["interest_income"]["mtd"], 40.0)
        self.assertEqual(g["interest_expense"]["mtd"], -40.0)
        self.assertEqual(g["opex"]["ytd"], -30.0)
        self.assertIsNone(g["opex"]["mtd"])                         # no December cost file
        self.assertEqual(g["nii"]["mtd"], 0.0)
        self.assertFalse(g["operating_profit"]["mtd_complete"])
        self.assertEqual(g["operating_profit"]["ytd"], 30.0)        # 100 - 40 - 30

    def test_month_movement_of_costs(self):
        b = bl.build("2026-11", {}, {("16", "700010001"): 30_000.0}, {("16", "700010001"): 10_000.0})
        kit = next(x for x in b["branches"] if x["code"] == "16")
        self.assertEqual(kit["groups"]["opex"]["mtd"], -20.0)
        self.assertTrue(kit["groups"]["opex"]["mtd_complete"])


class ViewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("fin", password="x")
        self.user.groups.add(Group.objects.create(name="finance"))
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_live_board(self):
        board = bl.build("2026-12", {("16", "400010001", 12): 5_000.0}, None, None)
        with mock.patch.object(bl, "board", return_value=board):
            r = self.client.get("/staff_management/branch-performance/live/", {"month": "2026-12"})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.data["board"]["total"]["interest_income"]["mtd"], 5.0)

    def test_preparing_and_bad_month(self):
        with mock.patch.object(bl, "board", return_value=None):
            r = self.client.get("/staff_management/branch-performance/live/")
        self.assertTrue(r.data["preparing"])
        r = self.client.get("/staff_management/branch-performance/live/", {"month": "1999-01"})
        self.assertEqual(r.status_code, 400)
