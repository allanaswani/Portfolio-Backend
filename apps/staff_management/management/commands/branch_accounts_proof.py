"""Recompute a Branch Accounts workbook from its own formulas and inputs, and
set every P&L Summary / Branch_PBT_Movement figure beside Finance's.

    python manage.py branch_accounts_proof /path/Branch_Accounts_October_2026.xlsx

Read-only. October 2026 (30 Nov 2026): 677 of 677 and 267 of 267.
"""
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Prove the Branch Accounts workbook recomputes to Finance's figures."

    def add_arguments(self, parser):
        parser.add_argument("path")

    def handle(self, *args, **opts):
        from apps.staff_management import branch_accounts as ba

        with open(opts["path"], "rb") as f:
            book = ba.read_workbook(f.read())
        for sheet, (same, total, diffs) in ba.proof(book).items():
            self.stdout.write(f"{sheet}: {same} of {total} formula cells equal Finance's")
            for cell, want, got in diffs[:20]:
                self.stdout.write(f"   {cell}: file {want}  computed {got}")
