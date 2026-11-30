"""Branch Accounts workbook recomputed from its own formulas: a small book
shaped like Finance's - Raw TB (GL x cost centre), GL Mapping SUMIFS into
branch columns, 'This Month-BS & PL' rows, a P&L Summary that INDEX/MATCHes
into it and ranks branches, a date read with MONTH(). Real reader, engine,
proof."""
import datetime
import io

from django.test import SimpleTestCase
from openpyxl import Workbook

from . import branch_accounts as ba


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
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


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
