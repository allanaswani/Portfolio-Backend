"""Remove every Sales Staff row (branch_employee_dmc_data) for one sales code.

    manage.py remove_sales_staff_rows MK4474
    manage.py remove_sales_staff_rows MK4474 --apply

Asked 15 Dec 2026 for Monica Kamau (MK4474), a BBM carried eight times on the
Sales Staff table. The Sales Staff page can edit and add rows but has no
delete, so this is how a row comes off. Only branch_employee_dmc_data is
touched; the Branch Managers table (branch_final_employee_dmc_data) is not.
Each deleted row stays in the table's history (simple_history).

Without --apply it lists the rows and changes nothing.
"""

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Remove one sales code's rows from the Sales Staff table."

    def add_arguments(self, parser):
        parser.add_argument("code")
        parser.add_argument("--apply", action="store_true",
                            help="Delete them. Without this nothing is changed.")

    def handle(self, **o):
        from django.core.cache import cache
        from django.db import transaction

        from apps.staff_management.models import BranchEmployeeDmcData

        w = self.stdout.write
        code = o["code"].strip().replace(" ", "").upper()
        rows = list(BranchEmployeeDmcData.objects.filter(sales_code__iexact=code))
        w("")
        w(f"  branch_employee_dmc_data rows for {code}: {len(rows)}")
        for r in rows:
            w(f"    id {r.id}  PF {r.staff_pf_number}  {r.staff_name}  role "
              f"{r.staff_role!r}  branch {r.staff_branch}  start {r.start_date}  "
              f"active {r.active}")
        if not rows:
            w("")
            return
        if not o["apply"]:
            w("  dry run - nothing deleted. Add --apply to delete these rows.")
            w("")
            return
        with transaction.atomic():
            for r in rows:
                r.delete()
        for key in ("workbook_roster_roles_v2", "workbook_roster_starts"):
            cache.delete(key)
        w(f"  deleted {len(rows)} row(s).")
        from apps.staff_management.live_scorecard import resolve_person

        person = resolve_person(code)
        w(f"  the card now resolves {code} to: "
          + (f"{person.roster}, role {person.role_code or '(none)'}, "
             f"branch {person.branch}" if person else "no roster"))
        w("")
