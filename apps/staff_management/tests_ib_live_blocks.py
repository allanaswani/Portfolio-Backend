"""The IB card's property, VIC, training and leave lines read the live
readers the RM cards use, and never fall below the desk's latest figure."""
import datetime
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase

from . import ib_live

HEAD = ["staff_pf", "sales_code", "staff_name", "staff_role", "staff_branch", "staff_zone"]


def _block(label, rows):
    out = [[label] + [None] * 17, HEAD + [None] * 12]
    for code, oct_value in rows:
        r = [1, code, "x", "IB RM", "Head Office", "HO"] + [None] * 12
        r[6 + 10 - 1] = oct_value       # the desk's October
        out.append(r)
    out.append([None] * 18)
    return out


def _grids():
    return {
        "Group_Synergies": (_block("Number of Property", [("MC4131", 0)])
                            + _block("Value of Property", [("MC4131", 0)])
                            + _block("VIC Premiums Life", [("MC4131", 1944724)])
                            + _block("VIC Premiums Non-Life", [("MC4131", None)])),
        "NPS_Trainings_Leave": (_block("NPS", [("MC4131", 0.5)])
                                + _block("Training", [("MC4131", 19)])
                                + _block("Leave", [("MC4131", 1)])),
    }


def _fig(v, label="feed"):
    return {"value": v, "as_at": None, "as_at_label": label, "problem": None, "failed": False}


class IbLiveBlockTests(SimpleTestCase):

    def test_rows_are_found_per_block(self):
        rows = ib_live.person_block_rows(_grids()["Group_Synergies"], "mc4131")
        self.assertEqual(rows, {"number of property": 2, "value of property": 6,
                                "vic premiums life": 10, "vic premiums non-life": 14})

    def test_live_figures_raise_but_never_lower_the_desks(self):
        grids = _grids()
        holder = SimpleNamespace(sales_code="MC4131", name="Mary Murage", pf=4131,
                                 branch="Head Office")
        found = {"property_units": _fig(1), "property_value": _fig(8_200_000),
                 "vic_life": _fig(900_000), "vic_non_life": _fig(120_000),
                 "training_hours": _fig(26, "training return to Nov 2026"),
                 "leave_cleared": _fig(None)}
        with mock.patch("apps.staff_management.live_scorecard.live_actuals",
                        return_value=found):
            got = ib_live.live_blocks(grids, holder, datetime.date(2026, 12, 1), 10, 12)
        col = 6 + 12 - 1
        gs, ntl = grids["Group_Synergies"], grids["NPS_Trainings_Leave"]
        self.assertEqual(gs[2][col], 1)
        self.assertEqual(gs[6][col], 8_200_000)
        self.assertEqual(gs[10][col], 1944724)          # held: live 900k is lower
        self.assertEqual(gs[14][col], 120_000)          # the desk had none
        self.assertEqual(ntl[6][col], 26)
        self.assertIsNone(ntl[2][col])                  # NPS is not read live
        self.assertTrue(got[("Group_Synergies", "VIC Premiums Life")][3])
        self.assertNotIn(("NPS_Trainings_Leave", "Leave"), got)

    def test_labels_name_the_source(self):
        payload = {"perspectives": [{"lines": [
            {"kpi_code": "group_synergies", "kpi_name": "VIC Premiums target - 5 M VIC & Non Life 3 M.", "weight": 0.05},
            {"kpi_code": "group_synergies", "kpi_name": "non-life as per assigned Target", "weight": 0.05},
            {"kpi_code": "nps_trainings_leave", "kpi_name": "As per trainings defined in the curriculum", "weight": 0.025},
            {"kpi_code": "nps_trainings_leave", "kpi_name": "Global NPS score", "weight": 0.05, "as_at": "the desk's October figure"},
        ]}]}
        ib_live.label_blocks(payload, {
            ("Group_Synergies", "VIC Premiums Life"): (1944724, 900000.0, "VIC paid", True),
            ("Group_Synergies", "VIC Premiums Non-Life"): (120000, 120000.0, "VIC paid", False),
            ("NPS_Trainings_Leave", "Training"): (26, 26.0, "training return to Nov 2026", False),
        }, "October")
        lines = payload["perspectives"][0]["lines"]
        self.assertTrue(lines[0]["as_at"].startswith("the desk's October figure - the live"))
        self.assertEqual(lines[1]["as_at"], "live: VIC paid")
        self.assertEqual(lines[2]["as_at"], "live: training return to Nov 2026")
        self.assertEqual(lines[3]["as_at"], "the desk's October figure")
