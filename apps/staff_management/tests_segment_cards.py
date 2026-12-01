"""The Digital Mondays segment score, checked on the desk's own figures: each
of these desk values is a whole number of customers over the report's step
round(growth * m / 12), Python's rounding (95.5 -> 96)."""
import datetime

from django.test import SimpleTestCase

from . import segment_cards as sc

D = datetime.date


class SegmentScoreTests(SimpleTestCase):

    def _score(self, segment, kind, month, change):
        by_month = {D(2025, 12, 1): 1000, D(2026, month, 1): 1000 + change}
        return sc.scores(by_month, sc.GROWTH[(segment, kind)], 2026, month)[month]

    def test_the_desks_figures(self):
        for segment, kind, month, change, desk in (
                ("ULTIMATE", "active", 1, 131, 2.7292),      # /48
                ("ULTIMATE", "active", 2, -169, -1.7604),    # /96, 95.5 rounds to 96
                ("ULTIMATE", "digital", 2, -22, -1.6923),    # /13
                ("ULTIMATE", "digital", 3, -151, -7.55),     # /20
                ("DIASPORA", "active", 1, 187, 26.7143),     # /7
                ("DIASPORA", "active", 2, 21, 1.6154)):      # /13
            with self.subTest(segment=segment, kind=kind, month=month):
                self.assertAlmostEqual(self._score(segment, kind, month, change), desk, 4)

    def test_the_excluded_codes_are_the_reports(self):
        self.assertEqual(len(sc.EXCLUDED_JUSTIFIC), len(set(sc.EXCLUDED_JUSTIFIC)))
        self.assertIn("31810", sc.EXCLUDED_JUSTIFIC)
        self.assertIn("0", sc.EXCLUDED_JUSTIFIC)


class UltimateDormancyTests(SimpleTestCase):

    def test_the_month_being_lived_through_reads_the_private_segment(self):
        from unittest import mock

        from . import bo_branch_measures as bm

        with mock.patch.object(bm, "_live_dormant_segment", return_value=1034) as got:
            rate, how = bm.dormancy(D(2026, 11, 30), ("ULTIMATE", "Rehani"),
                                    today=D(2026, 11, 30))
        got.assert_called_once_with("ultimate")
        self.assertAlmostEqual(rate, 1034 / 5050)
        self.assertIn("Ultimate", how)

    def test_diaspora_has_no_live_month_and_october_is_the_desks(self):
        from . import bo_branch_measures as bm

        self.assertEqual(bm.dormancy(D(2026, 11, 30), ("DIASPORA",),
                                     today=D(2026, 11, 30)), (None, ""))
        rate, how = bm.dormancy(D(2026, 10, 31), ("ULTIMATE",), today=D(2026, 11, 30))
        self.assertAlmostEqual(rate, 1006 / 5050)
        self.assertEqual(how, "the desk's dormancy sheet")


class ErrorsShareTests(SimpleTestCase):

    def test_no_login_is_no_figure(self):
        self.assertIsNone(sc.returned_share("", 2026, 11))
        self.assertEqual(sc.ERRORS_SHEETS, {"CSO_UB_SCORECARD"})


def _weekly_book(path, ultimate_sep=3.6023):
    """A workbook laid out as digital_mondays_optimized.write_target_sheet
    writes it: a title row, then the frame's header and rows."""
    import openpyxl

    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for sheet, factor in (("Segment_1_Month_Trx_Active", 1), ("Segment_1_Month_Digital_Active", 0.5)):
        ws = wb.create_sheet(sheet)
        ws.append(["One Month Active"])
        ws.append(["Segment", "2025 Closing", "Growth", "2026 Closing",
                   "Sep_Target_Growth", "Sep_Target", "Sep_Active_Actual",
                   "Sep_Actual_Growth", "Sep_Score", "Oct_Score"])
        ws.append(["ULTIMATE", 2683, 573, 3256, 430, 3113, 4232, 1549,
                   ultimate_sep * factor, 1.25 * factor])
        ws.append(["DIASPORA", 3028, 79, 3107, 59, 3087, 5309, 2281, 38.661, None])
    wb.save(path)


class WeeklyWorkbookTests(SimpleTestCase):

    def test_scores_are_read_by_segment_and_month(self):
        import os
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "w.xlsx")
            _weekly_book(path)
            got = sc.read_weekly(path)
        self.assertAlmostEqual(got["active"]["ULTIMATE"][9], 3.6023)
        self.assertAlmostEqual(got["active"]["ULTIMATE"][10], 1.25)
        self.assertAlmostEqual(got["digital"]["ULTIMATE"][9], 3.6023 / 2)
        self.assertEqual(got["active"]["DIASPORA"], {9: 38.661})

    def test_file_dates(self):
        self.assertEqual(sc._file_date(sc.WEEKLY_PREFIX + "29-Nov-26.xlsx"), D(2026, 11, 29))
        self.assertIsNone(sc._file_date(sc.WEEKLY_PREFIX + "latest.xlsx"))


class WeeklyPickupTests(__import__("django.test", fromlist=["TestCase"]).TestCase):

    def setUp(self):
        from django.core.cache import cache

        cache.delete("segment_cards:weekly")

    def test_the_newest_file_is_read_and_kept_for_the_other_host(self):
        import os
        import tempfile

        from django.core.cache import cache
        from django.test import override_settings

        from .models import BoWorkbookFile

        with tempfile.TemporaryDirectory() as tmp:
            _weekly_book(os.path.join(tmp, sc.WEEKLY_PREFIX + "22-Nov-26.xlsx"), 1.0)
            _weekly_book(os.path.join(tmp, sc.WEEKLY_PREFIX + "29-Nov-26.xlsx"), 2.0)
            with override_settings(ETL_ATTACHMENTS_DIR=tmp):
                value, when, name = sc.weekly_score("Ultimate", "active", 2026, 9)
        self.assertEqual((value, when), (2.0, D(2026, 11, 29)))
        self.assertTrue(name.endswith("29-Nov-26.xlsx"))
        # The other host sees no folder: it reads the stored copy.
        cache.delete("segment_cards:weekly")
        with override_settings(ETL_ATTACHMENTS_DIR="/no/such/folder"):
            self.assertEqual(sc.weekly_score("ULTIMATE", "digital", 2026, 10)[0], 0.625)
            self.assertIsNone(sc.weekly_score("ULTIMATE", "active", 2027, 1))
        self.assertTrue(BoWorkbookFile.objects.filter(kind=sc.WEEKLY_KIND).exists())


class SegmentRmsTests(SimpleTestCase):

    def test_the_templates_segment_rms_without_leavers(self):
        from unittest import mock

        from . import workbook_cards as wc

        casa = [["PF", "Code", "Name", "Role", "Branch", "Zone"],
                [1, "SJC3568", "Strousey", "Ultimate RM", "Left", "C"],
                [2, "HM3729", "Hilda", "Ultimate RM", "Rehani", "C"],
                [3, "jaa3890 ", "Jacinta", "ULTIMATE RM", "Hurlingham", "B"],
                [4, "DN3998", "Doris", "DIASPORA RM", "Diaspora", "D"]]
        with mock.patch.object(wc, "saved", return_value={"CASA": casa}):
            self.assertEqual(wc.segment_rms("ULTIMATE", 2026), ["HM3729", "JAA3890"])
            self.assertEqual(wc.segment_rms("DIASPORA", 2026), ["DN3998"])
