"""Every Boma Yangu "assisted by" spelling this year that credits nobody.

    manage.py afh_unmapped            (list; nothing written)
    manage.py afh_unmapped --apply    (link the ones with exactly ONE match)

For each spelling with counted applications (the AFH Applications report's
rules: one row per applicant, this year, not cancelled/declined) and no
afh_seller_mapping row: the applications, and the staff whose name has the
same words (a mapping row's name, staff_employee_data, or HFCB-Properties'
hfdi_employee_data - its staff_name, or its afh_name exactly). Only a spelling
that matches exactly one person (one PF) is linked by --apply, the way
afh_link does it: their placeholder row (afh_name blank or '0') gets the
spelling, else a new row on their PF. Two or no matches are listed for a
person to decide.
"""

import datetime

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "List (and with --apply link) AFH spellings that credit nobody."

    def add_arguments(self, parser):
        parser.add_argument("--year", type=int, default=datetime.date.today().year)
        parser.add_argument("--apply", action="store_true")

    def handle(self, **o):
        from apps.hfdi.models import AFHSellerMapping
        from apps.staff_management import afh_links
        from apps.staff_management import live_scorecard as ls
        from apps.staff_management.models import StaffEmployeeData

        write = self.stdout.write
        year = o["year"]
        # Compared exactly as the card and the report compare them:
        # lower(afh_name) = lower(assisted_by), spaces and all. The spelling
        # linked is the application's own, so a double space still matches.
        mapped = {str(a or "").lower()
                  for a in AFHSellerMapping.objects.values_list("afh_name", flat=True)}
        apps = {}
        for by, price, when in ls._afh_counted_applications(year, with_dates=True):
            if not by.strip() or by in mapped:
                continue
            apps.setdefault(by, []).append((when, price))

        people = []   # (pf, name, sales_code, source)
        for staff_id, name in AFHSellerMapping.objects.values_list("staff_id", "name"):
            sid = str(staff_id or "").strip()
            if sid.endswith(".0"):
                sid = sid[:-2]
            if sid and name:
                people.append((sid, name, "", "seller mapping"))
        for pf, name, code in StaffEmployeeData.objects.values_list(
                "staff_pf_number", "staff_name", "sales_code"):
            if pf and name:
                people.append((str(pf), name, code or "", "staff_employee_data"))
        # HFCB-Properties staff are not on staff_employee_data (9 Dec 2026:
        # 69 spellings found nobody). Their own table also records a Boma
        # Yangu name (afh_name), which nothing reads for the credit.
        from apps.hfdi.models import HfdiEmployeeData

        recorded, units = {}, {}
        for pf, name, code, afh, unit in HfdiEmployeeData.objects.values_list(
                "staff_pf_number", "staff_name", "sales_code", "afh_name", "staff_unit"):
            if not pf:
                continue
            units[str(pf)] = unit or ""
            if name:
                people.append((str(pf), name, code or "", "HFCB-Properties staff"))
            if afh and str(afh).strip():
                recorded.setdefault(str(afh).strip().lower(), []).append(
                    (str(pf), name or afh, code or "", "HFCB-Properties afh_name"))

        linked = review = 0
        write(f"\n  {len(apps)} spelling(s) with {year} applications and no mapping row\n")
        for spelling in sorted(apps, key=lambda s: -len(apps[s])):
            rows = apps[spelling]
            value = sum(p for _, p in rows)
            write(f"  {spelling!r}: {len(rows)} application(s), {value:,.0f}, "
                  f"{min(w for w, _ in rows):%d %b} to {max(w for w, _ in rows):%d %b}")
            hits = (recorded.get(spelling.strip(), [])
                    + [p for p in people if ls.names_agree(p[1], spelling)])
            pfs = sorted({h[0] for h in hits})
            for h in hits:
                write(f"      match: PF {h[0]}  {h[1]!r}  {h[2]}  ({h[3]})")
            if len(pfs) != 1:
                review += 1
                write(self.style.WARNING(
                    "      -> " + ("no staff with these words (the AFH report puts them "
                                   "under 'Others'): link by hand only if they are staff"
                                   if not pfs else f"{len(pfs)} people match: decide which")))
                continue
            pf = pfs[0]
            code = next((h[2] for h in hits if h[2]), "")
            person = ls.resolve_person(code) if code else None
            name = next((h[1] for h in hits if h[3] == "seller mapping"), hits[0][1])
            props = any(h[3].startswith("HFCB-Properties") for h in hits)
            action, target = afh_links.plan(
                pf, spelling, name=name, code=code,
                branch=(person.branch if person else ""),
                properties=(units.get(pf, "") if props else None))
            write(f"      -> {afh_links.describe(action, target)}")
            if o["apply"] and action != "linked":
                afh_links.apply(action, target, spelling)
                linked += 1
        write("")
        if o["apply"]:
            write(self.style.SUCCESS(f"  linked {linked}; {review} left for you to decide"))
        else:
            write(self.style.WARNING(
                f"  Dry run - nothing written. {review} need a decision; "
                f"--apply links only the single matches."))
        write("")
