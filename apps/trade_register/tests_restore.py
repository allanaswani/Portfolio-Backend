"""restore_trade_finance_rows: an entry whose TF row an upload removed gets it back."""

from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from rest_framework.test import APITestCase

from apps.staff_management.models import TradeFinanceData

from .mirror import mirror_trade_finance
from .models import TradeRegisterEntry
from .tests_mirror import _tf


class RestoreTradeFinanceRowsTests(APITestCase):
    def _orphan(self, **kw):
        """An entry mirrored from a TF row, then the row deleted as the year upload does."""
        tf = _tf(**kw)
        mirror_trade_finance()
        entry = TradeRegisterEntry.objects.get(tf=tf)
        TradeFinanceData.objects.filter(pk=tf.pk).delete()
        entry.refresh_from_db()
        self.assertIsNone(entry.tf_id)
        return entry

    def test_lists_only_without_apply(self):
        self._orphan(guarantee_ref="HFCB/GTE/260910/01", issue_date="2026-09-10", month="09", year="2026",
                     segment="ULTIMATE")
        out = StringIO()
        call_command("restore_trade_finance_rows", stdout=out)
        self.assertIn("HFCB/GTE/260910/01", out.getvalue())
        self.assertIn("Nothing written", out.getvalue())
        self.assertFalse(TradeFinanceData.objects.exists())

    def test_apply_recreates_the_row_as_recorded(self):
        entry = self._orphan(guarantee_ref="HFCB/GTE/260910/01", issue_date="2026-09-10", month="09",
                             year="2026", segment="ULTIMATE", commission_lcy=4321)
        call_command("restore_trade_finance_rows", "--apply", stdout=StringIO())
        entry.refresh_from_db()
        tf = TradeFinanceData.objects.get(pk=entry.tf_id)
        self.assertEqual((tf.guarantee_ref, tf.segment, tf.month, tf.year),
                         ("HFCB/GTE/260910/01", "ULTIMATE", "09", "2026"))
        self.assertEqual(Decimal(str(tf.commission_lcy)), Decimal("4321"))
        # Run again: nothing left to restore, no duplicate.
        call_command("restore_trade_finance_rows", "--apply", stdout=StringIO())
        self.assertEqual(TradeFinanceData.objects.filter(guarantee_ref="HFCB/GTE/260910/01").count(), 1)

    def test_existing_unheld_row_is_linked_not_duplicated(self):
        entry = self._orphan(guarantee_ref="HFCB/GTE/260911/01", issue_date="2026-09-11", month="09", year="2026")
        again = _tf(guarantee_ref="HFCB/GTE/260911/01", issue_date="2026-Sep-11", month="09", year="2026")
        call_command("restore_trade_finance_rows", "--apply", stdout=StringIO())
        entry.refresh_from_db()
        self.assertEqual(entry.tf_id, again.pk)
        self.assertEqual(TradeFinanceData.objects.count(), 1)
