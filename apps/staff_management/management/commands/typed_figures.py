"""What has been typed in for one person, and what their card shows for it.

    manage.py typed_figures AKL3116 --month 2026-11

Lists every Figures-to-load row for the person this year (month, line,
value, source), then the card's lines for those KPIs - and for account
planning and covenant tracking always - with the figure and its label.
Read-only.
"""

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "A person's loaded (typed-in) figures and the card lines they feed."

    def add_arguments(self, parser):
        parser.add_argument("code")
        parser.add_argument("--month", default="", help="YYYY-MM (default: last month)")

    def handle(self, **o):
        from apps.staff_management.live_scorecard import CARRIED_LOADED_COUNTS
        from apps.staff_management.scorecard_archive import card_for, closed_period, month_end
        from apps.staff_management.scorecard_automation.models import ScEmployeePerformanceActual

        write = self.stdout.write
        code = o["code"].strip()
        period = o["month"].strip() or closed_period()
        end = month_end(period)
        rows = list(ScEmployeePerformanceActual.objects
                    .filter(sales_code__iexact=code, eom_date__year=end.year)
                    .order_by("kpi_code", "eom_date"))
        write(f"\n  {code}: {len(rows)} loaded figure(s) in {end.year}")
        for r in rows:
            write(f"    {r.eom_date:%b %Y}  {r.kpi_code:<48} {float(r.kpi_value):>14,.2f}  "
                  f"source {getattr(r, 'source', '') or '(typed / template)'}")
        kpis = {r.kpi_code for r in rows} | set(CARRIED_LOADED_COUNTS)
        card, signoff = card_for(code, period)
        write(f"\n  {period} card"
              + (f" - SIGNED {signoff.signed_at:%d %b %Y}" if signoff and signoff.signed_at else ""))
        if not card.get("has_card"):
            write(f"    no card: {card.get('detail')}")
            return
        words = ("plan", "covenant", "review")
        for p in card.get("perspectives") or []:
            for line in p.get("lines") or []:
                text = f"{line.get('kpi_code')} {line.get('kpi_name')}".lower()
                if line.get("kpi_code") in kpis or any(w in text for w in words):
                    write(f"    {line.get('kpi_name')!r}: actual {line.get('ytd_actual')}  "
                          f"target {line.get('ytd_target')}  | {line.get('as_at') or ''}")
        write("")
