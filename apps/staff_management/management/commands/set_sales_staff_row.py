"""Set the role or the active flag on one sales code's Sales Staff rows
(branch_employee_dmc_data).

    manage.py set_sales_staff_row CO4115 --role "MORTGAGE ARM"
    manage.py set_sales_staff_row DSR421 --active 0
    manage.py set_sales_staff_row CO4115 --role "MORTGAGE ARM" --apply

Asked 21 Dec 2026 for Claudine Odhiambo: CO4115 carried "MORTGAGE BUSINESS
ARM", which no report's Mortgage ARM tab selects (they select staff_role ==
"MORTGAGE ARM"), and her former DSR421 row was still active as SME DSR, Head
Office. The reports read only active = 1 rows, so --active 0 retires a row
without deleting it. Targets, start date and the DSR seller-code allocation
are not touched: iApply and policy sales under the old code still link to
the person by PF.

Each change stays in the table's history (simple_history). Without --apply it
prints what it would change and changes nothing.
"""

from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Set staff_role and/or active on one sales code's Sales Staff rows."

    def add_arguments(self, parser):
        parser.add_argument("code")
        parser.add_argument("--role", default=None,
                            help='The role as the reports write it, e.g. "MORTGAGE ARM".')
        parser.add_argument("--active", type=int, choices=(0, 1), default=None,
                            help="1 = on the reports, 0 = retired.")
        parser.add_argument("--apply", action="store_true",
                            help="Write it. Without this nothing is changed.")

    def handle(self, **o):
        from django.core.cache import cache
        from django.db import transaction

        from apps.staff_management.live_scorecard import card_role_for, resolve_person
        from apps.staff_management.models import BranchEmployeeDmcData

        w = self.stdout.write
        code = o["code"].strip().replace(" ", "").upper()
        role = " ".join(o["role"].split()) if o["role"] else None
        active = o["active"]
        if role is None and active is None:
            raise CommandError("Give --role, --active or both.")
        if role and not card_role_for(role):
            raise CommandError(f"No card is set up for the role {role!r}.")
        rows = list(BranchEmployeeDmcData.objects.filter(sales_code__iexact=code))
        if not rows:
            raise CommandError(f"{code} has no Sales Staff row.")

        w("")
        for r in rows:
            w(f"  id {r.id}  {r.staff_name}  PF {r.staff_pf_number}  branch {r.staff_branch}")
            w(f"    now:   role {r.staff_role!r}  active {r.active}  start {r.start_date}")
            w(f"    after: role {(role or r.staff_role)!r}  "
              f"active {r.active if active is None else active}  start {r.start_date}")
        if not o["apply"]:
            w("  dry run - nothing changed. Add --apply to write it.")
            w("")
            return

        with transaction.atomic():
            for r in rows:
                if role:
                    r.staff_role = role
                if active is not None:
                    r.active = active
                r.save()
        for key in ("workbook_roster_roles_v2", "workbook_roster_starts"):
            cache.delete(key)
        w(f"  updated {len(rows)} row(s).")
        person = resolve_person(code)
        w(f"  the card now resolves {code} to: "
          + (f"{person.roster}, role {person.role_code or '(none)'}, "
             f"branch {person.branch}" if person else "no roster"))
        w("")
