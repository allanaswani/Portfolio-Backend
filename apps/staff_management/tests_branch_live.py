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


class ProvisionTests(SimpleTestCase):
    def test_lines_are_finance_signs_in_thousands(self):
        lines = bl.provision_lines({"16": {"ytd_adj": 2_179_340.68, "mtd_adj": None,
                                           "ytd_loss": 12_099_965.24, "mtd_loss": None}})
        self.assertAlmostEqual(lines["16"][bl.STAGE3_ROW][0], -2179.34068)
        self.assertAlmostEqual(lines["16"][bl.LLP_ROW][0], -12099.96524)
        self.assertIsNone(lines["16"][bl.LLP_ROW][1])

    def test_board_with_and_without_provisions(self):
        revenue = {("16", "400010001", 10): 100_000.0}
        prov = {"lines": {"16": {bl.STAGE3_ROW: (-2.0, -1.0), bl.LLP_ROW: (-10.0, -4.0)}}, "month_held": True}
        kit = next(x for x in bl.build("2026-10", revenue, {}, {}, None, prov)["branches"] if x["code"] == "16")
        self.assertEqual(kit["groups"]["interest_income"]["ytd"], 98.0)      # 100 less Stage 3
        self.assertEqual(kit["groups"]["provisions"]["ytd"], -10.0)
        self.assertEqual(kit["groups"]["profit_after_provisions"]["ytd"], 88.0)
        self.assertTrue(kit["groups"]["profit_after_provisions"]["ytd_complete"])
        bare = next(x for x in bl.build("2026-10", revenue, {}, {})["branches"] if x["code"] == "16")
        self.assertFalse(bare["groups"]["interest_income"]["ytd_complete"])
        self.assertIsNone(bare["groups"]["provisions"]["ytd"])

    def test_check_picks_the_column_that_gives_finance(self):
        fin = {"16": {bl.STAGE3_ROW: -2.0, bl.LLP_ROW: -10.0}, "17": {bl.STAGE3_ROW: 0.0, bl.LLP_ROW: -5.0}}
        good = {"16": {"ytd_adj": 2000.0, "ytd_loss": 10_000.0, "mtd_adj": 0.0, "mtd_loss": 0.0},
                "17": {"ytd_adj": 0.0, "ytd_loss": 5_000.0, "mtd_adj": 0.0, "mtd_loss": 0.0}}
        with mock.patch.object(bl, "finance_closed_month", return_value=("2026-10", fin)), \
                mock.patch.object(bl, "read_provisions",
                                  side_effect=lambda y, m, c: (good if c == "branch2" else {}, None)):
            check = bl.provision_check()
        self.assertEqual(check["column"], "branch2")
        self.assertEqual(check["agree"], 2)
        self.assertTrue(check["proven"])                 # all of a 2-branch month
        with mock.patch.object(bl, "finance_closed_month", return_value=(None, {})):
            self.assertFalse(bl.provision_check()["proven"])


class SummaryTests(SimpleTestCase):
    def test_month_by_month_lines(self):
        revenue = {("16", "400010001", 1): 10_000.0, ("16", "400010001", 2): 20_000.0,
                   ("16", "600110001", 2): -5_000.0}
        costs = {("16", "700010001"): 7_000.0}                                   # year to date
        prov = {"by_code": {"16": {1: (0.0, 1_000.0), 2: (0.0, 500.0)}}, "months_held": {1, 2}}
        s = bl.summary("2026-02", revenue, costs, prov)
        self.assertEqual(s["months"], ["2026-01", "2026-02"])
        lines = {ln["line"]: ln for ln in s["branches"]["16"]}
        self.assertEqual(lines["Total interest income"]["monthly"], [10.0, 20.0])
        # lease-liability interest (row 16) is a GL 7 cost: interest expense has no months
        self.assertEqual(lines["Interest expense"]["monthly"], [None, None])
        self.assertEqual(lines["Net interest income"]["monthly"], [None, None])
        self.assertEqual(lines["Net interest income"]["ytd"], 25.0)
        self.assertEqual(lines["Staff costs"]["monthly"], [None, None])          # no posting period
        self.assertEqual(lines["Staff costs"]["ytd"], -7.0)
        self.assertEqual(lines["Profit before provisions"]["monthly"], [None, None])
        self.assertEqual(lines["Profit before provisions"]["ytd"], 18.0)
        self.assertEqual(lines["Loan loss provision"]["monthly"], [-1.0, -0.5])
        self.assertEqual(lines["Profit after provisions"]["ytd"], 16.5)
        self.assertTrue(lines["Profit after provisions"]["ytd_complete"])

    def test_unknown_parts(self):
        prov = {"by_code": {"16": {1: (0.0, 1_000.0)}}, "months_held": {1}}   # February not loaded
        s = bl.summary("2026-02", {("16", "400010001", 1): 10_000.0}, None, prov)
        lines = {ln["line"]: ln for ln in s["branches"]["16"]}
        self.assertEqual(lines["Loan interest income"]["monthly"], [10.0, None])  # Stage 3 Feb unknown
        self.assertEqual(lines["Interest on overdrafts"]["monthly"], [0.0, 0.0])
        self.assertIsNone(lines["Staff costs"]["ytd"])                           # no cost file
        self.assertFalse(lines["Profit after provisions"]["ytd_complete"])


class ReadProvisionsTests(TestCase):
    def test_sums_the_ifrs_book_by_finance_branch(self):
        from apps.portfolio.models import LoansMomIFRSMovement

        for eom, branch, charge, adj in [
                (datetime.date(2026, 9, 1), "KITENGELA", 1000.0, 100.0),
                (datetime.date(2026, 10, 1), "KITENGELA BRANCH", 500.0, 50.0),
                (datetime.date(2026, 10, 1), "THIKA ROAD MALL-TRM", 200.0, 0.0),
                (datetime.date(2026, 10, 1), "SPECIAL ASSETS", 9999.0, 0.0)]:
            LoansMomIFRSMovement.objects.create(eom_date=eom, lns_account="1", branch=branch,
                                                branch2=branch, pl_charge=charge, int_adj=adj)
        found, held = bl.read_provisions(2026, 10, "branch")
        self.assertEqual(held, datetime.date(2026, 10, 1))
        self.assertEqual(found["16"], {"ytd_adj": 150.0, "ytd_loss": 1350.0, "mtd_adj": 50.0, "mtd_loss": 450.0,
                                     "by_month": {9: [100.0, 900.0], 10: [50.0, 450.0]}})
        self.assertEqual(found["260"]["ytd_loss"], 200.0)
        self.assertEqual(len(found), 2)                          # SPECIAL ASSETS is no branch
        nov, held = bl.read_provisions(2026, 11, "branch")
        self.assertEqual(held, datetime.date(2026, 10, 1))
        self.assertIsNone(nov["16"]["mtd_loss"])                 # November not loaded

    def test_loan_balances_and_npl(self):
        from apps.portfolio.models import LoansMomIFRSMovement

        for eom, branch, gross, grade in [
                (datetime.date(2026, 9, 1), "KITENGELA", 999.0, "NORMAL"),
                (datetime.date(2026, 10, 1), "KITENGELA BRANCH", 1000.0, "NORMAL"),
                (datetime.date(2026, 10, 1), "KITENGELA", 300.0, " loss "),
                (datetime.date(2026, 10, 1), "KITENGELA", 200.0, "WATCH"),
                (datetime.date(2026, 10, 1), "SPECIAL ASSETS", 9999.0, "LOSS")]:
            LoansMomIFRSMovement.objects.create(eom_date=eom, lns_account="1", branch=branch,
                                                branch2=branch, current_gross=gross, current_grade=grade)
        eom, loans = bl.read_loans(2026, 12, "branch")           # latest month held: October
        self.assertEqual(eom, datetime.date(2026, 10, 1))
        self.assertEqual(loans, {"16": {"balance": 1500.0, "npl": 300.0, "base": None}})

    def test_finance_book_rules_shortfalls_nyali_and_year_start(self):
        """Auction Shortfalls are off the book; Nyali is reported in Mombasa;
        the year's base is January's opening gross."""
        from apps.portfolio.models import LoansMomIFRSMovement

        jan, nov = datetime.date(2026, 1, 1), datetime.date(2026, 11, 1)
        for eom, branch, prev, prev_grade, gross, grade, charge in [
                (jan, "MOMBASA", 800.0, "NORMAL", 810.0, "NORMAL", 0.0),
                (jan, "MOMBASA", 50.0, "AUCTION SHORTFALLS", 50.0, "AUCTION SHORTFALLS", 0.0),
                (jan, "NYALI", 10.0, "NORMAL", 10.0, "NORMAL", 0.0),
                (nov, "MOMBASA", 900.0, "NORMAL", 900.0, "NORMAL", 120.0),
                (nov, "MOMBASA", 100.0, "DOUBTFUL", 100.0, "DOUBTFUL", 0.0),
                (nov, "MOMBASA", 40.0, "AUCTION SHORTFALLS", 40.0, "Auction Shortfalls", 0.0),
                (nov, "NYALI", 14.0, "NORMAL", 14.0, "NORMAL", -62.58)]:
            LoansMomIFRSMovement.objects.create(
                eom_date=eom, lns_account="1", branch=branch, branch2=branch, prev_gross=prev,
                prev_grade=prev_grade, current_gross=gross, current_grade=grade, pl_charge=charge,
                int_adj=0.0)
        eom, loans = bl.read_loans(2026, 11, "branch")
        self.assertEqual(eom, nov)
        self.assertEqual(loans, {"300": {"balance": 1014.0, "npl": 100.0, "base": 810.0}})
        found, _held = bl.read_provisions(2026, 11, "branch")
        self.assertAlmostEqual(found["300"]["ytd_loss"], 57.42)   # 120 + Nyali's -62.58


class LoanRatioTests(SimpleTestCase):
    def test_finance_formulas(self):
        # Finance's Kitengela, October 2026: YTD loan loss 12,099,965.24 over
        # the book, annualised; growth against 31 Dec 2025 (692,640,731.35).
        r = bl.loan_ratios({"balance": 848_114_462.02, "npl": 70_000_000.0, "base": 692_640_731.35},
                           12_099_965.2431, 10)
        self.assertAlmostEqual(r["loan_growth"], (848_114_462.02 - 692_640_731.35) / 692_640_731.35)
        self.assertAlmostEqual(r["cost_of_risk"], 12_099_965.2431 / 848_114_462.02 / 10 * 12)
        self.assertAlmostEqual(r["npl_ratio"], 70_000_000.0 / 848_114_462.02)
        # Finance's own cell divides by August (806,034,615.77): 0.018014.
        self.assertAlmostEqual(bl.loan_ratios({"balance": 806_034_615.77}, 12_099_965.2431, 10)
                               ["cost_of_risk"], 0.018014, places=6)
        self.assertEqual(bl.loan_ratios({}, None, None),
                         {"loan_growth": None, "npl_ratio": None, "cost_of_risk": None})


class BalanceCheckTests(TestCase):
    def test_agreement_with_finance_published(self):
        published = {"16": {"deposits": 1_000_000.0, "loans": -2_000_000.0},
                     "17": {"deposits": 1_000_000.0, "loans": 500_000.0}}
        deps = {"16": {"balance": 1_000_500.0, "rate": 0.05}, "17": {"balance": 1_200_000.0, "rate": 0.04}}
        loans = {"16": {"balance": 2_000_000.0, "npl": 0.0}}
        with mock.patch.object(bl, "finance_published", return_value=("2026-10", published)), \
                mock.patch.object(bl, "read_deposits", return_value=(datetime.date(2026, 10, 31), deps)), \
                mock.patch.object(bl, "read_loans", return_value=(datetime.date(2026, 10, 1), loans)):
            c = bl.balance_check("branch")
        self.assertEqual(c["month"], "2026-10")
        self.assertEqual(c["deposits_agree"], 1)                 # 16 within 0.1%, 17 is 20% off
        self.assertEqual(c["loans_agree"], 1)                    # Finance's sign is ignored
        self.assertEqual(c["branches"]["17"]["loans"], (None, 500_000.0))
        self.assertEqual(c["of"], 22)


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

    def test_download_any_month_excel_and_deck(self):
        import io

        from openpyxl import load_workbook
        from pptx import Presentation

        dec = bl.build("2026-12", {("16", "400010001", 12): 5_000.0,
                                   ("16", "400010001", 11): 2_000.0}, None, None)
        nov = bl.build("2026-11", {("16", "400010001", 11): 2_000.0}, None, None)
        boards = {"2026-12": dec, "2026-11": nov}
        with mock.patch.object(bl, "board", side_effect=lambda m: boards.get(m)):
            r = self.client.get("/staff_management/branch-performance/live/",
                                {"month": "2026-12", "download": "xlsx"})
            self.assertEqual(r.status_code, 200)
            self.assertIn("Branch Financials December 2026 (live).xlsx", r["Content-Disposition"])
            wb = load_workbook(io.BytesIO(r.content))
            self.assertEqual(wb.sheetnames[:4], ["PBT before HQ costs", "Key ratios", "Drivers",
                                                 "P&L by line"])
            self.assertIn("Notes", wb.sheetnames)
            drivers = wb["Drivers"]
            self.assertEqual(drivers["A5"].value,
                             "November 2026 Branches YTD profit after provisions")
            self.assertAlmostEqual(drivers["B6"].value, 0.005)             # KES 5,000 = 0.005 M
            self.assertEqual(drivers["B8"].value, "not in the lake")       # FTP

            r = self.client.get("/staff_management/branch-performance/live/",
                                {"month": "2026-12", "download": "pptx"})
            self.assertEqual(r.status_code, 200)
            self.assertEqual(len(Presentation(io.BytesIO(r.content)).slides), 4)

    def test_preparing_and_bad_month(self):
        with mock.patch.object(bl, "board", return_value=None):
            r = self.client.get("/staff_management/branch-performance/live/")
        self.assertTrue(r.data["preparing"])
        r = self.client.get("/staff_management/branch-performance/live/", {"month": "1999-01"})
        self.assertEqual(r.status_code, 400)
