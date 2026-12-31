"""Give a person a Sales Staff row for their new code and role, from a date,
and keep the row of the code they leave.

    manage.py record_role_change MG3929 --role "PB ARM" --from 2026-09-01 --former DSR353
    manage.py record_role_change MG3929 --role "PB ARM" --from 2026-09-01 --former DSR353 --apply

The former code's row stays ACTIVE and as it was: the reports read only
active = 1 rows, and they carry that code's sales (21 Dec 2026). The new row
copies the person's details from it, takes the new role and start date, and
carries the targets the branch DMC roster sets for that role's other holders
where they share one figure; a line the desk sets per person is left empty
for the desk. It never carries the former role's plan.

The first version of this command MOVED the former row (MG3929, 15 Dec 2026:
DSR353's row became MG3929's). Run on such a code, it puts the former row
back, from the moved row's own history, exactly as it stood before the move.

Without --apply it prints what it would change and changes nothing.
"""

import datetime

from django.core.management.base import BaseCommand, CommandError

#: Who the person is - copied onto the new row. Everything else is the role's.
IDENTITY = ("staff_pf_number", "staff_name", "staff_unit", "brn_code", "staff_branch",
            "staff_zone", "staff_email", "team_leader", "team_leader_name",
            "employment_date", "exit_date", "staff_exit")


class Command(BaseCommand):
    help = "New Sales Staff row for a new code and role; the former row is kept."

    def add_arguments(self, parser):
        parser.add_argument("code", help="The new sales code.")
        parser.add_argument("--role", required=True,
                            help='The role as the roster writes it, e.g. "PB ARM".')
        parser.add_argument("--from", dest="start", required=True,
                            help="First day of the new role, YYYY-MM-DD.")
        parser.add_argument("--former", required=True,
                            help="The code the person held before.")
        parser.add_argument("--apply", action="store_true",
                            help="Write it. Without this nothing is changed.")

    def handle(self, **o):
        from django.core.cache import cache
        from django.db import transaction

        from apps.staff_management.live_scorecard import (
            card_role_for, resolve_person, role_roster_targets)
        from apps.staff_management.models import BranchEmployeeDmcData, EmployeeRoleHistory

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
        fields = [f.name for f in BranchEmployeeDmcData._meta.fields if f.name != "id"]
        targets = [f for f in fields if f.startswith("target_")]
        mine = list(BranchEmployeeDmcData.objects.filter(sales_code__iexact=code))
        theirs = list(BranchEmployeeDmcData.objects.filter(sales_code__iexact=former))
        w("")

        if mine and not theirs:
            # The first version moved the former row. Put it back as it was.
            restore = []
            for r in mine:
                was = (r.history.filter(sales_code__iexact=former)
                       .order_by("-history_date", "-history_id").first())
                if was is not None:
                    restore.append(was)
            if not restore:
                raise CommandError(f"{code} already has a Sales Staff row and its "
                                   f"history shows no {former} row to put back.")
            for was in restore:
                w(f"  put back {former}: {was.staff_name}  {was.staff_role!r}  start "
                  f"{was.start_date}  active {was.active}  (as at {was.history_date:%d %b %Y})")
            if not o["apply"]:
                w("  dry run - nothing changed. Add --apply to put it back.\n")
                return
            with transaction.atomic():
                for was in restore:
                    BranchEmployeeDmcData.objects.create(
                        **{f: getattr(was, f) for f in fields})
            w(f"  {former}'s row is back, active as it was. {code}'s row is unchanged; "
              f"its card no longer reads the {former} targets on it.\n")
            return

        if mine:
            raise CommandError(f"{code} already has a Sales Staff row.")
        if not theirs:
            raise CommandError(f"{former} has no Sales Staff row.")
        src = sorted(theirs, key=lambda r: r.id or 0)[-1]
        shared = role_roster_targets(title, targets, exclude_code=code)
        w(f"  keep {former}: {src.staff_name}  {src.staff_role!r}  active {src.active} (unchanged)")
        w(f"  new  {code}: {title!r}  start {start}  branch {src.staff_branch}")
        w(f"    targets the roster sets for every {title}:")
        for f, (v, n, m) in sorted(shared.items()):
            w(f"      {f:34} {v:,}   ({n} of {m} {title}s)")
        if not shared:
            w("      none shared - the desk sets this role's targets per person")
        if not o["apply"]:
            w("  dry run - nothing changed. Add --apply to write it.\n")
            return
        with transaction.atomic():
            values = {f: getattr(src, f) for f in IDENTITY}
            values.update({f: shared[f][0] if f in shared else None for f in targets})
            BranchEmployeeDmcData.objects.create(
                sales_code=code, staff_role=title, start_date=start, active=1, **values)
            EmployeeRoleHistory.objects.filter(sales_code__iexact=code).delete()
        for key in ("workbook_roster_roles_v2", "workbook_roster_starts"):
            cache.delete(key)
        person = resolve_person(code)
        w(f"  the card now resolves {code} to: "
          + (f"{person.roster}, role {person.role_code}, branch {person.branch}, "
             f"started {person.started}" if person else "no roster"))
        w("")
