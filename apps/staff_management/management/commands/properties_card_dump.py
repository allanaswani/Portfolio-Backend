"""HFCB-Properties scorecard: everything needed to port its lines to live data.

    python manage.py properties_card_dump

Prints, from the loaded Master Scorecard and its actuals template:

1. every card line and the template sheet it reads (column M), per role card;
2. every template sheet: people with a figure in the desk's month, and whether
   a live reader exists for it (hfdi_live.CANDIDATES);
3. for each sheet with no reader: its header and three filled rows, so the
   measure (count, amount, days, rate) is seen before a rule is written;
4. for each sheet with a reader: the four people furthest apart, the desk's
   January..desk-month figures beside the source's, so a timing, key or rule
   difference is visible;
5. the "active" flag on hfdi_employee_data against the Master's own
   staff_list (active = 1) for the same people.

Read-only.
"""
import datetime

from django.core.management.base import BaseCommand, CommandError


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _fmt(v):
    if not _num(v):
        return "-" if v in (None, "") else str(v)[:10]
    return f"{v:,.2f}" if abs(v) < 1000 else f"{v:,.0f}"


class Command(BaseCommand):
    help = "Dump the HFCB-Properties card lines, template sheets and reader comparison."

    def add_arguments(self, parser):
        parser.add_argument("--year", type=int, default=datetime.date.today().year)
        parser.add_argument("--person", default="",
                            help="PF (the Master's staff_id) or name: only that person's card "
                                 "- each line, its template sheet, the desk's figures, reader")

    def person(self, book, actuals, spec, run, who):
        from apps.staff_management import hfdi_live
        from apps.staff_management import workbook_cards as wc

        w = self.stdout.write
        first = spec.template_first_month
        want = who.strip().lower()
        h = next((h for h in wc.holders(book)
                  if h.sales_code == who.strip() or h.name.strip().lower() == want), None)
        if h is None:
            raise CommandError(f"{who!r} is not on the Master's staff_list.")
        w(f"{h.name}  staff_id {h.sales_code}  role {h.role!r}  card sheet {h.sheet}  "
          f"report role group {hfdi_live.role_group(h)}")
        card = book["cards"].get(h.sheet) or {}
        kpi, feed, weight = spec.cols["measure"], spec.cols["feed"], spec.cols["weight"]
        import calendar

        months = " ".join(calendar.month_abbr[m].rjust(10) for m in range(1, run + 1))
        w(f"\n  {'line':48} {'weight':>7}  sheet / reader\n  {'':48} {'':7}  desk {months}")
        for row in card.get("grid") or []:
            name = row[kpi] if len(row) > kpi else None
            src = row[feed] if len(row) > feed else None
            if not (name and src) or str(name).strip() == spec.header:
                continue
            sheet = str(src).strip()
            grid = next((g for s, g in actuals.items() if s.lower() == sheet.lower()), None)
            reader = "reader" if sheet in hfdi_live.CANDIDATES else "NO READER"
            wt = row[weight] if len(row) > weight else None
            w(f"\n  {str(name).strip()[:48]:48} {_fmt(wt):>7}  {sheet} / {reader}"
              + ("" if grid is not None else "  (NO SUCH TEMPLATE SHEET)"))
            if grid is None:
                continue
            r = hfdi_live._person_rows(grid, h, first)
            if r is None:
                w(f"  {'':48} {'':7}  no row for this person; header "
                  f"{[str(x)[:14] for x in grid[0][:first]]}")
                continue
            w(f"  {'':48} {'':7}  desk " + " ".join(
                f"{_fmt(grid[r][first + m] if len(grid[r]) > first + m else None):>10}"
                for m in range(run)))
            if reader == "NO READER":
                w(f"  {'':48} {'':7}  header {[str(x)[:14] for x in grid[0][:first]]} "
                  f"row {[str(x)[:20] for x in grid[r][:first]]}")
        self.formulas(book, actuals, spec, run, h)

    def formulas(self, book, actuals, spec, run, h):
        """Every scored row of the card: its cells' values and the actual,
        YTD-target and score formulas (the evaluator's tokens), and the
        figure each template sheet the row names holds for this person in
        November with the live card's fill - why a line reads what it does."""
        import json

        from apps.staff_management import hfdi_live

        w = self.stdout.write
        card = book["cards"].get(h.sheet) or {}
        cols = spec.cols
        first = spec.template_first_month
        w("\n== Formulas, row by row (actual / ytd target / score)")
        for r, row in enumerate(card.get("grid") or []):
            wt = row[cols["weight"]] if len(row) > cols["weight"] else None
            if not _num(wt):
                continue
            text = " | ".join(str(row[c])[:40] for c in (cols["measure"], cols["initiative"])
                              if c is not None and len(row) > c and row[c])
            w(f"\n  row {r + 1}: {text}")
            w(f"    values: " + " ".join(_fmt(v) for v in row[:cols['feed'] + 1]))
            for name in ("actual", "ytd", "score"):
                tokens = card.get("f", {}).get(f"{r},{cols[name]}")
                w(f"    {name:6} {json.dumps(tokens, default=str)[:600] if tokens else '(typed value)'}")
        w("\n== Every template sheet: this person's row, Jan..Dec")
        for sheet, grid in actuals.items():
            r = hfdi_live._person_rows(grid, h, first)
            if r is None:
                continue
            vals = [grid[r][first + m] if len(grid[r]) > first + m else None for m in range(12)]
            if any(_num(v) for v in vals):
                w(f"  {sheet:28} " + " ".join(f"{_fmt(v):>10}" for v in vals))

    def handle(self, *args, **o):
        from apps.staff_management import hfdi_live
        from apps.staff_management import workbook_cards as wc
        from apps.staff_management.live_scorecard import name_tokens

        w = self.stdout.write
        year = o["year"]
        spec = wc.SPECS[wc.HFDI]
        book, actuals = wc.saved(spec.files[0], year), wc.saved(spec.files[1], year)
        if not book or not actuals:
            raise CommandError("Load the HFCB-Properties Master Scorecard and its template first.")
        run = wc.ib_run_month(book)
        first = spec.template_first_month
        months = [datetime.date(year, m, 1).strftime("%b") for m in range(1, run + 1)]
        if o["person"]:
            self.person(book, actuals, spec, run, o["person"])
            return

        # 1. card lines -> template sheet
        w(f"== 1. Card lines and the template sheet each reads (desk's month {run})")
        kpi, feed = spec.cols["measure"], spec.cols["feed"]
        weight = spec.cols["weight"]
        for sheet, card in book["cards"].items():
            w(f"\n  [{sheet}]")
            for row in card.get("grid") or []:
                name = row[kpi] if len(row) > kpi else None
                src = row[feed] if len(row) > feed else None
                if name and src and str(name).strip() != spec.header:
                    wt = row[weight] if len(row) > weight else None
                    w(f"    {str(name).strip()[:55]:55} {_fmt(wt):>8}  -> {str(src).strip()}")

        # 2. template sheets
        w("\n== 2. Template sheets")
        col = first + run - 1
        for sheet, grid in actuals.items():
            filled = sum(1 for r in grid[1:] if len(r) > col and _num(r[col]))
            state = "reader" if sheet in hfdi_live.CANDIDATES else "NO READER"
            w(f"  {sheet:28} rows {len(grid) - 1:5}  with a {months[-1]} figure {filled:4}  {state}")

        # 3. sheets with no reader
        w("\n== 3. Sheets with no reader: header and three filled rows")
        for sheet, grid in actuals.items():
            if sheet in hfdi_live.CANDIDATES or not grid:
                continue
            w(f"\n  [{sheet}]  header: {[str(h)[:14] for h in grid[0][:first + run]]}")
            shown = 0
            for r in grid[1:]:
                if len(r) > col and _num(r[col]) and r[col] != 0:
                    w(f"    {str(r[1] or '')[:24]:24} {str(r[2] or '')[:18]:18} "
                      + " ".join(f"{_fmt(r[first + m]):>10}" for m in range(run)))
                    shown += 1
                    if shown == 3:
                        break

        # 4. desk vs source, month by month
        w("\n== 4. Desk against source, " + " ".join(f"{m:>10}" for m in months))
        people = [h for h in wc.holders(book) if h.sheet in book["cards"]]
        codes = hfdi_live.code_map()
        for sheet, candidates in hfdi_live.CANDIDATES.items():
            grid = actuals.get(sheet) or []
            for label, fn in candidates:
                try:
                    src = fn(year)
                except Exception as exc:  # noqa: BLE001
                    w(f"\n  {sheet} / {label}: not read ({type(exc).__name__}: {exc})")
                    continue
                rows = []
                for h in people:
                    r = hfdi_live._person_rows(grid, h, first)
                    if r is None:
                        continue
                    key = hfdi_live.source_key(fn, h, codes)
                    desk = [grid[r][first + m] if len(grid[r]) > first + m else None
                            for m in range(run)]
                    got = (src.get(key) or [None] * 12)[:run] if key else None
                    last = got[-1] if got and _num(got[-1]) else 0
                    gap = abs((desk[-1] if _num(desk[-1]) else 0) - last)
                    shown = " ".join(sorted(key))[:10] if isinstance(key, frozenset) else key
                    rows.append((gap, h.name, shown, desk, got))
                rows.sort(key=lambda x: -x[0])
                w(f"\n  {sheet} / {label}")
                for _gap, name, key, desk, got in rows[:4]:
                    w(f"    {name[:22]:22} {str(key or 'no code'):10} desk   "
                      + " ".join(f"{_fmt(v):>10}" for v in desk))
                    w(f"    {'':22} {'':10} source "
                      + (" ".join(f"{_fmt(v):>10}" for v in got) if got else "(no key)"))

        # 5. active flag
        w("\n== 5. hfdi_employee_data 'active' against the Master's staff_list (active = 1)")
        rows = hfdi_live._rows("SELECT sales_code, staff_name, active FROM hfdi_employee_data", [])
        by_name = {}
        for code, name, active in rows:
            by_name.setdefault(frozenset(name_tokens(name)), []).append((code, active))
        missing, inactive = [], []
        for h in people:
            hits = by_name.get(frozenset(name_tokens(h.name)))
            if not hits:
                missing.append(h.name)
            elif not any(str(a).strip().lower() in ("1", "true", "yes", "y") for _c, a in hits):
                inactive.append(f"{h.name} ({', '.join(f'{c}={a}' for c, a in hits)})")
        on_list = {frozenset(name_tokens(h.name)) for h in people}
        active_off_list = [f"{n} ({c})" for c, n, a in rows
                           if str(a).strip().lower() in ("1", "true", "yes", "y")
                           and frozenset(name_tokens(n)) not in on_list]
        w(f"  {len(people)} people active on staff_list")
        w(f"  {len(inactive)} of them NOT active on hfdi_employee_data: {'; '.join(inactive) or '-'}")
        w(f"  {len(missing)} of them not on hfdi_employee_data by name: {'; '.join(missing) or '-'}")
        w(f"  {len(active_off_list)} active on hfdi_employee_data but not on staff_list: "
          f"{'; '.join(active_off_list) or '-'}")
