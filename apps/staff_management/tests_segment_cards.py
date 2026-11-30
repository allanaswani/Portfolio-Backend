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
