"""Move a person's Sales Staff row to another branch.

    manage.py set_staff_branch MG3929 --branch buruburu
    manage.py set_staff_branch MG3929 --branch buruburu --apply

Michael Gitonga (MG3929, PB ARM) is at Buruburu; his Sales Staff row still
said THIKA BRANCH, so his card read Thika (15 Dec 2026). The branch's own
spelling, branch code and zone are copied from the other Sales Staff rows at
that branch - the one combination they carry - and the command refuses when
they disagree or when no row names the branch. History is kept.

Without --apply it prints what it would change and changes nothing.
"""

from collections import Counter

from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Move a Sales Staff row to another branch."

    def add_arguments(self, parser):
        parser.add_argument("code")
        parser.add_argument("--branch", required=True,
                            help="Part of the branch name, e.g. buruburu.")
        parser.add_argument("--apply", action="store_true")

    def handle(self, **o):
        from django.core.cache import cache

        from apps.staff_management.models import BranchEmployeeDmcData

        w = self.stdout.write
        code = o["code"].strip().replace(" ", "").upper()
        rows = list(BranchEmployeeDmcData.objects.filter(sales_code__iexact=code))
        if not rows:
            raise CommandError(f"{code} has no Sales Staff row.")
        others = (BranchEmployeeDmcData.objects
                  .filter(staff_branch__icontains=o["branch"].strip())
                  .exclude(sales_code__iexact=code))
        combos = Counter((r.staff_branch, r.brn_code, r.staff_zone) for r in others)
        if not combos:
            raise CommandError(f"No Sales Staff row names a branch like {o['branch']!r}.")
        w("")
        w("  branch, code and zone on the other rows there:")
        for (b, c, z), n in combos.most_common():
            w(f"    {b}  brn_code {c}  {z}  ({n} rows)")
        if len({(b.strip().upper() if b else "", c) for b, c, _z in combos}) != 1:
            raise CommandError("Those rows disagree; nothing changed.")
        (branch, brn, zone), _n = combos.most_common(1)[0]
        for r in rows:
            w(f"  id {r.id}  {r.staff_name}: {r.staff_branch} ({r.brn_code}, {r.staff_zone})"
              f" -> {branch} ({brn}, {zone})")
        if not o["apply"]:
            w("  dry run - nothing changed. Add --apply to move it.")
            w("")
            return
        for r in rows:
            r.staff_branch, r.brn_code, r.staff_zone = branch, brn, zone
            r.save()
        for key in ("workbook_roster_roles_v2", "workbook_roster_starts"):
            cache.delete(key)
        w(f"  moved {len(rows)} row(s).")
        w("")
