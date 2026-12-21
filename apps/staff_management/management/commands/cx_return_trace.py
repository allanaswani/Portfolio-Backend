"""What a back-office card's CRM or KYC line reads from the CX team's returns.

    manage.py cx_return_trace IO3870
    manage.py cx_return_trace IO3870 --month 2026-11
    manage.py cx_return_trace IO3870 --kind kyc

The line reads the CX return only when BOTH hold (workbook_cards, BO CRM/KYC):
the return has exactly one row for the person (CRM: by name, else one row at
their branch sharing a name word; KYC: by branch), and the actuals template
has a row for them on the CRM/KYC sheet to write it into. Otherwise the card
shows the desk's latest figure. This prints each of those facts.

Read-only. ASCII output only.
"""
import datetime

from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Trace a back-office card's CRM or KYC line to the CX return."

    def add_arguments(self, parser):
        parser.add_argument("sales_code")
        parser.add_argument("--month", default="", help="YYYY-MM (default: this month)")
        parser.add_argument("--kind", default="crm", choices=("crm", "kyc"))

    def handle(self, sales_code, **opts):
        from apps.staff_management import cx_returns
        from apps.staff_management.live_scorecard import name_tokens, names_agree
        from apps.staff_management.workbook_cards import (
            BACK_OFFICE, SPECS, _get_template, _sheet_named, _template_row, holders, saved,
        )

        w = self.stdout.write
        code = sales_code.strip().upper()
        today = datetime.date.today()
        if opts["month"]:
            try:
                y, m = (int(x) for x in opts["month"].split("-"))
            except ValueError as exc:
                raise CommandError("--month is YYYY-MM") from exc
        else:
            y, m = today.year, today.month
        kind = opts["kind"]
        spec = SPECS[BACK_OFFICE]

        book, actuals = saved(spec.files[0], y), saved(spec.files[1], y)
        if book is None or actuals is None:
            raise CommandError(f"no back-office workbook/template loaded for {y}")
        holder = next((h for h in holders(book) if h.sales_code == code), None)
        if holder is None:
            raise CommandError(f"{code} is not on the back-office List for {y}")
        w(f"{holder.name} | {code} | List role {holder.role} | branch {holder.branch} | card {holder.sheet}")

        sheet = _sheet_named(actuals, kind.upper())
        w(f"\nTEMPLATE sheet {kind.upper()}: {sheet or 'NOT FOUND'}")
        row = _template_row(actuals, kind.upper(), code, 0, holder.name) if sheet else None
        if row is None:
            w("  NO ROW for this person on the template sheet (by code or name) -> the return "
              "cannot be written in; the card shows the desk's figure.")
        else:
            w(f"  row: code {row[1] if len(row) > 1 else ''!r} name {row[2] if len(row) > 2 else ''!r} "
              f"branch {row[4] if len(row) > 4 else ''!r}")
            w("  desk months: " + ", ".join(
                f"{mm:02d}={_get_template(actuals, kind.upper(), code, mm, 0, holder.name)}" for mm in range(1, 13)))

        w(f"\nCX RETURNS loaded for {kind} {y}:")
        stored = list(cx_returns._keys(kind, y).order_by("kind"))
        if not stored:
            w("  NONE loaded")
        for s in stored:
            rows = (s.payload or {}).get("rows") or []
            months = sorted({int(mm) for r in rows for mm in (r.get("months") or {})})
            w(f"  {s.kind} | file {s.file_name!r} | loaded {s.loaded_at:%Y-%m-%d %H:%M} by {s.loaded_by!r} "
              f"| {len(rows)} rows | months {months}")
        rows = cx_returns._loaded(kind, y).get("rows") or []
        fresh = sum(len((s.payload or {}).get("rows") or []) for s in stored)
        if len(rows) != fresh:
            w(f"  NOTE: the card reads {len(rows)} cached rows; the stored returns hold {fresh}")

        names = [n for n in (holder.name, row[2] if row is not None and len(row) > 2 else None) if n]
        branches = [b for b in (row[4] if row is not None and len(row) > 4 else None, holder.branch) if b]
        w(f"\nMATCHING with names {names} branches {branches}:")
        if kind == "crm":
            by_name = [r for r in rows if any(names_agree(r["label"], n) for n in names)]
            w(f"  by name: {len(by_name)}")
            for r in by_name:
                w(f"    {r['label']!r} @ {r.get('branch')!r} {r.get('months')}")
            fallback = cx_returns._same_branch_spelling(rows, names, branches)
            if not by_name:
                w(f"  same-branch spelling fallback: {len(fallback)}")
                for r in fallback:
                    w(f"    {r['label']!r} @ {r.get('branch')!r} {r.get('months')}")
            words = set().union(*(name_tokens(n) for n in names))
            near = [r for r in rows if words & name_tokens(r["label"])]
            w(f"  any row sharing a name word {sorted(words)}: {len(near)}")
            for r in near:
                w(f"    {r['label']!r} @ {r.get('branch')!r} {r.get('months')}")
            at_branch = [r for r in rows if cx_returns.branch_of(r.get("branch")) in
                         {cx_returns.branch_of(b) for b in branches}]
            w(f"  rows at the branch: {len(at_branch)}")
            for r in at_branch:
                w(f"    {r['label']!r} @ {r.get('branch')!r} {r.get('months')}")
        value = cx_returns.running_total(kind, y, m, names=names, branches=branches)
        w(f"\nRESULT running total to {y}-{m:02d}: {value}")
        if value is not None and row is not None:
            w("  -> the card's line reads the CX return.")
        else:
            w("  -> the card's line falls back to the desk's figure.")
