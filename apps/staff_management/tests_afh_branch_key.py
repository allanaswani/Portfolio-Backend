"""A branch manager's AFH units: the card's branch name and the mapping's
org_unit must reach the same key however each spells the branch."""
from django.test import SimpleTestCase

from .live_scorecard import _afh_branch_key


class AfhBranchKeyTests(SimpleTestCase):
    def test_harambee_spellings_are_one_branch(self):
        """Anthony Ombati (AMO1009), Dec 2026: the BM workbook says 'Harambee',
        the AFH report's branch is 'Harambee Ave', and mapping rows say
        'Harambee Avenue Branch'. The card counted 0 against the report's 4."""
        keys = {_afh_branch_key(t) for t in
                ("Harambee", "Harambee Ave", "Harambee Avenue Branch",
                 "HARAMBEE AVE BRANCH", "Gill House")}
        self.assertEqual(keys, {"HARAMBEEAVE"})

    def test_river_road_still_folds(self):
        self.assertEqual(_afh_branch_key("River Road"), _afh_branch_key("Riverroad"))
        self.assertEqual(_afh_branch_key("RIVERROAD BRANCH"), "RIVERROAD")

    def test_thika_and_trm_stay_apart(self):
        self.assertNotEqual(_afh_branch_key("Thika"), _afh_branch_key("Thika Road Mall-Trm"))
        self.assertEqual(_afh_branch_key("TRM"), _afh_branch_key("Thika Road Mall-Trm"))
