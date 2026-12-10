"""Read the Analytics bancassurance report's branch commissions and set them
beside Finance's stored month ("Bancassurance Commissions YTD" on the P&L
Summary, KES '000).

    python manage.py banca_commission_check --month 2026-10
    python manage.py banca_commission_check --month 2026-10 --file "/app/etl_attachments/bancassurance/Bancassurance report - 31-Oct-2026.xlsx"
    python manage.py banca_commission_check --save      # fix each closed month not yet fixed

Read-only unless --save.
"""
from django.core.management.base import BaseCommand, CommandError

from apps.staff_management import banca_commission as bc


class Command(BaseCommand):
    help = "Compare the bancassurance report's branch commissions with Finance's month."

    def add_arguments(self, parser):
        parser.add_argument("--month", default="", help="YYYY-MM stored Branch P&L month")
        parser.add_argument("--file", default="")
        parser.add_argument("--save", action="store_true")
        parser.add_argument("--months", action="store_true",
                            help="print each branch's commission month by month")

    def handle(self, *args, **opts):
        path = opts["file"] or bc.latest_report()
        if not path:
            raise CommandError(f"No '{bc.PATTERN}' in {', '.join(bc.FOLDERS)}.")
        try:
            found = bc.read(path)
        except bc.BancaReportError as exc:
            raise CommandError(str(exc))
        w = self.stdout.write
        w(f"{found['file']}: year {found['year']}, months {found['months']}, "
          f"{len(found['branches'])} of {len(bc.BRANCHES)} branches read.")
        if found["unmatched"]:
            w(f"Rows with no branch matched: {found['unmatched']}")
        missing = sorted(set(bc.BRANCHES) - set(found["branches"]), key=int)
        if missing:
            w(f"Branches not found in the report: {[bc.BRANCHES[c] for c in missing]}")
        if opts["months"]:
            w("code " + " ".join(f"{bc.MONTHS[m - 1]:>9}" for m in found["months"]))
            for code in sorted(found["branches"], key=int):
                row = found["branches"][code]
                w(f"{code:>4} " + " ".join(f"{row.get(m, 0):>9,.0f}" for m in found["months"]))
        if opts["month"]:
            self._compare(found, opts["month"])
        if opts["save"]:
            done = bc.freeze(found, "manage.py")
            w(self.style.SUCCESS(f"Fixed months {done} from {found['file']}." if done else
                                 "No closed month left to fix - months already fixed are never moved."))

    def _compare(self, found, month):
        from apps.staff_management import branch_pl as ba
        from apps.staff_management import workbook_cards as wc

        w = self.stdout.write
        y, m = (int(x) for x in month.split("-"))
        if found["year"] != y:
            w(f"The report is for {found['year']}, not {y}.")
            return
        stored = wc.saved(f"{ba.STORE}:{month}") or {}
        board = ba.dashboard(stored.get("report") or {})
        if not board["branches"]:
            w(f"{month} is not stored on the Branch P&L page.")
            return
        report = bc.ytd(found, m)
        same = 0
        w(f"\n{'Code':>5}  {'Branch':<22}{'Finance KES':>14}{'Report KES':>14}{'Diff':>10}")
        for b in sorted(board["branches"], key=lambda b: b.get("rank") or 0):
            fin = (b.get("banca") or 0) * 1000
            rep = report.get(b["code"])
            diff = None if rep is None else rep - fin
            ok = diff is not None and abs(diff) < 1
            same += ok
            w(f"{b['code']:>5}  {b['name'][:21]:<22}{fin:>14,.0f}"
              f"{'' if rep is None else f'{rep:,.0f}':>14}"
              f"{'' if diff is None else f'{diff:,.0f}':>10}{'' if ok else '  <-'}")
        w(f"\n{same} of {len(board['branches'])} branches agree to the shilling "
          f"(year to date to {month}).")
