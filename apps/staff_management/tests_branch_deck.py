"""The Branch Financials deck: Finance's layout, a month's figures, Excel's
colour scales, own-branch decks, drivers from the previous month."""
import io

from django.test import SimpleTestCase
from pptx import Presentation

from . import branch_deck as bd

RATIOS = dict(deposit_growth=0.2, loan_growth=0.1, deposit_rate=0.05, loan_rate=0.12,
              spread=0.07, stage3_adjustment=0.001, stage3_loan_rate=0.11, npl_ratio=0.08,
              cost_of_risk=0.01)


def branch(code, name, rank, pbt, **more):
    b = dict(code=code, name=name, rank=rank, interest_income=1000.0, interest_expense=-400.0,
             ftp_income=50.0, nii=650.0, nfi=100.0, opex=-200.0, op_profit=550.0, llp=-50.0,
             banca=10.0, pbt_ex_banca=pbt, pbt=pbt + 10)
    b.update(RATIOS)
    b.update(more)
    return b


BOARD = {"branches": [branch("20", "River Road", 2, -5000.0, npl_ratio=0.3),
                      branch("200", "Rehani", 1, 341261.6, npl_ratio=0.02)],
         "total": dict(branch("", "", None, 336261.6), interest_income=2000.0)}


def tables(data):
    p = Presentation(io.BytesIO(data))
    out = [next(sh for sh in s.shapes if sh.has_table).table for s in list(p.slides)[1:3]]
    titles = [sh.text_frame.text for s in p.slides for sh in s.shapes
              if sh.has_text_frame and "YTD" in sh.text_frame.text]
    return p, out, titles


class ColourScaleTests(SimpleTestCase):
    def test_excel_three_colour_scale(self):
        scale = ("FF0000", ("percentile", 50), "FFEB84", "63BE7B")
        values = [0.0, 0.5, 1.0]
        self.assertEqual(bd.scale_colour(0.0, values, scale), "FF0000")
        self.assertEqual(bd.scale_colour(0.5, values, scale), "FFEB84")
        self.assertEqual(bd.scale_colour(1.0, values, scale), "63BE7B")
        # Each channel steps toward the far colour and is truncated.
        self.assertEqual(bd.scale_colour(0.25, values, scale), "FF7542")

    def test_fixed_midpoint_npl(self):
        scale = dict(bd.RATIO_SCALES)["npl_ratio"]
        self.assertEqual(bd.scale_colour(0.1, [0.02, 0.1, 0.44], scale), "FFEB84")

    def test_percentile_is_excel_inc(self):
        self.assertAlmostEqual(bd._percentile_inc([1, 2, 3, 4], 75), 3.25)


class DeckTests(SimpleTestCase):
    def test_month_rows_by_rank_amounts_and_signs(self):
        p, (pbt, ratios), titles = tables(bd.build(BOARD, "2026-11"))
        self.assertEqual(titles, ["Branch PBT before HQ costs – YTD November 2026",
                                  "Branch key ratios – YTD November 2026"])
        self.assertEqual(len(pbt.rows), 4)                       # header, 2 branches, total
        self.assertEqual([pbt.cell(r, 1).text for r in (1, 2, 3)], ["Rehani", "River Road", "Total"])
        self.assertEqual(pbt.cell(1, 11).text, "341,262 ")
        self.assertEqual(pbt.cell(2, 11).text, "(5,000)")
        self.assertIn("November", pbt.cell(0, 11).text)
        self.assertEqual(pbt.cell(3, 2).text, "2,000 ")
        self.assertEqual(ratios.cell(1, 9).text, "2.00%")
        self.assertIn("load October 2026", p.slides[3].shapes[-1].text_frame.text)

    def test_branch_manager_deck_has_their_branch_only(self):
        _p, (pbt, ratios), _t = tables(bd.build(BOARD, "2026-11", only="20"))
        self.assertEqual([pbt.cell(r, 1).text for r in range(1, len(pbt.rows))],
                         ["River Road", "Total"])
        self.assertEqual(len(ratios.rows), 3)

    def test_drivers_from_the_previous_month(self):
        prev = dict(BOARD["total"], interest_income=1000.0, pbt_ex_banca=335261.6)
        p = Presentation(io.BytesIO(bd.build(BOARD, "2026-11", prev)))
        charts = [sh for sh in p.slides[3].shapes if sh.has_chart]
        self.assertEqual(len(charts), 1)
        cats = list(charts[0].chart.plots[0].categories)
        self.assertEqual(cats[0], "October 2026 Branches YTD PBT")
        self.assertEqual(cats[-1], "November 2026 Branches YTD PBT")
        texts = [sh.text_frame.text for sh in p.slides[3].shapes if sh.has_text_frame]
        self.assertIn("+1 M (+0.3%)", texts)
