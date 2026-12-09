"""Link a Boma Yangu "assisted by" spelling to a member of staff.

    manage.py afh_link AKL3116 "Abed kibet lelgo"            (dry run)
    manage.py afh_link ENM1958 "Eric ngigi mukami" --apply

The card and the AFH Applications report credit an application on
lower(afh_seller_mapping.afh_name) = lower(assisted_by), and take a mapping
row as the person's when its staff_id is their sales code or PF.

* The person already has that spelling on a row: nothing to do.
* They have a row with no AFH name (blank or '0', the placeholder the mapping
  file carries): that row gets the spelling, everything else on it kept.
* Otherwise a new row on their PF, copying subsidiary / unit / org unit from
  their existing row, else from staff_employee_data and the roster's branch.

Then prints what the card counts for them. Nothing is written without --apply.
"""

import datetime

from django.core.management.base import BaseCommand, CommandError

PLACEHOLDERS = {"", "0", "nan", "none"}


class Command(BaseCommand):
    help = "Link a Boma Yangu 'assisted by' spelling to a member of staff."

    def add_arguments(self, parser):
        parser.add_argument("code", help="The person's sales code (ENM1958).")
        parser.add_argument("afh_name", help="Exactly as Boma Yangu spells the seller.")
        parser.add_argument("--org-unit", default="",
                            help="Org unit for a NEW row (default: their row's, else their branch).")
        parser.add_argument("--apply", action="store_true", help="Write it.")

    def handle(self, **o):
        from apps.hfdi.models import AFHSellerMapping
        from apps.staff_management import live_scorecard as ls
        from apps.staff_management.models import StaffEmployeeData
        from apps.staff_management.scorecard_archive import closed_period, month_end

        write = self.stdout.write
        code = o["code"].strip()
        afh = " ".join(o["afh_name"].split())
        if not afh:
            raise CommandError("Give the AFH name.")
        person = ls.resolve_person(code)
        if person is None:
            raise CommandError(f"{code!r} is on no roster.")
        pf = str(ls.pf_for(code, ls.roster_row(code)) or "").strip()
        if not pf:
            raise CommandError(f"No PF number found for {code}.")
        keys = {code.upper(), pf, f"{pf}.0"}
        rows = [r for r in AFHSellerMapping.objects.order_by("id")
                if str(r.staff_id or "").strip().upper() in keys]

        write(f"\n  {person.name} | {code} | PF {pf} | branch {person.branch}")
        for r in rows:
            write(f"    existing id {r.id}: staff_id {r.staff_id!r} afh_name {r.afh_name!r} "
                  f"name {r.name!r} subsidiary {r.staff_subsidiary!r} "
                  f"unit {r.staff_unit!r} org_unit {r.org_unit!r}")

        if any(str(r.afh_name or "").strip().lower() == afh.lower() for r in rows):
            write(self.style.SUCCESS(f"  {afh!r} is already linked. Nothing to do."))
        else:
            blank = next((r for r in rows
                          if str(r.afh_name or "").strip().lower() in PLACEHOLDERS), None)
            if blank is not None:
                write(f"  -> set afh_name of row id {blank.id} to {afh!r} (rest kept)")
                if o["apply"]:
                    blank.afh_name = afh
                    blank.save(update_fields=["afh_name"])
            else:
                like = rows[0] if rows else None
                staff = StaffEmployeeData.objects.filter(staff_pf_number=pf).first()
                branch = str(person.branch or "").strip()
                if branch.upper().endswith(" BRANCH"):
                    branch = branch[:-7]
                new = dict(
                    staff_id=pf, afh_name=afh, name=person.name.title() if person.name else "",
                    staff_subsidiary=(like.staff_subsidiary if like else "HFCB Limited"),
                    staff_unit=(like.staff_unit if like else
                                (getattr(staff, "staff_unit", "") or "")),
                    org_unit=(o["org_unit"] or (like.org_unit if like else branch.title())),
                )
                write(f"  -> new row: {new}")
                if o["apply"]:
                    AFHSellerMapping.objects.create(**new)

        if not o["apply"]:
            write(self.style.WARNING("  Dry run - nothing written. Add --apply."))
            return
        end = month_end(closed_period())
        today = datetime.date.today()
        for label, year, up_to in ((f"to {end:%d %b %Y}", end.year, end),
                                   ("to today", today.year, None)):
            units, value, _ = ls._afh_property_ytd(
                code, person.name, year, staff_pf=pf, up_to=up_to)
            write(self.style.SUCCESS(
                f"  card now counts {label}: {units} unit(s), {value:,.0f}"))
        write("")
