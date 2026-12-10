"""Show how the live branch P&L's provisions compare with Finance's closed
month, branch by branch, read by each IFRS branch column.

    python manage.py branch_live_check

Read-only.
"""
from django.core.management.base import BaseCommand

from apps.staff_management import branch_live as bl


class Command(BaseCommand):
    help = "Live branch P&L: IFRS provisions beside Finance's closed month"

    def handle(self, *args, **opts):
        w = self.stdout.write
        month, fin = bl.finance_closed_month()
        if not month:
            w("No closed Finance month is stored (branch_pl:YYYY-MM).")
            return
        y, m = (int(x) for x in month.split("-"))
        w(f"Finance's closed month: {month}, {len(fin)} branches. KES '000, year to date.")
        for column in ("branch", "branch2"):
            found, held = bl.read_provisions(y, m, column)
            ours = bl.provision_lines(found)
            w(f"\nIFRS book by {column} (months held to {held}):")
            w(f"{'code':>5} {'Fin Stage3':>11} {'ours':>11} {'Fin LLP':>11} {'ours':>11}")
            agree = 0
            for code in sorted(fin, key=int):
                f = fin[code]
                o = ours.get(code, {bl.STAGE3_ROW: (0.0, None), bl.LLP_ROW: (0.0, None)})
                same = all(abs(o[r][0] - f[r]) < 1 for r in (bl.STAGE3_ROW, bl.LLP_ROW))
                agree += same
                w(f"{code:>5} {f[bl.STAGE3_ROW]:>11,.0f} {o[bl.STAGE3_ROW][0]:>11,.0f} "
                  f"{f[bl.LLP_ROW]:>11,.0f} {o[bl.LLP_ROW][0]:>11,.0f}{'' if same else '  <-'}")
            w(f"{agree} of {len(fin)} branches agree by {column}.")
        check = bl.provision_check()
        style = self.style.SUCCESS if check["proven"] else self.style.WARNING
        w(style(f"\nUsed in the live P&L: {'yes, by ' + check['column'] if check['proven'] else 'no'} "
                f"({check['agree']} of {check['of']}; needs {bl.PROVEN_AT})."))
        for column in ("branch", "branch2"):
            bc = bl.balance_check(column)
            if not bc["month"]:
                w("\nFinance's published balances are not stored with its closed month.")
                break
            w(f"\nMonth-end balances at {bc['month']}, KES millions (loans by IFRS {column}):")
            w(f"{'code':>5} {'Fin deposits':>13} {'ours':>10} {'Fin loans':>11} {'ours':>10}")
            for code, row in sorted(bc["branches"].items(), key=lambda kv: int(kv[0])):
                cells = []
                for k in ("deposits", "loans"):
                    ours, theirs = row[k]
                    cells += ["-" if theirs is None else f"{theirs / 1e6:,.1f}",
                              "-" if ours is None else f"{ours / 1e6:,.1f}"]
                w(f"{code:>5} {cells[0]:>13} {cells[1]:>10} {cells[2]:>11} {cells[3]:>10}")
            w(f"Within 0.1%: deposits {bc['deposits_agree']} of {bc['of']}, "
              f"loans {bc['loans_agree']} of {bc['of']}.")
