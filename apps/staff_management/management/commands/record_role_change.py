"""Record that somebody holds a new role under a new code, from a date.

    manage.py record_role_change MG3929 --role "PB ARM" --from 2026-09-01 --former DSR353
    manage.py record_role_change MG3929 --role "PB ARM" --from 2026-09-01 --former DSR353 --apply

For a move the rosters have not caught up with: Michael Gitonga, PB DSR as
DSR353 on the branch DMC roster, PB ARM as MG3929 from September 2026 (15 Dec
2026), and MG3929 was on no roster, so there was no card. This writes one
``employee_role_history`` row for the new code - the roster the card already
reads for people the DMC tables do not carry - with the name, branch, zone
and team leader copied from the former code's DMC row. The card then scores
the role from that start date (targets prorated from it).

Without --apply it prints what it would write and changes nothing.
"""

import datetime

from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Record a new role under a new code (employee_role_history)."

    def add_arguments(self, parser):
        parser.add_argument("code", help="The new sales code.")
        parser.add_argument("--role", required=True,
                            help='The role as the roster writes it, e.g. "PB ARM".')
        parser.add_argument("--from", dest="start", required=True,
                            help="First day of the new role, YYYY-MM-DD.")
        parser.add_argument("--former", default="",
                            help="The code the person held before; their DMC row "
                                 "gives name, branch, zone and team leader.")
        parser.add_argument("--apply", action="store_true",
                            help="Write it. Without this nothing is changed.")

    def handle(self, **o):
        from apps.staff_management.live_scorecard import (
            card_role_for, resolve_person, roster_row)
        from apps.staff_management.models import EmployeeRoleHistory

        w = self.stdout.write
        code = o["code"].strip().replace(" ", "").upper()
        try:
            start = datetime.date.fromisoformat(o["start"])
        except ValueError:
            raise CommandError("--from must be YYYY-MM-DD")
        role = card_role_for(o["role"])
        if not role:
            raise CommandError(f"No card is set up for the role {o['role']!r}.")
        if roster_row(code) is not None:
            raise CommandError(f"{code} is already on the branch DMC roster; "
                               f"that row decides the role.")

        name = branch = zone = leader = ""
        former = o["former"].strip().replace(" ", "").upper()
        if former:
            row = roster_row(former)
            if row is None:
                raise CommandError(f"{former} is not on the branch DMC roster.")
            name = (row.staff_name or "").strip()
            branch = (row.staff_branch or row.staff_unit or "").strip()
            zone = (row.staff_zone or "").strip()
            leader = (getattr(row, "team_leader_name", "") or row.team_leader or "").strip()
        notes = " | ".join([name, branch, zone, leader])

        w("")
        w(f"  {code}  role {role} ({o['role']})  from {start}")
        w(f"  name {name or '-'}  branch {branch or '-'}  zone {zone or '-'}  "
          f"team leader {leader or '-'}" + (f"  (from {former})" if former else ""))
        existing = list(EmployeeRoleHistory.objects.filter(sales_code__iexact=code))
        for e in existing:
            w(f"  already recorded: {e.role_code} {e.start_date} -> {e.end_date}")
        if not o["apply"]:
            w("  dry run - nothing written. Add --apply to write it.")
            w("")
            return

        obj, created = EmployeeRoleHistory.objects.update_or_create(
            sales_code=code, role_code=role, start_date=start,
            defaults={"notes": notes, "role_status": "permanent"})
        w(f"  {'written' if created else 'updated'}: employee_role_history id {obj.id}")
        person = resolve_person(code)
        w(f"  the card now resolves {code} to: "
          + (f"{person.roster}, role {person.role_code}, branch {person.branch}, "
             f"started {person.started}" if person else "no roster"))
        w("")
