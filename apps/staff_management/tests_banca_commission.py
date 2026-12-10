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

    def test_freeze_takes_closed_months_once(self):
        import datetime
        from unittest import mock

        store = {}
        found = {"year": 2026, "report_date": datetime.date(2026, 11, 7), "file": "r1",
                 "months": [9, 10, 11], "branches": {"200": {9: 1.0, 10: 2.0, 11: 3.0}}}
        with mock.patch.object(bc, "saved", lambda y: store.get(y)), \
                mock.patch.object(bc, "_store", lambda y, d, f, w: store.__setitem__(y, d)):
            self.assertEqual(bc.freeze(found), [9, 10])        # November is still open
            later = dict(found, file="r2", report_date=datetime.date(2026, 12, 8),
                         branches={"200": {9: 99.0, 10: 99.0, 11: 4.0}})
            self.assertEqual(bc.freeze(later), [11])           # Sep/Oct never move
        self.assertEqual(store[2026]["branches"]["200"], {"9": 1.0, "10": 2.0, "11": 4.0})

    def test_seed_from_finance_tab(self):
        from unittest import mock

        store = {}
        tab = [["Code", "Branch", "Jan", "Feb"], [200, "REHANI", 148443, 159827],
               [999, "NOT A BRANCH", 1, 1]]
        with mock.patch.object(bc, "saved", lambda y: store.get(y)), \
                mock.patch.object(bc, "_store", lambda y, d, f, w: store.__setitem__(y, d)):
            self.assertEqual(bc.seed_from_workbook({"tables": {"Bancassurance ": tab}}, "2026-02"), 1)
        self.assertEqual(store[2026]["branches"], {"200": {"1": 148443.0, "2": 159827.0}})
        self.assertEqual(store[2026]["frozen"], {"1": "Finance workbook", "2": "Finance workbook"})

    def test_every_finance_branch_name_is_known(self):
        self.assertEqual(len(bc.BRANCHES), 22)
        self.assertEqual(bc.CODE_OF["THIKA ROAD MALL-TRM"], "260")
        self.assertEqual(bc._norm(" Harambee Ave Branch "), "HARAMBEE AVE")
