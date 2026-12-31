"""The back-office cards, computed from the workbook's own formulas.

Against the real files (2026_BO_Non_Sales_Scorecards - Q2 with_updated_targets
.xlsb over 2026_BO_Actual_Template.xlsx) every one of the 108 September cards
the desk's macro recorded on Monthly_Summ comes out exactly - Bob Waigwa's
92.58% among them. These tests hold the evaluator to the same rules on a
small card of their own, built the way the reader builds one.
"""

import datetime

from django.test import SimpleTestCase, TestCase

from . import workbook_cards as bo

CARD = "TELLER_SCORECARD"


def ref(r, c, sheet=None):
    return ["r", sheet, r, c]


def area(r1, c1, r2, c2, sheet=None):
    return ["a", sheet, r1, c1, r2, c2]


def n(v):
    return ["n", v]


def book():
    """A teller card of three lines, as read_scorecards would return it.

    Rows are 0-based: row 9 is the card's row 10.
    """
    grid = [[None] * 16 for _ in range(14)]
    grid[7][1] = "Perspective"
    grid[9][1] = "Financials 10.0%"
    for r, measure, weight, pm, feed in (
            (9, "Account Opening", 0.5, 4.0, "CASA"),
            (10, "Training hours", 0.3, 48.0, "Training_hours"),
            (11, "NPS", 0.2, 0.6, "NPS")):
        grid[r][2], grid[r][4], grid[r][5], grid[r][11] = (measure, weight,
                                                           pm, feed)
    grid[12][1] = "TOTAL SCORE:"

    def actual(r):
        # +VLOOKUP($C$2, INDIRECT("[t.xlsx]"&$L10&"!"&"$c:$R"), $O$1, 0)
        return [ref(1, 2), n("[t.xlsx]"), ref(r, 11), ["b", "&"], n("!"),
                ["b", "&"], n("$c:$R"), ["b", "&"], ["f", "INDIRECT", 1],
                ref(0, 14), n(0.0), ["f", "VLOOKUP", 4], ["u", "+"]]

    capped = lambda r, cap: [  # noqa: E731 - IF(H/G>cap, cap, H/G)
        ref(r, 7), ref(r, 6), ["b", "/"], n(cap), ["b", ">"], n(cap),
        ref(r, 7), ref(r, 6), ["b", "/"], ["f", "IF", 3]]
    f = {
        "0,14": [ref(0, 1, "Constants")],                       # O1
        # G10 = F10*('Constants'!$B$2 - M10): monthly × months elapsed
        "9,6": [ref(9, 5), ref(1, 1, "Constants"), ref(9, 12), ["b", "-"],
                ["b", "*"]],
        # G11 = F11*(('Constants'!$B$2 - M11)/12): annual × months/12
        "10,6": [ref(10, 5), ref(1, 1, "Constants"), ref(10, 12), ["b", "-"],
                 n(12.0), ["b", "/"], ["b", "*"]],
        "11,6": [ref(11, 5)],                                    # a level
        "9,7": actual(9), "10,7": actual(10), "11,7": actual(11),
        "9,8": capped(9, 1.2), "10,8": capped(10, 1.0),
        "11,8": capped(11, 1.2),
        # M = prorate, from the List: VLOOKUP($C$2, List!C:O, 13, 0)
        **{f"{r},12": [ref(1, 2), area(0, 2, 1048575, 14, "List"), n(13.0),
                       n(0.0), ["f", "VLOOKUP", 4]] for r in (9, 10, 11)},
        **{f"{r},9": [ref(r, 8), ref(r, 4), ["b", "*"]] for r in (9, 10, 11)},
        # J6 = SUM(J10:J12)/1 - tAttrSum, the compact SUM
        "5,9": [area(9, 9, 11, 9), ["f", "SUM", 1]],
    }
    list_grid = [["StaffPF-Number", "StaffSalesCode", "Staff - Name", "Role",
                  "Branch"] + [None] * 10,
                 [3783.0, "BCK3783", "Bob Waigwa", "Teller", "Kitengela"]
                 + [None] * 9 + [0.0],
                 [9999.0, "NEW9999", "New Joiner", "Teller", "Kitengela"]
                 + [None] * 9 + [6.0]]
    summ = [["PF", "SalesCode", "Name", "Role", "Branch", "Zone"]
            + [None] * 12,
            [3783.0, "BCK3783", "x", "Teller", "Kitengela", "Zone A",
             0.5] + [None] * 11]
    return {"cards": {CARD: {"grid": grid, "f": f}},
            "tables": {"List": list_grid,
                       "Constants": [["Month_column", 13.0],
                                     ["Month_count", 9.0], [None], [None],
                                     ["Year", 2026.0]],
                       "Monthly_Summ": summ},
            "problems": []}


def template(values):
    """{sheet: {name: [Jan … Dec]}} → the actuals template's grids."""
    out = {}
    for sheet, people in values.items():
        grid = [["PF", "Code", "Staff - Name", "Role", "Branch", "Zone"]
                + [f"2026-{m:02d}-01" for m in range(1, 13)]]
        for name, months in people.items():
            grid.append([1.0, "X", name, "Teller", "Kitengela", "Zone A"]
                        + months + [None] * (12 - len(months)))
        out[sheet] = grid
    return out


ACTUALS = template({
    "CASA": {"Bob Waigwa": [2, 4, 6, 8, 10, 12, 14, 20, 26],
             "New Joiner": [0, 0, 0, 0, 0, 0, 1, 2, 3]},
    "Training_hours": {"Bob Waigwa": [0, 6, 11, 15, 18, 22, 22, 22, 40],
                       "New Joiner": [0, 0, 0, 0, 0, 0, 0, 0, 5]},
    "NPS": {"Bob Waigwa": [0.5] * 8 + [0.7241379310344828]},
})


def holder(name):
    return next(h for h in bo.holders(book()) if h.name == name)


class EvaluatorTests(TestCase):

    def test_the_month_picks_the_template_column_and_the_target(self):
        card = bo.compute(book(), ACTUALS, holder("Bob Waigwa"), 9)
        opening, training, nps = card["lines"]
        self.assertEqual((opening["ytd_target"], opening["actual"]),
                         (36.0, 26))
        self.assertAlmostEqual(opening["score"], 26 / 36)
        # 48 a year, nine months gone: 36. 40 hours is over - capped at 100%.
        self.assertEqual((training["ytd_target"], training["actual"]),
                         (36.0, 40))
        self.assertEqual(training["score"], 1.0)
        self.assertEqual(nps["score"], 1.2)
        self.assertAlmostEqual(card["total"],
                               0.5 * 26 / 36 + 0.3 * 1.0 + 0.2 * 1.2)

        august = bo.compute(book(), ACTUALS, holder("Bob Waigwa"), 8)
        self.assertEqual(august["lines"][0]["ytd_target"], 32.0)
        self.assertEqual(august["lines"][0]["actual"], 20)

    def test_a_joiner_is_prorated_from_the_list(self):
        card = bo.compute(book(), ACTUALS, holder("New Joiner"), 9)
        # Six months before joining: 4 × (9 - 6) = 12.
        self.assertEqual(card["lines"][0]["ytd_target"], 12.0)

    def test_a_name_the_template_lacks_is_the_workbooks_own_na(self):
        card = bo.compute(book(), ACTUALS, holder("New Joiner"), 9)
        self.assertEqual(card["lines"][2]["actual"], {"e": "#N/A"})
        self.assertEqual(card["total"], {"e": "#N/A"})

    def test_months_ignore_a_stray_figure(self):
        stray = template({"CASA": {"Bob Waigwa": [1, 2, 3, 0, 0, 0, 0, 0, 0,
                                                  1]},
                          "KYC": {f"P{i}": [1, 1, 1] for i in range(10)}})
        self.assertEqual(bo.template_months(stray), [1, 2, 3])

    def test_excel_comparisons(self):
        self.assertTrue(bo._compare("<", 5.0, "a"))       # text after numbers
        self.assertTrue(bo._compare("=", "Bob", "bob"))   # no case
        self.assertTrue(bo._compare("=", None, 0.0))      # blank is 0
        self.assertEqual(bo._round("ROUNDUP", 2.01, 0), 3.0)


class StoredCardTests(TestCase):

    def setUp(self):
        stored = bo.rebuild(book(), ACTUALS, loaded_by="test")
        self.assertEqual(stored, 2 * 9)

    def test_the_card_page_shows_the_workbook_card(self):
        from .live_scorecard import build_card, resolve_person

        person = resolve_person("BCK3783")
        self.assertEqual(person.role_code, "bo_teller")
        self.assertEqual(person.branch, "Kitengela")
        card = build_card("BCK3783", as_at=datetime.date(2026, 9, 30))
        self.assertTrue(card["has_card"])
        self.assertAlmostEqual(card["performance_score"],
                               round(0.5 * 26 / 36 + 0.3 + 0.24, 4))
        lines = [ln for p in card["perspectives"] for ln in p["lines"]]
        self.assertEqual([ln["ytd_target"] for ln in lines], [36.0, 36.0, 0.6])
        self.assertEqual(card["coverage_note"], "")
        self.assertEqual(len(card["months_loaded"]), 9)

    def test_the_score_the_macro_recorded_wins_and_says_so(self):
        """January was recorded at 50% with that month's targets."""
        from .live_scorecard import build_card

        card = build_card("BCK3783", as_at=datetime.date(2026, 1, 31))
        self.assertEqual(card["performance_score"], 0.5)
        self.assertIn("recorded 50.0%", card["coverage_note"])

    def test_the_desks_september_figure_meets_septembers_target(self):
        """October is open and the desk's latest is September: each line
        shows September's year to date against September's target, not
        ten months of target."""
        bo.save_file("scorecards", book())
        bo.save_file("actuals", ACTUALS)
        card = bo.live_card("BCK3783", None, datetime.date(2026, 10, 31))
        lines = [ln for p in card["perspectives"] for ln in p["lines"]]
        opening, training = lines[0], lines[1]
        # 4 a month × 9 = 36, not 40; 48 a year × 9/12 = 36, not 40.
        self.assertEqual((opening["ytd_target"], opening["ytd_actual"]),
                         (36.0, 26))
        self.assertAlmostEqual(opening["score"], 26 / 36)
        self.assertEqual((training["ytd_target"], training["ytd_actual"]),
                         (36.0, 40))
        self.assertIn("(Sep 2026)", opening["as_at"])
        self.assertAlmostEqual(card["performance_score"],
                               round(0.5 * 26 / 36 + 0.3 + 0.24, 4))

    def _open_month_with_a_proven_feed(self, **feed):
        from unittest.mock import patch

        from . import bo_live_feeds

        bo.save_file("scorecards", book())
        bo.save_file("actuals", ACTUALS)
        bo.save_file(bo_live_feeds.STORE_KIND, {"CASA": dict({
            "kind": "code_count", "sheet": "CASA", "codes": ["1"], "rows": "all",
            "cumulative": True, "month": "2026-09"}, **feed)})
        with patch.object(bo_live_feeds, "live_value", return_value=30.0):
            return bo.live_card("BCK3783", None, datetime.date(2026, 10, 31))

    def test_only_a_proven_line_reads_live_and_the_card_says_how_many(self):
        card = self._open_month_with_a_proven_feed()
        opening, training, _ = [ln for p in card["perspectives"] for ln in p["lines"]]
        # October's own target (4 x 10), and the card's formula read the figure.
        self.assertEqual((opening["ytd_target"], opening["ytd_actual"]), (40.0, 30.0))
        self.assertAlmostEqual(opening["score"], 30 / 40)
        self.assertEqual(opening["as_at"], "live, as at 31 Oct 2026")
        self.assertIn("(Sep 2026)", training["as_at"])
        self.assertEqual(card["live_lines"], 1)
        self.assertIn("1 of 3 lines read today's figures", card["how_scored"])
        self.assertIn("2 show the desk's latest figure (up to September 2026)",
                      card["how_scored"])

    def test_what_was_added_after_the_desks_month_still_counts(self):
        """The warehouse's year to date reads below the desk's (a definition
        that counts differently), but October still added to it: the card
        shows the desk's September plus the warehouse's October movement."""
        from unittest.mock import patch

        from . import live_scorecard

        bo.save_file("scorecards", book())
        bo.save_file("actuals", ACTUALS)

        def engine(ytd):
            return {"perspectives": [{"lines": [
                {"kpi_code": "training", "kpi_name": "Training hours",
                 "ytd_actual": ytd}]}]}

        with patch.object(live_scorecard, "_engine_card",
                          return_value=engine(25.0)) as earlier:
            card = bo.live_card("BCK3783", engine(30.0), datetime.date(2026, 10, 31))
        self.assertEqual(earlier.call_args.kwargs["as_at"], datetime.date(2026, 9, 30))
        training = card["perspectives"][0]["lines"][1]
        self.assertEqual(training["ytd_actual"], 45.0)        # 40 + (30 - 25)
        self.assertIn("the desk's year to date to Sep 2026 (40) plus 5 from the "
                      "warehouse since", training["as_at"])

        # Nothing added since: the desk's figure stands, and says why.
        with patch.object(live_scorecard, "_engine_card", return_value=engine(30.0)):
            card = bo.live_card("BCK3783", engine(30.0), datetime.date(2026, 10, 31))
        training = card["perspectives"][0]["lines"][1]
        self.assertEqual(training["ytd_actual"], 40)
        self.assertIn("the warehouse reads 30", training["as_at"])

    def test_nothing_proven_says_so_rather_than_calling_the_card_live(self):
        bo.save_file("scorecards", book())
        bo.save_file("actuals", ACTUALS)
        card = bo.live_card("BCK3783", None, datetime.date(2026, 10, 31))
        self.assertEqual(card["live_lines"], 0)
        self.assertIn("0 of 3 lines read today's figures", card["how_scored"])

    def test_the_desk_check_lists_cards_that_differ(self):
        from io import StringIO

        from django.core.management import call_command

        bo.save_file("scorecards", book())
        bo.save_file("actuals", ACTUALS)
        out = StringIO()
        call_command("scorecard_desk_check", stdout=out)
        text = out.getvalue()
        self.assertIn("person-months match the desk", text)
        # January was recorded at 50% with that month's targets: it differs.
        self.assertIn("BCK3783", text)

    def test_a_row_spelt_differently_is_found_by_sales_code(self):
        """Joseph Gatundu: the card looks rows up by name, and a template row
        spelt differently left Productivity #N/A while the desk scored him."""
        renamed = {}
        for sheet, grid in ACTUALS.items():
            rows = [list(r) for r in grid]
            for r in rows[1:]:
                if r[2] == "Bob Waigwa":
                    r[1], r[2] = "BCK3783", "Waigwa, Bob"
            renamed[sheet] = rows
        card = bo.compute(book(), renamed, holder("Bob Waigwa"), 9)
        self.assertNotIsInstance(card["lines"][2]["actual"], dict)
        self.assertAlmostEqual(card["lines"][2]["actual"], 0.7241379310344828)
        self.assertNotIsInstance(card["total"], dict)

    def test_a_missing_row_waits_rather_than_unscoring_the_card(self):
        """A line the workbook shows as #N/A (no row for the person on that
        sheet) waits and is not counted; the card keeps a score and is not
        "Not scored" - the desk scored Joseph Gatundu from a row our copy
        lacked."""
        from unittest.mock import patch

        bo.save_file("scorecards", book())
        bo.save_file("actuals", ACTUALS)
        real = bo.compute

        def no_row_on_the_first_line(*args, **kwargs):
            card = real(*args, **kwargs)
            first = card["lines"][0]
            first["actual"] = first["score"] = first["weighted"] = {"e": "#N/A"}
            return card

        with patch.object(bo, "compute", side_effect=no_row_on_the_first_line):
            card = bo.live_card("BCK3783", None, datetime.date(2026, 10, 31))
        self.assertEqual(card["not_scored"], "")
        self.assertIsNotNone(card["performance_score"])
        # It waits (not counted) rather than unscoring the whole card.
        self.assertTrue(card["perspectives"][0]["lines"][0]["pending"])

    def _div0_on_nps(self, engine_line):
        from unittest.mock import patch

        bo.save_file("scorecards", book())
        bo.save_file("actuals", ACTUALS)
        real = bo.compute

        def no_target_on_nps(*args, **kwargs):
            card = real(*args, **kwargs)
            card["lines"][2]["score"] = card["lines"][2]["weighted"] = {"e": "#DIV/0!"}
            return card

        engine = {"has_card": True, "live": True, "perspectives": [{"lines": [
            {"kpi_code": "zz", "kpi_name": "NPS", **engine_line}]}]}
        with patch.object(bo, "compute", side_effect=no_target_on_nps):
            return bo.live_card("BCK3783", engine, datetime.date(2026, 10, 31))

    def test_a_line_whose_base_is_genuinely_zero_is_left_off_and_the_rest_scored(self):
        """Jackson Nyawa: his allocated customers had no December 2025 loan
        book, so Asset Growth has no target - the card scores the rest."""
        card = self._div0_on_nps({
            "pending_label": "No target set", "pending": "x",
            "base_is_zero": "the customers allocated to this sales code had no "
                            "loan balance at December 2025"})
        self.assertIsNotNone(card["performance_score"])
        self.assertIn("Not applicable", card["not_applicable"])
        nps = card["perspectives"][0]["lines"][2]
        self.assertEqual(nps["pending_label"], "Not applicable")
        self.assertIsNone(nps["score"])
        lines = [ln for p in card["perspectives"] for ln in p["lines"]]
        rest = sum(ln["weighted_score"] or 0 for ln in lines)
        self.assertAlmostEqual(card["performance_score"],
                               round(rest / (1 - nps["weight"]), 4), places=4)

    def test_a_line_whose_base_could_not_be_read_still_leaves_the_card_unscored(self):
        card = self._div0_on_nps({"pending_label": "No target set",
                                  "pending": "the table could not be read"})
        self.assertIsNone(card["performance_score"])
        self.assertIn("Not scored", card["not_scored"])

    def test_a_line_with_no_target_says_why(self):
        """A #DIV/0! line shows the engine's reason it has no target, not
        just the error (Jackson Nyawa's Income Contribution, Asset Growth)."""
        from unittest.mock import patch

        bo.save_file("scorecards", book())
        bo.save_file("actuals", ACTUALS)
        real = bo.compute

        def no_target_on_nps(*args, **kwargs):
            card = real(*args, **kwargs)
            card["lines"][2]["score"] = card["lines"][2]["weighted"] = {"e": "#DIV/0!"}
            return card

        engine = {"has_card": True, "live": True, "perspectives": [{"lines": [
            {"kpi_code": "zz", "kpi_name": "NPS", "pending_label": "No target set",
             "pending": "the customers allocated to you had no loan balance at December 2025"}]}]}
        with patch.object(bo, "compute", side_effect=no_target_on_nps):
            card = bo.live_card("BCK3783", engine, datetime.date(2026, 10, 31))
        nps = card["perspectives"][0]["lines"][2]
        self.assertIn("No target for this line", nps["pending"])
        self.assertIn("no loan balance at December 2025", nps["pending"])

    def test_an_audit_line_with_no_return_still_builds_the_card(self):
        """No audit return loaded: the card must still build. A variable the
        audit lines reused crashed every back-office live card on 23 Nov 2026,
        and the page fell back to the general card (Joseph Gatundu 0.7%)."""
        b = book()
        b["cards"][CARD]["grid"][11][11] = "Branch_Audit"
        actuals = dict(ACTUALS)
        actuals.update(template({"Branch_Audit": {"Bob Waigwa": [0.8] * 9}}))
        bo.save_file("scorecards", b)
        bo.save_file("actuals", actuals)
        card = bo.live_card("BCK3783", None, datetime.date(2026, 10, 31))
        self.assertIsNotNone(card)
        self.assertTrue(card["has_card"])

    def test_the_audit_lines_read_internal_audits_return(self):
        """Branch_Audit_Resolution is the return's implementation rate and
        Branch_Audit its grade on the bank's audit band (Eldoret 0.93 / 1,
        Rehani 0.82 / 0.8 on the desk's own template)."""
        from .audit_returns import fold_branch
        from .models import ScAuditReturn

        def with_feed(feed):
            b = book()
            b["cards"][CARD]["grid"][11][11] = feed
            return b

        actuals = dict(ACTUALS)
        for feed in ("Branch_Audit_Resolution", "Branch_Audit"):
            actuals.update(template({feed: {"Bob Waigwa": [0.5] * 9}}))
        ScAuditReturn.objects.create(period="2026-09", branch="Kitengela",
                                     branch_key=fold_branch("Kitengela"),
                                     audit_score=1.72, implementation=0.82)
        bo.save_file("actuals", actuals)
        for feed, expected, words in (("Branch_Audit_Resolution", 0.82, "implementation 82%"),
                                      ("Branch_Audit", 0.8, "grade 1.72")):
            bo.save_file("scorecards", with_feed(feed))
            card = bo.live_card("BCK3783", None, datetime.date(2026, 10, 31))
            line = card["perspectives"][0]["lines"][2]
            self.assertAlmostEqual(line["ytd_actual"], expected)
            self.assertIn(words, line["as_at"])
        # A grade at or under 1.65 scores 1 on the band.
        ScAuditReturn.objects.filter(branch="Kitengela").update(audit_score=1.65)
        card = bo.live_card("BCK3783", None, datetime.date(2026, 10, 31))
        self.assertEqual(card["perspectives"][0]["lines"][2]["ytd_actual"], 1.0)

    def test_a_line_the_workbook_shows_as_an_error_leaves_no_score(self):
        """The workbook's total over an error is the error, so the desk gives
        no score. The live card used to add up only the lines with a number
        (Jackson Nyawa JN3696: 28.1% on 27.5% of his weight, 13 lines dividing
        by a target of 0)."""
        from unittest.mock import patch

        bo.save_file("scorecards", book())
        bo.save_file("actuals", ACTUALS)
        real = bo.compute

        def no_target_on_the_first_line(*args, **kwargs):
            card = real(*args, **kwargs)
            first = card["lines"][0]
            first["score"] = first["weighted"] = {"e": "#DIV/0!"}
            return card

        with patch.object(bo, "compute", side_effect=no_target_on_the_first_line):
            card = bo.live_card("BCK3783", None, datetime.date(2026, 10, 31))
        self.assertIsNone(card["performance_score"])
        self.assertIn("Not scored", card["not_scored"])
        self.assertIn("target is 0", card["not_scored"])
        self.assertIn("Not scored", card["coverage_note"])
        # The same person with every line scored keeps the score.
        bob = bo.live_card("BCK3783", None, datetime.date(2026, 10, 31))
        self.assertIsNotNone(bob["performance_score"])
        self.assertEqual(bob["not_scored"], "")

    def test_a_feed_proven_for_another_role_leaves_this_person_on_the_desk(self):
        card = self._open_month_with_a_proven_feed(roles=["BOM"])
        opening = card["perspectives"][0]["lines"][0]
        self.assertEqual(opening["ytd_actual"], 26)
        self.assertIn("(Sep 2026)", opening["as_at"])
        self.assertEqual(card["live_lines"], 0)

    def test_a_proven_trail_figure_reaches_the_card_by_name_too(self):
        from unittest.mock import patch

        from . import bo_live_feeds

        with patch.object(bo_live_feeds, "_iapply_live", return_value=30.0) as read:
            bo.save_file("scorecards", book())
            bo.save_file("actuals", ACTUALS)
            bo.save_file(bo_live_feeds.STORE_KIND, {"CASA": {
                "kind": "iapply", "sheet": "CASA", "measure": "apps_per_day", "span": "month",
                "identity": "code", "cumulative": False, "month": "2026-09"}})
            card = bo.live_card("BCK3783", None, datetime.date(2026, 10, 31))
        self.assertEqual(card["perspectives"][0]["lines"][0]["ytd_actual"], 30.0)
        self.assertEqual(read.call_args.args[2], "Bob Waigwa")

    def test_a_figure_the_cards_formula_does_not_find_is_not_called_live(self):
        from unittest.mock import patch

        with patch.object(bo, "_put_template", return_value=True):
            card = self._open_month_with_a_proven_feed()
        opening = card["perspectives"][0]["lines"][0]
        self.assertEqual(opening["ytd_actual"], 26)
        self.assertIn("(Sep 2026)", opening["as_at"])
        self.assertEqual(card["live_lines"], 0)

    def test_a_person_is_found_by_code_first_and_then_by_name(self):
        grids = template({"CASA": {"Bob Waigwa": [1], "New Joiner": [2]}})
        grids["CASA"][2][1] = "BCK3783"
        # Code wins over a name on someone else's row.
        self.assertEqual(bo._template_row(grids, "CASA", "BCK3783", 0, "Bob Waigwa")[2],
                         "New Joiner")
        self.assertEqual(bo._template_row(grids, "CASA", "NOPE", 0, "bob waigwa")[2],
                         "Bob Waigwa")
        self.assertIsNone(bo._template_row(grids, "CASA", "NOPE"))

    def test_a_feed_proven_for_this_role_reads_live(self):
        card = self._open_month_with_a_proven_feed(roles=["Teller"])
        self.assertEqual(card["perspectives"][0]["lines"][0]["ytd_actual"], 30.0)

    def test_a_line_awarded_in_full_and_one_that_then_waits_for_cx(self):
        """19 Nov 2026, the CX team on the Branch Service Ambassador card: SLA
        in full until branch automation is deployed; CSAT in full to October,
        then CX's own score - never the desk's blank September as a 0."""
        from unittest import mock

        bo.save_file("scorecards", book())
        bo.save_file("actuals", ACTUALS)
        rules = (
            {"sheet": CARD, "feed": "Training_hours", "until": None, "why": "not measured yet"},
            {"sheet": CARD, "feed": "NPS", "until": (2026, 10), "then": "wait",
             "why": "the survey had not started"},
        )
        with mock.patch.object(bo, "AWARDED_FULL", rules):
            october = bo.live_card("BCK3783", None, datetime.date(2026, 10, 31))
            november = bo.live_card("BCK3783", None, datetime.date(2026, 11, 30))
        _, training, nps = [ln for p in october["perspectives"] for ln in p["lines"]]
        # 100% of the weight, not the 120% cap: the actual is the YTD target.
        self.assertEqual((training["ytd_target"], training["ytd_actual"]), (40.0, 40.0))
        self.assertAlmostEqual(training["score"], 1.0)
        self.assertEqual((nps["ytd_actual"], nps["score"]), (0.6, 1.0))
        self.assertEqual(nps["as_at"],
                         "full score awarded: the survey had not started (CX team, 19 Nov 2026)")
        self.assertEqual(october["pending_lines"], 0)

        _, training, nps = [ln for p in november["perspectives"] for ln in p["lines"]]
        self.assertAlmostEqual(training["score"], 1.0)
        self.assertIsNone(nps["ytd_actual"])
        self.assertIn("Waiting for the CX team's NPS score; up to October 2026",
                      nps["pending"])
        self.assertEqual(november["pending_lines"], 1)

    def test_awarded_full_names_only_the_bsa_lines_cx_asked_for(self):
        self.assertEqual(bo.awarded_full("BSA_SCORECARD", "SLA", 2027, 3)[1], "full")
        self.assertEqual(bo.awarded_full("BSA_SCORECARD", "CSAT", 2026, 10)[1], "full")
        self.assertEqual(bo.awarded_full("BSA_SCORECARD", "CSAT", 2026, 11)[1], "wait")
        self.assertEqual(bo.awarded_full("BSA_SCORECARD", "NPS", 2026, 10), (None, None))
        self.assertEqual(bo.awarded_full("TELLER_SCORECARD", "SLA", 2026, 10), (None, None))

    def test_a_month_before_any_card_says_so(self):
        from .live_scorecard import build_card

        # Outside the workbook's year: not a workbook card, stored or live.
        card = build_card("BCK3783", as_at=datetime.date(2025, 12, 31))
        self.assertNotIn("workbook_card", card)


def sales_book():
    """A Business_Banking card of two lines, the sales workbook's way:
    targets SUMIF'd off Summary Allocation by name, actuals by INDIRECT,
    the score in K2. Rows are 0-based."""
    sheet = "Business_Banking"
    grid = [[None] * 16 for _ in range(12)]
    grid[4][1] = "KPI"
    grid[5][1] = "Weighted sales (100.0%)"
    for r, measure, weight, feed in ((5, "New Customers", 0.6,
                                      "New_Customers"),
                                     (6, "Trade Finance", 0.4,
                                      "Trade_Finance_Income")):
        grid[r][2], grid[r][4], grid[r][12] = measure, weight, feed
    grid[10][0] = "Reviewee Name:"
    alloc = area(0, 2, 1048575, 2, "Summary Allocation")

    def actual(r):
        return [ref(1, 2), n("[2026_Actual_Template.xlsx]"), ref(r, 12),
                ["b", "&"], n("!"), ["b", "&"], n("$c:$R"), ["b", "&"],
                ["f", "INDIRECT", 1], ref(0, 13), n(0.0),
                ["f", "VLOOKUP", 4]]

    f = {
        "0,13": [ref(4, 1, "Constants")],                       # N1
        # H6 = SUMIF(alloc C, $C$2, alloc D)
        "5,7": [alloc, ref(1, 2), area(0, 3, 1048575, 3,
                                       "Summary Allocation"),
                ["f", "SUMIF", 3]],
        "6,7": [area(0, 4, 1048575, 4, "Summary Allocation"), alloc,
                ref(1, 2), ["f", "SUMIFS", 3]],
        # I = H/(12/months)
        "5,8": [ref(5, 7), n(12.0), ref(5, 1, "Constants"), ["b", "/"],
                ["b", "/"]],
        # an array formula: SUM(2^ROW(INDIRECT("1:"&months))) - 2+4+8 = 14
        "6,8": [["array"], n(2.0), n("1:"), ref(5, 1, "Constants"),
                ["b", "&"], ["f", "INDIRECT", 1], ["f", "ROW", 1],
                ["b", "^"], ["f", "SUM", 1]],
        "5,9": actual(5), "6,9": actual(6),
        **{f"{r},10": [ref(r, 9), ref(r, 8), ["b", "/"]] for r in (5, 6)},
        **{f"{r},11": [ref(r, 10), ref(r, 4), ["b", "*"]] for r in (5, 6)},
        "1,10": [area(5, 11, 6, 11), ["f", "SUM", 1]],          # K2
    }
    list_grid = [["sales_code", "name", "role", "branch", "BBM"],
                 ["CM1", "Charles Muchiri", "SME RM", "Machakos", "Boss"]]
    allocation = [["x", "y", "name", "new", "trade"],
                  [None, None, "Charles Muchiri", 24.0, 70.0]]
    summ = [[None]] * 4 + [["sales_code", "Name", "Role", "Branch"]
                           + [None] * 12,
                           ["CM1", "Charles Muchiri", "SME RM", "Machakos",
                            0.25]]
    return {"book": bo.SALES,
            "cards": {sheet: {"grid": grid, "f": f}},
            "tables": {"List": list_grid, "Summary Allocation": allocation,
                       "Constants": [["Year", 2026.0], [None], [None],
                                     [None], ["Month_column", 7.0],
                                     ["Month_count", 3.0]],
                       "Monthly_Summ": summ},
            "problems": []}


SALES_ACTUALS = template({
    "New_Customers": {"Charles Muchiri": [2, 4, 6]},
    # The card asks for "Trade_Finance_Income"; Excel ignores the case.
    "Trade_Finance_income": {"Charles Muchiri": [5, 10, 14]},
    "Asset_Drawdown": {},
})


class SalesWorkbookTests(TestCase):

    def test_targets_actuals_and_the_array_formula(self):
        book = sales_book()
        holder = bo.holders(book)[0]
        self.assertEqual(holder.sheet, "Business_Banking")
        card = bo.compute(book, SALES_ACTUALS, holder, 3)
        customers, trade = card["lines"]
        self.assertEqual(customers["pm"], 24.0)          # SUMIF
        self.assertEqual(customers["ytd_target"], 6.0)   # 24 / (12/3)
        self.assertEqual(customers["actual"], 6)
        self.assertEqual(trade["pm"], 70.0)              # SUMIFS
        self.assertEqual(trade["ytd_target"], 14.0)      # 2+4+8
        self.assertEqual(trade["actual"], 14)            # case-blind sheet
        self.assertAlmostEqual(card["total"], 1.0)

    def test_a_closed_month_is_the_workbook_card_and_an_open_one_is_not(self):
        from .live_scorecard import build_card

        book = sales_book()
        self.assertEqual(bo.actuals_book(SALES_ACTUALS), bo.SALES)
        stored = bo.rebuild(book, SALES_ACTUALS, loaded_by="test")
        self.assertEqual(stored, 3)
        march = bo.stored_month("CM1", datetime.date(2026, 3, 1), bo.SALES)
        payload = bo.card_payload(march, asked=datetime.date(2026, 3, 31))
        self.assertEqual(payload["workbook_card"], bo.SALES)
        self.assertEqual(payload["staff"]["role_code"], "sme_rm")
        self.assertEqual(payload["months_loaded"],
                         ["2026-01", "2026-02", "2026-03"])
        # January was recorded at 25% by the desk's run.
        january = bo.stored_month("CM1", datetime.date(2026, 1, 1), bo.SALES)
        self.assertEqual(january.recorded, 0.25)
        self.assertIsNone(bo.stored_month("CM1", datetime.date(2026, 4, 1),
                                          bo.SALES))
        # Not on any roster here, so the open month has no live card - but
        # it is not the workbook's either.
        self.assertNotEqual(
            build_card("CM1", as_at=datetime.date(2026, 4, 30)).get(
                "workbook_card"), bo.SALES)

    def test_only_a_proven_rm_line_reads_the_warehouse(self):
        """April is open. New Customers was found to give the desk's figures,
        so it reads the warehouse against April's targets; Trade Finance was
        found to differ, and April is not a month the desk filled, so it reads
        April's warehouse figure too and the card says how far apart they were."""
        from . import sales_live_feeds
        from .scorecard_automation.models import ScKpi

        book = sales_book()
        bo.rebuild(book, SALES_ACTUALS, loaded_by="test")
        bo.save_file("sales_scorecards", book)
        bo.save_file("sales_actuals", SALES_ACTUALS)
        for code, name, sheet in (("nc", "New Customers", "New_Customers"),
                                  ("tf", "Trade Finance",
                                   "Trade_Finance_Income")):
            ScKpi.objects.create(kpi_code=code, kpi_name=name,
                                 score_cap=1.2, actuals_sheet=sheet)
        engine = {"perspectives": [{"lines": [
            {"kpi_code": "nc", "kpi_name": "New Customers",
             "ytd_actual": 9.0},
            {"kpi_code": "tf", "kpi_name": "Trade Finance",
             "ytd_actual": 99.0}]}]}
        bo.save_file(sales_live_feeds.STORE_KIND, {
            "newcustomers|newcustomers": {
                "name": "New Customers", "match": 0.95, "live": True,
                "month": "2026-03"},
            "tradefinanceincome|tradefinance": {
                "name": "Trade Finance", "match": 0.5, "live": False,
                "month": "2026-03"}})

        card = bo.live_card("CM1", engine, datetime.date(2026, 4, 30))
        customers, trade = [ln for p in card["perspectives"]
                            for ln in p["lines"]]
        # 24 a year, four months: 8; the warehouse's 9.
        self.assertEqual((customers["ytd_target"], customers["ytd_actual"]),
                         (8.0, 9.0))
        self.assertEqual(customers["as_at"], "live, as at 30 Apr 2026")
        # April is a month the desk did not fill, so it is scored on April's
        # warehouse figure even though Trade Finance matched only 50% - and the
        # card says how far apart the two were (decided 9 Nov 2026).
        self.assertEqual(trade["ytd_actual"], 99.0)
        self.assertIn("differs from the desk's", trade["as_at"])

    def test_tat_loan_reads_the_month_and_no_actions_is_not_marks(self):
        """TAT (Loan) carried the desk's September 0 into later months and
        scored it 100% (the card's =IF(J<=I,1,...)). An open month reads the
        iApply seller view; no loan actions that month waits, unscored."""
        from unittest.mock import patch

        from . import loan_tat_seller

        book = sales_book()
        book["cards"]["Business_Banking"]["grid"][6][12] = "TAT_Loans"
        actuals = template({
            "New_Customers": {"Charles Muchiri": [2, 4, 6]},
            "TAT_Loans": {"Charles Muchiri": [0, 0, 0]},
            "Asset_Drawdown": {}})
        bo.rebuild(book, actuals, loaded_by="test")
        bo.save_file("sales_scorecards", book)
        bo.save_file("sales_actuals", actuals)
        april = datetime.date(2026, 4, 30)

        def tat_line(found):
            with patch.object(loan_tat_seller, "seller_month_tat",
                              return_value=found) as read:
                card = bo.live_card("CM1", None, april)
            read.assert_called_with(2026, 4)
            return [ln for p in card["perspectives"] for ln in p["lines"]][1], card

        line, card = tat_line({"OTHER": 3.0})
        self.assertIsNone(line["score"])
        self.assertIn("No loan actions under CM1 in April 2026", line["pending"])
        line, card = tat_line({"CM1": 5.0})
        self.assertEqual(line["ytd_actual"], 5.0)
        self.assertIn("iApply loan TAT report, seller view", line["as_at"])

    def test_a_loss_goes_into_the_card_in_the_templates_sign(self):
        """PL_Charge stores a loan loss as a negative; the engine reads the
        charge as a positive. The card's formula reads the template's sign,
        so a positive charge scored as beating a negative target."""
        from .scorecard_automation.models import ScKpi

        book = sales_book()
        bo.rebuild(book, SALES_ACTUALS, loaded_by="test")
        bo.save_file("sales_scorecards", book)
        bo.save_file("sales_actuals", SALES_ACTUALS)
        ScKpi.objects.create(kpi_code="tf", kpi_name="Trade Finance",
                             score_cap=1.2, negate=True,
                             actuals_sheet="Trade_Finance_Income")
        # The fixture's sheet only grows, so the flipped figure must be above
        # the desk's 14 to be read: -20 from the engine is +20 on the card.
        engine = {"perspectives": [{"lines": [
            {"kpi_code": "tf", "kpi_name": "Trade Finance",
             "ytd_actual": -20.0}]}]}
        from . import sales_live_feeds

        bo.save_file(sales_live_feeds.STORE_KIND, {"tradefinanceincome|tradefinance": {
            "name": "Trade Finance", "match": 0.95, "live": True, "month": "2026-03"}})
        card = bo.live_card("CM1", engine, datetime.date(2026, 4, 30))
        trade = [ln for p in card["perspectives"] for ln in p["lines"]][1]
        self.assertEqual(trade["ytd_actual"], 20.0)

    def test_a_growth_below_the_desks_shows_the_growth_and_holds_the_score(self):
        """19 Nov 2026, River Road's Deposit Growth: September's 3.81bn was a
        quarter-end balance that left in October. The card showed September's
        figure as his growth today. A balance-growth line (STICKY_SHEETS) now
        shows the real growth, and its score stays at what the desk's figure
        scored when that is higher."""
        from unittest import mock

        from . import sales_live_feeds
        from .scorecard_automation.models import ScKpi

        book = sales_book()
        bo.rebuild(book, SALES_ACTUALS, loaded_by="test")
        bo.save_file("sales_scorecards", book)
        bo.save_file("sales_actuals", SALES_ACTUALS)
        ScKpi.objects.create(kpi_code="tf", kpi_name="Trade Finance",
                             score_cap=1.2, actuals_sheet="Trade_Finance_Income")
        bo.save_file(sales_live_feeds.STORE_KIND, {"tradefinanceincome|tradefinance": {
            "name": "Trade Finance", "match": 0.95, "live": True, "month": "2026-03"}})

        def trade(value):
            engine = {"perspectives": [{"lines": [
                {"kpi_code": "tf", "kpi_name": "Trade Finance", "ytd_actual": value}]}]}
            card = bo.live_card("CM1", engine, datetime.date(2026, 4, 30))
            return [ln for p in card["perspectives"] for ln in p["lines"]][1]

        with mock.patch.object(bo, "STICKY_SHEETS", {"tradefinanceincome"}):
            at_desk = trade(14.0)          # the desk's March year to date
            below = trade(10.0)
        self.assertEqual(below["ytd_actual"], 10.0)                # the real growth
        self.assertEqual(below["score"], at_desk["score"])         # the score held
        self.assertEqual(below["weighted_score"], at_desk["weighted_score"])
        self.assertIn("the score is held at the desk's year to date to Mar 2026 (14)",
                      below["as_at"])

    def test_a_line_the_warehouse_has_nothing_for_keeps_the_desk(self):
        from .scorecard_automation.models import ScKpi

        book = sales_book()
        bo.rebuild(book, SALES_ACTUALS, loaded_by="test")
        bo.save_file("sales_scorecards", book)
        bo.save_file("sales_actuals", SALES_ACTUALS)
        ScKpi.objects.create(kpi_code="nc", kpi_name="New Customers",
                             score_cap=1.2, actuals_sheet="New_Customers")
        engine = {"perspectives": [{"lines": [
            {"kpi_code": "nc", "kpi_name": "New Customers",
             "ytd_actual": None}]}]}
        card = bo.live_card("CM1", engine, datetime.date(2026, 4, 30))
        customers = card["perspectives"][0]["lines"][0]
        # The desk's March 6 against March's target 6, said so.
        self.assertEqual((customers["ytd_target"], customers["ytd_actual"]),
                         (6.0, 6))
        self.assertIn("(Mar 2026)", customers["as_at"])

    def test_the_probe_compares_the_desk_with_the_warehouse(self):
        from . import sales_live_feeds

        self.assertTrue(sales_live_feeds.same(1_000_000.0, 1_000_400.0))
        self.assertFalse(sales_live_feeds.same(1_000_000.0, 1_002_000.0))
        self.assertTrue(sales_live_feeds.same(0.9167, 0.91667))
        self.assertFalse(sales_live_feeds.same(6.0, 5.0))


class BackOfficeProofTests(TestCase):
    """A back-office line goes live only by reproducing the desk's figures."""

    MEASURES = {"A1": {"rows": 430, "original": 430, "reversed": 4, "days": 10},
                "A2": {"rows": 200, "original": 200, "reversed": 1, "days": 5},
                "A3": {"rows": 330, "original": 330, "reversed": 3, "days": 11}}

    def test_transactions_per_day_worked_is_found(self):
        from . import bo_live_feeds as f

        desk = [("A1", 43.0), ("A2", 40.0), ("A3", 30.0)]
        share, ratio = f.best_ratio(desk, self.MEASURES, 21)
        self.assertEqual((share, ratio["num"], ratio["den"]), (1.0, "rows", "days"))

    def test_an_error_rate_is_found(self):
        from . import bo_live_feeds as f

        self.assertAlmostEqual(f._ratio(self.MEASURES["A1"], "reversed", "rows", 21), 4 / 430)

    def test_figures_nothing_explains_are_not_proven(self):
        from . import bo_live_feeds as f

        self.assertIsNone(f.best_ratio([("A1", 7777.0), ("A2", 8888.0)], self.MEASURES, 21))

    def test_a_person_with_no_days_gives_no_figure_rather_than_nought(self):
        from . import bo_live_feeds as f

        self.assertIsNone(f._ratio({"rows": 5, "days": 0}, "rows", "days", 21))

    def test_weekdays_leave_out_the_weekend(self):
        import datetime as dt

        from . import bo_live_feeds as f

        self.assertEqual(f._weekdays(dt.date(2026, 8, 1), dt.date(2026, 9, 1)), 21)

    def test_a_branch_feed_is_read_by_branch(self):
        from unittest.mock import patch

        from . import bb_live_feeds, bo_live_feeds as f

        feed = {"kind": "bb_branch", "feed": {"kind": "ifrs", "sheet": "PL_Charge"}}
        with patch.object(bb_live_feeds, "live_value", return_value=12.0) as read:
            self.assertEqual(f.live_value(feed, "A1", None, branch="Meru"), 12.0)
        read.assert_called_once_with(feed["feed"], "Meru", None)

    def test_a_small_rate_must_really_be_close(self):
        from . import bo_live_feeds as f

        self.assertFalse(f._close(0.003, 0.012))
        self.assertTrue(f._close(0.003, 0.00301))
        self.assertTrue(f._close(43.0, 43.1))
        self.assertFalse(f._close(43.0, 44.0))
        self.assertFalse(f._close(5.0, None))

    def test_everybody_having_the_same_figure_proves_nothing(self):
        from . import bo_live_feeds as f

        self.assertFalse(f._varied([1.0, 1.0, 1.0, 1.0, 1.0]))
        self.assertTrue(f._varied([1.0, 2.0, 3.0]))

    def test_every_feed_can_be_described_in_words(self):
        from . import bo_live_feeds as f

        self.assertIn("day worked", f.describe({"kind": "ratio", "label": "rows per day worked"}))
        self.assertIn("(Teller)", f.describe({"kind": "ratio", "label": "x", "roles": ["Teller"]}))
        self.assertIn("branch figure", f.describe({"kind": "bb_branch", "feed": {"label": "IFRS"}}))


class AccountOpeningTrailProofTests(TestCase):
    """RBO lines measure who actioned a step, as the accounts-TAT report does."""

    def _months(self, **month):
        from . import bo_live_feeds as f

        return {8: {**dict.fromkeys(f.IAPPLY_FIELDS, 0.0), **month}}

    def test_each_measure_is_the_reports_arithmetic(self):
        from . import bo_live_feeds as f

        m = self._months(apps=90, actions=300, days=10, returned=9, pb_time=20, pb_steps=10,
                         bb_time=9, bb_steps=3)
        read = lambda name: f.iapply_value(m, name, "month", 8, None, 2026)  # noqa: E731
        self.assertEqual(read("tat_pb"), 2.0)
        self.assertEqual(read("tat_bb"), 3.0)
        self.assertEqual(read("apps_per_day"), 9.0)
        self.assertEqual(read("returned_of_apps"), 0.1)
        self.assertEqual(read("apps_per_weekday"), 90 / 21)

    def test_a_running_average_counts_from_the_sheets_first_month(self):
        from . import bo_live_feeds as f

        m = {5: {"pb_time": 100.0, "pb_steps": 1.0}, 6: {"pb_time": 4.0, "pb_steps": 2.0},
             7: {"pb_time": 2.0, "pb_steps": 2.0}}
        self.assertEqual(f.iapply_value(m, "tat_pb", "running", 7, 6, 2026), 1.5)
        self.assertEqual(f.iapply_value(m, "tat_pb", "month", 7, 6, 2026), 1.0)
        self.assertEqual(f.iapply_value(m, "tat_pb", "ytd", 7, 6, 2026), 106 / 5)

    def _people(self):
        names = {"ann one": "AA1", "ben two": "BB2", "cy three": "CC3", "di four": "DD4",
                 "ed five": "EE5", "flo six": "FF6"}
        by_user = {c: {7: {"pb_time": 2.0 * (n + 1), "pb_steps": 2.0},
                       8: {"pb_time": 6.0 * (n + 1), "pb_steps": 2.0}}
                   for n, c in enumerate(names.values())}
        return names, by_user

    def test_the_right_definition_is_found_and_checked_on_the_month_before(self):
        from . import bo_live_feeds as f

        names, by_user = self._people()
        desk = {n: 3.0 * (i + 1) for i, n in enumerate(names)}
        prior = {n: 1.0 * (i + 1) for i, n in enumerate(names)}
        share, feed, seen = f.prove_iapply(desk, prior, list(names.items()), by_user, 2026, 8, 7)
        self.assertEqual((share, seen), (1.0, 6))
        self.assertEqual((feed["measure"], feed["span"], feed["identity"]),
                         ("tat_pb", "month", "code"))

    def test_a_match_that_fails_the_month_before_is_not_a_match(self):
        from . import bo_live_feeds as f

        names, by_user = self._people()
        desk = {n: 3.0 * (i + 1) for i, n in enumerate(names)}
        prior = {n: 77.0 for n in names}
        found = f.prove_iapply(desk, prior, list(names.items()), by_user, 2026, 8, 7)
        self.assertIsNone(found)

    def test_a_sign_in_name_is_tried_when_the_code_finds_nobody(self):
        from . import bo_live_feeds as f

        self.assertEqual(f._iapply_key("BN4018", "Brian Njenga", "username"), "BRIAN.NJENGA")
        names, by_user = self._people()
        renamed = {f._iapply_key("", n, "username"): by_user[c] for n, c in names.items()}
        desk = {n: 3.0 * (i + 1) for i, n in enumerate(names)}
        _, feed, _ = f.prove_iapply(desk, {}, list(names.items()), renamed, 2026, 8, 7)
        self.assertEqual(feed["identity"], "username")

    def test_the_trail_writes_an_initial_and_a_name(self):
        from . import bo_live_feeds as f

        self.assertEqual(f.login_map(["eunice gititi"], {"EGITITI": {}}),
                         {"eunice gititi": "EGITITI"})
        # The surname may come first on the List, and a middle name may be the one used.
        self.assertEqual(f.login_map(["kuria john mwangi"], {"JKURIA": {}}),
                         {"kuria john mwangi": "JKURIA"})

    def test_a_sign_in_two_people_could_hold_goes_to_neither(self):
        from . import bo_live_feeds as f

        self.assertEqual(f.login_map(["john kuria", "jane kuria"], {"JKURIA": {}}), {})

    def test_a_person_with_two_possible_sign_ins_is_left_out(self):
        from . import bo_live_feeds as f

        self.assertEqual(f.login_map(["john kuria"], {"JKURIA": {}, "KJOHN": {}}), {})

    def _logins(self):
        names, by_user = self._people()
        written = {"ann one": "AONE", "ben two": "BTWO", "cy three": "CTHREE",
                   "di four": "DFOUR", "ed five": "EFIVE", "flo six": "FSIX"}
        return names, {written[n]: by_user[c] for n, c in names.items()}

    def test_the_proof_finds_people_by_their_sign_in(self):
        from . import bo_live_feeds as f

        names, trail = self._logins()
        desk = {n: 3.0 * (i + 1) for i, n in enumerate(names)}
        share, feed, _ = f.prove_iapply(desk, {}, list(names.items()), trail, 2026, 8, 7)
        self.assertEqual((share, feed["identity"]), (1.0, "login"))
        self.assertEqual(feed["logins"]["ben two"], "BTWO")

    def test_a_card_reads_only_the_sign_in_the_proof_checked(self):
        from unittest.mock import patch

        from django.core.cache import cache

        from . import bo_live_feeds as f

        names, trail = self._logins()
        rows = [(u, m, *[v.get(k, 0.0) for k in f.IAPPLY_FIELDS])
                for u, months in trail.items() for m, v in months.items()]
        feed = {"kind": "iapply", "measure": "tat_pb", "span": "month", "identity": "login",
                "logins": {"ben two": "BTWO"}}
        day = datetime.date(2026, 8, 31)
        cache.delete(f"bo_iapply:{day.isoformat()}")
        with patch.object(f, "_iapply_rows", return_value=rows):
            self.assertEqual(f._iapply_live(feed, "BB2", "Ben Two", day), 6.0)
            self.assertIsNone(f._iapply_live(feed, "AA1", "Ann One", day))
        cache.delete(f"bo_iapply:{day.isoformat()}")

    def test_the_query_runs_on_the_real_engine(self):
        """The table's shape, as accounts_tat.py names it: text dates, mixed ids."""
        from django.db import connection

        from . import bo_live_feeds as f

        if connection.vendor != "postgresql":
            self.skipTest("the trail query is PostgreSQL")
        with connection.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS iapply_accounts_tat")
            cur.execute("DROP TABLE IF EXISTS customers")
            cur.execute('''CREATE TABLE iapply_accounts_tat ("ApplicationId" varchar(40),
                "Customerid" varchar(40), "CreationDate" varchar(40),
                "ActionDate" timestamp, "StatusTo" varchar(80),
                "ActionUser" varchar(40), "ActionUserName" varchar(80))''')
            cur.execute("CREATE TABLE customers (cust_id bigint, segment varchar(60))")
            cur.execute("INSERT INTO customers VALUES (1, 'MASS'), (2, 'SMALL ENTERPRISES')")
            for row in (
                    ("A", "1", "2026-08-01 08:00:00", "2026-08-02 08:00:00", "RBO", "bn4018", "Brian Njenga"),
                    ("A", "1", "2026-08-01 08:00:00", "2026-08-05 08:00:00", "Stored", "BN4018", "Brian Njenga"),
                    ("B", "C-2", "bad date", "2026-08-03 08:00:00", "RBO", "BN4018", "Returned to CSO"),
                    ("C", "2", "2026-08-01 08:00:00", "2026-08-04 08:00:00", "RBO", "BN4018", "Brian Njenga")):
                cur.execute('''INSERT INTO iapply_accounts_tat ("ApplicationId", "Customerid",
                    "CreationDate", "ActionDate", "StatusTo", "ActionUser", "ActionUserName")
                    VALUES (%s, %s, %s, %s, %s, %s, %s)''', row)
        out = f._iapply_by_user(f._iapply_rows(2026, datetime.date(2026, 9, 1), 30000))
        got = out["BN4018"][8]
        self.assertEqual((got["apps"], got["actions"], got["returned"]), (3.0, 4.0, 1.0))
        # A's first step is one day; its closing step counts for nothing.
        self.assertEqual((got["pb_time"], got["pb_steps"]), (1.0, 1.0))
        self.assertEqual((got["bb_time"], got["bb_steps"]), (3.0, 1.0))


class WholeBackOfficeProofTests(TestCase):
    """The whole proof, start to finish, over a diary of six tellers."""

    PEOPLE = {"AA1": ("Ann One", "Meru", 100, 10), "BB2": ("Ben Two", "Thika", 200, 8),
              "CC3": ("Cy Three", "Nyeri", 300, 12), "DD4": ("Di Four", "Embu", 110, 11),
              "EE5": ("Ed Five", "Kisii", 90, 6), "FF6": ("Flo Six", "Nakuru", 400, 20)}

    def setUp(self):
        from . import bo_live_feeds

        self.f = bo_live_feeds
        grids = book()
        grids["tables"]["List"] = grids["tables"]["List"][:1] + [
            [float(i), code, who[0], "Teller", who[1]] + [None] * 9 + [0.0]
            for i, (code, who) in enumerate(self.PEOPLE.items())]
        self.book = grids

    def _load(self, productivity):
        rows = {who[0]: [0] * 7 + [value] for who, value in productivity}
        charge = {who[0]: [0] * 7 + [float(n + 1) * 1000]
                  for n, who in enumerate(self.PEOPLE.values())}
        bo.save_file("scorecards", self.book)
        bo.save_file("actuals", template({"Trx_Productivity": rows, "PL_Charge": charge}))

    def _diary(self, sql, params, timeout_ms):
        if "trx_code, max(trx_name)" in sql:
            return [(c, "T1", "TELLER", w[2], w[2]) for c, w in self.PEOPLE.items()]
        if "transaction_ref" in sql:
            names = list(self.f.MEASURES)
            out = []
            for c, w in self.PEOPLE.items():
                values = dict.fromkeys(names, w[2])
                values.update(days=w[3], reversed=1)
                out.append((c, *[values[n] for n in names]))
            return out
        return [(c, w[3], w[2]) for c, w in self.PEOPLE.items()]

    def _prove(self, **patches):
        from unittest.mock import patch

        from . import bb_live_feeds

        log = []
        totals = patches.get("totals", {})
        with (patch.object(self.f, "_rows", side_effect=self._diary)), \
                patch.object(bb_live_feeds, "_totals", return_value=totals), \
                patch.object(bb_live_feeds, "_branch_total",
                             side_effect=lambda t, branch, feed: t.get(branch)):
            found = self.f.probe(2026, 8, out=log.append)
        return found, log

    def test_a_sheet_that_matches_goes_live_and_one_that_stops_is_dropped(self):
        self._load([(w, w[2] / w[3]) for w in self.PEOPLE.values()])
        found, _ = self._prove()
        feed = found["Trx_Productivity"]
        self.assertEqual((feed["kind"], feed["den"], feed["match"]), ("ratio", "days", 1.0))
        self.assertIn("Trx_Productivity", self.f.proven())

        # The next month's desk figures no longer follow the diary.
        self._load([(w, 1000.0 + n) for n, w in enumerate(self.PEOPLE.values())])
        found, log = self._prove()
        self.assertNotIn("Trx_Productivity", found)
        self.assertNotIn("Trx_Productivity", self.f.proven())
        self.assertTrue(any("back to the desk's figure: Trx_Productivity" in x for x in log))

    def test_a_branch_sheet_can_go_live_from_the_branch_managers_reading(self):
        self._load([(w, 1000.0 + n) for n, w in enumerate(self.PEOPLE.values())])
        totals = {w[1]: float(n + 1) * 1000 for n, w in enumerate(self.PEOPLE.values())}
        found, _ = self._prove(totals=totals)
        feed = found["PL_Charge"]
        self.assertEqual((feed["kind"], feed["match"]), ("bb_branch", 1.0))
        self.assertEqual(feed["feed"]["sheet"], "PL_Charge")

    def test_nothing_is_proven_when_nothing_matches(self):
        self._load([(w, 1000.0 + n) for n, w in enumerate(self.PEOPLE.values())])
        found, _ = self._prove()
        self.assertEqual(found, {})


class TheProofMustNotCompareTheDeskWithItselfTests(TestCase):
    def setUp(self):
        self.assertEqual(bo.rebuild(book(), ACTUALS, loaded_by="test"), 2 * 9)
        bo.save_file("scorecards", book())
        bo.save_file("actuals", ACTUALS)

    def test_a_closed_month_asked_for_the_warehouse_is_not_the_stored_card(self):
        from .live_scorecard import _engine_card

        as_at = datetime.date(2026, 9, 30)
        self.assertIn("workbook_card", _engine_card("BCK3783", as_at=as_at))
        self.assertNotIn("workbook_card",
                         _engine_card("BCK3783", as_at=as_at, warehouse_only=True))

    def test_an_old_result_from_the_desk_against_itself_is_not_live(self):
        from . import bo_live_feeds as f

        bo.save_file(f.ENGINE_STORE_KIND, {"casa|accountopening": {
            "name": "Account Opening", "match": 1.0, "live": True}})
        self.assertFalse(f.engine_proven()["casa|accountopening"]["live"])

    def test_a_real_result_stays_live(self):
        from . import bo_live_feeds as f

        bo.save_file(f.ENGINE_STORE_KIND, {"casa|accountopening": {
            "name": "Account Opening", "match": 1.0, "live": True, "warehouse_read": True}})
        self.assertTrue(f.engine_proven()["casa|accountopening"]["live"])


class WhyNotLiveTests(TestCase):
    """A branch line on the desk's figure says why, from the last proof."""

    def test_the_three_answers(self):
        from . import bb_live_feeds as f

        self.assertIn("no warehouse source", f.why_not_live("NPS"))
        self.assertIn("not yet compared", f.why_not_live("PL_Charge"))
        bo.save_file(f.TRIED_KIND, {"PL_Charge": {
            "match": 0.45, "median": 0.1, "label": "x", "month": "2026-09"}})
        self.assertEqual(f.why_not_live("PL_Charge"),
                         "the closest warehouse definition matched 45% of "
                         "branches for Sep 2026, 70% needed")
        self.assertIn("matched", f.why_not_live("Banca_Assurance_Income", 4) + "matched")
        self.assertIn("not yet compared", f.why_not_live("Banca_Assurance_Income", 4))


class PropertyDefinitionTests(TestCase):
    """What each definition asks the warehouse for; the proof decides which is right."""

    def _sql(self, **options):
        from unittest.mock import patch

        from . import bb_live_feeds as f

        with patch.object(f, "_rows", return_value=[]) as rows:
            f._totals(dict({"kind": "property", "measure": "volume"}, **options), 2026, 9, 1000)
        return rows.call_args[0][0]

    def test_the_first_definition_is_unchanged(self):
        sql = self._sql()
        self.assertIn("COALESCE(sale_month, booking_date)", sql)
        self.assertIn("hfdi_projects_inventory_sales_data", sql)
        self.assertNotIn("employee_table", sql)

    def test_the_reports_rule_does_not_count_a_booking_as_a_sale(self):
        self.assertNotIn("booking_date", self._sql(dated="sale"))

    def test_the_weighted_report_reads_its_own_table(self):
        sql = self._sql(dated="sale", source="weighted")
        self.assertIn("hfdi_weighted_dashboard_sales_data", sql)
        self.assertNotIn("hfdi_projects_inventory_sales_data", sql)
        self.assertNotIn("booking_date", sql)

    def test_the_seller_can_be_found_through_their_pf(self):
        sql = self._sql(dated="sale", seller="pf")
        self.assertIn("FROM employee_table e", sql)
        self.assertIn("FLOOR(d.staff_pf_number::numeric) = FLOOR(e.staff_id::numeric)", sql)

    def test_every_definition_runs_on_the_real_engine(self):
        from django.db import connection

        from . import bb_live_feeds as f

        if connection.vendor != "postgresql":
            self.skipTest("the property query is PostgreSQL")
        columns = ("project_name varchar(80), unit_name varchar(80), staff_name varchar(80), "
                   "unit_value numeric, sale_month date")
        with connection.cursor() as cur:
            for table in ("weighted_dashboard_manual_sales_table", "employee_table",
                          "hfdi_projects_inventory_sales_data", "branch_employee_dmc_data",
                          "hfdi_weighted_dashboard_sales_data"):
                cur.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
            cur.execute(f"CREATE TABLE weighted_dashboard_manual_sales_table ({columns}, booking_date date)")
            cur.execute(f"CREATE TABLE hfdi_projects_inventory_sales_data ({columns}, booking_date date)")
            # The weighted report's table is deliberately given no booking date.
            cur.execute(f"CREATE TABLE hfdi_weighted_dashboard_sales_data ({columns})")
            cur.execute("CREATE TABLE employee_table (staff_id numeric, name varchar(80))")
            cur.execute("""CREATE TABLE branch_employee_dmc_data (staff_pf_number integer,
                           staff_name varchar(80), staff_branch varchar(80))""")
            cur.execute("INSERT INTO employee_table VALUES (4018, 'Brian Njenga')")
            # The roster spells them differently, so only the PF finds them.
            cur.execute("INSERT INTO branch_employee_dmc_data VALUES (4018, 'B. Njenga', 'THIKA')")
            for table in ("hfdi_projects_inventory_sales_data", "weighted_dashboard_manual_sales_table"):
                cur.execute(f"""INSERT INTO {table} VALUES
                    ('P', '1', 'Brian Njenga', 100, '2026-08-10', '2026-08-01'),
                    ('P', '2', 'Brian Njenga', 100, NULL, '2026-08-01')""")
            cur.execute("""INSERT INTO hfdi_weighted_dashboard_sales_data VALUES
                    ('P', '1', 'Brian Njenga', 100, '2026-08-10')""")
        thika = f.branch_key("THIKA")
        for key in ("Plot_Sales_Volume", "Plot_Sales_Value"):
            for _label, kind, options in f.DEFINITIONS[key]:
                f._totals({"kind": kind, **options}, 2026, 9, 30000)
        read = lambda **o: f._totals(  # noqa: E731
            {"kind": "property", "measure": "volume", **o}, 2026, 9, 30000)
        self.assertEqual(read(), {})  # the name differs on the roster
        self.assertEqual(read(seller="pf"), {thika: 2.0})  # a booking counted as a sale
        self.assertEqual(read(seller="pf", dated="sale"), {thika: 1.0})
        self.assertEqual(read(seller="pf", dated="sale", source="weighted"), {thika: 1.0})

    def test_every_listed_definition_builds(self):
        from . import bb_live_feeds as f

        for key in ("Plot_Sales_Volume", "Plot_Sales_Value"):
            self.assertEqual(len(f.DEFINITIONS[key]), 4)
            for _label, kind, options in f.DEFINITIONS[key]:
                self.assertIn("one_per_unit", self._sql(**{"kind": kind, **options}))


class BranchProofTests(TestCase):
    """The branch proof, over a template and a warehouse of its own."""

    DEFINITIONS = {"Plot_Sales_Volume": [("units", "property", {"zeros": True})]}

    def _prove(self, desk, warehouse, month=10):
        from unittest.mock import patch

        from . import bb_live_feeds as f

        people = [type("H", (), {"sales_code": f"C{i}", "branch": f"B{i}"})()
                  for i in range(len(desk))]
        rows = [["x"] * 6 + ["m"] * 12] + [
            [1, f"C{i}", "n", "r", "b", "z"] + [0.0] * (month - 1) + [v]
            for i, v in enumerate(desk)]
        actuals = {"Plot_Sales_Volume": rows}
        log = []
        with patch.object(f, "DEFINITIONS", self.DEFINITIONS), \
                patch.object(f, "_branch_managers", return_value=(people, actuals)), \
                patch.object(f, "_totals", return_value={}), \
                patch.object(f, "_branch_total",
                             side_effect=lambda t, branch, feed: warehouse[int(branch[1:])]):
            found = f.probe(2026, month, out=log.append)
        return found, log

    def test_a_month_of_noughts_proves_nothing(self):
        """October: 22 blank branches, 19 of them nought in the warehouse too."""
        found, log = self._prove([0.0] * 22, [0.0] * 19 + [1.0] * 3)
        self.assertEqual(found, {})
        self.assertIn("skipped", log[0])

    def test_real_figures_that_match_go_live(self):
        found, _ = self._prove([1.0, 2.0, 3.0, 0.0], [1.0, 2.0, 3.0, 0.0])
        self.assertIn("Plot_Sales_Volume", found)

    def test_a_sheet_that_stops_passing_is_dropped(self):
        from . import bb_live_feeds as f

        bo.save_file(f.STORE_KIND, {"Plot_Sales_Volume": {"kind": "property", "sheet": "x"}})
        _, log = self._prove([100.0, 200.0, 300.0], [1.0, 2.0, 3.0])
        self.assertNotIn("Plot_Sales_Volume", f.proven())
        self.assertTrue(any("back to the desk's figure" in x for x in log))

    def test_a_month_not_filled_in_leaves_what_was_proven(self):
        from . import bb_live_feeds as f

        bo.save_file(f.STORE_KIND, {"Plot_Sales_Volume": {"kind": "property", "sheet": "x", "match": 0.9}})
        self._prove([0.0] * 5, [0.0] * 5)
        self.assertIn("Plot_Sales_Volume", f.proven())

    def test_close_on_the_median_alone_is_not_enough(self):
        """Every branch 5% off: the median is well inside the old 10%, none within 2%."""
        from . import bb_live_feeds as f

        found, log = self._prove([100.0, 200.0, 300.0], [105.0, 210.0, 315.0])
        self.assertEqual(found, {})
        self.assertNotIn("Plot_Sales_Volume", f.proven())
        self.assertTrue(any("median branch 5.0% off" in x and "not good enough" in x for x in log))

    def test_a_result_that_passed_on_the_median_stops_counting_at_once(self):
        from . import bb_live_feeds as f

        bo.save_file(f.STORE_KIND, {
            "Active_Customers": {"kind": "active", "sheet": "x", "match": 0.59, "median": 0.019},
            "Deposit_Growth": {"kind": "deposits", "sheet": "y", "match": 1.0, "median": 0.0}})
        self.assertEqual(list(f.proven()), ["Deposit_Growth"])


class FeedProofScreenTests(TestCase):
    URL = "/staff_management/scorecard-automation/feed-proof/"

    def setUp(self):
        from django.contrib.auth.models import User
        from rest_framework.test import APIClient

        self.client = APIClient()
        self.client.force_authenticate(User.objects.create_superuser("root.admin", password="x"))

    def test_nobody_else_may_open_or_run_it(self):
        from django.contrib.auth.models import User

        self.client.force_authenticate(User.objects.create_user("some.one"))
        self.assertEqual(self.client.get(self.URL).status_code, 403)
        self.assertEqual(self.client.post(self.URL, {"book": "sales", "month": "2026-08"},
                                          format="json").status_code, 403)

    def test_a_bad_request_is_refused(self):
        for body in ({"book": "x", "month": "2026-08"}, {"book": "sales", "month": "soon"},
                     {"book": "sales", "month": "2026-13"}):
            self.assertEqual(self.client.post(self.URL, body, format="json").status_code, 400)

    def test_a_run_records_what_happened_even_when_it_fails(self):
        from unittest.mock import patch

        from . import feed_proof

        with patch.object(feed_proof, "_run_book", side_effect=RuntimeError("no warehouse")):
            state = feed_proof.run("sales", 2026, 8, "root.admin")
        self.assertEqual(state["state"], "failed")
        self.assertIn("no warehouse", state["log"][-1])
        self.assertEqual(feed_proof.status()["state"], "failed")

    def test_only_one_run_at_a_time(self):
        from unittest.mock import patch

        from . import feed_proof

        with patch.object(feed_proof, "status", return_value={
                "state": "running", "started_at": feed_proof._now().isoformat()}):
            self.assertFalse(feed_proof.start("sales", 2026, 8))
            self.assertEqual(self.client.post(self.URL, {"book": "sales", "month": "2026-08"},
                                              format="json").status_code, 409)

    def test_a_run_that_died_does_not_block_the_next(self):
        import datetime as dt

        from . import feed_proof

        old = (feed_proof._now() - dt.timedelta(hours=4)).isoformat()
        self.assertFalse(feed_proof._is_running({"state": "running", "started_at": old}))

    def test_the_screen_says_when_a_run_died(self):
        import datetime as dt

        from . import feed_proof
        from .workbook_cards import save_file

        old = (feed_proof._now() - dt.timedelta(hours=2)).isoformat()
        save_file(feed_proof.STATUS_KIND, {"state": "running", "started_at": old,
                                           "updated_at": old, "log": []})
        state = self.client.get(self.URL).json()["status"]
        self.assertEqual(state["state"], "stopped")
        self.assertIn("Run it again", state["log"][-1])

    def test_a_second_press_is_refused_once_a_run_has_started(self):
        from unittest.mock import patch

        from . import feed_proof

        with patch.object(feed_proof.threading, "Thread"):
            self.assertTrue(feed_proof.start("sales", 2026, 8, "root.admin"))
            self.assertFalse(feed_proof.start("sales", 2026, 8, "root.admin"))

    def _template_through_august(self):
        grid = template({"CASA": {f"P{i}": [1] * 8 for i in range(10)}})
        bo.save_file("actuals", grid)
        bo.save_file("sales_actuals", grid)

    def test_a_month_the_desk_has_not_loaded_is_refused(self):
        self._template_through_august()
        year = __import__("apps.staff_management.feed_proof", fromlist=["x"])._now().year
        response = self.client.post(self.URL, {"book": "sales", "month": f"{year}-10"},
                                    format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn(f"Its latest month is {year}-08", response.json()["detail"])

    def test_the_screen_offers_only_the_months_the_desk_has(self):
        from . import feed_proof

        self._template_through_august()
        year = feed_proof._now().year
        months = self.client.get(self.URL).json()["months"]
        self.assertEqual(months["sales"][-1], f"{year}-08")
        self.assertEqual(months["back_office"], [f"{year}-{m:02d}" for m in range(1, 9)])
        self.assertEqual(months["scheme"], [])

    def test_too_few_to_compare_never_replaces_a_result(self):
        from unittest.mock import patch

        from . import sales_live_feeds as f

        bo.save_file(f.STORE_KIND, {"newcustomers|newcustomers": {
            "name": "New Customers", "match": 0.95, "live": True, "month": "2026-08"}})
        bo.save_file("sales_scorecards", {"tables": {}, "cards": {}})
        bo.save_file("sales_actuals", {})
        line = {"feed": "New_Customers", "measure": "New Customers", "initiative": ""}
        person = type("P", (), {"sales_code": "A1", "name": "A"})()
        with patch.object(f, "_people", return_value=[person]), \
                patch.object(f, "_pairs", return_value=[(line, 0, 5.0)]):
            f.probe(2026, 10, out=lambda *_: None)
        self.assertTrue(f.proven()["newcustomers|newcustomers"]["live"])

    def test_an_empty_diary_month_says_so_and_not_that_codes_are_wrong(self):
        from unittest.mock import patch

        from . import bo_live_feeds as f

        bo.save_file("scorecards", book())
        bo.save_file("actuals", ACTUALS)
        bo.save_file(f.STORE_KIND, {"CASA": {"kind": "ratio", "sheet": "CASA"}})
        log = []
        with patch.object(f, "_rows", return_value=[]):
            self.assertEqual(f.probe(2026, 10, out=log.append), {})
        self.assertIn("transaction_diary has no rows for October 2026", log[-1])
        self.assertIn("CASA", f.proven())

    def test_the_screen_shows_nothing_proven_yet(self):
        data = self.client.get(self.URL).json()
        self.assertEqual(data["summary"]["back_office"], [])


class RunningTotalInTheLatestMonthTests(TestCase):
    """A running total cannot fall: a nought after a figure in the desk's latest
    month is a cell the desk had not filled, not a fall (Naomi Kagiri, Thika:
    Value of Property Sales 29m Jul, 38m Aug, 0 Sep on the 30 Oct template)."""

    @staticmethod
    def _sheet(sept_naomi, sept_other=5):
        head = ["PF", "Code", "Name", "Role", "Branch", "Zone"] + list(range(1, 13))
        naomi = [1466, "NWK1466", "Naomi Kagiri", "BM", "Thika", "Zone A",
                 0, 0, 0, 0, 0, 0, 29_000_000, 38_000_000, sept_naomi, 0, 0, 0]
        other = [1, "AB1", "Other", "BM", "Embu", "Zone B",
                 0, 0, 0, 0, 0, 0, 1, 2, sept_other, 0, 0, 0]
        return {"Plot_Sales_Value": [head, naomi, other]}

    def _naomi(self, actuals, month):
        from .workbook_cards import _carry_forward

        _carry_forward(actuals, "Plot_Sales_Value", month)
        return actuals["Plot_Sales_Value"][1][5 + month]

    def test_a_nought_after_a_figure_keeps_the_figure(self):
        self.assertEqual(self._naomi(self._sheet(0), 9), 38_000_000)
        self.assertEqual(self._naomi(self._sheet(0), 11), 38_000_000)

    def test_a_figure_the_desk_entered_stands(self):
        self.assertEqual(self._naomi(self._sheet(40_000_000), 9), 40_000_000)


class StoredCardRunningTotalTests(TestCase):
    """The stored (closed-month) card applies the running-total rule too: the
    desk's own workbook scored Naomi Kagiri's September Value of Property Sales
    at 38m while the uploaded template still had 0 in September."""

    def test_an_unfilled_running_total_takes_the_last_figure(self):
        from .workbook_cards import running_totals_filled

        head = ["PF", "Code", "Name", "Role", "Branch", "Zone"] + list(range(1, 13))
        row = [1466, "NWK1466", "Naomi", "BM", "Thika", "Zone A",
               0, 0, 0, 0, 0, 0, 29, 38, 0, 0, 0, 0]
        rate = [1466, "NWK1466", "Naomi", "BM", "Thika", "Zone A",
                0, 0, 0, 0, 0, 0, 0.5, 0.6, 0, 0, 0, 0]
        actuals = {"Plot_Sales_Value": [head, row], "PAR": [head, rate]}
        filled = running_totals_filled(actuals, 9)
        self.assertEqual(filled["Plot_Sales_Value"][1][14], 38)
        # Not a running total: the desk's nought stands, and the original is untouched.
        self.assertEqual(filled["PAR"][1][14], 0)
        self.assertEqual(actuals["Plot_Sales_Value"][1][14], 0)

    def test_a_filled_running_total_shows_the_recomputed_score(self):
        """The desk's recorded 73.8% predates Naomi's 38m year to date; the
        recomputed 75.6% is shown and the card says why."""
        import datetime as _dt

        from .workbook_cards import card_payload

        rec = type("R", (), {})()
        rec.book, rec.total, rec.recorded = "branch_business", 0.756, 0.738
        rec.card = {"lines": [], "filled_running_totals": ["Value of Property Sales"]}
        rec.month, rec.sales_code, rec.staff_name = _dt.date(2026, 9, 1), "NWK1466", "Naomi"
        rec.sheet, rec.branch = "BM_Scorecard", "Thika"
        payload = card_payload(rec)
        self.assertEqual(payload["performance_score"], 0.756)
        self.assertIn("before Value of Property Sales", payload["coverage_note"])
        # Without a filled line the desk's recorded score still wins.
        rec.card = {"lines": []}
        self.assertEqual(card_payload(rec)["performance_score"], 0.738)


class CarriedLineRescoredTests(TestCase):
    def test_the_rescore_month_keeps_the_running_total(self):
        """The live card re-scores a carried line at the month its figure is
        from; that month's unfilled running total must not turn it to 0."""
        from .workbook_cards import running_totals_filled

        head = ["PF", "Code", "Name", "Role", "Branch", "Zone"] + list(range(1, 13))
        row = [1466, "NWK1466", "Naomi", "BM", "Thika", "Zone A",
               0, 0, 0, 0, 0, 0, 29, 38, 0, 38, 0, 0]
        filled = running_totals_filled({"Plot_Sales_Value": [head, row]}, 9)
        self.assertEqual(filled["Plot_Sales_Value"][1][14], 38)


class ListWinsTests(TestCase):
    """The desk's List decides role and branch (23 Nov 2026): the roster and
    HR job titles no longer move anybody."""

    def test_the_list_stands_against_the_roster_and_hr(self):
        from unittest import mock

        from . import workbook_cards as wc

        book = {"book": "back_office", "cards": {}, "tables": {"List": [["h"] * 9] + [
            [1695, "JOO1695", "Jasper Ondari", "BOM", "TRM"],
            [3870, "IO3870", "Ivan Ombiru", "Teller", "RiverRoad"],
            [3465, "JN3465", "Joseph Gatundu", "Teller", "Harambee"],
        ]}}
        roster = {"JOO1695": ("Jasper Ondari", "CSO", "TRM BRANCH", 1695, True),
                  "IO3870": ("Ivan Ombiru", "CSO", "RIVERROAD BRANCH", 3870, True),
                  "JN3465": ("Joseph Gatundu", "TELLER", "HARAMBEE AVE BRANCH", 3465, True)}
        with mock.patch.object(wc, "roster_roles", return_value=roster),                 mock.patch.object(wc, "hr_roles", return_value={"1695": "CSO"}):
            jasper, ivan, joseph = wc.holders(book)
        self.assertEqual((jasper.role, jasper.branch), ("BOM", "TRM"))
        self.assertEqual((ivan.role, ivan.branch), ("Teller", "RiverRoad"))
        self.assertEqual(joseph.branch, "Harambee")


class RosterOverridesListTests(TestCase):
    """The branch roster corrects a List row the desk has not updated - while
    LIST_WINS is off. Kept, switched off, so turning it back on is safe."""

    def setUp(self):
        from unittest import mock

        from . import workbook_cards as wc

        patcher = mock.patch.object(wc, "LIST_WINS", False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _book(self, book_kind, rows):
        return {"book": book_kind, "tables": {"List": [["h"] * 9] + rows}, "cards": {}}

    def test_back_office_role_and_branch_follow_the_roster(self):
        from unittest import mock

        from . import workbook_cards as wc

        book = self._book("back_office", [
            [3227, "JKK3227", "Joseph Kinuthia", "BOM", "Naivasha"],
            [1, "UB1", "Ultimate CSO", "CSO_UB", "Westlands"],
            [2, "EM2", "Someone at Embu", "CSO", "Embu"],
        ])
        roster = {"JKK3227": ("Joseph Kinuthia", "CSO", "EMBU BRANCH", 3227, True),
                  "UB1": ("Ultimate CSO", "CSO", "WESTLANDS BRANCH", 1, True)}
        with mock.patch.object(wc, "roster_roles", return_value=roster):
            joseph, ub, _embu = wc.holders(book)
        self.assertEqual((joseph.role, joseph.sheet, joseph.branch),
                         ("CSO", "CSO_SCORECARD", "Embu"))
        self.assertEqual((ub.role, ub.sheet), ("CSO_UB", "CSO_UB_SCORECARD"))

    def test_branch_spellings_fold_to_one_key(self):
        from . import workbook_cards as wc

        for one, other in (("HARAMBEE AVE BRANCH", "Harambee"),
                           ("SAMEER BUSINESS PARK BRANCH", "SameerPark"),
                           ("RIVER ROAD", "Riverroad"), ("TRM BRANCH", "TRM")):
            self.assertEqual(wc._branch_key(one), wc._branch_key(other), one)
        self.assertNotEqual(wc._branch_key("Naivasha"), wc._branch_key("Nakuru"))
        self.assertEqual(wc._branch_key("NAIVASHA"), "NAIVASHA")  # AVA inside a word stays

    def test_a_roster_spelling_of_the_same_branch_is_not_a_move(self):
        """The roster's "HARAMBEE AVE BRANCH" is the List's "Harambee" and
        "SAMEER BUSINESS PARK BRANCH" its "SameerPark": the card looks targets
        up by branch, so renaming them turned Productivity #N/A for every
        teller there. A real move takes the List's own spelling."""
        from unittest import mock

        from . import workbook_cards as wc

        book = self._book("back_office", [
            [3465, "JN3465", "Joseph Gatundu", "Teller", "Harambee"],
            [4417, "PZ4417", "Purity Zawadi", "Teller", "SameerPark"],
            [1815, "DAO1815", "Diana Osewe", "BOM", "Kisumu"],
            [1, "K1", "Someone", "Teller", "Kitengela"],
        ])
        roster = {"JN3465": ("Joseph Gatundu", "TELLER", "HARAMBEE AVE BRANCH", 3465, True),
                  "PZ4417": ("Purity Zawadi", "TELLER", "SAMEER BUSINESS PARK BRANCH", 4417, True),
                  "DAO1815": ("Diana Osewe", "BOM", "KITENGELA BRANCH", 1815, True),
                  "K1": ("Someone", "TELLER", "NOWHERE BRANCH", 1, True)}
        with mock.patch.object(wc, "roster_roles", return_value=roster),                 mock.patch.object(wc, "hr_roles", return_value={}):
            joseph, purity, diana, someone = wc.holders(book)
        self.assertEqual(joseph.branch, "Harambee")
        self.assertEqual(purity.branch, "SameerPark")
        self.assertEqual(diana.branch, "Kitengela")     # a real move, List spelling
        self.assertEqual(someone.branch, "Kitengela")   # a branch the List never names

    def test_a_more_specific_list_role_of_the_same_family_stands(self):
        """Christine Adhiambo: the List has Cash_Center at Rehani, the roster
        TELLER. She was put on the teller card and read 59% where the desk's
        cash-centre card gave her about 80%. Same for CSM_DB against CSO."""
        from unittest import mock

        from . import workbook_cards as wc

        book = self._book("back_office", [
            [3780, "CA3780", "Christine Adhiambo", "Cash_Center", "Rehani"],
            [3302, "HC3302", "A CSM", "CSM_DB", "Rehani"],
            [9, "TT9", "A Teller", "Teller", "Rehani"],
        ])
        roster = {"CA3780": ("Christine Adhiambo", "TELLER", "REHANI BRANCH", 3780, True),
                  "HC3302": ("A CSM", "CSO", "REHANI BRANCH", 3302, True),
                  "TT9": ("A Teller", "CSO", "REHANI BRANCH", 9, True)}
        with mock.patch.object(wc, "roster_roles", return_value=roster),                 mock.patch.object(wc, "hr_roles", return_value={}):
            christine, csm, moved = wc.holders(book)
        self.assertEqual((christine.role, christine.sheet), ("Cash_Center", "CASH_TELLER_SCORECARD"))
        self.assertEqual((csm.role, csm.sheet), ("CSM_DB", "CSM_DB_SCORECARD"))
        # A real move to another family still follows the roster.
        self.assertEqual(moved.role, "CSO")

    def test_an_inactive_roster_row_does_not_override_the_list(self):
        """Felix Saigon: the List has BSA at Komarock; his only DMC row is an
        old posting (TELLER, MACHAKOS BRANCH, active 0). His card said
        Machakos and his branch lines read Machakos's figures."""
        from unittest import mock

        from . import workbook_cards as wc

        book = self._book("back_office", [
            [3789, "FOS3789", "Felix Saigon", "BSA", "Komarock"]])
        book["cards"] = {"BSA_SCORECARD": {}, "TELLER_SCORECARD": {}}
        roster = {"FOS3789": ("Felix Saigon", "TELLER", "MACHAKOS BRANCH", 3789, False)}
        with mock.patch.object(wc, "roster_roles", return_value=roster),                 mock.patch.object(wc, "hr_roles", return_value={"3789": "BSA"}):
            (felix,) = wc.holders(book)
        self.assertEqual((felix.role, felix.sheet, felix.branch),
                         ("BSA", "BSA_SCORECARD", "Komarock"))

    def test_back_office_role_follows_the_hr_job_title(self):
        """Felix Saigon (PF 3789), promoted to Branch Service Ambassador on
        1 Mar 2026, was still a Teller on the desk's List."""
        from unittest import mock

        from . import workbook_cards as wc

        book = self._book("back_office", [
            [3789, "FS3789", "Felix Saigon", "Teller", "Komarock"],
            [10, "CC10", "Cash Centre", "Cash_Center", "Hurlingham"],
            [11, "NB11", "No BSA card yet", "Teller", "Thika"],
        ])
        book["cards"] = {"BSA_SCORECARD": {}, "TELLER_SCORECARD": {},
                         "CASH_TELLER_SCORECARD": {}}
        hr = {"3789": "BSA", "10": "Teller"}
        with mock.patch.object(wc, "roster_roles", return_value={}), \
                mock.patch.object(wc, "hr_roles", return_value=hr):
            felix, cash, other = wc.holders(book)
        self.assertEqual((felix.role, felix.sheet), ("BSA", "BSA_SCORECARD"))
        # A Cash_Center teller whose HR title says Teller stays on its card.
        self.assertEqual((cash.role, cash.sheet), ("Cash_Center", "CASH_TELLER_SCORECARD"))
        self.assertEqual(other.role, "Teller")
        # No BSA card in the workbook: nothing to move to.
        book["cards"].pop("BSA_SCORECARD")
        with mock.patch.object(wc, "roster_roles", return_value={}), \
                mock.patch.object(wc, "hr_roles", return_value=hr):
            self.assertEqual(wc.holders(book)[0].role, "Teller")

    def test_branch_managers_come_from_the_list_only(self):
        """The branch table still named Dennis Geni (left 10 March 2026) for
        Naivasha; a roster BBM missing from the List gets no card."""
        from unittest import mock

        from . import workbook_cards as wc

        book = self._book("branch_business", [[1452, "NJK1452", "Nelly Kibet", "Naivasha"]])
        roster = {"DG3727": ("Dennis Geni", "BBM", "NAIVASHA BRANCH", 3727, True)}
        with mock.patch.object(wc, "roster_roles", return_value=roster):
            got = [h.sales_code for h in wc.holders(book)]
        self.assertEqual(got, ["NJK1452"])

class CardWithoutStoredMonthTests(TestCase):
    def test_a_holder_the_desk_never_sent_a_card_still_gets_the_live_card(self):
        """Dennis Geni: on the roster as Naivasha's BBM, never on the desk's
        branch-manager List, so no stored month - the live card finds him."""
        from unittest import mock

        from . import workbook_cards as wc

        book = sales_book()
        bo.save_file("sales_scorecards", book)
        bo.save_file("sales_actuals", SALES_ACTUALS)
        holder = wc.holders(book)[0]
        with mock.patch.object(wc, "holders", return_value=[holder]):
            card = wc.live_card(holder.sales_code, {"perspectives": []},
                                datetime.date(2026, 4, 30))
        self.assertIsNotNone(card)
        self.assertEqual(card["staff"]["sales_code"], holder.sales_code)


class RosterBranchTableTests(TestCase):
    def test_a_branch_manager_only_on_the_branch_table_is_on_the_roster(self):
        from django.core.cache import cache
        from django.db import connection

        from .workbook_cards import roster_roles

        cache.delete("workbook_roster_roles_v2")
        from django.db import models as dm

        from .models import BranchFinalEmployeeDmcData

        fields = {"sales_code": "DG3727", "staff_name": "Dennis Geni", "staff_role": "BBM",
                  "staff_branch": "NAIVASHA BRANCH", "staff_pf_number": 3727, "active": 1}
        for f in BranchFinalEmployeeDmcData._meta.concrete_fields:
            if f.name in fields or f.name == "id" or f.null or f.has_default()                     or getattr(f, "auto_now", False) or getattr(f, "auto_now_add", False):
                continue
            fields[f.name] = 0 if isinstance(f, (dm.IntegerField, dm.FloatField,
                                                  dm.DecimalField)) else "x"
        BranchFinalEmployeeDmcData.objects.create(**fields)
        self.assertEqual(roster_roles()["DG3727"],
                         ("Dennis Geni", "BBM", "NAIVASHA BRANCH", 3727, True))


class NoCardListTests(TestCase):
    """Julie Ambundo (JMA1138) moved from Kisumu BOM to CX Manager at head
    office; the desk's back-office workbook still carries her as a BOM."""

    def setUp(self):
        from django.core.cache import cache

        from apps.staff_management import workbook_cards as wc

        cache.clear()
        wc.save_file(wc.NO_CARD, {"JMA1138": {"from": "2026-10",
                                              "reason": "CX Manager, Head Office"}})

    def test_off_from_the_month_on_and_on_before_it(self):
        import datetime

        from apps.staff_management import workbook_cards as wc

        self.assertIsNotNone(wc.off_card("JMA1138", datetime.date(2026, 10, 31)))
        self.assertIsNotNone(wc.off_card("jma 1138", datetime.date(2026, 11, 1)))
        self.assertIsNone(wc.off_card("JMA1138", datetime.date(2026, 9, 30)))
        self.assertIsNone(wc.off_card("NJK1452", datetime.date(2026, 10, 31)))

    def test_the_card_says_there_is_none(self):
        import datetime

        from apps.staff_management.live_scorecard import build_card

        card = build_card("JMA1138", as_at=datetime.date(2026, 10, 31))
        self.assertFalse(card["has_card"])
        self.assertEqual(card["reason"], "no_card")
        self.assertIn("CX Manager, Head Office", card["detail"])


class YearToDateCannotFallTests(TestCase):
    """Joseph Kinuthia JKK3227 (11 Nov 2026): 28 accounts at September read 15
    on his November card, and both account-opening TATs read the branch's
    whole-year average with no account on his own queue."""

    def _card(self, engine_lines):
        from .scorecard_automation.models import ScKpi

        bo.save_file("scorecards", book())
        bo.save_file("actuals", ACTUALS)
        for code, name, sheet in (("t_ao", "Account Opening", "CASA"),
                                  ("t_nps", "NPS", "NPS")):
            ScKpi.objects.update_or_create(kpi_code=code, defaults=dict(kpi_name=name, score_cap=1.2,
                                 actuals_sheet=sheet))
        engine = {"perspectives": [{"lines": engine_lines}]}
        return [ln for p in bo.live_card(
            "BCK3783", engine, datetime.date(2026, 11, 11))["perspectives"]
            for ln in p["lines"]]

    def test_a_running_count_below_the_desks_keeps_the_desks(self):
        # CASA's target is 4 a month: 36 at September, 44 at November - a
        # running count, though CASA is not on ACCUMULATING_SHEETS.
        opening, _, _ = self._card([
            {"kpi_code": "t_ao", "kpi_name": "Account Opening", "ytd_actual": 15.0}])
        self.assertEqual((opening["ytd_target"], opening["ytd_actual"]), (36.0, 26))
        self.assertIn("(Sep 2026)", opening["as_at"])

    def test_a_running_count_above_the_desks_reads_live(self):
        opening, _, _ = self._card([
            {"kpi_code": "t_ao", "kpi_name": "Account Opening", "ytd_actual": 30.0}])
        self.assertEqual(opening["ytd_actual"], 30.0)
        self.assertIn("live, as at 11 Nov 2026", opening["as_at"])

    def _proven(self, *keys):
        from unittest.mock import patch

        from . import bo_live_feeds

        return patch.object(bo_live_feeds, "engine_proven",
                            return_value={k: {"live": True} for k in keys})

    def test_a_growing_target_alone_does_not_make_a_running_count(self):
        """A prorated growth target grows month by month, but the balance
        behind it can fall: on a PROVEN line the lower live figure stands."""
        from unittest.mock import patch

        with patch.object(bo, "BO_ACCUMULATING_SHEETS", set()), \
                self._proven("casa|accountopening"):
            opening, _, _ = self._card([
                {"kpi_code": "t_ao", "kpi_name": "Account Opening", "ytd_actual": 15.0}])
        self.assertEqual(opening["ytd_actual"], 15.0)
        self.assertIn("live, as at 11 Nov 2026", opening["as_at"])

    def test_a_proven_level_may_fall(self):
        # NPS's target is the same every month, so a lower month is a result -
        # once the reader has been shown to give the desk's figures.
        with self._proven("nps|nps"):
            _, _, nps = self._card([
                {"kpi_code": "t_nps", "kpi_name": "NPS", "ytd_actual": 0.5}])
        self.assertEqual(nps["ytd_actual"], 0.5)

    def test_an_unproven_figure_cannot_score_worse_than_the_desks(self):
        """11 Nov 2026: PAR 0.02 -> 1 and Leave 1 -> 0.71 on an RM card, from
        definitions never matched to the desk. The desk's figure stands."""
        _, _, nps = self._card([
            {"kpi_code": "t_nps", "kpi_name": "NPS", "ytd_actual": 0.5}])
        self.assertAlmostEqual(nps["ytd_actual"], 0.7241379310344828)
        self.assertIn("(Sep 2026)", nps["as_at"])

    def test_an_unproven_figure_that_scores_better_reads_live(self):
        _, _, nps = self._card([
            {"kpi_code": "t_nps", "kpi_name": "NPS", "ytd_actual": 0.75}])
        self.assertEqual(nps["ytd_actual"], 0.75)

    def test_account_opening_tat_never_takes_the_engines_figure(self):
        from unittest.mock import patch

        from . import account_opening as ao

        # Nothing actioned this month: the desk's latest month stands, never
        # the engine's branch-wide 5.48.
        with patch.object(bo, "BO_DESK_TAT_SHEETS", {"nps"}),                 patch.object(ao, "desk_turnaround", return_value=(None, 0)):
            _, _, nps = self._card([
                {"kpi_code": "t_nps", "kpi_name": "NPS", "ytd_actual": 5.48}])
        self.assertAlmostEqual(nps["ytd_actual"], 0.7241379310344828)
        self.assertIn("(Sep 2026)", nps["as_at"])
        # A month's own rate, not a year to date.
        self.assertTrue(nps["as_at"].startswith("latest month"), nps["as_at"])

    def test_account_opening_tat_reads_the_desks_report_for_the_month(self):
        from unittest.mock import patch

        from . import account_opening as ao

        with patch.object(bo, "BO_DESK_TAT_SHEETS", {"nps"}),                 patch.object(ao, "desk_turnaround", return_value=(0.2255, 63)) as read:
            _, _, nps = self._card([
                {"kpi_code": "t_nps", "kpi_name": "NPS", "ytd_actual": 5.48}])
        self.assertEqual(nps["ytd_actual"], 0.2255)
        self.assertIn("the accounts TAT report", nps["as_at"])
        # The user is the template row's code column; the month is November's.
        self.assertEqual(read.call_args.args[0], "X")
        self.assertEqual(read.call_args.args[2], datetime.date(2026, 11, 1))



class EngineTargetCellsTests(SimpleTestCase):
    """A joiner the desk has not put on Summary Allocation gets the engine's
    per-person target, prorated as the workbook prorates (Jackson Nyawa)."""

    def test_missing_targets_come_from_the_engine_prorated(self):
        from . import workbook_cards as wc

        spec = wc.SPECS["sales"]
        lines = [
            {"row": 8, "feed": "New_Customers", "measure": "New Customers",
             "typed": False, "pm": 0.0, "growth": 0.0},
            {"row": 10, "feed": "Revenue_Contribution", "measure": "Income Contribution",
             "typed": False, "pm": 0.0, "growth": 0.0},
            {"row": 11, "feed": "Plot_Sales_Volume", "measure": "Number of Property",
             "typed": False, "pm": 4.0, "growth": 4.0},          # the desk's own: kept
            {"row": 12, "feed": "PL_Charge", "measure": "Loan Loss",
             "typed": False, "pm": 0.0, "growth": 0.0},          # sign-flipped: skipped
        ]
        pool = [
            {"feed": "newcustomers", "name": "newcustomers", "negate": False,
             "line": {"growth_target": 120.0, "prior_year": None, "annual_target": 120.0,
                      "target_source": "your DMC row"}},
            {"feed": "revenuecontribution", "name": "incomecontribution", "negate": False,
             "line": {"growth_target": None, "prior_year": 1000.0, "annual_target": 2200.0}},
            {"feed": "plotsalesvolume", "name": "numberofproperty", "negate": False,
             "line": {"growth_target": 99.0}},
            {"feed": "plcharge", "name": "loanloss", "negate": True,
             "line": {"growth_target": 5.0}},
        ]
        lines.append({"row": 7, "feed": "Active_Customers", "measure": "Active Customers",
                      "typed": False, "pm": 0.0, "growth": 0.0})
        pool.append({"feed": "activecustomers", "name": "activecustomers", "negate": False,
                     "line": {"growth_target": None, "prior_year": 40.0, "annual_target": 8.0,
                              "target_is_rate": True}})
        out = wc.engine_target_cells(spec, lines, pool, lambda row: 9.0)
        # A rate line: 20% of 40 allocated customers is the growth, 40 the base.
        self.assertEqual(out[7][0][(6, spec.cols["growth"])], 8.0 * 3 / 12)
        self.assertEqual(out[7][0][(6, spec.cols["prior"])], 40.0)
        out.pop(7)
        self.assertEqual(sorted(out), [8, 10])

        g, prior = spec.cols["growth"], spec.cols["prior"]
        self.assertEqual(out[8][0][(7, g)], 120.0 * 3 / 12)        # joined in September
        self.assertEqual(out[10][0][(9, g)], (2200.0 - 1000.0) * 3 / 12)
        self.assertEqual(out[10][0][(9, prior)], 1000.0)

    def test_two_lines_on_one_sheet_take_their_own_engine_targets(self):
        """VIC Premiums and its non-life line read the same sheet: each takes
        its own engine target (the non-life one had the life target)."""
        from . import workbook_cards as wc

        spec = wc.SPECS["sales"]
        lines = [
            {"row": 13, "feed": "VIC", "measure": "VIC Premiums", "initiative": "life",
             "typed": False, "pm": 0.0, "growth": 0.0},
            {"row": 14, "feed": "VIC", "measure": "", "initiative": "non-life as per assigned Target",
             "typed": False, "pm": 0.0, "growth": 0.0},
        ]
        pool = [
            {"feed": "vic", "name": "vicpremiums", "negate": False,
             "line": {"annual_target": 5634.0}},
            {"feed": "vic", "name": "vicpremiumsnonlife", "negate": False,
             "line": {"annual_target": 51815.0}},
        ]
        out = wc.engine_target_cells(spec, lines, pool, lambda row: 9.0)
        g = spec.cols["growth"]
        self.assertEqual(out[13][0][(12, g)], 5634.0 * 3 / 12)
        self.assertEqual(out[14][0][(13, g)], 51815.0 * 3 / 12)


class LoanBookFromStartTests(SimpleTestCase):
    """Jackson Nyawa (JN3696, prorate_new 9): his allocated customers had no
    December 2025 loan book; their book at the end of September 2026 is the
    base, and growth is measured from it."""

    def _run(self, engine_line, prorate=9, as_at=datetime.date(2026, 10, 31)):
        from unittest.mock import patch

        from . import workbook_cards as wc

        spec = wc.SPECS["sales"]
        books = {"sep_26_bal": 13212895.55, "oct_26_bal": 13300000.0}
        with patch("services.portfolio_service.allocated_loan_book",
                   side_effect=lambda code, col: books.get(col)):
            return spec, wc._loan_book_from_start(
                spec, [{"row": 20}], {20: engine_line}, "JN3696",
                lambda r: prorate, as_at)

    def test_september_book_is_the_base_and_growth_is_from_it(self):
        spec, out = self._run({"base_is_zero": "no loan balance at December 2025",
                               "base_key": "december_loan_book", "target_rate": 0.38})
        cells, why = out[20]
        c = spec.cols
        self.assertAlmostEqual(cells[(19, c["growth"])], 0.38 * 13212895.55 * 3 / 12)
        self.assertAlmostEqual(cells[(19, c["prior"])], 13212895.55)
        self.assertAlmostEqual(cells[(19, c["actual"])], 13300000.0 - 13212895.55)
        self.assertIn("September 2026", why)

    def test_nobody_else_changes(self):
        _spec, out = self._run({"base_key": "december_loan_book", "target_rate": 0.38})
        self.assertEqual(out, {})                       # December base was not zero
        _spec, out = self._run({"base_is_zero": "x", "base_key": "december_loan_book",
                                "target_rate": 0.38}, prorate=0)
        self.assertEqual(out, {})                       # holds the full year


class AssetGrowthCapTests(SimpleTestCase):
    """Summary Allocation caps Asset Growth per role: IF(Assets x rate >= cap,
    cap, Assets x rate) - three PB ARMs with big books all at 40,500,000."""

    def test_cap_read_from_a_capped_row_of_the_role(self):
        from . import workbook_cards as wc

        row = lambda role, assets, growth: [None, "X", "N", role] + [None] * 7 + [assets, growth]
        book = {"tables": {"Summary Allocation": [[], [], [],
                row("PB ARM", 194730921.0, 40500000.0),          # capped
                row("PB ARM", 2246595.0, 853706.0)]}}             # 38%, not capped
        self.assertEqual(wc.asset_growth_cap(book, "PB ARM", 0.38), 40500000.0)

    def test_cap_from_the_formula_when_no_row_is_capped(self):
        from . import workbook_cards as wc

        self.assertEqual(wc.asset_growth_cap({"tables": {}}, "SME RM", 0.43), 116100000.0)
        self.assertIsNone(wc.asset_growth_cap({"tables": {}}, "Teller", 0.38))


class RoleAfterChangeTests(SimpleTestCase):
    """Ivan Ombiru (IO3870): Teller on the desk's List, CSO from October 2026
    (a role change recorded on the Proration screen). The List wins for its
    months; from the recorded change on he holds the roster's CSO."""

    def _call(self, entries, roster, month):
        from unittest import mock

        from . import workbook_cards as wc

        spec = wc.SPECS[wc.BACK_OFFICE]
        holder = type("H", (), {"sales_code": "IO3870", "role": "Teller"})()
        book = {"cards": {sheet: {} for sheet in spec.role_sheets.values()}}
        with mock.patch.object(wc, "proration", return_value={"IO3870": entries}), \
                mock.patch.object(wc, "roster_roles", return_value=roster):
            return wc.role_after_change(spec, book, holder, month)

    def test_from_the_recorded_change_he_holds_the_rosters_role(self):
        from . import workbook_cards as wc

        roster = {"IO3870": ("Ivan Ombiru", "CSO", "RiverRoad", "3870", True)}
        entry = [{"reason": "role_change", "from": "2026-10"}]
        spec = wc.SPECS[wc.BACK_OFFICE]
        self.assertEqual(self._call(entry, roster, datetime.date(2026, 11, 24))[:2],
                         ("CSO", spec.role_sheets["CSO"]))
        # September is the List's: no change.
        self.assertIsNone(self._call(entry, roster, datetime.date(2026, 9, 30)))

    def test_after_an_acting_period_ends_the_rosters_role_and_branch(self):
        # Joseph Kinuthia (JKK3227): acting BOM Naivasha May-Aug 2026, a CSO
        # at Embu on the roster; the List still says BOM Naivasha.
        from unittest import mock

        from . import workbook_cards as wc

        spec = wc.SPECS[wc.BACK_OFFICE]
        holder = type("H", (), {"sales_code": "JKK3227", "role": "BOM"})()
        book = {"cards": {sheet: {} for sheet in spec.role_sheets.values()},
                "tables": {"List": [["PF", "Code", "Name", "Role", "Branch"],
                                    [3227, "JKK3227", "Joseph Kinuthia", "BOM", "Naivasha"],
                                    [1, "X1", "Other", "CSO", "Embu"]]}}
        roster = {"JKK3227": ("Joseph Kinuthia", "CSO", "EMBU BRANCH", "3227", True)}
        acting = [{"reason": "acting", "from": "2026-05", "to": "2026-08"}]
        with mock.patch.object(wc, "proration", return_value={"JKK3227": acting}), \
                mock.patch.object(wc, "roster_roles", return_value=roster):
            october = wc.role_after_change(spec, book, holder, datetime.date(2026, 10, 31))
            august = wc.role_after_change(spec, book, holder, datetime.date(2026, 8, 31))
        self.assertEqual(october, ("CSO", spec.role_sheets["CSO"], "Embu"))
        self.assertIsNone(august)          # still acting: the List's BOM stands

    def test_an_entry_naming_the_role_and_branch_wins_from_its_month(self):
        # Joseph Kinuthia (JKK3227), 31 Dec 2026: CSO Embu after acting
        # May-Aug, BOM Nyeri from December; the roster still reads CSO Embu.
        from unittest import mock

        from . import workbook_cards as wc

        spec = wc.SPECS[wc.BACK_OFFICE]
        holder = type("H", (), {"sales_code": "JKK3227", "role": "CSO"})()
        book = {"cards": {sheet: {} for sheet in spec.role_sheets.values()},
                "tables": {"List": [["PF", "Code", "Name", "Role", "Branch"],
                                    [3227, "JKK3227", "Joseph Kinuthia", "CSO", "Embu"],
                                    [1, "X1", "Other", "BOM", "Nyeri"]]}}
        roster = {"JKK3227": ("Joseph Kinuthia", "CSO", "EMBU BRANCH", "3227", True)}
        entries = [{"reason": "acting", "from": "2026-05", "to": "2026-08"},
                   {"reason": "promotion", "from": "2026-12", "role": "BOM",
                    "branch": "Nyeri"}]
        with mock.patch.object(wc, "proration", return_value={"JKK3227": entries}), \
                mock.patch.object(wc, "roster_roles", return_value=roster):
            november = wc.role_after_change(spec, book, holder, datetime.date(2026, 11, 30))
            december = wc.role_after_change(spec, book, holder, datetime.date(2026, 12, 31))
        self.assertIsNone(november)        # the roster's CSO, which he already holds
        self.assertEqual(december, ("BOM", spec.role_sheets["BOM"], "Nyeri"))

    def test_an_entry_naming_the_role_leaves_the_earlier_months_targets(self):
        from unittest import mock

        from . import workbook_cards as wc

        book = {"tables": {"List": [["Code", "prorate_promotion"], ["JKK3227", 0]]},
                "year": 2026}
        holder = type("H", (), {"sales_code": "JKK3227", "row": 1})()
        entry = {"reason": "promotion", "from": "2026-12", "role": "BOM", "branch": "Nyeri"}
        with mock.patch.object(wc, "proration", return_value={"JKK3227": [entry]}), \
                mock.patch.object(wc, "book_year", return_value=2026):
            self.assertEqual(wc.proration_cells(book, holder, 11), {})
            self.assertEqual(wc.proration_cells(book, holder, 12), {1: 12.0})

    def test_no_recorded_change_the_list_stands(self):
        roster = {"IO3870": ("Ivan Ombiru", "CSO", "RiverRoad", "3870", True)}
        self.assertIsNone(self._call([], roster, datetime.date(2026, 11, 24)))
        self.assertIsNone(self._call([{"reason": "acting", "from": "2026-10", "to": "2026-11"}],
                                     roster, datetime.date(2026, 11, 24)))


class FormulaTextTests(SimpleTestCase):
    """Formulas written as text (.xlsm) read into the same RPN the .xlsb
    reader makes, so one evaluator runs both."""

    def test_precedence_functions_and_missing_arguments(self):
        t = bo.formula_tokens
        # Negation binds tighter than power: =-2^2 is 4.
        self.assertEqual(t("=-2^2"), [n(2.0), ["u", "-"], n(2.0), ["b", "^"]])
        self.assertEqual(t("=1+2*3"), [n(1.0), n(2.0), n(3.0), ["b", "*"], ["b", "+"]])
        self.assertEqual(t('=IF(A1<>"",,1)'),
                         [ref(0, 0), n(""), ["b", "<>"], n(None), n(1.0), ["f", "IF", 3]])
        self.assertEqual(t("=SUM('Summary Allocation'!$BJ:$BJ)"),
                         [area(0, 61, 1048575, 61, "Summary Allocation"), ["f", "SUM", 1]])
        self.assertEqual(t('=_xlfn.CONCAT("a""b",5%)'),
                         [n('a"b'), n(5.0), ["u", "%"], ["f", "CONCAT", 2]])
        self.assertEqual(t("=[1]Portfolio_Data!$K:$K")[0], n({"e": "#REF!"}))


def _row(width=64, **cells):
    row = [None] * width
    for col, value in cells.items():
        row[int(col[1:])] = value
    return row


class ProbationWorkbookTests(TestCase):
    """The mortgage probation workbook's card for the joiners the sales
    Summary Allocation does not carry (Roy Gitonga from August; Monicah
    Mwaniki, Claudine Odhiambo, Dorine Oseko from September)."""

    BJ = 61  # mortgage_mkt_rate, in both workbooks

    def _sales(self):
        t = bo.formula_tokens
        grid = [[None] * 16 for _ in range(10)]
        grid[4][1], grid[4][2], grid[5][2], grid[5][4] = "KPI", "KPI Description", "Line", 1.0
        grid[7][0] = "Reviewee Name:"
        card = {"grid": grid, "f": {"5,7": t("=1")}}
        heading = _row(**{"c61": "mortgage_mkt_rate"})
        return {
            "book": bo.SALES,
            "cards": {"Mortgage_Business": card},
            "tables": {
                "List": [["sales_code", "name", "role", "branch", "BBM"],
                         ["RG4072", "Roy Gitonga", "Mortgage Business ARM", "Mortgage",
                          "Stella Mutai", None, None, None, 8.0],
                         ["MM4047", "Monicah Mwaniki", "Mortgage Business ARM", "Mortgage",
                          "Stella Mutai", None, None, None, 9.0],
                         ["GK4139", "Gladys Kitonga", "Mortgage Business ARM", "Mortgage",
                          "Stella Mutai", None, None, None, 0.0]],
                "Summary Allocation": [
                    _row(), heading, _row(c1="SALES  CODE", c2="Name"),
                    _row(c0="Mortgage", c1="GK4139", c2="Gladys Kitonga", c61=100e6)],
                "Constants": [["Year", 2026.0], [None], [None], [None],
                              ["Month_column", 12.0], ["Month_count", 8.0]],
            },
            "problems": [],
        }

    def _probation(self, heading="mortgage_mkt_rate"):
        t = bo.formula_tokens
        grid = [[None] * 16 for _ in range(10)]
        grid[4][1], grid[4][2], grid[5][2], grid[5][4] = (
            "KPI", "KPI Description", "Net Mortgage sales", 1.0)
        grid[7][0] = "Reviewee Name:"
        card = {"grid": grid, "f": {
            "5,7": t("=+SUMIFS('Summary Allocation'!$BJ:$BJ,"
                     "'Summary Allocation'!$C:$C,$C$2)"),
            "5,8": t("=IFERROR(+H6/((12-O6)/(Constants!$B$6-O6)),0)"),
            "5,14": t("=VLOOKUP($C$2,List!B:I,8,0)"),
            "1,10": t("=I6"),
        }}
        return {
            "year": 2026,
            "cards": {"Mortgage_ARM": card},
            "allocation": [
                _row(c1="Prob_target_months(extended)", c2=8),
                _row(c1="Prob_target_months", c2=6, c61=heading),
                _row(c0="Branch", c1="SALES  CODE", c2="Name"),
                _row(c0="Mortgage", c1="BO4411", c2="Brian Omondi", c61=52.5e6),
                _row(c0="Mortgage", c1="RG4072", c2="Roy Gitonga", c61=36e6),
                _row(c0="Mortgage", c1="GK4139", c2="Gladys Kitonga", c61=67.5e6),
                # The probation List spells her "Monica".
                _row(c0="Mortgage", c1="MM4047", c2="Monica Mwaniki", c61=18e6),
            ],
            "list": [["sales_code", "name", "role", "branch", "BBM"],
                     ["BO4411", "Brian Omondi", "Mortgage Business RM", "left"],
                     ["GK4139", "Gladys Kitonga", "Mortgage Business ARM", "Mortgage"],
                     ["RG4072", "Roy Gitonga", "Mortgage Business ARM", "Mortgage"],
                     ["MM4047", "Monica Mwaniki", "Mortgage Business ARM", "Mortgage"]],
            "constants": [["Year", 2026.0]],
            "problems": [],
        }

    def _holder(self, merged, code):
        return next(h for h in bo.holders(merged) if h.sales_code == code)

    def test_only_joiners_off_the_sales_allocation_take_the_probation_card(self):
        merged = bo.with_probation(self._sales(), probation=self._probation())
        self.assertEqual(merged["probation"],
                         {"RG4072": "Mortgage_ARM", "MM4047": "Mortgage_ARM"})
        self.assertEqual(self._holder(merged, "RG4072").sheet, "Mortgage_ARM")
        # Allocated on the sales workbook: the sales card stands.
        self.assertEqual(self._holder(merged, "GK4139").sheet, "Mortgage_Business")

    def test_the_desks_probation_targets_prorated_from_the_joining_month(self):
        merged = bo.with_probation(self._sales(), probation=self._probation())
        roy = bo.compute(merged, {}, self._holder(merged, "RG4072"), 10)
        line = roy["lines"][0]
        # 36m for the probation; from August: 36m x (10 - 8) / (12 - 8).
        self.assertEqual((line["pm"], line["ytd_target"]), (36e6, 18e6))
        self.assertEqual(roy["total"], 18e6)
        # Looked up under the sales List's spelling of her name.
        monicah = bo.compute(merged, {}, self._holder(merged, "MM4047"), 10)
        self.assertEqual(monicah["lines"][0]["pm"], 18e6)
        self.assertEqual(monicah["lines"][0]["ytd_target"], 6e6)

    def test_no_card_before_the_targets_start(self):
        merged = bo.with_probation(self._sales(), probation=self._probation())
        months = [m for _h, m, _c in bo.compute_all(merged, {"CASA": [[None]]},
                                                    months=[8, 9, 10],
                                                    only={"RG4072", "MM4047"})]
        self.assertEqual(sorted(months), [9, 10, 10])

    def test_a_differently_laid_out_allocation_is_not_used(self):
        merged = bo.with_probation(self._sales(),
                                   probation=self._probation(heading="avg_bal"))
        self.assertNotIn("probation", merged)
        self.assertTrue(any("laid out differently" in p for p in merged["problems"]))
        self.assertEqual(self._holder(merged, "RG4072").sheet, "Mortgage_Business")

    def test_saved_sales_workbook_carries_the_probation_cards(self):
        bo.save_file("sales_scorecards", self._sales(), year=2026)
        self.assertNotIn("probation", bo.saved("sales_scorecards", 2026))
        bo.save_file(bo.PROBATION_KIND, self._probation(), year=2026)
        self.assertEqual(set(bo.saved("sales_scorecards", 2026)["probation"]),
                         {"RG4072", "MM4047"})

    def test_the_upload_screen_reads_the_xlsm_and_scores_the_joiners(self):
        import io

        from django.contrib.auth.models import User
        from django.core.files.uploadedfile import SimpleUploadedFile
        from openpyxl import Workbook
        from rest_framework.test import APIClient

        from .models import BoScorecard

        bo.save_file("sales_scorecards", self._sales(), year=2026)
        bo.save_file("sales_actuals", {"Asset_Drawdown": [["PF"]]}, year=2026)
        prob = self._probation()
        wb = Workbook()
        ws = wb.active
        ws.title = "Mortgage_ARM"
        ws["B5"], ws["C5"], ws["C6"], ws["E6"] = "KPI", "KPI Description", "Net Mortgage sales", 1.0
        ws["A8"] = "Reviewee Name:"
        ws["H6"] = ("=+SUMIFS('Summary Allocation'!$BJ:$BJ,"
                    "'Summary Allocation'!$C:$C,$C$2)")
        ws["I6"] = "=IFERROR(+H6/((12-O6)/(Constants!$B$6-O6)),0)"
        ws["O6"] = "=VLOOKUP($C$2,List!B:I,8,0)"
        ws["K2"] = "=I6"
        for title, rows in (("Summary Allocation", prob["allocation"]),
                            ("List", prob["list"]), ("Constants", [["Year", 2026]])):
            sheet = wb.create_sheet(title)
            for row in rows:
                sheet.append(row)
        buf = io.BytesIO()
        wb.save(buf)

        client = APIClient()
        client.force_authenticate(User.objects.create_superuser("root.admin", password="x"))
        url = "/staff_management/scorecard-automation/manual-figures/bo-actuals/"
        upload = lambda: SimpleUploadedFile(  # noqa: E731
            "Mortgage Business Probation scorecards_H2_2026.xlsm", buf.getvalue())
        checked = client.post(url, {"file": upload()}, format="multipart")
        self.assertEqual(checked.status_code, 200, checked.content)
        self.assertFalse(checked.json()["applied"])
        self.assertIn("RG4072  Roy Gitonga: Mortgage_ARM card, scored from September",
                      checked.json()["detail"])
        self.assertIsNone(bo.saved(bo.PROBATION_KIND, 2026))

        loaded = client.post(url, {"file": upload(), "apply": "1"}, format="multipart")
        self.assertEqual(loaded.status_code, 200, loaded.content)
        self.assertEqual(set(bo.saved("sales_scorecards", 2026)["probation"]),
                         {"RG4072", "MM4047"})
        # Nothing stored before their targets start (the template's months
        # here are none, so nothing at all - and certainly not August).
        self.assertFalse(BoScorecard.objects.filter(sales_code="RG4072",
                                                    month=datetime.date(2026, 8, 1)).exists())


class LoanApprovalsTests(TestCase):
    """The probation card's Loan Approvals line (30%): the desk typed only
    its target, so it is scored off the iApply loan trail - the approved
    amount on applications whose offer letter was accepted."""

    def _trail(self, rows):
        from django.db import connection

        from . import loan_applications as la

        with connection.cursor() as cur:
            cur.execute(f"""
                CREATE TABLE IF NOT EXISTS {la.TABLE} (
                    id bigserial PRIMARY KEY,
                    "ApplicationId" varchar(40), "SellerCode" varchar(40),
                    "CreationDate" varchar(40),
                    "ActionDate" timestamp without time zone,
                    "StatusTo" varchar(160), "ApprovedAmount" varchar(40))
            """)
            for app, code, at, status, amount in rows:
                cur.execute(
                    f'INSERT INTO {la.TABLE} ("ApplicationId", "SellerCode", '
                    f'"CreationDate", "ActionDate", "StatusTo", "ApprovedAmount") '
                    f'VALUES (%s, %s, %s, %s, %s, %s)',
                    [app, code, "2026-01-05 00:00:00", at, status, amount])

    def test_the_trail_sums_accepted_offers_at_their_approved_amount(self):
        from . import loan_applications as la

        self._trail([
            ("A1", "RG4072", "2026-03-01", "Credit Approval", "20000000"),
            ("A1", "RG4072", "2026-03-10", "RM Processing Accepted Letter Of Offer", "20000000"),
            ("A1", "RG4072", "2026-03-12", "CAOD To initiate disbursement process", None),
            # Accepted, then cancelled: not an approval.
            ("A2", "RG4072", "2026-04-01", "RM Processing application with accepted offer letter", "9000000"),
            ("A2", "RG4072", "2026-04-09", "MRC To cancel application at offer letter preparation", None),
            # Names an accepted offer letter but is a cancellation.
            ("A3", "RG4072", "2026-05-01", "HCS To cancel application with accepted offer letter", "7000000"),
            # Accepted in October.
            ("A4", "rg4072 ", "2026-10-03", "AMCA Processing Accepted Letter Of Offer", "15000000.50"),
            # Somebody else's.
            ("A5", "MM4047", "2026-03-10", "RM Processing Accepted Letter Of Offer", "50000000"),
        ])
        sep = la.accepted_offers("RG4072", 2026, datetime.date(2026, 9, 30))
        self.assertEqual((sep["applications"], sep["amount"]), (1, 20_000_000))
        octo = la.accepted_offers("RG4072", 2026, datetime.date(2026, 10, 31))
        self.assertEqual((octo["applications"], octo["amount"]), (2, 35_000_000.5))
        self.assertEqual(octo["latest"], datetime.date(2026, 10, 3))

    def _cards(self):
        t = bo.formula_tokens
        probation = ProbationWorkbookTests()._probation()
        card = probation["cards"]["Mortgage_ARM"]
        card["grid"][6][2], card["grid"][6][4] = (
            "Loan Approvals(Subject to paid commitment fees & offer letter acceptance)", 0.3)
        card["f"]["6,7"] = t("=+SUMIFS('Summary Allocation'!$BE:$BE,"
                             "'Summary Allocation'!$C:$C,$C$2)")
        for row in probation["allocation"][3:]:
            row[56] = 100e6
        card["f"]["0,13"] = t("=Constants!$B$5")  # the card's N1: the month's column
        return ProbationWorkbookTests()._sales(), probation

    def test_the_card_scores_the_line_from_the_trail(self):
        from unittest import mock

        sales, probation = self._cards()
        merged = bo.with_probation(sales, probation=probation)
        roy = next(h for h in bo.holders(merged) if h.sales_code == "RG4072")
        with mock.patch.object(bo, "loan_approvals_value", return_value=12e6) as read:
            card = bo.compute(merged, {}, roy, 10)
        read.assert_called_with("RG4072", 2026, 10)
        line = next(ln for ln in card["lines"] if ln["measure"].startswith("Loan Approvals"))
        self.assertEqual(line["feed"], bo.LOAN_APPROVALS_FEED)
        self.assertFalse(line["typed"])
        # 100m for the probation; from August: 100m x (10 - 8) / (12 - 8).
        self.assertEqual((line["pm"], line["ytd_target"], line["actual"]),
                         (100e6, 50e6, 12e6))
        self.assertAlmostEqual(line["score"], 0.24)
        self.assertAlmostEqual(line["weighted"], 0.072)

    def test_a_month_the_desk_filled_keeps_the_desks_figure(self):
        from unittest import mock

        sales, probation = self._cards()
        merged = bo.with_probation(sales, probation=probation)
        roy = next(h for h in bo.holders(merged) if h.sales_code == "RG4072")
        # The template's own Loan_Approvals sheet: PF, code, name, role,
        # branch, zone, then Jan..Dec as running totals.
        actuals = {bo.LOAN_APPROVALS_FEED: [
            ["PF", "Code", "Name", "Role", "Branch", "Zone"] + [None] * 12,
            [4072, "RG4072", "Roy Gitonga", "Mortgage Business RM", "Mortgage", None,
             None, None, None, None, None, None, None, 0, 18_500_000]]}
        with mock.patch.object(bo, "loan_approvals_value", return_value=25e6):
            sep = bo.compute(merged, actuals, roy, 9)
            octo = bo.compute(merged, actuals, roy, 10)
        line = lambda card: next(ln for ln in card["lines"]  # noqa: E731
                                 if ln["measure"].startswith("Loan Approvals"))
        self.assertEqual(line(sep)["actual"], 18_500_000)
        # October is not on the template: the trail's figure.
        self.assertEqual(line(octo)["actual"], 25e6)

    def test_a_customer_target_is_a_whole_number(self):
        """A customer line's YTD target rounds UP, as the card's own count
        lines do (Number of Property I11 =ROUNDUP) - Naomi Kamau was set
        0.17 of a customer. A month the desk scored keeps its own figure."""
        from unittest import mock

        sales, probation = self._cards()
        card = probation["cards"]["Mortgage_ARM"]
        t = bo.formula_tokens
        card["grid"][6][2] = "New Business Banking Customers"
        card["f"]["6,7"] = t("=0.5")
        card["f"]["6,8"] = t("=+H7/3")
        merged = bo.with_probation(sales, probation=probation)
        roy = next(h for h in bo.holders(merged) if h.sales_code == "RG4072")
        line = lambda c: next(ln for ln in c["lines"]  # noqa: E731
                              if ln["measure"].startswith("New Business"))
        with mock.patch.object(bo, "_recorded_for", return_value={}):
            self.assertEqual(line(bo.compute(merged, {}, roy, 10))["ytd_target"], 1)
        with mock.patch.object(bo, "_recorded_for",
                               return_value={("RG4072", 10): 0.5}):
            self.assertAlmostEqual(
                line(bo.compute(merged, {}, roy, 10))["ytd_target"], 0.5 / 3)

    def test_a_row_the_desk_completes_is_left_as_the_desk_wrote_it(self):
        sales, probation = self._cards()
        card = probation["cards"]["Mortgage_ARM"]
        card["f"]["6,9"] = bo.formula_tokens("=5")
        self.assertIs(bo.complete_loan_approvals(card), card)
        merged = bo.with_probation(sales, probation=probation)
        self.assertNotIn("completed_rows", merged["cards"]["Mortgage_ARM"])
