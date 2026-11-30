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
