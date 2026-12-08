"""Set hfdi_employee_data.active / staff_exit / exit_date from HR.

    python manage.py sync_hfdi_active            # shows what would change
    python manage.py sync_hfdi_active --apply    # writes it

The flag is only ever cleared by the exits sheet of an HR upload, so it drifts;
the properties ETL reports (weighted sales, group synergies) filter on it.
Who is employed follows apps.hfdi.roster: an exit date (the record's or HR's)
means exited unless a later HR listing still has the person; otherwise HR's
latest Employee Listing Report decides. A PF HR has never had is listed and
left as it is.
"""
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Set hfdi_employee_data.active from exit dates and HR's latest listing."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Write the changes.")

    def handle(self, *args, **o):
        from apps.hfdi.models import HfdiEmployeeData
        from apps.hfdi.roster import Roster

        roster = Roster()
        w = self.stdout.write
        w(f"HR listing used: {roster.listing_date or 'none loaded - HR roster exit flags'}")
        on, off, unknown = [], [], []
        for e in HfdiEmployeeData.objects.all().order_by("staff_name"):
            state, why, when = roster.status(e.staff_pf_number, e.exit_date)
            if state is None:
                unknown.append((e, why))
            elif state and (e.active != 1 or e.staff_exit != 0):
                on.append((e, why, when))
            elif not state and (e.active != 0 or e.staff_exit != 1
                                or (when and not e.exit_date)):
                off.append((e, why, when))
        line = lambda e, why: f"  {e.staff_pf_number:>6}  {e.sales_code or '-':10} {(e.staff_name or ''):32} {why}"
        w(f"{len(on)} to set ACTIVE:")
        for e, why, _ in on:
            w(line(e, why))
        w(f"{len(off)} to set EXITED:")
        for e, why, _ in off:
            w(line(e, why))
        w(f"{len(unknown)} HR has never had, left as they are:")
        for e, why in unknown:
            w(line(e, f"active={e.active}"))
        if not o["apply"]:
            w("Dry run - nothing written. Add --apply to write.")
            return
        for e, _why, _when in on:
            e.active, e.staff_exit = 1, 0
            e.save(update_fields=["active", "staff_exit", "updated_at"])
        for e, _why, when in off:
            e.active, e.staff_exit = 0, 1
            if when and not e.exit_date:
                e.exit_date = when
            e.save(update_fields=["active", "staff_exit", "exit_date", "updated_at"])
        w(f"Written: {len(on) + len(off)} rows.")
