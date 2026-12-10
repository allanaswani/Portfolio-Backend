"""Branch Accounts workbook recomputed from its own formulas: a small book
shaped like Finance's - Raw TB (GL x cost centre), GL Mapping SUMIFS into
branch columns, 'This Month-BS & PL' rows, a P&L Summary that INDEX/MATCHes
into it and ranks branches, a date read with MONTH(). Real reader, engine,
proof."""
import datetime
import io

from unittest import mock

from django.test import SimpleTestCase, TestCase, TransactionTestCase
from openpyxl import Workbook

from . import branch_pl as ba


def workbook(tb_amount_rehani=100.0, cached_ok=True):
    wb = Workbook()
    tb = wb.active
    tb.title = "Raw TB"
    tb.append(["GL", "GL NAME", "NAME", "Cost Centers", "Cost Centers Name", "Act. Costs"])
    tb.append([400001, "Interest on loans", "Rehani", 200, "Rehani", tb_amount_rehani])
    tb.append([400001, "Interest on loans", "River Road", 20, "River Road", 40.0])
    gl = wb.create_sheet("GL Mapping")
    gl.append([None, "Branch", None, None, 200, 20])
    gl.append([None, "Interest income", 400001, None,
               "=SUMIFS('Raw TB'!$F:$F,'Raw TB'!$A:$A,$C2,'Raw TB'!$D:$D,E$1)",
               "=SUMIFS('Raw TB'!$F:$F,'Raw TB'!$A:$A,$C2,'Raw TB'!$D:$D,F$1)"])
    tm = wb.create_sheet("This Month-BS & PL")
    tm.append([None, 200, 20])
    tm.append([None, "='GL Mapping'!E2", "='GL Mapping'!F2"])
    tm["R1"] = datetime.datetime(2026, 10, 31)
    tm["B3"], tm["C3"] = "=B2/MONTH($R$1)*12", "=C2/MONTH($R$1)*12"
    pl = wb.create_sheet("P&L Summary")
    pl.append(["Rank", "Branch Code", "Interest", "Annualised"])
    for i, code in enumerate((200, 20), start=2):
        pl.append([f"=_xlfn.RANK.EQ(C{i},$C$2:$C$3,0)", code,
                   f"=INDEX('This Month-BS & PL'!$B$2:$C$2,MATCH(B{i},'This Month-BS & PL'!$B$1:$C$1,0))",
                   f"=INDEX('This Month-BS & PL'!$B$3:$C$3,MATCH(B{i},'This Month-BS & PL'!$B$1:$C$1,0))"])
    mv = wb.create_sheet("Branch_PBT_Movement")
    mv["A1"], mv["B1"] = "Total", "=SUM('P&L Summary'!C2:C3)"
    lb = wb.create_sheet("Loan_Branch 2026")
    lb["R1"] = datetime.datetime(2026, 10, 1)          # the month the workbook reports
    lb.append([])
    lb["B2"], lb["C2"], lb["D2"] = "Branch Code", "Branch", datetime.datetime(2026, 10, 1)
    lb["B3"], lb["C3"], lb["D3"] = 200, "Rehani", 18962966570.0
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


class BranchPerformanceScreenTests(TestCase):
    URL = "/staff_management/branch-performance/"

    def setUp(self):
        from django.contrib.auth.models import Group, User
        from rest_framework.test import APIClient

        from . import branch_performance_views as bpv

        patcher = mock.patch.object(bpv.BranchPerformanceUploadView, "BACKGROUND", False)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = APIClient()
        user = User.objects.create_user("finance.user")
        user.groups.add(Group.objects.get_or_create(name="finance")[0])
        self.client.force_authenticate(user)

    def test_upload_check_save_and_show(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        data = workbook()
        r = self.client.post(self.URL + "upload/", {"file": SimpleUploadedFile("ba.xlsx", data)},
                             format="multipart")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertIn("Branch Accounts for 2026-10", r.data["detail"])
        self.assertIn("Nothing has been saved yet", r.data["detail"])
        r = self.client.post(self.URL + "upload/", {"file": SimpleUploadedFile("ba.xlsx", data),
                                                    "apply": "1"}, format="multipart")
        self.assertTrue(r.data["applied"])
        shown = self.client.get(self.URL).data
        self.assertEqual(shown["months"], ["2026-10"])
        self.assertTrue(shown["can_load"])
        self.assertIsNotNone(shown["dashboard"])

    def test_branch_manager_opens_on_own_branch_and_cannot_load(self):
        from django.contrib.auth.models import Group, User
        from django.core.files.uploadedfile import SimpleUploadedFile
        from apps.portfolio.models import Profile

        self.client.post(self.URL + "upload/", {"file": SimpleUploadedFile("ba.xlsx", workbook()),
                                                "apply": "1"}, format="multipart")
        bm = User.objects.create_user("rehani.bm")
        bm.groups.add(Group.objects.get_or_create(name="branch_portfolio")[0])
        Profile.objects.update_or_create(user=bm, defaults={"branch": "REHANI BRANCH"})
        self.client.force_authenticate(bm)
        shown = self.client.get(self.URL).data
        self.assertEqual(shown["my_branch"], "200")       # Finance numbers Rehani 200
        self.assertFalse(shown["can_load"])
        self.assertEqual(self.client.post(self.URL + "upload/", {}).status_code, 403)
        # Their own branch only - never another branch's figures.
        self.assertEqual(shown["scope"], "branch")
        self.assertEqual([b["code"] for b in shown["dashboard"]["branches"]], ["200"])
        self.assertEqual(shown["branch_count"], 2)
        self.assertEqual(shown["dashboard"]["reconciliation"], [])

    def test_download_whole_bank_and_branch_manager_own_branch_only(self):
        """Finance downloads every report sheet, the balance sheet included;
        a branch manager's file has their branch and the bank total only."""
        from django.contrib.auth.models import Group, User
        from django.core.files.uploadedfile import SimpleUploadedFile
        from openpyxl import load_workbook
        from apps.portfolio.models import Profile

        self.client.post(self.URL + "upload/", {"file": SimpleUploadedFile("ba.xlsx", workbook()),
                                                "apply": "1"}, format="multipart")
        r = self.client.get(self.URL + "?download=xlsx")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Branch Performance 2026-10.xlsx", r["Content-Disposition"])
        wb = load_workbook(io.BytesIO(r.content))
        # The formatted report first, Finance's own sheets kept after it.
        self.assertEqual(wb.sheetnames, ["PBT before HQ costs", "Key ratios", "Drivers",
                                         "Finance - P&L Summary", "Finance - Balance Sheet & P&L",
                                         "Finance - Branch PBT Movement"])
        rows = list(wb["Finance - P&L Summary"].iter_rows(values_only=True))
        self.assertEqual([row[1] for row in rows[1:3]], [200, 20])
        self.assertEqual(rows[1][2], 100)                  # computed, not the formula
        self.assertEqual(wb["Finance - Balance Sheet & P&L"]["B2"].value, 100)

        bm = User.objects.create_user("rehani.bm2")
        bm.groups.add(Group.objects.get_or_create(name="branch_portfolio")[0])
        Profile.objects.update_or_create(user=bm, defaults={"branch": "REHANI BRANCH"})
        self.client.force_authenticate(bm)
        r = self.client.get(self.URL + "?download=xlsx")
        self.assertEqual(r.status_code, 200)
        wb = load_workbook(io.BytesIO(r.content))
        # The balance sheet has branches as columns, so it cannot be split
        # by branch and is left out of a branch manager's file.
        self.assertEqual(wb.sheetnames, ["PBT before HQ costs", "Key ratios", "Drivers",
                                         "Finance - P&L Summary"])
        codes = [row[1] for row in wb["Finance - P&L Summary"].iter_rows(min_row=2, values_only=True)]
        self.assertEqual(codes, [200])
        pbt = wb["PBT before HQ costs"]
        self.assertEqual([pbt.cell(r, 2).value for r in range(5, pbt.max_row + 1)], [200, None])

    def test_deck_download(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        self.client.post(self.URL + "upload/", {"file": SimpleUploadedFile("ba.xlsx", workbook()),
                                                "apply": "1"}, format="multipart")
        r = self.client.get(self.URL + "?download=pptx")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Branch Accounts October 2026.pptx", r["Content-Disposition"])
        self.assertTrue(r.content.startswith(b"PK"))

    def test_branch_manager_with_no_branch_sees_nothing(self):
        from django.contrib.auth.models import Group, User
        from django.core.files.uploadedfile import SimpleUploadedFile

        self.client.post(self.URL + "upload/", {"file": SimpleUploadedFile("ba.xlsx", workbook()),
                                                "apply": "1"}, format="multipart")
        bm = User.objects.create_user("nobranch.bm")
        bm.groups.add(Group.objects.get_or_create(name="branch_portfolio")[0])
        self.client.force_authenticate(bm)
        shown = self.client.get(self.URL).data
        self.assertIsNone(shown["dashboard"])
        self.assertIn("No branch is assigned", shown["detail"])

    def test_one_upload_also_updates_the_scorecards_operating_profit(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from .models import BoWorkbookFile

        found = {"year": 2026, "latest_month": 10, "ytd": {200: [1.0] * 10 + [None] * 2},
                 "names": {200: "Rehani"}}
        with mock.patch("apps.staff_management.branch_accounts.read", return_value=found):
            r = self.client.post(self.URL + "upload/", {"file": SimpleUploadedFile("ba.xlsx", workbook()),
                                                        "apply": "1"}, format="multipart")
        self.assertIn("scorecards updated: Operating Profit to 2026-10", r.data["detail"])
        row = BoWorkbookFile.objects.get(kind="branch_accounts:2026")
        self.assertEqual(row.payload["latest_month"], 10)
        # ...and that year row is not a dashboard month.
        self.assertEqual(self.client.get(self.URL).data["months"], ["2026-10"])

    def test_a_file_with_no_branch_rows_is_refused(self):
        import io
        import openpyxl
        from django.core.files.uploadedfile import SimpleUploadedFile

        wb = openpyxl.load_workbook(io.BytesIO(workbook()))
        wb["P&L Summary"]["B1"] = "Code"          # no "Branch Code" heading: no branches
        out = io.BytesIO()
        wb.save(out)
        r = self.client.post(self.URL + "upload/", {"file": SimpleUploadedFile("x.xlsx", out.getvalue()),
                                                    "apply": "1"}, format="multipart")
        self.assertEqual(r.status_code, 400, r.data)
        self.assertIn("no branch rows", r.data["detail"])
        self.assertEqual(self.client.get(self.URL).data["months"], [])

    def test_the_operating_profit_feed_is_not_a_month(self):
        """branch_accounts:2026 is the branch managers' Operating Profit feed
        (one row a year) - it once showed here as an empty "January 2026"."""
        from .models import BoWorkbookFile

        BoWorkbookFile.objects.create(kind="branch_accounts:2026", payload={"year": 2026})
        shown = self.client.get(self.URL).data
        self.assertEqual(shown["months"], [])
        self.assertIsNone(shown["dashboard"])

    def test_others_cannot_read_or_load(self):
        from django.contrib.auth.models import User

        self.client.force_authenticate(User.objects.create_user("some.one"))
        self.assertEqual(self.client.get(self.URL).status_code, 403)
        self.assertEqual(self.client.post(self.URL + "upload/", {}).status_code, 403)


class BackgroundCheckTests(TransactionTestCase):
    """The check runs in a thread with its own database connection, so its
    state must be committed - hence a TransactionTestCase."""
    URL = BranchPerformanceScreenTests.URL

    def setUp(self):
        from django.contrib.auth.models import Group, User
        from rest_framework.test import APIClient

        self.client = APIClient()
        user = User.objects.create_user("finance.user")
        user.groups.add(Group.objects.get_or_create(name="finance")[0])
        self.client.force_authenticate(user)

    def test_the_check_runs_in_the_background_and_is_polled(self):
        import time
        from django.core.files.uploadedfile import SimpleUploadedFile
        from . import branch_performance_views as bpv

        with mock.patch.object(bpv.BranchPerformanceUploadView, "BACKGROUND", True):
            r = self.client.post(self.URL + "upload/", {"file": SimpleUploadedFile("ba.xlsx", workbook())},
                                 format="multipart")
        self.assertEqual(r.status_code, 202, r.data)
        for _ in range(100):
            state = self.client.get(self.URL + "upload/", {"job": r.data["job"]}).data
            if state["state"] == "done":
                break
            time.sleep(0.1)
        self.assertEqual(state["state"], "done")
        self.assertEqual(state["status"], 200, state)
        self.assertIn("Nothing has been saved yet", state["detail"])
        self.assertEqual(self.client.get(self.URL + "upload/", {"job": "nope"}).status_code, 404)


class PreviousMonthTests(SimpleTestCase):
    def test_previous_month_drivers_from_its_own_sheet(self):
        grid = [["BRANCH CODE", 16, 17, 999]] + [[f"r{i}", 0, 0, 0] for i in range(2, 111)]
        for key, row in ba.DRIVER_ROWS.items():
            grid[row - 1] = [key, 10.0, 5.0, 1000.0]               # 999 is not a branch
        book = {"tables": {"September 2026": grid}}
        out = ba.previous_totals(book, "2026-10", [16, 17])
        self.assertEqual(out["sheet"], "September 2026")
        self.assertEqual(out["opex"], 15.0)
        self.assertEqual(out["pbt_ex_banca"], 15.0 * len(ba.DRIVER_ROWS))
        self.assertIsNone(ba.previous_totals(book, "2026-12", [16]))   # no "November 2026"
        jan = ba.previous_totals({"tables": {"Dec 2025": grid}}, "2026-01", [16])
        self.assertEqual(jan["llp"], 10.0)


class DashboardShapeTests(SimpleTestCase):
    """dashboard() reads Finance's P&L Summary by its headings (as in the
    October 2026 file) and the PBT movement by month."""

    def test_reads_branches_total_movement_and_checker(self):
        from . import branch_pl as ba

        report = {
            "P&L Summary": [
                [None], [None],
                ["Rank", "Branch Code", "Branch", "Branch Interest Income on Loans",
                 "Net Interest Income", "OP Profit Before Provisions",
                 "PBT after Provisions (ex-HQ cost, Income & Bancassurance)  -",
                 "PBT after Provisions (ex-HQ Cost & Income), incl. Bancassurance",
                 "CIR (without provisions)", "NPL Ratio"],
                [1, 200, "Rehani ", 1243398.4, 329813.2, 362586.4, 341261.6, 342987.1, 0.109, 0.369],
                [2, 19, "Hurlingham ", 400.0, 300.0, 200.0, 150.0, 155.0, 0.4, 0.1],
                [None, None, "Total", 1243798.4, 330113.2, 362786.4, 341411.6, 343142.1, 0.17, 0.22],
                [None, "Checker "],
                [None, "Branch Profit", 1969688.4],
                [None, "HQ Cost", -2988618.9],
            ],
            "Branch_PBT_Movement": [
                [None, None, None, None, "PBT after Provisions"],
                [None, "Rank", "Branch Code", "Branch", "Sep 2026 MTD", "October 2026 MTD",
                 "PBT Movement MoM", "Comment"],
                [None, 1, 200, "Rehani ", 31065.7, 37173.3, 6107.6, "PBT increased by"],
            ],
        }
        board = ba.dashboard(report, {"200": {"deposits": 29e9, "loans": 19e9}},
                             {"200": {"deposits": 28.9e9}})
        rehani = board["branches"][0]
        self.assertEqual((rehani["code"], rehani["name"], rehani["rank"]), ("200", "Rehani", 1.0))
        self.assertEqual(rehani["pbt"], 342987.1)              # incl. bancassurance
        self.assertEqual(rehani["pbt_ex_banca"], 341261.6)
        self.assertEqual(rehani["npl_ratio"], 0.369)
        self.assertEqual(rehani["pbt_monthly"], [31065.7, 37173.3])
        self.assertEqual(rehani["pbt_change"], 6107.6)
        self.assertEqual(rehani["balances"]["deposits_today"], 28.9e9)
        self.assertEqual(len(board["branches"]), 2)
        self.assertEqual(board["total"]["pbt"], 343142.1)
        self.assertEqual(board["movement"]["months"], ["Sep 2026", "October 2026"])
        self.assertEqual([r["label"] for r in board["reconciliation"]], ["Branch Profit", "HQ Cost"])


class BranchAccountsTests(SimpleTestCase):
    def test_the_report_recomputes_from_the_inputs(self):
        book = ba.read_workbook(workbook())
        shared = {"evals": {}, "index": {}}
        self.assertEqual(ba.evaluate(book, "P&L Summary", 1, 2, shared), 100.0)   # Rehani
        self.assertEqual(ba.evaluate(book, "P&L Summary", 2, 2, shared), 40.0)    # River Road
        self.assertEqual(ba.evaluate(book, "P&L Summary", 1, 0, shared), 1.0)     # rank
        self.assertAlmostEqual(ba.evaluate(book, "P&L Summary", 1, 3, shared), 120.0)  # 100/10*12
        self.assertEqual(ba.evaluate(book, "Branch_PBT_Movement", 0, 1, shared), 140.0)

    def test_a_new_raw_tb_flows_through_every_sheet(self):
        book = ba.read_workbook(workbook())
        # A new month's trial balance: only the input sheet changes.
        book["tables"]["Raw TB"][1][5] = 250.0
        shared = {"evals": {}, "index": {}}
        self.assertEqual(ba.evaluate(book, "P&L Summary", 1, 2, shared), 250.0)
        self.assertEqual(ba.evaluate(book, "Branch_PBT_Movement", 0, 1, shared), 290.0)
