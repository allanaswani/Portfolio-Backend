"""Where one person sits on every roster, under every code they have held.

    manage.py role_change_probe MG3929
    manage.py role_change_probe MG3929 --also DSR353
    manage.py role_change_probe --changes 2026

Michael Gitonga sold as DSR353 and holds MG3929 since his change of role in
September 2026; his card says MG3929 "is on none of the three rosters". This
prints, for the code and every code linked to it by PF, each record a card
reads - so a role change can be told apart from a roster that was never
updated, and the date the change shows up in the data can be read rather than
assumed.

``--changes YEAR`` lists, for everybody, the role-change evidence the data
already holds for that year: DMC roster rows whose start_date falls after
1 January, and HR record history where the job title or sales code changed.
That is what decides whether proration can be set from the data alone.

Read-only. Nothing is written.
"""

import datetime

from django.core.management.base import BaseCommand, CommandError


def _norm(code):
    return str(code or "").strip().replace(" ", "").upper()


def _pf(value):
    text = str(value or "").strip()
    if text.endswith(".0"):
        text = text[:-2]
    return text.lstrip("0") or text


class Command(BaseCommand):
    help = "Every roster record for one person, under every code linked by PF."

    def add_arguments(self, parser):
        parser.add_argument("code", nargs="?", default="")
        parser.add_argument("--also", action="append", default=[],
                            help="Another code to include (e.g. the former code).")
        parser.add_argument("--pf", default="",
                            help="The PF number, when no record links the code to one.")
        parser.add_argument("--changes", type=int, default=0,
                            help="Year: list role-change evidence for everybody.")

    def handle(self, **opts):
        if opts["changes"]:
            return self._changes(opts["changes"])
        if not opts["code"]:
            raise CommandError("Give a sales code, or --changes YEAR.")
        self._person(opts)

    # -- one person ------------------------------------------------------
    def _person(self, opts):
        from django.db import transaction

        from apps.staff_management.models import (
            BoScorecard, BranchEmployeeDmcData, BranchFinalEmployeeDmcData,
            DSRSalesCode, EmployeeRoleHistory, StaffEmployeeData,
        )

        w = self.stdout.write
        codes = [_norm(opts["code"])] + [_norm(c) for c in opts["also"] if _norm(c)]
        pfs = {_pf(opts["pf"])} if opts["pf"] else set()

        # PFs carried against any of the codes, anywhere.
        for model in (BranchEmployeeDmcData, BranchFinalEmployeeDmcData):
            for p in model.objects.filter(sales_code__in=codes).values_list(
                    "staff_pf_number", flat=True):
                if p:
                    pfs.add(_pf(p))
        for p in StaffEmployeeData.objects.filter(sales_code__in=codes).values_list(
                "staff_pf_number", flat=True):
            pfs.add(_pf(p))
        hist = StaffEmployeeData.history.model
        for p in hist.objects.filter(sales_code__in=codes).values_list(
                "staff_pf_number", flat=True).distinct():
            pfs.add(_pf(p))
        for p in DSRSalesCode.objects.filter(sales_code__in=codes).values_list(
                "pf_number", flat=True):
            pfs.add(_pf(p))
        for p in BoScorecard.objects.filter(sales_code__in=codes).exclude(
                staff_pf="").values_list("staff_pf", flat=True).distinct():
            pfs.add(_pf(p))
        pfs.discard("")
        pf_ints = [int(p) for p in pfs if p.isdigit()]

        # Codes carried against those PFs.
        for model in (BranchEmployeeDmcData, BranchFinalEmployeeDmcData):
            for c in model.objects.filter(staff_pf_number__in=pf_ints).values_list(
                    "sales_code", flat=True):
                if _norm(c) and _norm(c) not in codes:
                    codes.append(_norm(c))
        for c in list(StaffEmployeeData.objects.filter(
                staff_pf_number__in=pf_ints).values_list("sales_code", flat=True)) + \
                list(hist.objects.filter(staff_pf_number__in=pf_ints).values_list(
                    "sales_code", flat=True).distinct()):
            if _norm(c) and _norm(c) not in codes:
                codes.append(_norm(c))
        for c, p in DSRSalesCode.objects.values_list("sales_code", "pf_number"):
            if _pf(p) in pfs and _norm(c) not in codes:
                codes.append(_norm(c))

        w("")
        w(f"  codes: {', '.join(codes)}")
        w(f"  PF:    {', '.join(sorted(pfs)) or '(none found - pass --pf)'}")

        w("")
        w("  -- branch DMC rosters (by code or PF) -------------------------")
        for model in (BranchEmployeeDmcData, BranchFinalEmployeeDmcData):
            rows = list(model.objects.filter(sales_code__in=codes)) + [
                r for r in model.objects.filter(staff_pf_number__in=pf_ints)
                if _norm(r.sales_code) not in codes]
            w(f"  {model._meta.db_table}: {len(rows)} row(s)")
            for r in rows:
                w(f"    id {r.id}  code {r.sales_code}  PF {r.staff_pf_number}  "
                  f"{r.staff_name}  role {r.staff_role!r}  branch {r.staff_branch}  "
                  f"employed {r.employment_date}  start {r.start_date}  "
                  f"exit {r.exit_date}  active {r.active}")

        w("")
        w("  -- HR record (staff_employee_data) ----------------------------")
        for r in StaffEmployeeData.objects.filter(staff_pf_number__in=pf_ints):
            w(f"    PF {r.staff_pf_number}  code {r.sales_code}  {r.staff_name}  "
              f"title {r.job_title!r}  unit {r.staff_unit}  employed "
              f"{r.employment_date}  active {r.is_active}  updated {r.updated_at:%Y-%m-%d}")
        w("  history (every saved version, oldest first):")
        prev = None
        for h in hist.objects.filter(staff_pf_number__in=pf_ints).order_by("history_date"):
            now = (h.sales_code, h.job_title, h.staff_unit)
            mark = "" if prev is None or prev == now else "   <- changed"
            w(f"    {h.history_date:%Y-%m-%d %H:%M}  {h.history_type}  code "
              f"{h.sales_code}  title {h.job_title!r}  unit {h.staff_unit}{mark}")
            prev = now

        w("")
        w("  -- role history (employee_role_history) -----------------------")
        for r in EmployeeRoleHistory.objects.filter(sales_code__in=codes).order_by("start_date"):
            w(f"    {r.sales_code}  {r.role_code}  {r.start_date} -> {r.end_date}  "
              f"{r.role_status}  {r.notes[:60]!r}")

        w("")
        w("  -- DSR seller-code allocation ---------------------------------")
        for r in DSRSalesCode.objects.all():
            if _pf(r.pf_number) in pfs or _norm(r.sales_code) in codes:
                w(f"    {r.sales_code}  PF {r.pf_number}  {r.salesperson}  role "
                  f"{r.role!r}  branch {r.branch}  allocated {r.allocation_date}")

        w("")
        w("  -- stored workbook cards (bo_scorecards) ----------------------")
        seen = {}
        for r in BoScorecard.objects.filter(sales_code__in=codes).order_by("month"):
            key = (r.sales_code, r.book, r.sheet, r.branch)
            first, _ = seen.get(key, (r.month, r.month))
            seen[key] = (first, r.month)
        for (c, book, sheet, branch), (first, last) in seen.items():
            w(f"    {c}  {book}  {sheet}  {branch}  {first:%Y-%m} .. {last:%Y-%m}")
        if not seen:
            w("    none")

        w("")
        w("  -- workbook Lists, Scheme, Banca, proration, no-card -----------")
        from apps.staff_management import banca_cards, scheme_cards
        from apps.staff_management import workbook_cards as wc

        for spec in wc.SPECS.values():
            try:
                with transaction.atomic():
                    book = wc.saved(spec.files[0])
            except Exception as exc:  # noqa: BLE001
                w(f"    {spec.label}: could not read ({type(exc).__name__})")
                continue
            if book is None:
                continue
            for h in wc.holders(book, keep_off=True):
                if h.sales_code in codes or (h.pf and _pf(h.pf) in pfs):
                    w(f"    {spec.label} List: {h.sales_code}  {h.name}  role "
                      f"{h.role!r}  sheet {h.sheet}  branch {h.branch}")
        for c in codes:
            for label, fn in (("Scheme", scheme_cards.stored_for),
                              ("Banca DSR", banca_cards.stored_for)):
                try:
                    with transaction.atomic():
                        rec = fn(c)
                except Exception:  # noqa: BLE001
                    rec = None
                if rec is not None:
                    w(f"    {label} workbook: {c}  {getattr(rec, 'staff_name', '')}")
            for entry in wc.proration().get(c) or []:
                w(f"    proration entry {c}: {entry}")
            off = wc.no_card().get(c)
            if off:
                w(f"    no-card entry {c}: {off}")

        w("")
        w("  -- what the card resolves each code to ------------------------")
        from apps.staff_management.live_scorecard import resolve_person

        for c in codes:
            p = resolve_person(c)
            if p is None:
                w(f"    {c}: on no roster")
            else:
                w(f"    {c}: {p.roster}  role {p.role_code or '(none)'}  "
                  f"branch {p.branch}  started {p.started}")
        w("")

    # -- everybody -------------------------------------------------------
    def _changes(self, year):
        from apps.staff_management.models import (
            BranchEmployeeDmcData, BranchFinalEmployeeDmcData, StaffEmployeeData,
        )

        w = self.stdout.write
        jan1 = datetime.date(year, 1, 1)

        for model in (BranchEmployeeDmcData, BranchFinalEmployeeDmcData):
            total = model.objects.count()
            with_start = model.objects.exclude(start_date__isnull=True).count()
            rows = (model.objects.filter(start_date__gt=jan1,
                                         start_date__year=year)
                    .order_by("start_date"))
            w("")
            w(f"  {model._meta.db_table}: {total} rows, {with_start} with a "
              f"start_date, {rows.count()} starting after 1 Jan {year}")
            for r in rows:
                w(f"    {r.start_date}  {r.sales_code}  PF {r.staff_pf_number}  "
                  f"{r.staff_name}  role {r.staff_role!r}  employed {r.employment_date}")

        hist = StaffEmployeeData.history.model
        w("")
        w(f"  staff_employee_data history in {year}: "
          f"{hist.objects.filter(history_date__year=year).count()} saved versions")
        last = {}
        changes = []
        for h in hist.objects.order_by("staff_pf_number", "history_date"):
            now = (h.sales_code, h.job_title)
            before = last.get(h.staff_pf_number)
            if before is not None and before != now and h.history_date.year == year:
                changes.append((h, before))
            last[h.staff_pf_number] = now
        w(f"  job title or sales code changed in {year}: {len(changes)}")
        for h, (code, title) in changes:
            w(f"    {h.history_date:%Y-%m-%d}  PF {h.staff_pf_number}  {h.staff_name}  "
              f"{code} {title!r} -> {h.sales_code} {h.job_title!r}")
        w("")
