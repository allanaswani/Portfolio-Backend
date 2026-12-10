"""Branch Performance Dashboard (DWH MVP2, Finance spec of 13 Aug 2026).

POST upload/  Finance's Branch Accounts workbook for a month (.xlsx). Its own
              formulas are recomputed from its inputs and every P&L Summary
              and Branch_PBT_Movement figure set beside the file's; it is
              stored only when all of them agree (October 2026: 677/677 and
              267/267). ``apply`` saves; without it nothing is written.
GET  ""       The months loaded, and for one month (``?month=YYYY-MM``,
              default the latest) the P&L Summary, Branch_PBT_Movement and
              Graph tables, plus each branch's deposits and loans in Postgres
              today beside Finance's published figures for that month.
"""
import datetime

from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from core.permissions import InGroup

#: Who reads the dashboard: Finance, senior management, business performance,
#: branch managers (the spec's audience). A superuser always can.
READERS = ("finance", "ceo", "exco", "business_performance", "branch_portfolio")
#: Who loads Finance's workbook: Finance only (it is their monthly close).
LOADERS = ("finance",)


def _my_branch(user):
    """A branch manager's own branch code (as Finance's workbook numbers
    branches), so the page opens on it; "" for everyone else. The branch is
    the profile's, or the rosters' when the profile has none - the same rule
    as the Branch Portfolio pages."""
    if not user.groups.filter(name="branch_portfolio").exists():
        return ""
    try:
        from apps.branch_portfolio.views import _get_profile
        from core.date_utils import branch_code_for

        code = branch_code_for(_get_profile(user).branch)
        return str(code) if code is not None else ""
    except Exception:  # noqa: BLE001 - no profile: the page just opens on the bank
        return ""


#: Who sees every branch. Everyone else in READERS (the branch managers)
#: sees their own branch only.
WHOLE_BANK = ("finance", "ceo", "exco", "business_performance")


def _sees_whole_bank(user):
    return user.is_superuser or user.groups.filter(name__in=WHOLE_BANK).exists()


def _months():
    from .models import BoWorkbookFile

    import re
    from . import branch_pl as ba

    prefix = f"{ba.STORE}:"
    found = (k[len(prefix):] for k in BoWorkbookFile.objects.filter(
        kind__startswith=prefix).values_list("kind", flat=True))
    return sorted((m for m in found if re.fullmatch(r"\d{4}-\d{2}", m)), reverse=True)


def _live_months(today=None):
    """Every month of this year to this one, newest first, and last year's."""
    today = today or datetime.date.today()
    out = [f"{today.year}-{m:02d}" for m in range(today.month, 0, -1)]
    return out + [f"{today.year - 1}-{m:02d}" for m in range(12, 0, -1)]


class BranchLiveView(APIView):
    """GET ``branch-performance/live/?month=YYYY-MM`` (default this month):
    the branch P&L read from the lake by Finance's GL Mapping - see
    :mod:`branch_live`. No upload. A branch manager gets their own branch."""
    permission_classes = [IsAuthenticated, InGroup(*READERS)]

    def get(self, request):
        from . import branch_live

        months = _live_months()
        month = request.query_params.get("month") or months[0]
        if month not in months:
            return Response({"detail": "Unknown month."}, status=400)
        try:
            board = branch_live.board(month)
        except Exception as exc:  # noqa: BLE001 - say why, never a bare 500
            return Response({"months": months, "month": month, "board": None,
                             "detail": f"The lake could not be read ({type(exc).__name__}: {exc})."})
        if board is None:
            return Response({"months": months, "month": month, "board": None, "preparing": True,
                             "detail": "Reading the lake for this month - it fills in within a minute or two."})
        whole = _sees_whole_bank(request.user)
        mine = _my_branch(request.user)
        if not whole and not mine:
            return Response({"months": months, "month": month, "board": None,
                             "detail": "No branch is assigned to your account."})
        kind = request.query_params.get("download")
        if kind in ("xlsx", "pptx"):
            return self._download(kind, month, board, None if whole else mine)
        board = dict(board)
        if not whole:
            board["branches"] = [b for b in board["branches"] if b["code"] == mine]
            if board.get("summary"):
                board["summary"] = {**board["summary"], "branches": {
                    k: v for k, v in board["summary"]["branches"].items() if k == mine}}
            if board.get("balances"):
                bal = board["balances"]
                board["balances"] = {
                    **bal, "branches": {k: v for k, v in bal["branches"].items() if k == mine},
                    "check": {**bal["check"], "branches": {
                        k: v for k, v in bal["check"]["branches"].items() if k == mine}}}
        return Response({"months": months, "month": month, "board": board,
                         "scope": "bank" if whole else "branch", "my_branch": mine})

    @staticmethod
    def _download(kind, month, live, only):
        """The month's Branch Financials from the lake: the deck (pptx) or the
        formatted workbook (xlsx). ``only``: a branch manager's branch - its
        rows alone, beside the bank total, as the closed-month files do."""
        from django.http import HttpResponse

        from . import branch_deck, branch_excel
        from . import branch_live as bl

        board = bl.deck_board(live)
        prev_live = None
        try:
            prev_live = bl.board(branch_deck._previous(month))
        except Exception:  # noqa: BLE001 - the drivers then say so
            prev_live = None
        previous = bl.deck_board(prev_live)["total"] if prev_live else None
        a = live.get("as_at") or {}
        note = (f"Live from the data lake: income to {a.get('income') or '-'}, branch expenses to "
                f"{a.get('costs') or '-'}, provisions to {a.get('provisions') or 'not shown'}. "
                f"FTP, bancassurance and HQ cost are not in the lake - those columns are blank "
                f"and profit is before them.")
        missing = (f"The drivers need {branch_deck._previous(month)} read from the lake too - "
                   f"open that month on the Branch P&L page, then download again.")
        label = "Branches YTD profit after provisions"
        unknown = {k for k, _l in branch_deck.DRIVERS if board["total"].get(k) is None}
        name, year = branch_deck._month_words(month)
        suffix = f" - branch {only}" if only else ""
        if kind == "pptx":
            data = branch_deck.build(board, month, previous, only=only,
                                     profit_key="profit_after_provisions", profit_label=label,
                                     note=note, missing=missing, unknown=unknown)
            ctype = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
        else:
            notes = [note] + [f"{n['line']}: {n['source']}" for n in live.get("not_in_lake") or []] \
                + list((live.get("balances") or {}).get("rules") or []) + [
                "Branch costs have no month in the lake (SAP's BSEG lines carry no posting period; "
                "the BKPF header is not loaded), so they are shown year to date only.",
                "Every line is read by Finance's GL Mapping (the 72 P&L lines and their GLs)."]
            data = branch_excel.build(board, month, previous, only=only,
                                      profit_key="profit_after_provisions", profit_label=label,
                                      note=note, missing=missing, live=live, notes=notes,
                                      unknown=unknown)
            ctype = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        resp = HttpResponse(data, content_type=ctype)
        resp["Content-Disposition"] = (f'attachment; filename="Branch Financials {name} {year} '
                                       f'(live){suffix}.{kind}"')
        return resp


class BranchPerformanceView(APIView):
    permission_classes = [IsAuthenticated, InGroup(*READERS)]

    def get(self, request):
        from . import branch_pl as ba
        from . import workbook_cards as wc

        months = _months()
        month = request.query_params.get("month") or (months[0] if months else None)
        if not month or month not in months:
            user = request.user
            return Response({"months": months, "dashboard": None,
                             "can_load": user.is_superuser or user.groups.filter(
                                 name__in=LOADERS).exists(),
                             "detail": "No month is loaded yet."})
        stored = wc.saved(f"{ba.STORE}:{month}") or {}
        if request.query_params.get("download") == "xlsx":
            return self._download(request, ba, stored, month)
        if request.query_params.get("download") == "pptx":
            return self._deck(request, ba, stored, month)
        today, daily_error = {}, ""
        try:
            today = ba.branch_balances()
        except Exception as exc:  # noqa: BLE001 - the month's figures still show
            daily_error = f"Today's balances could not be read ({type(exc).__name__})."
        board = ba.dashboard(stored.get("report") or {}, stored.get("published"), today)
        user = request.user
        can_load = user.is_superuser or user.groups.filter(name__in=LOADERS).exists()
        whole = _sees_whole_bank(user)
        mine = _my_branch(user)
        count = len(board["branches"])
        if not whole:
            # A branch manager sees their own branch only, beside the bank's
            # totals - never another branch's figures.
            if not mine:
                return Response({"months": months, "month": month, "dashboard": None,
                                 "can_load": False, "scope": "branch",
                                 "detail": "No branch is assigned to your account."})
            board["branches"] = [b for b in board["branches"] if b["code"] == mine]
            board["movement"]["rows"] = [r for r in board["movement"]["rows"]
                                         if r["code"] == mine]
            board["reconciliation"] = []
        return Response({"months": months, "month": month, "dashboard": board,
                         "my_branch": mine, "scope": "bank" if whole else "branch",
                         "branch_count": count,
                         "proof": stored.get("proof"), "file_name": stored.get("file_name"),
                         "loaded_by": stored.get("loaded_by"), "loaded_at": stored.get("loaded_at"),
                         "can_load": can_load,
                         "daily_as_at": datetime.date.today().isoformat(),
                         "daily_error": daily_error,
                         "daily_rule": ("Deposits: daily_balance_movement by branch code, positive "
                                        "balances, internal and virtual accounts out. Loans: "
                                        "loan_daily_balance_movement by branch code. Postgres, "
                                        "latest day - set beside Finance's published month-end.")})

    @staticmethod
    def _deck(request, ba, stored, month):
        """``?download=pptx``: the Branch Financials deck Finance shares -
        PBT before HQ costs, key ratios, drivers (from the previous month
        when it is stored). A branch manager's deck has their branch only."""
        from django.http import HttpResponse

        from . import branch_deck
        from . import workbook_cards as wc

        branch = None
        if not _sees_whole_bank(request.user):
            branch = _my_branch(request.user)
            if not branch:
                return Response({"detail": "No branch is assigned to your account."},
                                status=403)
        board = ba.dashboard(stored.get("report") or {})
        # The previous month from the workbook's own sheet for it (stored with
        # the month); else that month's own upload, when it is here.
        previous = stored.get("previous_total")
        if not previous:
            before = wc.saved(f"{ba.STORE}:{branch_deck._previous(month)}") or {}
            previous = ba.dashboard(before.get("report") or {}).get("total") or None
        data = branch_deck.build(board, month, previous, only=branch)
        name, year = branch_deck._month_words(month)
        resp = HttpResponse(
            data,
            content_type="application/vnd.openxmlformats-officedocument.presentationml.presentation")
        resp["Content-Disposition"] = (f'attachment; filename="Branch Accounts {name} {year}'
                                       + (f" - branch {branch}" if branch else "") + '.pptx"')
        return resp

    @staticmethod
    def _download(request, ba, stored, month):
        """``?download=xlsx``: the month's P&L Summary, Balance Sheet & P&L,
        Branch PBT Movement and Graph as an Excel file. A branch manager's
        file holds their own branch (and the bank total) only."""
        from django.http import HttpResponse

        branch = None
        if not _sees_whole_bank(request.user):
            branch = _my_branch(request.user)
            if not branch:
                return Response({"detail": "No branch is assigned to your account."},
                                status=403)
        from . import branch_deck, branch_excel
        from . import workbook_cards as wc

        report = stored.get("report") or {}
        board = ba.dashboard(report)
        previous = stored.get("previous_total")
        if not previous:
            before = wc.saved(f"{ba.STORE}:{branch_deck._previous(month)}") or {}
            previous = ba.dashboard(before.get("report") or {}).get("total") or None
        # Finance's own sheets, as stored, after the report (a branch
        # manager's keep their branch's rows and the Total only).
        finance = []
        for key, title in ba.DOWNLOAD_SHEETS:
            grid = report.get(key)
            if grid and branch is not None:
                grid = ba._branch_only(grid, branch)
            if grid:
                finance.append((f"Finance - {title}", grid))
        data = branch_excel.build(board, month, previous, only=branch, finance_sheets=finance)
        name = (f"Branch Performance {month}" + (f" - branch {branch}" if branch else "")
                + ".xlsx")
        resp = HttpResponse(
            data, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        resp["Content-Disposition"] = f'attachment; filename="{name}"'
        return resp


#: A check's state is a row in the shared database (BoWorkbookFile), not the
#: cache: the poll can land on another worker - or the other app host - and
#: must still find it.
JOB_KEY = "branch_pl_job:{}"
#: The recompute follows formula chains thousands of calls deep; a web worker
#: thread's stack is too small for that, so the job thread gets its own.
JOB_STACK = 512 * 1024 * 1024


def _job_set(job, **state):
    from .models import BoWorkbookFile

    BoWorkbookFile.objects.update_or_create(kind=JOB_KEY.format(job),
                                            defaults={"payload": state})


def _job_get(job):
    from .models import BoWorkbookFile

    if not job:
        return None
    row = BoWorkbookFile.objects.filter(kind=JOB_KEY.format(job)).first()
    return row.payload if row is not None else None


def _run_job(job, data, file_name, who, apply):
    from django.db import close_old_connections, connection

    close_old_connections()
    try:
        status, body = check_and_save(data, file_name, who, apply)
        _job_set(job, state="done", status=status, **body)
    except Exception as exc:  # noqa: BLE001 - the reason is the answer
        _job_set(job, state="done", status=500, applied=False,
                 detail=f"The workbook could not be checked: {type(exc).__name__}: {exc}")
    finally:
        connection.close()


def start_job(data, file_name, who, apply):
    """Check (and, with ``apply``, save) the workbook in a background thread
    → the job id. Its state is a BoWorkbookFile row, :data:`JOB_KEY`."""
    import threading
    import uuid

    from django.utils import timezone

    from .models import BoWorkbookFile

    # Yesterday's checks are done with.
    BoWorkbookFile.objects.filter(
        kind__startswith=JOB_KEY.format(""),
        loaded_at__lt=timezone.now() - datetime.timedelta(days=1)).delete()
    job = uuid.uuid4().hex[:16]
    _job_set(job, state="running", detail="Checking the workbook - this takes about a minute.")
    old = threading.stack_size()
    for size in (JOB_STACK, JOB_STACK // 2, JOB_STACK // 8):   # the largest the OS allows
        try:
            threading.stack_size(size)
            break
        except ValueError:
            continue
    try:
        threading.Thread(target=_run_job, args=(job, data, file_name, who, apply),
                         name=f"branch-pl-{job[:8]}", daemon=True).start()
    finally:
        threading.stack_size(old)
    return job


class BranchPerformanceUploadView(APIView):
    """POST the workbook → 202 {"job"}; GET ``?job=`` → the job's state
    ("running", or "done" with the check's answer and ``status``)."""
    permission_classes = [IsAuthenticated, InGroup(*LOADERS)]
    parser_classes = [MultiPartParser, FormParser]
    MAX_BYTES = 40 * 1024 * 1024
    #: Tests set this False to run the job in the request.
    BACKGROUND = True

    def get(self, request):
        state = _job_get(request.query_params.get("job", ""))
        if state is None:
            return Response({"state": "missing",
                             "detail": "That check is no longer known - load the file again."},
                            status=404)
        return Response(state)

    def post(self, request):
        upload = request.FILES.get("file")
        if upload is None:
            return Response({"file": "Choose the Branch Accounts workbook."}, status=400)
        if upload.size > self.MAX_BYTES:
            return Response({"file": "That file is over 40 MB."}, status=400)
        apply = str(request.data.get("apply", "")).lower() in ("1", "true", "yes")
        who = getattr(request.user, "username", "")
        data = upload.read()
        if not self.BACKGROUND:
            status, body = check_and_save(data, upload.name, who, apply)
            return Response(body, status=status)
        job = start_job(data, upload.name, who, apply)
        return Response({"job": job, "state": "running",
                         "detail": "Checking the workbook - this takes about a minute."},
                        status=202)


def check_and_save(data, file_name, who, apply):
    """Read, recompute and check Finance's workbook; save it when ``apply``
    and every figure agrees → (http status, body)."""
    from . import branch_pl as ba
    from . import workbook_cards as wc

    try:
        book = ba.read_workbook(data)
    except Exception as exc:  # noqa: BLE001 - the reason is the answer
        return 400, {"applied": False, "detail": f"That workbook could not be read: {exc}"}
    month = ba.workbook_month(book)
    if not month:
        return 400, {"applied": False, "detail": "The workbook does not say its month "
                                                 "(Loan_Branch 2026!R1)."}
    proof = ba.proof(book)
    summary = {s: {"same": same, "total": total,
                   "first_differences": [list(map(str, d)) for d in diffs[:10]]}
               for s, (same, total, diffs) in proof.items()}
    lines = [f"{s}: {v['same']} of {v['total']} figures recompute to the file's"
             for s, v in summary.items()]
    head = f"Branch Accounts for {month}.\n" + "\n".join(lines)
    if not all(v["same"] == v["total"] for v in summary.values()):
        return 400, {"applied": False, "proof": summary,
                     "detail": head + "\nNot saved: every figure must recompute to the file's own."}
    report = ba.report(book)
    board = ba.dashboard(report)
    if not board["branches"]:
        return 400, {"applied": False, "proof": summary,
                     "detail": head + "\nNot saved: no branch rows were found in its P&L Summary "
                                      "(Rank, Branch Code, Branch ...). Is this Finance's Branch "
                                      "Accounts workbook?"}
    head += (f"\n{len(board['branches'])} branches read; branch PBT year to date "
             f"KES {(board['total'].get('pbt') or 0) / 1000:,.1f}M.")
    if not apply:
        return 200, {"applied": False, "proof": summary, "month": month,
                     "detail": head + "\nNothing has been saved yet."}
    wc.save_file(f"{ba.STORE}:{month}", {
        "month": month, "report": report, "proof": summary,
        "published": ba.published_balances(book, month),
        "previous_total": ba.previous_totals(book, month,
                                             [b["code"] for b in board["branches"]]),
        "file_name": file_name, "loaded_by": who,
        "loaded_at": datetime.datetime.now().isoformat(timespec="seconds")},
        file_name, who)
    # Finance's own bancassurance months (its "Bancassurance " tab) are the
    # official ones: they fix those months; later ones come from the report.
    from . import banca_commission as bc

    seeded = bc.seed_from_workbook(book, month, who)
    # The same file is the branch managers' scorecard Operating Profit feed
    # (branch_accounts, one row a year) - one upload keeps both current.
    feed = scorecard_feed(data, file_name, who)
    if seeded:
        feed += f"\nBancassurance: Finance's months to {month} kept for {seeded} branches."
    return 200, {"applied": True, "proof": summary, "month": month,
                 "detail": head + "\nSaved.\n" + feed}


def scorecard_feed(data, file_name, who):
    """Load the workbook into the scorecards' Operating Profit feed → a line
    saying what it did."""
    import io

    from . import branch_accounts

    try:
        found = branch_accounts.read(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001 - the dashboard is saved either way
        return f"Branch managers' scorecards NOT updated: the file could not be read for them ({exc})."
    if not found.get("ytd") or not found.get("latest_month"):
        return "Branch managers' scorecards NOT updated: no branch PBT figures were found for them."
    branch_accounts.save(found, file_name, who)
    return (f"Branch managers' scorecards updated: Operating Profit to "
            f"{found['year']}-{int(found['latest_month']):02d}, {len(found['ytd'])} branches.")

class SapTrialBalanceView(APIView):
    """DWH MVP2 "Ingest the SAP Trial Balance".

    GET              the reporting dates loaded (count, total, flags, who, when).
    POST file, date  check the SAP trial balance by cost centre for ``date``
                     (YYYY-MM-DD); with ``apply`` store it, with ``replace``
                     replace that date's load. See sap_tb.py."""
    permission_classes = [IsAuthenticated, InGroup(*LOADERS)]
    parser_classes = [MultiPartParser, FormParser]
    MAX_BYTES = 40 * 1024 * 1024

    def get(self, request):
        from .models import SapTrialBalanceLoad

        return Response({"loads": [
            {"reporting_date": l.reporting_date.isoformat(), "file_name": l.file_name,
             "record_count": l.record_count, "total_amount": float(l.total_amount),
             "duplicate_count": l.duplicate_count, "incomplete_count": l.incomplete_count,
             "unassigned_count": l.unassigned_count,
             "loaded_by": l.loaded_by, "loaded_at": l.loaded_at.isoformat(timespec="seconds"),
             "sha256": l.sha256}
            for l in SapTrialBalanceLoad.objects.all()]})

    def post(self, request):
        from . import sap_tb

        upload = request.FILES.get("file")
        if upload is None:
            return Response({"file": "Choose the SAP trial balance file."}, status=400)
        if upload.size > self.MAX_BYTES:
            return Response({"file": "That file is over 40 MB."}, status=400)
        flag = lambda k: str(request.data.get(k, "")).lower() in ("1", "true", "yes")  # noqa: E731
        try:
            date = sap_tb.parse_date(request.data.get("date", ""))
            found = sap_tb.read(upload.read(), upload.name)
            detail = sap_tb.summary(found, date)
            body = {"applied": False, "reporting_date": date.isoformat(),
                    "record_count": found["record_count"], "total_amount": float(found["total"]),
                    "duplicate_count": found["duplicates"],
                    "incomplete_count": found["incomplete"],
                    "unassigned_count": found["unassigned"], "branches": found["branches"]}
            if not flag("apply"):
                return Response(dict(body, detail=detail + "\nNothing has been saved yet."))
            sap_tb.save(found, date, upload.name, getattr(request.user, "username", ""),
                        replace=flag("replace"))
        except sap_tb.TrialBalanceError as exc:
            return Response({"applied": False, "detail": str(exc)}, status=400)
        except Exception as exc:  # noqa: BLE001 - the reason is the answer
            return Response({"applied": False,
                             "detail": f"The file could not be read: {exc}"}, status=400)
        return Response(dict(body, applied=True, detail=detail + "\nSaved."))
