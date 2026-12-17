"""Asset Finance desk API: the book, arrears, pipeline and assets, read live
(snapshot.py). Administrators and the asset_finance group."""
import io

from django.http import HttpResponse
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from . import snapshot

GROUP = "asset_finance"
#: The lists the summary leaves out; each has its own endpoint.
LISTS = ("accounts",)


def may_use(user):
    return bool(user and user.is_authenticated and (
        user.is_superuser or user.groups.filter(name=GROUP).exists()))


class MayUse(BasePermission):
    message = "The Asset Finance desk is for administrators and the asset_finance group."

    def has_permission(self, request, view):
        return may_use(request.user)


def _failed(exc):
    return Response({"detail": f"The figures could not be read: {type(exc).__name__}: {exc}"[:600]}, status=503)


def _meta(data, refreshing):
    return {"computed_at": data["computed_at"], "seconds": data.get("seconds"), "dates": data["dates"],
            "sources": data["sources"], "errors": data["errors"], "refreshing": refreshing,
            "refresh_error": data.get("refresh_error"), "fresh_minutes": int(snapshot.FRESH.total_seconds() // 60)}


class SummaryView(APIView):
    """Everything but the long lists: headline, book, arrears, trend, new
    loans, pipeline summary and asset coverage."""

    permission_classes = [IsAuthenticated, MayUse]

    def get(self, request):
        try:
            data, refreshing = snapshot.get()
        except Exception as exc:  # noqa: BLE001
            return _failed(exc)
        pipe = {k: v for k, v in data["pipeline"].items() if k not in ("open", "superseded", "disbursed")}
        assets = {k: v for k, v in data["assets"].items() if k != "rows"}
        loans = {k: v for k, v in data["new_loans"].items() if k != "accounts"}
        return Response({**_meta(data, refreshing), "kpis": data["kpis"], "book": data["book"],
                         "arrears": data["arrears"], "trend": data["trend"], "new_loans": loans,
                         "pipeline": pipe, "assets": assets})


class ListView(APIView):
    """One long list: accounts, open / superseded / disbursed applications,
    new loans or assets."""

    permission_classes = [IsAuthenticated, MayUse]

    def get(self, request, name):
        try:
            data, refreshing = snapshot.get()
        except Exception as exc:  # noqa: BLE001
            return _failed(exc)
        rows = {
            "accounts": data["accounts"],
            "open": data["pipeline"].get("open", []),
            "superseded": data["pipeline"].get("superseded", []),
            "disbursed": data["pipeline"].get("disbursed", []),
            "new-loans": data["new_loans"].get("accounts", []),
            "assets": data["assets"].get("rows", []),
        }.get(name)
        if rows is None:
            return Response({"detail": f"No list called {name}."}, status=404)
        return Response({**_meta(data, refreshing), "rows": rows})


class RefreshView(APIView):
    """Read every source again now."""

    permission_classes = [IsAuthenticated, MayUse]

    def post(self, request):
        try:
            data, _ = snapshot.get(force=True)
        except Exception as exc:  # noqa: BLE001
            return _failed(exc)
        return Response(_meta(data, False))


SHEETS = [
    ("Book by product", ("book", "by_product")), ("Book by segment", ("book", "by_segment")),
    ("Book by branch", ("book", "by_branch")), ("Accounts", ("accounts",)),
    ("Arrears buckets", ("arrears", "buckets")), ("Arrears by product", ("arrears", "by_product")),
    ("Arrears by branch", ("arrears", "by_branch")), ("Arrears by collector", ("arrears", "by_collector")),
    ("Book trend", ("trend",)), ("New loans", ("new_loans", "accounts")),
    ("Pipeline by stage", ("pipeline", "by_stage")), ("Pipeline by branch", ("pipeline", "by_branch")),
    ("Open applications", ("pipeline", "open")), ("Superseded", ("pipeline", "superseded")),
    ("Disbursed this year", ("pipeline", "disbursed")), ("Assets (iApply)", ("assets", "rows")),
]


def workbook(data):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    wb = Workbook()
    wb.remove(wb.active)
    head = Font(bold=True, color="FFFFFF")
    fill = PatternFill("solid", fgColor="084B65")
    for title, path in SHEETS:
        rows = data
        for k in path:
            rows = (rows or {}).get(k) if isinstance(rows, dict) else None
        if not isinstance(rows, list) or not rows:
            continue
        ws = wb.create_sheet(title[:31])
        cols = [c for c in rows[0].keys() if not isinstance(rows[0][c], (dict, list))]
        ws.append(cols)
        for cell in ws[1]:
            cell.font, cell.fill = head, fill
        for r in rows:
            ws.append([r.get(c) for c in cols])
        ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


class ExportView(APIView):
    """Every table of the latest read as one Excel workbook."""

    permission_classes = [IsAuthenticated, MayUse]

    def get(self, request):
        try:
            data, _ = snapshot.get()
        except Exception as exc:  # noqa: BLE001
            return _failed(exc)
        resp = HttpResponse(workbook(data),
                            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        resp["Content-Disposition"] = f'attachment; filename="Asset_Finance_{data["dates"]["latest"]}.xlsx"'
        return resp
