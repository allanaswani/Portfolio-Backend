"""Move a person's Sales Staff row to their new code and role, from a date.

    manage.py record_role_change MG3929 --role "PB ARM" --from 2026-09-01 --former DSR353
    manage.py record_role_change MG3929 --role "PB ARM" --from 2026-09-01 --former DSR353 --apply

For a move the roster has not caught up with: Michael Gitonga, PB DSR as
DSR353 on the branch DMC roster (Sales Staff), PB ARM as MG3929 from
September 2026 (15 Dec 2026). The card reads a person's targets off their own
Sales Staff row and prorates from its start_date - the way Jackson Nyawa
(JN3696, PB ARM from September) is scored - so the row itself is moved:
sales_code, staff_role and start_date. Its targets are left as they are and
printed, so what the card will score against is seen before --apply.

The row's earlier state stays in the table's history (simple_history). The
DSR seller-code allocation is not touched, so iApply sales filed under the
old code still link to the person by PF.

Without --apply it prints what it would change and changes nothing.
"""

import datetime

from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Move a Sales Staff row to a new code, role and start date."

    def add_arguments(self, parser):
        parser.add_argument("code", help="The new sales code.")
        parser.add_argument("--role", required=True,
                            help='The role as the roster writes it, e.g. "PB ARM".')
        parser.add_argument("--from", dest="start", required=True,
                            help="First day of the new role, YYYY-MM-DD.")
        parser.add_argument("--former", required=True,
                            help="The code the Sales Staff row carries now.")
        parser.add_argument("--apply", action="store_true",
                            help="Write it. Without this nothing is changed.")

    def handle(self, **o):
        from django.core.cache import cache
        from django.db import transaction

        from apps.staff_management.live_scorecard import card_role_for, resolve_person
        from apps.staff_management.models import (
            BranchEmployeeDmcData, EmployeeRoleHistory)

        w = self.stdout.write
        code = o["code"].strip().replace(" ", "").upper()
        former = o["former"].strip().replace(" ", "").upper()
        title = " ".join(o["role"].split())
        try:
            start = datetime.date.fromisoformat(o["start"])
        except ValueError:
            raise CommandError("--from must be YYYY-MM-DD")
        if not card_role_for(title):
            raise CommandError(f"No card is set up for the role {title!r}.")
        if BranchEmployeeDmcData.objects.filter(sales_code__iexact=code).exists():
            raise CommandError(f"{code} already has a Sales Staff row.")
        rows = list(BranchEmployeeDmcData.objects.filter(sales_code__iexact=former))
        if not rows:
            raise CommandError(f"{former} has no Sales Staff row.")

        w("")
        for r in rows:
            w(f"  id {r.id}  {r.staff_name}  PF {r.staff_pf_number}  branch {r.staff_branch}")
            w(f"    now:   {r.sales_code}  {r.staff_role!r}  start {r.start_date}  active {r.active}")
            w(f"    after: {code}  {title!r}  start {start}")
            targets = [(f.name, getattr(r, f.name)) for f in r._meta.fields
                       if f.name.startswith("target_") and getattr(r, f.name) not in (None, 0)]
            w("    targets on the row (the card scores against these):")
            for name, value in targets:
                w(f"      {name:34} {value:,}" if isinstance(value, (int, float))
                  else f"      {name:34} {value}")
            if not targets:
                w("      none")
        if not o["apply"]:
            w("  dry run - nothing changed. Add --apply to move the row.")
            w("")
            return

        with transaction.atomic():
            for r in rows:
                r.sales_code, r.staff_role, r.start_date = code, title, start
                r.save()
            # A role-history row an earlier version of this command wrote for
            # the code is superseded by the roster row.
            gone = EmployeeRoleHistory.objects.filter(sales_code__iexact=code).delete()[0]
        for key in ("workbook_roster_roles_v2", "workbook_roster_starts"):
            cache.delete(key)
        w(f"  moved {len(rows)} row(s)" + (f"; removed {gone} role-history row(s)" if gone else ""))
        person = resolve_person(code)
        w(f"  the card now resolves {code} to: "
          + (f"{person.roster}, role {person.role_code}, branch {person.branch}, "
             f"started {person.started}" if person else "no roster"))
        w("")
