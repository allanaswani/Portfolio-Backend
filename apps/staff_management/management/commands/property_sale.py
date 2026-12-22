"""Credit a property sale that no feed carries - an auction sale, a plot a
branch person facilitated - to a person's property line (number and value
of property) and their branch manager's.

    manage.py property_sale "Hannah Muthoni" --property "Karuku Court 343" \
        --buyer "Victor Gitau Ndirangu" --date 2026-10-07 --amount 13550000 \
        --kind auction --apply
    manage.py property_sale --list
    manage.py property_sale --remove <SALES CODE>:<id>

Without --apply it shows what it would save. Kept in the stored-files table
(kind ``property_sales_entered``) - the same store the API uses.
"""
import datetime

from django.core.cache import cache
from django.core.management.base import BaseCommand, CommandError

KINDS = ("auction", "facilitated", "other")


class Command(BaseCommand):
    help = "Credit a property sale no feed carries (auction, facilitated) to a card."

    def add_arguments(self, parser):
        parser.add_argument("who", nargs="?", default="",
                            help='A sales code or a name ("Hannah Muthoni").')
        parser.add_argument("--property", default="")
        parser.add_argument("--buyer", default="")
        parser.add_argument("--date", default="", help="YYYY-MM-DD the sale was made.")
        parser.add_argument("--amount", default="", help="KSh, commas allowed.")
        parser.add_argument("--kind", default="other", choices=KINDS)
        parser.add_argument("--note", default="")
        parser.add_argument("--apply", action="store_true")
        parser.add_argument("--list", action="store_true")
        parser.add_argument("--remove", default="", help="<SALES CODE>:<id>")

    def handle(self, **o):
        import uuid

        from apps.staff_management import live_scorecard as ls
        from apps.staff_management import workbook_cards as wc
        from apps.staff_management.management.commands.card_doctor import _by_name

        stored = dict(wc.saved(ls.PROPERTY_ENTRIES) or {})
        write = self.stdout.write

        if o["list"]:
            rows = [(c, e) for c, es in stored.items() for e in es or []]
            if not rows:
                write("No sales entered.")
            for code, e in sorted(rows, key=lambda r: str(r[1].get("date"))):
                write(f"{code}:{e['id']}  {e.get('name', '')} ({e.get('branch', '')})  "
                      f"{e['date']}  {float(e['amount']):,.0f}  {e.get('kind')}  "
                      f"{e.get('property')}  buyer {e.get('buyer') or '-'}")
            return

        if o["remove"]:
            code, _, ident = o["remove"].partition(":")
            code = code.strip().upper()
            rows = [e for e in stored.get(code) or [] if e.get("id") != ident.strip()]
            if len(rows) == len(stored.get(code) or []):
                raise CommandError(f"No entry {o['remove']!r}. See --list.")
            stored[code] = rows
            wc.save_file(ls.PROPERTY_ENTRIES, stored, "property_sales", "property_sale")
            cache.delete(ls.PROPERTY_ENTRIES)
            write(f"Removed {o['remove']}.")
            return

        who = (o["who"] or "").strip()
        if not who:
            raise CommandError("Give a sales code or a name, or --list.")
        code = who.replace(" ", "").upper()
        person = ls.resolve_person(code)
        if person is None:
            found = _by_name(who)
            if len(found) > 1:
                lines = "\n".join(f"      {c:<12} {n}" for c, n in found[:12])
                raise CommandError(f"{who!r} matches {len(found)} people. Run it again "
                                   f"with one of these codes:\n{lines}")
            if not found:
                raise CommandError(f"{who!r} is on no roster.")
            code = found[0][0]
            person = ls.resolve_person(code)
            if person is None:
                raise CommandError(f"{code} is on no roster with a card.")

        prop = " ".join(o["property"].split())
        if not prop:
            raise CommandError("Give --property.")
        try:
            sold = datetime.date.fromisoformat(o["date"])
        except ValueError:
            raise CommandError("--date is YYYY-MM-DD.")
        if sold > datetime.date.today():
            raise CommandError("--date is in the future.")
        try:
            amount = float(o["amount"].replace(",", ""))
        except ValueError:
            amount = 0.0
        if amount <= 0:
            raise CommandError("Give --amount in KSh.")
        for e in stored.get(code) or []:
            if e.get("date") == sold.isoformat() and \
                    " ".join(str(e.get("property") or "").split()).lower() == prop.lower():
                raise CommandError(f"Already entered for {person.name}: {code}:{e['id']}.")

        entry = {"id": uuid.uuid4().hex[:8], "property": prop,
                 "buyer": " ".join(o["buyer"].split()), "date": sold.isoformat(),
                 "amount": amount, "kind": o["kind"], "note": o["note"],
                 "name": person.name, "branch": person.branch or "",
                 "pf": str(ls.pf_for(code, ls.roster_row(code)) or ""),
                 "by": "property_sale",
                 "at": datetime.datetime.now().isoformat(timespec="seconds")}
        write(f"{person.name}  {code}  branch {person.branch or '-'}")
        write(f"  {o['kind']} sale {sold:%d %b %Y}  {amount:,.0f}  {prop}"
              f"  buyer {entry['buyer'] or '-'}")
        if not o["apply"]:
            write("Nothing saved. Add --apply to save it.")
            return
        stored[code] = list(stored.get(code) or []) + [entry]
        wc.save_file(ls.PROPERTY_ENTRIES, stored, "property_sales", "property_sale")
        cache.delete(ls.PROPERTY_ENTRIES)
        units, value, _l, _e = ls.entered_property_sales(code, sold.year)
        write(f"Saved {code}:{entry['id']}. {person.name} now has {units} entered "
              f"sale(s), {value:,.0f}, on their {sold.year} property line"
              + (f" and {person.branch}'s branch card." if person.branch else "."))
