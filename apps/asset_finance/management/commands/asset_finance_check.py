"""Read every Asset Finance source now and print what the pages will show.

    python manage.py asset_finance_check
"""
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Read the Asset Finance book, pipeline and assets now and print the headline."

    def handle(self, *args, **opts):
        from apps.asset_finance import snapshot

        data, _ = snapshot.get(force=True)
        w = self.stdout.write
        w(f"read in {data['seconds']} s; book day {data['dates']['latest']} "
          f"(month-end {data['dates']['month_end']}, year-end {data['dates']['year_end']})")
        for name, text in data["sources"].items():
            w(f"  {name:9} {text}")
        for name, err in data["errors"].items():
            w(self.style.ERROR(f"  NOT READ {name}: {err}"))
        for k in data["kpis"]:
            v = k["value"]
            shown = "-" if v is None else f"{v:.1%}" if k["kind"] == "pct" else f"KES {v:,.0f}"
            w(f"  {k['label']:28} {shown:>20}   {k.get('note') or ''}")
        p = data["pipeline"]
        if p.get("ok"):
            w(f"pipeline: {p['open_count']} open (KES {p['open_value']:,.0f}), {p['superseded_count']} superseded, "
              f"{p['disbursed_count']} disbursed this year; newest action {p['newest_action']}")
            for r in p["by_stage"][:8]:
                w(f"  {r['name']:8} {r['applications']:4}  KES {r['value']:>15,.0f}  avg {r['avg_days_at_stage'] or 0:.0f} days")
        c = data["assets"].get("coverage") or {}
        if c:
            w(f"assets: {c['applications']} applications, {c['with_asset']} with an asset description, "
              f"loaded {c.get('loaded_at')}")
