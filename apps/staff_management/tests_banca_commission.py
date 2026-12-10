"""The bancassurance report's branch commissions: the lower COMMISSIONS table
on Branch_Performance, branch names from the premiums table on the same row."""
import os
import tempfile

from django.test import SimpleTestCase
from openpyxl import Workbook

from . import banca_commission as bc


def report(folder, date="31-Oct-2026"):
    wb = Workbook()
    ws = wb.active
    ws.title = "Branch_Performance"
    # Zone tables (premiums at A, commissions at H).
    ws.cell(3, 8, "COMMISSIONS")
    ws.cell(4, 1, "zone")
    ws.cell(4, 8, "Sep-2026")
    ws.cell(4, 9, "Oct-2026")
    ws.cell(5, 1, "NAIROBI")
    ws.cell(5, 8, 1.0)
    # Branch tables, lower down: names on the left, no name in the commissions.
    ws.cell(9, 8, "COMMISSIONS")
    for j, h in enumerate(["Sep-2026", "Oct-2026", "ytd_cumulative"], start=8):
        ws.cell(10, j, h)
    rows = [("1", "NAIROBI", "REHANI BRANCH", 76682, 159464),
            ("2", "COAST", "MOMBASA BRANCH", 41903, 137661),
            ("3", "X", "HFCB-BI", 5, 5),
            (None, None, None, 118590, 297130)]                        # total row
    for i, (rank, zone, name, sep, oct_) in enumerate(rows, start=11):
        ws.cell(i, 1, rank)
        ws.cell(i, 2, zone)
        ws.cell(i, 3, name)
        ws.cell(i, 8, sep)
        ws.cell(i, 9, oct_)
        ws.cell(i, 10, sep + oct_)
    path = os.path.join(folder, f"Bancassurance report - {date}.xlsx")
    wb.save(path)
    return path


class ReadTests(SimpleTestCase):
    def test_branch_rows_months_and_ytd(self):
        with tempfile.TemporaryDirectory() as d:
            path = report(d)
            found = bc.read(path)
        self.assertEqual(found["year"], 2026)
        self.assertEqual(found["months"], [9, 10])
        self.assertEqual(found["branches"], {"200": {9: 76682.0, 10: 159464.0},
                                             "300": {9: 41903.0, 10: 137661.0}})
        self.assertEqual(found["unmatched"], ["HFCB-BI"])
        self.assertEqual(bc.ytd(found, 10)["200"], 236146.0)
        self.assertEqual(bc.ytd(found, 9)["300"], 41903.0)

    def test_latest_report_by_date_in_name(self):
        with tempfile.TemporaryDirectory() as d:
            report(d, "07-Nov-2026")
            report(d, "31-Oct-2026")
            self.assertTrue(bc.latest_report((d,)).endswith("07-Nov-2026.xlsx"))
            self.assertIsNone(bc.latest_report((os.path.join(d, "none"),)))

    def test_every_finance_branch_name_is_known(self):
        self.assertEqual(len(bc.BRANCHES), 22)
        self.assertEqual(bc.CODE_OF["THIKA ROAD MALL-TRM"], "260")
        self.assertEqual(bc._norm(" Harambee Ave Branch "), "HARAMBEE AVE")
