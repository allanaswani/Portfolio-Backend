"""Credit / ALM analytics API. Every analysis is computed behind the page
(lake.py) and kept as a run; these views show the newest good run, start a
new one, take Credit's restructured listing and the market rates."""
import datetime
import decimal
import hashlib

from django.http import HttpResponse
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from . import lake, sheets, vintage
from .models import AlmRun, MarketRate, RestructureListing, RestructureSource

#: Administrators, and whoever an administrator puts in this group.
GROUP = "credit_alm"
KINDS = dict(AlmRun.KINDS)
#: Sheets with more rows than this are not sent with the run; the page asks
#: for them one at a time (the restructured monthly history is ~20,000 rows).
INLINE_ROWS = 1500
MAX_LISTING_BYTES = 60 * 1024 * 1024


def may_use(user):
    return bool(user and user.is_authenticated and (
        user.is_superuser or user.groups.filter(name=GROUP).exists()))


class MayUse(BasePermission):
    message = "Credit / ALM analytics is for administrators and the credit_alm group."

    def has_permission(self, request, view):
        return may_use(request.user)


def _who(request):
    u = request.user
    return (u.get_full_name() or u.get_username() or "")[:150]


def _run_info(run):
    if run is None:
        return None
    return {"id": run.id, "kind": run.kind, "status": run.status,
            "started_at": run.started_at.isoformat(), "requested_by": run.requested_by,
            "finished_at": run.finished_at.isoformat() if run.finished_at else None,
            "error": (run.error or "").split("\n")[0][:500],
            "listing": run.listing.file_name if run.listing_id else None,
            "source": (run.params or {}).get("source"),
            "latest_month_end": (run.result or {}).get("meta", {}).get("latest_month_end")}


def _listing_info(listing):
    if listing is None:
        return None
    return {"id": listing.id, "file_name": listing.file_name, "uploaded_at": listing.uploaded_at.isoformat(),
            "uploaded_by": listing.uploaded_by, "events": listing.event_count, "accounts": listing.account_count,
            "first_month": listing.first_month.isoformat() if listing.first_month else None,
            "last_month": listing.last_month.isoformat() if listing.last_month else None,
            "not_used": len(listing.skipped or [])}


def _kind_or_404(kind):
    return kind if kind in KINDS else None


def _chosen_run(request, kind):
    rid = request.query_params.get("run")
    qs = AlmRun.objects.filter(kind=kind, status=AlmRun.DONE)
    if rid:
        return qs.filter(pk=rid).first()
    return qs.order_by("-started_at").first()


class OverviewView(APIView):
    """Where each analysis stands; starts the next run that is due."""

    permission_classes = [IsAuthenticated, MayUse]

    def get(self, request):
        started = lake.auto_refresh()
        out = {"started": started, "kinds": []}
        for kind, label in AlmRun.KINDS:
            last = AlmRun.objects.filter(kind=kind).order_by("-started_at").first()
            good = AlmRun.objects.filter(kind=kind, status=AlmRun.DONE).order_by("-started_at").first()
            res = (good.result or {}) if good else {}
            out["kinds"].append({"kind": kind, "label": label, "last": _run_info(last), "good": _run_info(good),
                                 "kpis": res.get("kpis") or [], "meta": res.get("meta") or {},
                                 "finding": (res.get("observations") or [None])[0]})
        out["listing"] = _listing_info(RestructureListing.objects.order_by("-uploaded_at").first())
        out["market_rate_months"] = MarketRate.objects.count()
        out["restructure_source"] = _source_info()
        info = lake.lake_latest(check=False) or {}
        out["lake"] = {"dates": info.get("dates") or {}, "checked_at": info.get("checked_at"),
                       "error": info.get("error") or "",
                       "check_every_minutes": int(lake.LAKE_CHECK_EVERY.total_seconds() // 60)}
        deposits_run = AlmRun.objects.filter(kind=AlmRun.DEPOSITS, status=AlmRun.DONE).order_by("-started_at").first()
        meta = ((deposits_run.result or {}).get("meta") or {}) if deposits_run else {}
        cbr = meta.get("profits_cbr") or {}
        tb = meta.get("treasury_91d") or {}
        out["rates_feed"] = {"cbr_months": len(cbr), "cbr_first": min(cbr) if cbr else None,
                             "cbr_last": max(cbr) if cbr else None,
                             "cbr_latest": cbr[max(cbr)] if cbr else None,
                             "tbill_months": len(tb), "tbill_last": max(tb) if tb else None}
        return Response(out)


def _source_info():
    source, codes = RestructureSource.current()
    row = RestructureSource.objects.order_by("-updated_at").first()
    return {"source": source, "codes": list(codes),
            "choices": [{"code": c, "name": n, "default": c in vintage.DEFAULT_PROFITS_CODES}
                        for c, n in vintage.PROFITS_CODES.items()],
            "updated_by": row.updated_by if row else None,
            "updated_at": row.updated_at.isoformat() if row else None}


class RestructureSourceView(APIView):
    """Where the restructured vintage reads restructures. GET -> the setting;
    POST {"source": "profits"|"listing", "codes": [99100, ...]} changes it and
    starts a new restructured run."""

    permission_classes = [IsAuthenticated, MayUse]

    def get(self, request):
        return Response(_source_info())

    def post(self, request):
        source = str(request.data.get("source") or "").strip()
        if source not in dict(RestructureSource.SOURCES):
            return Response({"detail": "source must be 'profits' or 'listing'."}, status=400)
        try:
            codes = vintage.clean_codes(request.data.get("codes") or vintage.DEFAULT_PROFITS_CODES)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=400)
        if source == RestructureSource.LISTING and not RestructureListing.objects.exists():
            return Response({"detail": "No listing has been uploaded yet - upload Credit's listing first."},
                            status=409)
        row = RestructureSource.objects.order_by("-updated_at").first() or RestructureSource()
        row.source, row.codes, row.updated_by = source, list(codes), _who(request)
        row.save()
        run = lake.start(AlmRun.RESTRUCTURED, requested_by=_who(request))
        return Response({"setting": _source_info(), "run": _run_info(run)}, status=200)


class ResultView(APIView):
    """The newest good run of an analysis (or ?run=<id>): summary,
    observations, charts and every sheet up to INLINE_ROWS rows; larger
    sheets are listed with their size and fetched from SheetView."""

    permission_classes = [IsAuthenticated, MayUse]

    def get(self, request, kind):
        if not _kind_or_404(kind):
            return Response({"detail": "Unknown analysis."}, status=404)
        run = _chosen_run(request, kind)
        last = AlmRun.objects.filter(kind=kind).order_by("-started_at").first()
        if run is None:
            return Response({"kind": kind, "label": KINDS[kind], "run": None, "last": _run_info(last)})
        res = run.result or {}
        listed = []
        for sh in res.get("sheets") or []:
            entry = {"key": sh["key"], "name": sh["name"], "heading": sh.get("heading"),
                     "columns": sh["columns"], "kinds": sh.get("kinds"), "row_count": len(sh["rows"])}
            if len(sh["rows"]) <= INLINE_ROWS:
                entry["rows"] = sh["rows"]
            listed.append(entry)
        return Response({"kind": kind, "label": KINDS[kind], "run": _run_info(run), "last": _run_info(last),
                         "meta": res.get("meta"), "summary": res.get("summary"), "kpis": res.get("kpis") or [],
                         "observations": res.get("observations"), "charts": res.get("charts"),
                         "sheets": listed})


class SheetView(APIView):
    permission_classes = [IsAuthenticated, MayUse]

    def get(self, request, kind, key):
        if not _kind_or_404(kind):
            return Response({"detail": "Unknown analysis."}, status=404)
        run = _chosen_run(request, kind)
        if run is None:
            return Response({"detail": "No finished run yet."}, status=404)
        for sh in (run.result or {}).get("sheets") or []:
            if sh["key"] == key:
                return Response(sh)
        return Response({"detail": "No such table in this run."}, status=404)


class DownloadView(APIView):
    """The run as an Excel workbook: Summary with the observations, then
    every table."""

    permission_classes = [IsAuthenticated, MayUse]

    def get(self, request, kind):
        if not _kind_or_404(kind):
            return Response({"detail": "Unknown analysis."}, status=404)
        run = _chosen_run(request, kind)
        if run is None:
            return Response({"detail": "No finished run yet."}, status=404)
        data = sheets.workbook("{} - computed {}".format(KINDS[kind], run.finished_at.strftime("%d %b %Y %H:%M")
                                                        if run.finished_at else ""), run.result or {})
        latest = (run.result or {}).get("meta", {}).get("latest_month_end") or ""
        name = "{} {}.xlsx".format(KINDS[kind], latest).strip()
        resp = HttpResponse(data, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        resp["Content-Disposition"] = 'attachment; filename="{}"'.format(name)
        return resp


class RunView(APIView):
    """Compute an analysis again now, behind the page."""

    permission_classes = [IsAuthenticated, MayUse]

    def post(self, request, kind):
        if not _kind_or_404(kind):
            return Response({"detail": "Unknown analysis."}, status=404)
        if kind == AlmRun.RESTRUCTURED and RestructureSource.current()[0] == RestructureSource.LISTING \
                and not RestructureListing.objects.exists():
            return Response({"detail": "Restructures are set to come from Credit's listing, and none has been "
                                       "uploaded. Upload it, or switch to Profits postings."}, status=409)
        params = {}
        if kind == AlmRun.DEPOSITS:
            try:
                months = int(request.data.get("months") or 60)
            except (TypeError, ValueError):
                months = 60
            params["months"] = max(24, min(months, 120))
        run = lake.start(kind, requested_by=_who(request), params=params)
        return Response(_run_info(run), status=202)


class RunsView(APIView):
    """The last runs of an analysis, good or not."""

    permission_classes = [IsAuthenticated, MayUse]

    def get(self, request):
        kind = request.query_params.get("kind")
        qs = AlmRun.objects.all().select_related("listing").order_by("-started_at")
        if kind:
            qs = qs.filter(kind=kind)
        return Response([_run_info(r) for r in qs[:30]])


class ListingView(APIView):
    """Credit's restructured listing: the newest one is what the restructured
    vintage reads. Uploading starts a run on it."""

    permission_classes = [IsAuthenticated, MayUse]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get(self, request):
        return Response([_listing_info(x) for x in RestructureListing.objects.order_by("-uploaded_at")[:20]])

    def post(self, request):
        f = request.FILES.get("file")
        if f is None:
            return Response({"detail": "Choose the listing file (.ods, .xlsx or .csv)."}, status=400)
        if f.size > MAX_LISTING_BYTES:
            return Response({"detail": "The file is larger than 60 MB."}, status=400)
        data = f.read()
        try:
            events, skipped = vintage.read_listing_bytes(f.name, data)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=400)
        except Exception as exc:  # noqa: BLE001 - a file we cannot read is the user's to fix
            return Response({"detail": "The file could not be read: {}: {}".format(type(exc).__name__, exc)[:400]},
                            status=400)
        listing = RestructureListing.objects.create(
            file_name=f.name[:255], sha256=hashlib.sha256(data).hexdigest(), uploaded_by=_who(request),
            event_count=len(events), account_count=int(events["account"].nunique()),
            first_month=min(events["restructure_month"]), last_month=max(events["restructure_month"]),
            events=vintage.events_to_json(events), skipped=vintage.skipped_to_json(skipped))
        run = lake.start(AlmRun.RESTRUCTURED, requested_by=_who(request))
        return Response({"listing": _listing_info(listing), "run": _run_info(run),
                         "not_used": vintage.skipped_to_json(skipped)}, status=201)


def _rate(value):
    if value in (None, ""):
        return None
    try:
        d = decimal.Decimal(str(value).strip().rstrip("%"))
    except decimal.InvalidOperation:
        raise ValueError("'{}' is not a number".format(value))
    if d < 0 or d > 50:
        raise ValueError("{} is outside 0 - 50 %".format(d))
    return d.quantize(decimal.Decimal("0.001"))


class MarketRatesView(APIView):
    """CBR and 91-day T-bill by month. Both fill themselves where the bank's
    data holds them (the CBR from core banking's CBR-linked loan base rate,
    the T-bill from Treasury's rates file); a typed value wins.
    POST {"rates": [{"month": "YYYY-MM", "cbr": 9.75, "tbill_91": 8.1}, ...]}
    sets those months; a month sent with both blank is removed."""

    permission_classes = [IsAuthenticated, MayUse]

    def get(self, request):
        """Every month of the latest deposit run (newest first), with what was
        typed and what core banking and Treasury's file gave."""
        typed = {r.month.strftime("%Y-%m"): r for r in MarketRate.objects.all()}
        run = AlmRun.objects.filter(kind=AlmRun.DEPOSITS, status=AlmRun.DONE).order_by("-started_at").first()
        meta = (run.result or {}).get("meta", {}) if run else {}
        treasury = meta.get("treasury_91d") or {}
        cbr = meta.get("profits_cbr") or {}
        months = sorted(set(meta.get("months") or []) | set(typed) | set(treasury) | set(cbr), reverse=True)
        rows = []
        for m in months:
            r = typed.get(m)
            rows.append({"month": m,
                         "cbr": float(r.cbr) if r and r.cbr is not None else None,
                         "tbill_91": float(r.tbill_91) if r and r.tbill_91 is not None else None,
                         "treasury_91d": treasury.get(m),
                         "profits_cbr": cbr.get(m),
                         "updated_by": r.updated_by if r else None})
        return Response({"rows": rows, "from_run": bool(run),
                         "computed_at": (meta.get("computed_at") if meta else None)})

    def post(self, request):
        rows = request.data.get("rates")
        if not isinstance(rows, list):
            return Response({"detail": "Send {\"rates\": [{\"month\": \"YYYY-MM\", \"cbr\": ..., "
                                       "\"tbill_91\": ...}]}."}, status=400)
        errors, clean = [], []
        for i, r in enumerate(rows, start=1):
            try:
                month = datetime.datetime.strptime(str(r.get("month", "")).strip()[:7], "%Y-%m").date()
            except ValueError:
                errors.append("Row {}: month must be YYYY-MM".format(i))
                continue
            try:
                clean.append((month, _rate(r.get("cbr")), _rate(r.get("tbill_91"))))
            except ValueError as exc:
                errors.append("Row {} ({}): {}".format(i, month.strftime("%Y-%m"), exc))
        if errors:
            return Response({"detail": "; ".join(errors[:20])}, status=400)
        who = _who(request)
        saved = removed = 0
        for month, cbr, tb in clean:
            if cbr is None and tb is None:
                removed += MarketRate.objects.filter(month=month).delete()[0]
                continue
            MarketRate.objects.update_or_create(month=month, defaults={"cbr": cbr, "tbill_91": tb,
                                                                       "updated_by": who})
            saved += 1
        return Response({"saved": saved, "removed": removed, "months": MarketRate.objects.count()})
