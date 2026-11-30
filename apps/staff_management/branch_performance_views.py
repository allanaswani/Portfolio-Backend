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
#: Who loads Finance's workbook.
LOADERS = ("finance", "business_performance")


def _months():
    from .models import BoWorkbookFile

    prefix = "branch_accounts:"
    return sorted((k[len(prefix):] for k in BoWorkbookFile.objects.filter(
        kind__startswith=prefix).values_list("kind", flat=True)), reverse=True)


class BranchPerformanceView(APIView):
    permission_classes = [IsAuthenticated, InGroup(*READERS)]

    def get(self, request):
        from . import branch_accounts as ba
        from . import workbook_cards as wc

        months = _months()
        month = request.query_params.get("month") or (months[0] if months else None)
        if not month or month not in months:
            return Response({"months": months, "report": None,
                             "detail": "No Branch Accounts workbook is loaded yet."})
        stored = wc.saved(f"{ba.STORE}:{month}") or {}
        daily, daily_error = [], ""
        try:
            today = ba.branch_balances()
            for code, pub in sorted((stored.get("published") or {}).items(),
                                    key=lambda kv: kv[1].get("name", "")):
                now = today.get(code, {})
                daily.append({"code": code, "branch": pub.get("name", ""),
                              "deposits_published": pub.get("deposits"),
                              "deposits_today": now.get("deposits"),
                              "loans_published": pub.get("loans"),
                              "loans_today": now.get("loans")})
        except Exception as exc:  # noqa: BLE001 - the month's report still shows
            daily_error = f"Today's balances could not be read ({type(exc).__name__})."
        return Response({"months": months, "month": month, "report": stored.get("report"),
                         "proof": stored.get("proof"), "file_name": stored.get("file_name"),
                         "loaded_by": stored.get("loaded_by"), "loaded_at": stored.get("loaded_at"),
                         "daily": daily, "daily_as_at": datetime.date.today().isoformat(),
                         "daily_error": daily_error,
                         "daily_rule": ("Deposits: daily_balance_movement by branch code, positive "
                                        "balances, internal and virtual accounts out. Loans: "
                                        "loan_daily_balance_movement by branch code. Postgres, "
                                        "latest day - set beside Finance's published month-end.")})


class BranchPerformanceUploadView(APIView):
    permission_classes = [IsAuthenticated, InGroup(*LOADERS)]
    parser_classes = [MultiPartParser, FormParser]
    MAX_BYTES = 40 * 1024 * 1024

    def post(self, request):
        from . import branch_accounts as ba
        from . import workbook_cards as wc

        upload = request.FILES.get("file")
        if upload is None:
            return Response({"file": "Choose the Branch Accounts workbook."}, status=400)
        if upload.size > self.MAX_BYTES:
            return Response({"file": "That file is over 40 MB."}, status=400)
        try:
            book = ba.read_workbook(upload.read())
        except Exception as exc:  # noqa: BLE001 - the reason is the answer
            return Response({"file": f"That workbook could not be read: {exc}"}, status=400)
        month = ba.workbook_month(book)
        if not month:
            return Response({"file": "The workbook does not say its month "
                                     "(Loan_Branch 2026!R1)."}, status=400)
        proof = ba.proof(book)
        summary = {s: {"same": same, "total": total,
                       "first_differences": [list(map(str, d)) for d in diffs[:10]]}
                   for s, (same, total, diffs) in proof.items()}
        lines = [f"{s}: {v['same']} of {v['total']} figures recompute to the file's"
                 for s, v in summary.items()]
        agrees = all(v["same"] == v["total"] for v in summary.values())
        head = f"Branch Accounts for {month}.\n" + "\n".join(lines)
        if not agrees:
            return Response({"applied": False, "proof": summary,
                             "detail": head + "\nNot saved: every figure must recompute to "
                                              "the file's own."}, status=400)
        apply = str(request.data.get("apply", "")).lower() in ("1", "true", "yes")
        if not apply:
            return Response({"applied": False, "proof": summary,
                             "detail": head + "\nNothing has been saved yet."})
        who = getattr(request.user, "username", "")
        wc.save_file(f"{ba.STORE}:{month}", {
            "month": month, "report": ba.report(book), "proof": summary,
            "published": ba.published_balances(book, month),
            "file_name": upload.name, "loaded_by": who,
            "loaded_at": datetime.datetime.now().isoformat(timespec="seconds")},
            upload.name, who)
        return Response({"applied": True, "proof": summary, "month": month,
                         "detail": head + "\nSaved."})
