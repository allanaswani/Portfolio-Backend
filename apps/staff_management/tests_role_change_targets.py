"""A role changer is scored against the NEW role's targets, never the plan
their row carried for the role they left (Michael Gitonga, MG3929: PB DSR as
DSR353 -> PB ARM from September 2026, 31 Dec 2026)."""

import datetime

from django.core.management import call_command
from django.test import TestCase

from .live_scorecard import role_roster_targets, targets_set_for_former_role
from .models import BranchEmployeeDmcData


def staff(code, role, **targets):
    return BranchEmployeeDmcData.objects.create(
        sales_code=code, staff_role=role, staff_name=code, staff_pf_number=1,
        staff_branch="BURUBURU BRANCH", active=1,
        start_date=datetime.date(2026, 1, 1), **targets)


class FormerRoleTargetsTests(TestCase):

    def setUp(self):
        for code in ("AR1", "AR2", "AR3"):
            staff(code, "PB ARM", target_loan_disbursement=60_000_000,
                  target_deposits_value=40_000_000 + (int(code[-1]) * 1000))

    def test_a_row_moved_to_a_new_role_keeps_the_former_roles_plan(self):
        row = staff("DSR9", "PB DSR", target_loan_disbursement=3_500_000)
        row.sales_code, row.staff_role = "NEW9", "PB ARM"
        row.start_date = datetime.date(2026, 9, 1)
        row.save()
        former = targets_set_for_former_role("NEW9")
        self.assertEqual(former[0], "PB DSR")

    def test_targets_loaded_after_the_change_are_the_new_roles(self):
        row = staff("DSR9", "PB DSR", target_loan_disbursement=3_500_000)
        row.sales_code, row.staff_role = "NEW9", "PB ARM"
        row.save()
        row.target_loan_disbursement = 55_000_000
        row.save()
        self.assertIsNone(targets_set_for_former_role("NEW9"))

    def test_a_respelt_role_is_not_a_change(self):
        row = staff("CO1", "MORTGAGE BUSINESS ARM", target_loan_disbursement=1)
        row.staff_role = "MORTGAGE ARM"
        row.save()
        self.assertIsNone(targets_set_for_former_role("CO1"))

    def test_the_roles_figure_is_the_one_its_holders_share(self):
        got = role_roster_targets("pb  arm", ["target_loan_disbursement",
                                              "target_deposits_value"])
        self.assertEqual(got["target_loan_disbursement"], (60_000_000, 3, 3))
        # Set person by person: no role figure.
        self.assertNotIn("target_deposits_value", got)

    def test_the_card_reads_the_roles_figure_not_the_dsr_plan(self):
        from .live_scorecard import _engine_card

        row = staff("DSR9", "PB DSR", target_loan_disbursement=3_500_000)
        row.sales_code, row.staff_role = "NEW9", "PB ARM"
        row.start_date = datetime.date(2026, 9, 1)
        row.save()
        card = _engine_card("NEW9", as_at=datetime.date(2026, 12, 31),
                            warehouse_only=True)
        lines = [ln for p in card.get("perspectives", []) for ln in p["lines"]
                 if ln.get("target_field") == "target_loan_disbursement"]
        self.assertTrue(lines, card.get("detail"))
        for ln in lines:
            self.assertEqual(ln.get("annual_target"), 60_000_000)
            self.assertIn("your PB DSR target", ln["target_source"])


class FormerCodeSalesFromTheRoleStartTests(TestCase):

    def test_a_former_codes_premiums_count_from_the_role_start_only(self):
        from unittest import mock

        from django.core.cache import cache

        from . import bb_live_feeds
        from .live_scorecard import live_actuals
        from .models import DSRSalesCode

        cache.clear()
        row = staff("NEW9", "PB ARM")
        row.staff_pf_number, row.start_date = 9353, datetime.date(2026, 9, 1)
        row.save()
        DSRSalesCode.objects.create(pf_number="9353", sales_code="DSR9",
                                    salesperson="NEW9")

        def sellers(year, month, _t, as_at=None):
            # DSR9 sold 300,000 Jan-Aug and 50,000 from September.
            dsr = 300_000.0 if month <= 8 else 350_000.0
            return {"DSR9": {"vic_life": dsr, "vic_non_life": 0.0, "non_vic": 0.0,
                             "all": dsr, "vic_life_n": 1, "vic_non_life_n": 0},
                    "NEW9": {"vic_life": 6_000.0, "vic_non_life": 0.0, "non_vic": 0.0,
                             "all": 6_000.0, "vic_life_n": 1, "vic_non_life_n": 0}}

        with mock.patch.object(bb_live_feeds, "banca_by_seller", side_effect=sellers):
            got = live_actuals("NEW9", wanted={"vic_life"},
                               as_at=datetime.date(2026, 12, 31))
        self.assertEqual(got["vic_life"]["value"], 56_000.0)


class RecordRoleChangeTests(TestCase):

    def test_the_former_row_stays_and_the_new_row_has_the_roles_targets(self):
        for code in ("AR1", "AR2"):
            staff(code, "PB ARM", target_loan_disbursement=60_000_000)
        staff("DSR9", "PB DSR", target_loan_disbursement=3_500_000)
        call_command("record_role_change", "NEW9", "--role", "PB ARM",
                     "--from", "2026-09-01", "--former", "DSR9", "--apply")
        old = BranchEmployeeDmcData.objects.get(sales_code="DSR9")
        self.assertEqual((old.staff_role, old.active), ("PB DSR", 1))
        new = BranchEmployeeDmcData.objects.get(sales_code="NEW9")
        self.assertEqual(new.target_loan_disbursement, 60_000_000)
        self.assertEqual(new.start_date, datetime.date(2026, 9, 1))

    def test_a_moved_former_row_is_put_back_from_history(self):
        row = staff("DSR9", "PB DSR", target_loan_disbursement=3_500_000)
        row.sales_code, row.staff_role = "NEW9", "PB ARM"
        row.save()
        call_command("record_role_change", "NEW9", "--role", "PB ARM",
                     "--from", "2026-09-01", "--former", "DSR9", "--apply")
        back = BranchEmployeeDmcData.objects.get(sales_code="DSR9")
        self.assertEqual((back.staff_role, back.active, back.target_loan_disbursement),
                         ("PB DSR", 1, 3_500_000))
        self.assertTrue(BranchEmployeeDmcData.objects.filter(sales_code="NEW9").exists())
