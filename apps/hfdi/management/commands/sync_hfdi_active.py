"""Set hfdi_employee_data.active from HR's roster (employee_table, by PF).

    python manage.py sync_hfdi_active            # shows what would change
    python manage.py sync_hfdi_active --apply    # writes it

The flag is only ever cleared by the exits sheet of an HR upload, so it drifts;
the properties ETL reports (weighted sales, group synergies) filter on it.
active = 1 where HR has the PF with exit = 0, 0 where HR has it exited. A PF HR
does not carry is listed and left as it is.
"""
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Set hfdi_employee_data.active from HR's employee_table, by PF."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Write the changes.")

    def handle(self, *args, **o):
        from apps.hfdi.models import HfdiEmployeeData
        from apps.hfdi.serializers import hr_roster

        roster = hr_roster()
        on, off, unknown = [], [], []
        for e in HfdiEmployeeData.objects.all().order_by("staff_name"):
            gone = roster.get(e.staff_pf_number)
            if gone is None:
                unknown.append(e)
                continue
            want = 1 if int(gone) == 0 else 0
            if e.active != want:
                (on if want else off).append(e)
        w = self.stdout.write
        w(f"{len(on)} to set ACTIVE (HR: employed):")
        for e in on:
            w(f"  {e.staff_pf_number:>6}  {e.sales_code or '-':10} {e.staff_name}")
        w(f"{len(off)} to set INACTIVE (HR: exited):")
        for e in off:
            w(f"  {e.staff_pf_number:>6}  {e.sales_code or '-':10} {e.staff_name}")
        w(f"{len(unknown)} not on HR's roster by PF, left as they are:")
        for e in unknown:
            w(f"  {e.staff_pf_number:>6}  {e.sales_code or '-':10} {e.staff_name} (active={e.active})")
        if not o["apply"]:
            w("Dry run - nothing written. Add --apply to write.")
            return
        for e in on + off:
            e.active = 1 if e in on else 0
            e.save(update_fields=["active", "updated_at"])
        w(f"Written: {len(on) + len(off)} rows.")
