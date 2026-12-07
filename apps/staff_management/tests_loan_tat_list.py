"""loan_tat_list prints the applications behind a card's TAT (Loan): the same
rows and the same average as live_scorecard._tat_ytd, worst first."""
import datetime
import io
import os
import tempfile

from django.core.management import CommandError, call_command
from django.db import connection
from django.test import TestCase, override_settings
from django.utils import timezone

from .live_scorecard import _tat_ytd
from .models import IapplyLoanApproval


@override_settings(DATABASE_ROUTERS=[])
class LoanTatListTests(TestCase):
    def setUp(self):
        with connection.schema_editor() as editor:
            editor.create_model(IapplyLoanApproval)
        self.addCleanup(self._drop)
        when = timezone.make_aware(datetime.datetime(2026, 11, 3, 9))
        for app, branch, code, days in (("A1", 500, "DSR1", 2), ("A2", 500, "DSR1", 140),
                                        ("A3", 500, "DSR2", 23), ("A4", 510, "DSR3", 9)):
            IapplyLoanApproval.objects.create(application_id=app, branch=branch,
                                              seller_code=code, creation_date=when,
                                              total_bank_tat=days, name=f"C {app}")
        IapplyLoanApproval.objects.create(application_id="OLD", branch=500,
                                          creation_date=when.replace(year=2025),
                                          total_bank_tat=999)

    def _drop(self):
        with connection.schema_editor() as editor:
            editor.delete_model(IapplyLoanApproval)

    def run_cmd(self, *args):
        out = io.StringIO()
        path = os.path.join(tempfile.mkdtemp(), "x.xlsx")
        call_command("loan_tat_list", *args, "--year", "2026", "--out", path, stdout=out)
        return out.getvalue(), path

    def test_branch_matches_the_card_and_lists_worst_first(self):
        text, path = self.run_cmd("--branch", "500")
        card = _tat_ytd("", 2026, branch_code=500)[0]
        self.assertAlmostEqual(card, (2 + 140 + 23) / 3)
        self.assertIn(f"average bank TAT {card:.1f} days", text)
        self.assertLess(text.index("A2 "), text.index("A3 "))   # 140 before 23
        self.assertNotIn("OLD", text)                            # other year
        self.assertNotIn("A4", text)                             # other branch
        from openpyxl import load_workbook
        ws = load_workbook(path).active
        self.assertEqual([ws.cell(r, 1).value for r in (3, 4, 5)], ["A2", "A3", "A1"])

    def test_seller_code(self):
        text, _ = self.run_cmd("--code", "dsr1")
        self.assertIn("2 rows, average bank TAT 71.0 days", text)

    def test_email_sends_the_file(self):
        from django.core import mail
        text, _ = self.run_cmd("--code", "dsr1", "--email", "a@example.com", "--email", "b@example.com")
        self.assertIn("Mailed to a@example.com, b@example.com", text)
        self.assertEqual(len(mail.outbox), 1)
        sent = mail.outbox[0]
        self.assertEqual(sent.to, ["a@example.com", "b@example.com"])
        self.assertEqual(sent.attachments[0][0], "x.xlsx")
        self.assertIn("71.0 days", sent.body)

    def test_no_rows_says_to_use_the_branch(self):
        with self.assertRaisesMessage(CommandError, "--branch"):
            self.run_cmd("--code", "NOBODY")
