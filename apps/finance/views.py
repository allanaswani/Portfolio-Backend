"""Finance API: annex classification adjustments (maker-checker).

Makers are the ``finance`` group, checkers ``finance_checker``; both can read.
The maker can never decide on their own batch, whatever groups they hold.
"""
import csv
import datetime
import hashlib
import io

from django.http import HttpResponse
from rest_framework.response import Response
from rest_framework.views import APIView

from core.permissions import InGroup

from . import gold, workflow
from .models import Adjustment, AdjustmentBatch, Evidence

MAKERS = ("finance",)
CHECKERS = ("finance_checker",)
READERS = MAKERS + CHECKERS
MAX_EVIDENCE = 20 * 1024 * 1024
MAX_ROWS = 50_000
COLUMNS = ("account_number", "proposed_classification", "reason")


def _ip(request):
    fwd = request.META.get("HTTP_X_FORWARDED_FOR", "")
    return (fwd.split(",")[0].strip() or request.META.get("REMOTE_ADDR")) or None


def _date(value):
    try:
        return datetime.date.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def _in(user, groups):
    return user.is_superuser or user.groups.filter(name__in=groups).exists()


def _batch(b, rows=False):
    out = {
        "id": b.id, "reporting_period": b.reporting_period, "status": b.status, "kind": b.kind,
        "gold_report_date": b.gold_report_date, "maker": b.maker.get_username(),
        "checker": b.checker.get_username() if b.checker else None,
        "created_at": b.created_at, "submitted_at": b.submitted_at, "decided_at": b.decided_at,
        "decision_note": b.decision_note, "source_file_name": b.source_file_name,
        "row_count": b.rows.count(),
    }
    if rows:
        out["rows"] = [{
            "account_number": r.account_number, "version": r.version, "status": r.status,
            "original_gold_classification": r.original_gold_classification,
            "previous_effective_classification": r.previous_effective_classification,
            "proposed_classification": r.proposed_classification, "reason": r.reason,
            "supersedes": r.supersedes_id, "approved_at": r.approved_at,
        } for r in b.rows.all()]
        out["evidence"] = [{"id": e.id, "file_name": e.file_name, "size": e.size,
                            "sha256": e.sha256, "uploaded_by": e.uploaded_by.get_username(),
                            "uploaded_at": e.uploaded_at} for e in b.evidence.all()]
        out["events"] = [{"action": e.action, "actor": e.actor.get_username(), "at": e.at,
                          "ip_address": e.ip_address, "detail": e.detail}
                         for e in b.events.all()]
    return out


def _read_upload(upload):
    """Rows of an .xlsx or .csv with the template's three columns."""
    name = (upload.name or "").lower()
    if name.endswith(".csv"):
        text = upload.read().decode("utf-8-sig", "replace")
        table = list(csv.reader(io.StringIO(text)))
    elif name.endswith(".xlsx"):
        import openpyxl

        book = openpyxl.load_workbook(upload, read_only=True, data_only=True)
        try:
            table = [list(r) for r in book.worksheets[0].iter_rows(values_only=True)]
        finally:
            book.close()
    else:
        raise ValueError("Send the template back as .xlsx or .csv.")
    table = [r for r in table if any(c not in (None, "") for c in r)]
    if not table:
        raise ValueError("The file is empty.")
    head = [" ".join(str(c or "").lower().split()).replace(" ", "_") for c in table[0]]
    missing = [c for c in COLUMNS if c not in head]
    if missing:
        raise ValueError(f"The first row needs the columns {', '.join(COLUMNS)}; "
                         f"missing: {', '.join(missing)}.")
    idx = {c: head.index(c) for c in COLUMNS}
    rows = []
    for r in table[1:]:
        cell = lambda c: r[idx[c]] if idx[c] < len(r) else None  # noqa: E731
        acc = cell("account_number")
        if isinstance(acc, float) and acc.is_integer():
            acc = int(acc)
        rows.append({"account_number": "" if acc is None else str(acc),
                     "proposed_classification": cell("proposed_classification") or "",
                     "reason": cell("reason") or ""})
    if len(rows) > MAX_ROWS:
        raise ValueError(f"A batch holds at most {MAX_ROWS:,} rows.")
    return rows


class AnnexReferenceView(APIView):
    """The Gold runs and the classifications an adjustment may propose."""

    permission_classes = [InGroup(*READERS)]

    def get(self, request):
        try:
            dates = gold.report_dates()
        except Exception as exc:  # noqa: BLE001 - the reason is the answer
            return Response({"detail": f"The warehouse could not be read: {exc}"}, status=503)
        wanted = _date(request.query_params.get("report_date")) or (dates[0] if dates else None)
        return Response({
            "report_dates": dates, "report_date": wanted,
            "classifications": gold.classifications(wanted) if wanted else [],
            "can_make": _in(request.user, MAKERS), "can_check": _in(request.user, CHECKERS),
        })


class AnnexBatchesView(APIView):
    """GET: batches, newest first (``status`` filters). POST: a single change
    (JSON) or a bulk file (``file``), with ``report_date``."""

    permission_classes = [InGroup(*READERS)]

    def get(self, request):
        rows = AdjustmentBatch.objects.select_related("maker", "checker")
        status = request.query_params.get("status")
        if status:
            rows = rows.filter(status=status)
        return Response([_batch(b) for b in rows[:500]])

    def post(self, request):
        if not _in(request.user, MAKERS):
            return Response({"detail": "Only Finance makers can create adjustments."}, status=403)
        gold_date = _date(request.data.get("report_date"))
        if gold_date is None:
            return Response({"detail": "Choose the warehouse run (report_date)."}, status=400)
        upload = request.FILES.get("file")
        try:
            if upload is not None:
                rows, kind, file_name = _read_upload(upload), "bulk", upload.name
            else:
                rows = [{c: request.data.get(c, "") for c in COLUMNS}]
                kind, file_name = "single", ""
            if gold_date not in gold.report_dates():
                return Response({"detail": f"The warehouse has no run dated {gold_date}."},
                                status=400)
            clean, errors = workflow.validate(rows, gold_date, gold_date)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=400)
        except Exception as exc:  # noqa: BLE001 - the reason is the answer
            return Response({"detail": f"The warehouse could not be read: {exc}"}, status=503)
        if errors:
            return Response({"detail": f"{len(errors)} of {len(rows)} row(s) failed; nothing was "
                                       f"saved. Correct them and upload again.",
                             "errors": errors}, status=400)
        batch = workflow.create_batch(request.user, gold_date, gold_date, clean, kind,
                                      file_name, _ip(request))
        return Response(_batch(batch, rows=True), status=201)


class AnnexBatchView(APIView):
    """GET one batch with rows, evidence and its audit trail. POST ``action``:
    submit, approve, return, reject or correct (``changes``)."""

    permission_classes = [InGroup(*READERS)]

    def get(self, request, pk):
        batch = AdjustmentBatch.objects.filter(pk=pk).first()
        if batch is None:
            return Response({"detail": "No such batch."}, status=404)
        workflow.log(batch, "viewed", request.user, _ip(request))
        return Response(_batch(batch, rows=True))

    def post(self, request, pk):
        action = str(request.data.get("action") or "")
        try:
            if action in ("submit", "correct"):
                if not _in(request.user, MAKERS):
                    return Response({"detail": "Only Finance makers can do that."}, status=403)
                if action == "submit":
                    batch = workflow.submit(pk, request.user, _ip(request))
                else:
                    batch = workflow.correct(pk, request.user, request.data.get("changes") or {},
                                             _ip(request))
            elif action in ("approve", "return", "reject"):
                if not _in(request.user, CHECKERS):
                    return Response({"detail": "Only Finance checkers can decide."}, status=403)
                batch = workflow.decide(pk, request.user, action,
                                        str(request.data.get("note") or ""), _ip(request))
            else:
                return Response({"detail": "Unknown action."}, status=400)
        except AdjustmentBatch.DoesNotExist:
            return Response({"detail": "No such batch."}, status=404)
        except workflow.WorkflowError as exc:
            return Response({"detail": str(exc)}, status=400)
        return Response(_batch(batch, rows=True))


class AnnexEvidenceView(APIView):
    """POST ``file``: attach a supporting document (maker, before a decision).
    GET ``?id=``: download one."""

    permission_classes = [InGroup(*READERS)]

    def post(self, request, pk):
        batch = AdjustmentBatch.objects.filter(pk=pk).first()
        if batch is None:
            return Response({"detail": "No such batch."}, status=404)
        if batch.maker_id != request.user.id or batch.status not in (
                AdjustmentBatch.DRAFT, AdjustmentBatch.RETURNED):
            return Response({"detail": "Only the maker can attach documents, before "
                                       "submitting."}, status=403)
        upload = request.FILES.get("file")
        if upload is None:
            return Response({"detail": "Choose the file."}, status=400)
        if upload.size > MAX_EVIDENCE:
            return Response({"detail": "A document can be at most 20 MB."}, status=400)
        data = upload.read()
        ev = Evidence.objects.create(batch=batch, file_name=upload.name[:255],
                                     content_type=(upload.content_type or "")[:120],
                                     size=len(data), sha256=hashlib.sha256(data).hexdigest(),
                                     data=data, uploaded_by=request.user)
        workflow.log(batch, "evidence_added", request.user, _ip(request),
                     file=ev.file_name, sha256=ev.sha256)
        return Response(_batch(batch, rows=True), status=201)

    def get(self, request, pk):
        ev = Evidence.objects.filter(batch_id=pk, pk=request.query_params.get("id")).first()
        if ev is None:
            return Response({"detail": "No such document."}, status=404)
        workflow.log(ev.batch, "evidence_downloaded", request.user, _ip(request),
                     file=ev.file_name)
        resp = HttpResponse(bytes(ev.data), content_type=ev.content_type or
                            "application/octet-stream")
        resp["Content-Disposition"] = f'attachment; filename="{ev.file_name}"'
        return resp


class AnnexOverridesView(APIView):
    """The approved overrides for a run - what reporting applies over Gold.
    ``?export=csv`` downloads them (``format`` is taken by DRF)."""

    permission_classes = [InGroup(*READERS)]

    def get(self, request):
        period = _date(request.query_params.get("report_date"))
        if period is None:
            return Response({"detail": "Give report_date."}, status=400)
        rows = [{"account_number": a.account_number, "reporting_period": a.reporting_period,
                 "original_gold_classification": a.original_gold_classification,
                 "classification": a.proposed_classification, "version": a.version,
                 "approved_at": a.approved_at, "batch": a.batch_id}
                for a in workflow.approved_overrides(period)]
        if request.query_params.get("export") == "csv":
            out = io.StringIO()
            writer = csv.DictWriter(out, fieldnames=list(rows[0]) if rows else
                                    ["account_number", "classification"])
            writer.writeheader()
            writer.writerows(rows)
            resp = HttpResponse(out.getvalue(), content_type="text/csv")
            resp["Content-Disposition"] = f'attachment; filename="annex_overrides_{period}.csv"'
            return resp
        return Response(rows)


def _effective(rows, period):
    """Add each row's approved override and any open change to the Gold row."""
    accs = [str(r["account_number"]) for r in rows]
    current = {a.account_number: a for a in Adjustment.objects.filter(
        account_number__in=accs, reporting_period=period, status=Adjustment.CURRENT)}
    pending = {a.account_number: a for a in Adjustment.objects.filter(
        account_number__in=accs, reporting_period=period, status__in=workflow.OPEN)}
    for r in rows:
        acc = str(r["account_number"])
        cur, open_ = current.get(acc), pending.get(acc)
        r["effective_classification"] = cur.proposed_classification if cur else r["new_classification"]
        r["overridden"] = cur is not None
        r["open_change"] = ({"batch": open_.batch_id, "status": open_.status,
                             "proposed_classification": open_.proposed_classification}
                            if open_ else None)
    return rows


class AnnexAccountsView(APIView):
    """The warehouse's classified accounts for a run, read only, with the
    approved override and any open change shown beside Gold's answer.
    ``?report_date=&classification=&search=&page=&page_size=``;
    ``?download=csv`` writes the whole filtered list."""

    permission_classes = [InGroup(*READERS)]

    def get(self, request):
        q = request.query_params
        period = _date(q.get("report_date"))
        if period is None:
            return Response({"detail": "Give report_date."}, status=400)
        cls, search = q.get("classification") or None, q.get("search") or None
        try:
            if (q.get("download") or "").lower() == "csv":
                from django.http import StreamingHttpResponse

                class Echo:
                    def write(self, v):
                        return v

                w = csv.writer(Echo())

                def stream():
                    yield "\ufeff"
                    yield w.writerow(gold.VIEW_COLUMNS)
                    for r in gold.all_accounts(period, cls, search):
                        yield w.writerow(["" if r[c] is None else r[c] for c in gold.VIEW_COLUMNS])

                resp = StreamingHttpResponse(stream(), content_type="text/csv; charset=utf-8")
                resp["Content-Disposition"] = f'attachment; filename="annex_accounts_{period}.csv"'
                return resp
            try:
                size = max(1, min(500, int(q.get("page_size") or 50)))
                page = max(1, int(q.get("page") or 1))
            except ValueError:
                size, page = 50, 1
            count, rows = gold.accounts(period, cls, search, page, size)
        except Exception as exc:  # noqa: BLE001 - the reason is the answer
            return Response({"detail": f"The warehouse could not be read: {exc}"}, status=503)
        return Response({"count": count, "results": _effective(rows, period)})


class AnnexSummaryView(APIView):
    """Accounts and balance per classification on a run, as Gold has them,
    with how many approved overrides apply."""

    permission_classes = [InGroup(*READERS)]

    def get(self, request):
        period = _date(request.query_params.get("report_date"))
        if period is None:
            return Response({"detail": "Give report_date."}, status=400)
        from django.core.cache import cache

        key = f"finance:annex:summary:{period}"
        rows = cache.get(key)
        if rows is None:
            try:
                rows = gold.summary(period)
            except Exception as exc:  # noqa: BLE001
                return Response({"detail": f"The warehouse could not be read: {exc}"}, status=503)
            cache.set(key, rows, 600)
        approved = workflow.approved_overrides(period)
        return Response({"classifications": rows,
                         "accounts": sum(r["accounts"] for r in rows),
                         "balance": sum(r["balance"] for r in rows),
                         "approved_overrides": approved.count()})


class AnnexTemplateView(APIView):
    """The bulk upload template: the three columns, nothing else."""

    permission_classes = [InGroup(*READERS)]

    def get(self, request):
        out = io.StringIO()
        csv.writer(out).writerow(COLUMNS)
        resp = HttpResponse(out.getvalue(), content_type="text/csv")
        resp["Content-Disposition"] = 'attachment; filename="annex_adjustments_template.csv"'
        return resp
