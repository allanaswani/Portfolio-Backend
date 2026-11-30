"""The workbook engine's MATCH, INDEX, XLOOKUP, SUMPRODUCT, RANK.EQ, EOMONTH
and TODAY - what Finance's Branch Accounts workbook needs (P&L Summary:
INDEX/MATCH into 'This Month-BS & PL', RANK.EQ for the rank). Each formula
is the engine's own parse of the text, evaluated on a small sheet."""
import datetime

from django.test import SimpleTestCase

from . import workbook_cards as wc

# A1:C4 - code, branch, profit
GRID = [["Code", "Branch", "Profit"],
        [200, "Rehani", 50.0],
        [20, "River Road", 80.0],
        [19, "Hurlingham", 65.0]]


class _Eval(wc.Evaluator):
    """The engine on one sheet, no scorecard around it."""

    def __init__(self, cells):
        self.spec = wc.SPECS[wc.BACK_OFFICE]
        self.book = {"tables": {"S": GRID}, "cards": {"S": {"grid": GRID, "f": cells}}}
        self.actuals, self.sheet, self.card = {}, "S", self.book["cards"]["S"]
        self.month, self.inputs, self.memo, self.busy = 10, {}, {}, set()
        self.array, self.list_name, self.list_override = False, "", {}
        self.holder, self.others = None, {}


def run(formula):
    ev = _Eval({"9,0": wc.formula_tokens(formula)})
    return ev.cell(9, 0)


class FunctionTests(SimpleTestCase):
    def test_match_exact_and_index(self):
        self.assertEqual(run("=MATCH(20,A2:A4,0)"), 2.0)
        self.assertEqual(run('=MATCH("hurlingham",B2:B4,0)'), 3.0)   # text without case
        self.assertEqual(run("=MATCH(99,A2:A4,0)"), wc.NA)
        # P&L Summary's own shape: INDEX(row, MATCH(code, codes row, 0)).
        self.assertEqual(run("=INDEX(C2:C4,MATCH(19,A2:A4,0))"), 65.0)
        self.assertEqual(run("=INDEX(A1:C4,3,2)"), "River Road")

    def test_xlookup(self):
        self.assertEqual(run('=_xlfn.XLOOKUP("Rehani",B2:B4,C2:C4)'), 50.0)
        self.assertEqual(run('=_xlfn.XLOOKUP("Kisumu",B2:B4,C2:C4,0)'), 0.0)
        self.assertEqual(run('=_xlfn.XLOOKUP("Kisumu",B2:B4,C2:C4)'), wc.NA)

    def test_sumproduct_and_rank(self):
        self.assertEqual(run("=SUMPRODUCT(A2:A4,C2:C4)"), 200 * 50 + 20 * 80 + 19 * 65)
        self.assertEqual(run("=_xlfn.RANK.EQ(C3,C2:C4,0)"), 1.0)     # 80: the highest
        self.assertEqual(run("=_xlfn.RANK.EQ(C2,C2:C4,0)"), 3.0)
        self.assertEqual(run("=_xlfn.RANK.EQ(C2,C2:C4,1)"), 1.0)     # ascending

    def test_eomonth_and_today(self):
        start = wc._to_serial(2026, 10, 15)
        end = run(f"=EOMONTH({start},0)")
        self.assertEqual(wc._from_serial(end), datetime.date(2026, 10, 31))
        self.assertEqual(wc._from_serial(run(f"=EOMONTH({start},-10)")),
                         datetime.date(2025, 12, 31))
        self.assertEqual(wc._from_serial(run("=TODAY()")), datetime.date.today())
