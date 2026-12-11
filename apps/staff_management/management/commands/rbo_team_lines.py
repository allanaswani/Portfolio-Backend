"""manage.py rbo_team_lines [--unit "Commercial Banking"] [--year 2026]

The retail back office cards' TYPED lines - the figures the desk types on the
card itself ("group numbers": disbursements, FX income, trade finance...)
instead of reading them from the actuals template through column K - set
beside what the warehouse gives for a team, summed over everyone whose
staff_employee_data.staff_unit is ``--unit``, as at the end of the month the
desk last ran the workbook.

Nothing is changed. It shows which typed line a team reading reproduces, so
that only a reading that gives the desk's own figure is ever made live.
"""
import datetime

from django.core.management.base import BaseCommand, CommandError

#: The platform's own readers that could make up a team figure.
KEYS = ("drawdowns", "asset_growth", "deposit_growth", "trade_income",
        "trade_volume", "new_accounts", "new_customers", "income_contribution",
        "direct_portfolio_contribution", "banca_total", "vic_total",
        "portfolio_aum", "active_customers")
RELATIVE = 0.005


def _close(a, b):
    return abs(a - b) <= max(0.01, abs(a) * RELATIVE)


class Command(BaseCommand):
    help = "The retail back office cards' typed lines beside the team's live figures."

    def add_arguments(self, parser):
        parser.add_argument("--unit", default="Commercial Banking")
        parser.add_argument("--year", type=int, default=datetime.date.today().year)

    def handle(self, *args, **opts):
        from apps.staff_management import feed_cache
        from apps.staff_management import workbook_cards as wc
        from apps.staff_management.live_scorecard import live_actuals
        from apps.staff_management.models import StaffEmployeeData

        w = self.stdout.write
        spec = wc.SPECS[wc.RETAIL_BO]
        book = wc.saved(spec.files[0], opts["year"])
        if book is None:
            raise CommandError("No retail back office workbook is loaded for that year.")
        month = wc.rbo_run_month(book)
        if month is None:
            raise CommandError("The workbook names no run month (Constants B2).")
        first = datetime.date(opts["year"], month, 1)
        as_at = wc._month_end(first)
        col = spec.cols

        # ── The typed lines, as the desk last ran each card ───────────────
        typed = {}          # measure -> {value: [sheets]}
        for sheet in wc.rbo_role_sheets(book).values():
            card = book["cards"].get(sheet)
            if not card:
                continue
            grid = card["grid"]
            for r in range(len(grid)):
                weight = wc._at(grid, r, col["weight"])
                value = wc._at(grid, r, col["actual"])
                if not wc._num(weight) or not wc._num(value):
                    continue
                label = (wc._txt(wc._at(grid, r, col["measure"]))
                         or wc._txt(wc._at(grid, r, col["initiative"])))
                if not label:
                    continue
                tokens = card["f"].get(f"{r},{col['actual']}", [])
                if any(t[0] == "f" and t[1] == "INDIRECT" for t in tokens):
                    continue        # read from the template: not a typed line
                typed.setdefault(label, {}).setdefault(float(value), []).append(sheet)

        # ── The typed lines a reader now gives: its figure for the desk's month
        from apps.staff_management import rbo_live_feeds as rlf

        for label in sorted(typed):
            if not rlf.team_line(label):
                continue
            got, how, why = rlf.team_value(label, opts["year"], month)
            for value in sorted(typed[label]):
                gap = "" if got is None else f"  difference {got - value:,.2f}"
                w(f"LIVE {label}: desk {value:,.2f} for {first:%b %Y}, read "
                  f"{'-' if got is None else f'{got:,.2f}'}{gap}  ({how or why})")
        w("")

        # ── The team, and what the warehouse gives for it ─────────────────
        unit = opts["unit"].strip().lower()
        team = sorted({
            ((code or "").strip().upper(), name)
            for code, name, u in StaffEmployeeData.objects.values_list(
                "sales_code", "staff_name", "staff_unit")
            if (u or "").strip().lower() == unit and (code or "").strip()})
        w(f"Typed lines on the retail back office cards, {first:%B %Y} "
          f"(the desk's last run), beside {len(team)} people in "
          f"'{opts['unit']}' as at {as_at:%d %b %Y}")
        w("Team: " + ", ".join(f"{c} {n}" for c, n in team))
        if not team:
            raise CommandError("Nobody's staff unit is that.")

        sums = {k: 0.0 for k in KEYS}
        read = {k: 0 for k in KEYS}
        problems = {}
        with feed_cache.waiting():
            for code, name in team:
                got = live_actuals(code, staff_name=name, wanted=set(KEYS), as_at=as_at)
                for k in KEYS:
                    fig = got.get(k) or {}
                    if fig.get("value") is None:
                        problems.setdefault(k, fig.get("problem") or "no figure")
                        continue
                    sums[k] += float(fig["value"])
                    read[k] += 1

        w("")
        w("Team readings:")
        for k in KEYS:
            note = "" if read[k] == len(team) else f"   ({problems.get(k, '')})"
            w(f"  {k:<32} {sums[k]:>20,.2f}   {read[k]} of {len(team)} read{note}")

        w("")
        w("Typed lines (desk figure -> any team reading that gives it):")
        for label in sorted(typed):
            for value, sheets in sorted(typed[label].items()):
                hits = [k for k in KEYS if read[k] and _close(value, sums[k])]
                w(f"  {label[:46]:<46} {value:>20,.2f}  "
                  f"{', '.join(hits) if hits else 'no team reading gives it'}"
                  f"   [{', '.join(sorted(set(sheets)))}]")
