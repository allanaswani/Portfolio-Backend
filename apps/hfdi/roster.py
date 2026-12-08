"""Who on hfdi_employee_data is still employed, from HR - not the table's
own "active" flag.

The flag drifts: the HR upload only ever clears it from an "exits" sheet, and
HR's Employee Listing Report (current staff) has none, so people who left stay
"active", and a record can carry an exit date yet read active.

* An exit date - on the record (hfdi_employee_data.exit_date) or on HR's
  roster (employee_table.staff_exit_date) - on or before today means exited,
  unless HR's latest Employee Listing Report, dated after that exit, still
  lists the person (rehired).
* Otherwise HR's latest Employee Listing Report (hr_employee_listing, newest
  as_of) decides: listed - employed; not listed - exited.
* No listing loaded: employee_table's exit flag (0 employed, 1 exited).
* HR has never had the PF: unknown (None).
"""
from __future__ import annotations

import datetime


def _day(value):
    return value.date() if isinstance(value, datetime.datetime) else value


class Roster:
    def __init__(self):
        from django.db import connection

        self.today = datetime.date.today()
        self.hr = {}            # PF -> (exited on any row, latest exit date)
        with connection.cursor() as cur:
            cur.execute("SELECT FLOOR(staff_id::numeric)::bigint, exit, staff_exit_date "
                        "FROM employee_table WHERE staff_id IS NOT NULL")
            for pf, gone, when in cur.fetchall():
                when = _day(when)
                was_gone, was_when = self.hr.get(pf, (False, None))
                self.hr[pf] = (was_gone or gone == 1,
                               max(d for d in (when, was_when) if d) if (when or was_when) else None)
        self.listing_date, self.listed = None, set()
        try:
            from apps.staff_management.models import HrEmployeeListing

            latest = HrEmployeeListing.objects.order_by("-as_of").values_list(
                "as_of", flat=True).first()
            if latest:
                self.listing_date = latest
                self.listed = set(HrEmployeeListing.objects.filter(as_of=latest)
                                  .values_list("pf_number", flat=True))
        except Exception:  # noqa: BLE001 - no listing table here
            pass

    def status(self, pf, exit_date=None):
        """→ (True employed / False exited / None unknown, why, exit date)."""
        listed = self.listing_date is not None and pf in self.listed
        gone, hr_date = self.hr.get(pf, (False, None))
        for when, whose in ((_day(exit_date), "exit date"), (hr_date, "HR exit date")):
            if when and when <= self.today and not (listed and self.listing_date > when):
                return False, f"{whose} {when:%d %b %Y}", when
        if self.listing_date is not None:
            if listed:
                return True, f"on HR's listing of {self.listing_date:%d %b %Y}", None
            if pf in self.hr:
                return False, f"not on HR's listing of {self.listing_date:%d %b %Y}", None
            return None, "HR has never had this PF", None
        if pf in self.hr:
            return (False, "exited on HR's roster", None) if gone \
                else (True, "on HR's roster, no exit", None)
        return None, "HR has never had this PF", None
