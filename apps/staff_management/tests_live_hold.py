"""The engine's live card keeps a line as the month closed when nothing since
scores higher (17 Dec 2026, MG3929)."""
import datetime

from django.test import SimpleTestCase

from .live_scorecard import hold_closed_month


def line(code, score, weight, as_at):
    return {"kpi_code": code, "score": score, "weight": weight,
            "weighted_score": None if score is None else score * weight,
            "ytd_actual": score, "as_at": as_at}


def card(*lines):
    return {"has_card": True, "live": True, "performance_score": 0,
            "perspectives": [{"perspective": "P", "weight": 1.0, "lines": list(lines)}]}


class HoldClosedMonthTests(SimpleTestCase):
    END = datetime.date(2026, 11, 30)

    def test_lower_or_missing_live_lines_keep_the_close(self):
        live = card(line("income_contribution", 0.0, 0.1, "as at 17 Dec 2026"),
                    line("drawdowns", 1.2, 0.1, "to Dec 2026"),
                    line("par", None, 0.05, ""),
                    line("weigted_tat", 0.2, 0.05, "Weighted TAT, December 2026"))
        closed = card(line("income_contribution", 0.5, 0.1, "as at 30 Nov 2026"),
                      line("drawdowns", 1.0, 0.1, "to Nov 2026"),
                      line("par", 1.0, 0.05, "as at Nov 2026"),
                      line("weigted_tat", 0.9, 0.05, "Weighted TAT, November 2026"))
        out = hold_closed_month(live, closed, self.END)
        lines = {ln["kpi_code"]: ln for ln in out["perspectives"][0]["lines"]}

        self.assertEqual(lines["income_contribution"]["score"], 0.5)
        self.assertIn("as the month closed (30 Nov 2026)", lines["income_contribution"]["as_at"])
        self.assertEqual(lines["drawdowns"]["score"], 1.2, "a higher live figure stands")
        self.assertEqual(lines["par"]["score"], 1.0, "blank now, scored at the close")
        self.assertEqual(lines["weigted_tat"]["score"], 0.2,
                         "Weighted TAT moves both ways")
        self.assertAlmostEqual(out["performance_score"], 0.05 + 0.12 + 0.05 + 0.01)
        self.assertEqual(out["scored_lines"], 4)
        self.assertEqual(live["perspectives"][0]["lines"][0]["score"], 0.0,
                         "the live card passed in is not changed")
