"""Load a SAP trial balance by cost centre for a reporting date.

    python manage.py load_sap_tb /path/to/RawTB.xlsx --date 2026-10-31          # check only
    python manage.py load_sap_tb /path/to/RawTB.xlsx --date 2026-10-31 --apply  # store
    python manage.py load_sap_tb /path/to/RawTB.xlsx --date 2026-10-31 --apply --replace

The file is the SAP export (or the Branch Accounts workbook - its Raw TB tab
is read). See apps/staff_management/sap_tb.py.
"""
import os

from django.core.management.base import BaseCommand, CommandError

from apps.staff_management import sap_tb


class Command(BaseCommand):
    help = "Check (and with --apply store) a SAP trial balance by cost centre."

    def add_arguments(self, parser):
        parser.add_argument("path")
        parser.add_argument("--date", required=True, help="reporting date YYYY-MM-DD")
        parser.add_argument("--apply", action="store_true")
        parser.add_argument("--replace", action="store_true")

    def handle(self, *args, **opts):
        try:
            date = sap_tb.parse_date(opts["date"])
            with open(opts["path"], "rb") as fh:
                data = fh.read()
            name = os.path.basename(opts["path"])
            found = sap_tb.read(data, name)
            self.stdout.write(sap_tb.summary(found, date))
            if not opts["apply"]:
                self.stdout.write("Nothing stored (add --apply).")
                return
            load = sap_tb.save(found, date, name, "manage.py", replace=opts["replace"])
        except (OSError, sap_tb.TrialBalanceError) as exc:
            raise CommandError(str(exc))
        self.stdout.write(self.style.SUCCESS(f"Stored: {load}."))
