"""Ingest the SAP Trial Balance: a file shaped like Finance's Raw TB tab -
read, flagged, stored once per reporting date, traceable."""
import datetime
import io

from django.test import SimpleTestCase, TestCase
from openpyxl import Workbook

from . import sap_tb

HEAD = ["GL", "GL NAME", "NAME", "Cost Centers", "Cost Centers Name", "Act. Costs"]


def tb_file(rows, sheet="Raw TB"):
    wb = Workbook()
    ws = wb.active
    ws.title = sheet
    ws.append(HEAD)
    for r in rows:
        ws.append(r)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


ROWS = [
    [400001, "Interest on loans", "Rehani", 200, "Rehani Branch", -100.0],
    [400001, "Interest on loans", "Kitengela", 16, "Kitengela Branch", -40.0],
    [500001, "Staff costs", "Head office", 100, "Head office Branch", 90.0],
    [500001, "Staff costs", "HR", 100001, "HUMAN RESOURCE", 30.0],
    [101000002, "Petty cash float", "Not assigned", None, "Not assigned", 20.0],
    [500001, "Staff costs", "HR", 100001, "HUMAN RESOURCE", 30.0],     # repeats row 5
    [None, "", "", 200, "Rehani Branch", 5.0],                          # no GL
]


class ReadTests(SimpleTestCase):
    def test_lines_count_total_branch_and_flags(self):
        found = sap_tb.read(tb_file(ROWS), "tb.xlsx")
        self.assertEqual(found["record_count"], 7)
        self.assertEqual(str(found["total"]), "35.00")
        self.assertEqual(found["branches"], ["16", "200"])
        flags = [l["flag"] for l in found["lines"]]
        self.assertEqual(flags, ["", "", "", "", "unassigned", "duplicate", "incomplete"])
        self.assertEqual([l["branch_code"] for l in found["lines"][:4]], ["200", "16", "", ""])
        self.assertEqual(found["lines"][0]["source_row"], 2)          # the file's own row

    def test_head_office_and_support_units_are_not_branches(self):
        for cc in ("100", "116", "100001", "20001", ""):
            self.assertFalse(sap_tb.is_branch(cc), cc)
        for cc in ("16", "26", "200", "310", "600"):
            self.assertTrue(sap_tb.is_branch(cc), cc)

    def test_workbook_raw_tb_tab_or_first_sheet_or_csv(self):
        self.assertEqual(sap_tb.read(tb_file(ROWS[:2], sheet="Sheet1"), "x.xlsx")["record_count"], 2)
        text = ",".join(HEAD) + "\n400001,Interest,Rehani,200,Rehani Branch,\"-1,000.50\"\n"
        found = sap_tb.read(text.encode(), "tb.csv")
        self.assertEqual(str(found["total"]), "-1000.50")

    def test_wrong_headings_are_refused(self):
        wb = Workbook()
        wb.active.append(["Account", "Amount"])
        out = io.BytesIO()
        wb.save(out)
        with self.assertRaises(sap_tb.TrialBalanceError):
            sap_tb.read(out.getvalue(), "x.xlsx")


class SaveTests(TestCase):
    DATE = datetime.date(2026, 10, 31)

    def test_loaded_once_replace_and_same_file_elsewhere(self):
        from .models import SapTrialBalanceLine, SapTrialBalanceLoad

        found = sap_tb.read(tb_file(ROWS), "tb.xlsx")
        load = sap_tb.save(found, self.DATE, "tb.xlsx", "faith")
        self.assertEqual((load.record_count, load.duplicate_count, load.incomplete_count,
                          load.unassigned_count), (7, 1, 1, 1))
        self.assertEqual(SapTrialBalanceLine.objects.filter(load=load).count(), 7)
        with self.assertRaises(sap_tb.TrialBalanceError):
            sap_tb.save(found, self.DATE, "tb.xlsx", "faith")              # once a date
        with self.assertRaises(sap_tb.TrialBalanceError):
            sap_tb.save(found, datetime.date(2026, 11, 30), "tb.xlsx", "faith")  # same file
        other = sap_tb.read(tb_file(ROWS[:3]), "tb2.xlsx")
        sap_tb.save(other, self.DATE, "tb2.xlsx", "faith", replace=True)
        self.assertEqual(SapTrialBalanceLoad.objects.get().record_count, 3)
        self.assertEqual(SapTrialBalanceLine.objects.count(), 3)


class ApiTests(TestCase):
    URL = "/staff_management/branch-performance/trial-balance/"

    def setUp(self):
        from django.contrib.auth.models import Group, User
        from rest_framework.test import APIClient

        self.client = APIClient()
        user = User.objects.create_user("finance.tb")
        user.groups.add(Group.objects.get_or_create(name="finance")[0])
        self.client.force_authenticate(user)

    def post(self, **extra):
        from django.core.files.uploadedfile import SimpleUploadedFile

        return self.client.post(self.URL, dict({"file": SimpleUploadedFile("tb.xlsx", tb_file(ROWS)),
                                                "date": "2026-10-31"}, **extra), format="multipart")

    def test_check_then_apply_then_list(self):
        r = self.post()
        self.assertEqual(r.status_code, 200, r.data)
        self.assertFalse(r.data["applied"])
        self.assertIn("Nothing has been saved yet", r.data["detail"])
        r = self.post(apply="1")
        self.assertTrue(r.data["applied"], r.data)
        self.assertEqual(self.post(apply="1").status_code, 400)            # already loaded
        loads = self.client.get(self.URL).data["loads"]
        self.assertEqual([(l["reporting_date"], l["record_count"]) for l in loads],
                         [("2026-10-31", 7)])

    def test_bad_date_and_non_finance(self):
        from django.contrib.auth.models import User

        self.assertEqual(self.post(date="31/10/2026").status_code, 400)
        self.client.force_authenticate(User.objects.create_user("someone"))
        self.assertEqual(self.client.get(self.URL).status_code, 403)
