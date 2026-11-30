"""The assistant's staff performance answers come from the scorecards issued
(Scorecards -> Summaries), not the old KPI engine's monthly table."""
import datetime
from unittest import mock

from django.test import SimpleTestCase

from . import agent_tools

GROUPS = [
    {"group": "Sales - RM", "headers": ["PF", "Sales code", "Name"],
     "rows": [{"identity": [1, "MC4131", "Mary C"], "code": "MC4131",
               "scores": [0.7, 0.81], "change": 0.11, "rank": 1},
              {"identity": [2, "AB1000", "Ann B"], "code": "AB1000",
               "scores": [0.6, None], "change": None}]},
    {"group": "Back Office - Teller", "headers": ["PF", "Sales code", "Name"],
     "rows": [{"identity": [3, "TT2000", "Tom T"], "code": "TT2000",
               "scores": [0.5, 0.65], "change": 0.15, "rank": 1}]},
]


class StaffPerformanceTests(SimpleTestCase):

    def test_scores_come_from_the_issued_cards_for_the_last_closed_month(self):
        with mock.patch("apps.staff_management.scorecard_summaries.group_summaries",
                        return_value=GROUPS) as got:
            out = agent_tools._staff_performance(today=datetime.date(2026, 11, 30))
        got.assert_called_once_with(2026, 10)
        self.assertEqual(out["month"], "2026-10")
        self.assertEqual(out["people_scored"], 2)           # a blank month is not a score
        top = out["top_performers"][0]
        self.assertEqual((top["staff_name"], top["score_pct"], top["scorecard"]),
                         ("Mary C", 81.0, "Sales - RM"))

    def test_filter_by_group_and_january_reads_december(self):
        with mock.patch("apps.staff_management.scorecard_summaries.group_summaries",
                        return_value=GROUPS) as got:
            out = agent_tools._staff_performance(department="back office",
                                                 today=datetime.date(2027, 1, 5))
        got.assert_called_once_with(2026, 12)
        self.assertEqual([p["sales_code"] for p in out["top_performers"]], ["TT2000"])
