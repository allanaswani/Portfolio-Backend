from rest_framework import generics, status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated

from core.permissions import AdministrationWrites
from rest_framework.response import Response
from rest_framework.views import APIView
from drf_spectacular.utils import extend_schema
import django_filters.rest_framework

from core.pagination import StandardPagination
from .models import (
    ScKpi, ScRole, ScRoleKpiMapping, ScEmployeePerformanceActual,
    ScEmployeeMonthlyPerformance,
)
from .serializers import (
    ScKpiSerializer, ScRoleSerializer, ScRoleKpiMappingSerializer,
    ScEmployeePerformanceActualSerializer, ScEmployeeMonthlyPerformanceSerializer,
    RunScorecardSerializer,
)
from .services import EmployeeMonthlyPerformanceService, MissingEmployeeActualService

_TAG = "Scorecard Automation"


@extend_schema(tags=[_TAG])
class ScKpiListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = ScKpiSerializer
    pagination_class = StandardPagination
    filter_backends = [django_filters.rest_framework.DjangoFilterBackend]
    filterset_fields = ["kpi_code", "kpi_calculation_mode", "is_active"]
    queryset = ScKpi.objects.all()


@extend_schema(tags=[_TAG])
class ScKpiDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = ScKpiSerializer
    queryset = ScKpi.objects.all()


@extend_schema(tags=[_TAG])
class ScRoleListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = ScRoleSerializer
    pagination_class = StandardPagination
    filter_backends = [django_filters.rest_framework.DjangoFilterBackend]
    filterset_fields = ["role_code", "role_type", "is_active"]
    queryset = ScRole.objects.all()


@extend_schema(tags=[_TAG])
class ScRoleDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = ScRoleSerializer
    queryset = ScRole.objects.all()


@extend_schema(tags=[_TAG])
class ScRoleKpiMappingListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = ScRoleKpiMappingSerializer
    pagination_class = StandardPagination
    filter_backends = [django_filters.rest_framework.DjangoFilterBackend]
    filterset_fields = ["role_code", "kpi_code", "plan_category", "is_bonus"]
    queryset = ScRoleKpiMapping.objects.all()


@extend_schema(tags=[_TAG])
class ScRoleKpiMappingDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = ScRoleKpiMappingSerializer
    queryset = ScRoleKpiMapping.objects.all()


@extend_schema(tags=[_TAG])
class ScEmployeePerformanceActualListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = ScEmployeePerformanceActualSerializer
    pagination_class = StandardPagination
    filter_backends = [django_filters.rest_framework.DjangoFilterBackend]
    filterset_fields = ["sales_code", "kpi_code", "eom_date"]
    queryset = ScEmployeePerformanceActual.objects.all()


@extend_schema(tags=[_TAG])
class ScEmployeePerformanceActualDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = ScEmployeePerformanceActualSerializer
    queryset = ScEmployeePerformanceActual.objects.all()


@extend_schema(tags=[_TAG])
class ScEmployeeMonthlyPerformanceListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = ScEmployeeMonthlyPerformanceSerializer
    pagination_class = StandardPagination
    filter_backends = [django_filters.rest_framework.DjangoFilterBackend]
    filterset_fields = ["sales_code", "role_code", "kpi_code", "eom_date"]
    queryset = ScEmployeeMonthlyPerformance.objects.all()


@extend_schema(tags=[_TAG])
class RefreshMissingActualsView(APIView):
    """Recompute which (employee, KPI) actuals are missing for a month."""
    permission_classes = [IsAuthenticated, AdministrationWrites]

    def post(self, request):
        eom_date = request.data.get("eom_date")
        if not eom_date:
            return Response({"detail": "eom_date is required."}, status=status.HTTP_400_BAD_REQUEST)
        records = MissingEmployeeActualService.update_missing_actuals_for_month(eom_date)
        return Response({"eom_date": eom_date, "missing_count": len(records)})


@extend_schema(tags=[_TAG], request=RunScorecardSerializer)
class RunMonthlyScorecardView(APIView):
    """
    Generate the monthly scorecard (scored EmployeeMonthlyPerformance rows) for a
    scope of employees: all / a single employee / a department / a current role.
    Fails if there are unresolved missing actuals for the targeted employees.
    """
    permission_classes = [IsAuthenticated, AdministrationWrites]

    def post(self, request):
        payload = RunScorecardSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data
        eom_date = data["eom_date"].replace(day=1).isoformat()
        scope = data["scope"]

        svc = EmployeeMonthlyPerformanceService
        try:
            if scope == "employee":
                if not data.get("sales_code"):
                    return Response({"detail": "sales_code is required for scope=employee."}, status=400)
                result = svc.run_monthly_kpi_scorecard_for_employee(data["sales_code"], eom_date)
            elif scope == "department":
                if not data.get("department"):
                    return Response({"detail": "department is required for scope=department."}, status=400)
                result = svc.run_monthly_kpi_scorecard_by_department(data["department"], eom_date)
            elif scope == "role":
                if not data.get("role_code"):
                    return Response({"detail": "role_code is required for scope=role."}, status=400)
                result = svc.run_monthly_kpi_scorecard_by_current_role(data["role_code"], eom_date)
            else:
                result = svc.run_monthly_kpi_scorecard(eom_date)
        except Exception as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(result)


# ─────────────────────────────────────────────────────────────────────────────
# Loading the workbooks
# ─────────────────────────────────────────────────────────────────────────────


def _may_load(user):
    """Loading everybody's figures is an administrator's action.

    An RM reads their own card and changes nothing on it, so this is the only
    gate the scorecard needs: it is not per-module RBAC, it is "may this person
    rewrite what 91 people are measured on".
    """
    return bool(user and user.is_authenticated
                and (user.is_superuser or user.is_staff
                     or user.groups.filter(name__in=("staff_mgt", "Management")).exists()))


def _may_set_figures(user):
    """May this person type in what everybody is measured on?

    Tighter than ``_may_load`` on purpose. That one accepts ``is_staff``, and
    ``is_staff`` is legacy noise in this estate - a great many accounts carry
    it for reasons that have nothing to do with administering scorecards. A
    screen that sets the figures people are paid on needs a real signal, so
    this takes a superuser or membership of an administration group and
    nothing else.

    ``_may_load`` is left alone rather than tightened, because the workbook
    uploads behind it are in use and locking somebody out of a working screen
    to make a point about a flag would be the wrong trade.
    """
    return bool(
        user and user.is_authenticated
        and (user.is_superuser
             or user.groups.filter(
                 name__in=("staff_mgt", "Management", "hr")).exists()))


def _may_view_figures(user):
    """May this person OPEN an Administration scorecard screen? Those who may
    set the figures, and the read-only administrator (``admin_viewer``), whose
    every save is still refused by ``_may_set_figures``."""
    from core.permissions import is_admin_viewer
    return _may_set_figures(user) or is_admin_viewer(user)


def _month_asked_for(request):
    """``?month=YYYY-MM`` -> that month's LAST day, or ``(None, None)``.

    Returns ``(None, Response)`` when the month cannot be used, so the caller
    reports it rather than quietly serving the wrong period.

    A month that has not finished is refused. A card for the month you are
    standing in shows a handful of days of actuals against a target
    pro-rated to the same handful - arithmetically consistent and completely
    misleading, because the warehouse feeds land in arrears.
    """
    import calendar
    import datetime

    raw = str(request.query_params.get("month") or "").strip()
    if not raw:
        return None, None

    try:
        year, month = raw.split("-")
        first = datetime.date(int(year), int(month), 1)
    except (ValueError, TypeError):
        return None, Response(
            {"month": f"{raw!r} is not a month. Use YYYY-MM, e.g. 2026-09."},
            status=status.HTTP_400_BAD_REQUEST)

    last = first.replace(
        day=calendar.monthrange(first.year, first.month)[1])
    if last >= datetime.date.today():
        return None, Response(
            {"month": f"{first:%B %Y} has not closed yet. A card can only be "
                      f"built for a month that has finished, because the "
                      f"figures arrive in arrears."},
            status=status.HTTP_400_BAD_REQUEST)
    return last, None


class _WorkbookUploadView(APIView):
    """Shared shape: read and report first, write only when asked.

    Two steps on purpose. The first upload reads the file and says what it
    found, writing nothing; only a second call with ``apply=true`` saves. These
    files set what every RM is measured on, and an import that silently
    replaced them would be worse than no import.
    """

    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]
    MAX_BYTES = 40 * 1024 * 1024
    SUFFIXES = (".xlsx", ".xlsm", ".xlsb")

    def _file(self, request):
        upload = request.FILES.get("file")
        if upload is None:
            return None, Response({"file": "Choose the workbook first."}, status=400)
        if not upload.name.lower().endswith(self.SUFFIXES):
            return None, Response(
                {"file": f"{upload.name} is not an Excel workbook. Save it as "
                         f".xlsx and try again."}, status=400)
        if upload.size > self.MAX_BYTES:
            return None, Response(
                {"file": f"That file is {upload.size / 1024 / 1024:.1f} MB; the "
                         f"limit is {self.MAX_BYTES // 1024 // 1024} MB."}, status=400)
        return upload, None

    @staticmethod
    def _asked_to_apply(request):
        return str(request.data.get("apply", "")).lower() in ("1", "true", "yes")


@extend_schema(tags=[_TAG])
class ScorecardSchemeUploadView(_WorkbookUploadView):
    """The Scheme scorecards for every month the actuals workbook holds: the
    desk's template (``template``, for its List roster) and the actuals
    workbook (``actuals``). ``month`` limits it to one.

    Computed exactly as the template computes them - see
    ``staff_management.scheme_cards``. Reports every card first; writes only
    with ``apply=true``.
    """

    def post(self, request):
        import datetime

        import openpyxl

        from apps.staff_management import scheme_cards as sc

        if not _may_load(request.user):
            return Response(
                {"detail": "Only an administrator can load the Scheme cards."},
                status=403)

        files = {}
        for field in ("template", "actuals"):
            upload = request.FILES.get(field)
            if upload is None:
                return Response({field: f"Choose the {field} workbook."},
                                status=400)
            if not upload.name.lower().endswith(self.SUFFIXES):
                return Response({field: f"{upload.name} is not an Excel "
                                        f"workbook."}, status=400)
            if upload.size > self.MAX_BYTES:
                return Response({field: f"{upload.name} is over "
                                        f"{self.MAX_BYTES // 1024 // 1024} MB."},
                                status=400)
            files[field] = upload

        # The Banca DSR workbook comes through the same screen: two workbooks,
        # the desk's template and its actuals, scored exactly as the template.
        try:
            formulas = openpyxl.load_workbook(files["template"], data_only=False)
        except Exception as exc:  # noqa: BLE001
            return Response({"detail": f"Those workbooks could not be read: {exc}"},
                            status=400)
        from apps.staff_management import banca_cards as bc

        if bc.is_banca_template(formulas):
            for f in files.values():
                f.seek(0)
            return self._banca(request, formulas, files)
        files["template"].seek(0)

        try:
            template = openpyxl.load_workbook(files["template"], data_only=True,
                                              read_only=True)
            actuals = openpyxl.load_workbook(files["actuals"], data_only=True,
                                             read_only=True)
            # EVERY month the actuals workbook holds is computed and stored,
            # so any month can be opened afterwards - one load, not one load
            # per month. ``month`` limits it to one. It used to be a single
            # required month that the screen pre-filled with LAST month, so
            # June workbooks were stored as September and Dennis Kimathi's
            # 77.3% card showed 15%; a month with no figures is now refused.
            period = sc.template_period(template)
            year = period.year if period else datetime.date.today().year
            only = None
            raw = str(request.data.get("month", "")).strip()
            if raw:
                try:
                    asked = datetime.datetime.strptime(raw[:7], "%Y-%m").date()
                except ValueError:
                    return Response({"month": "Which month? e.g. 2026-06"},
                                    status=400)
                year, only = asked.year, asked.month
            by_month, unplaced = sc.compute_months(
                template, actuals,
                lambda m: sc.loaded_figures(datetime.date(year, m, 1)),
                only=only, year=year)
        except sc.SchemeCardError as exc:
            return Response({"detail": str(exc)}, status=400)
        except Exception as exc:  # noqa: BLE001 - the message is for the reader
            return Response({"detail": f"Those workbooks could not be read: "
                                       f"{exc}"}, status=400)

        def row(person, result):
            total = result["total"]
            return {
                "sales_code": person.sales_code, "name": person.name,
                "card": person.sheet, "joined": person.joined,
                "total": total if isinstance(total, float) else None,
                "total_error": total if isinstance(total, str) else "",
                "empty_lines": sum(1 for ln in result["lines"]
                                   if ln.get("empty")),
                "not_loaded": [ln["kpi"] for ln in result["lines"]
                               if ln["score"] is None
                               and ln["weighted"] is None],
            }

        months = [{"month": datetime.date(year, m, 1).isoformat(),
                   "cards": [row(p, r) for p, r in cards]}
                  for m, cards in by_month.items()]
        body = {
            "applied": False,
            "template_month": period.isoformat() if period else None,
            "months": months,
            "not_placed": [{"row": n, "name": name, "role": role}
                           for n, name, role in unplaced],
        }
        if not self._asked_to_apply(request):
            return Response(body)

        who = (request.user.get_full_name() or request.user.username).strip()
        body["saved"] = sum(
            sc.store(cards, datetime.date(year, m, 1), loaded_by=who)
            for m, cards in by_month.items())
        body["applied"] = True
        # The desk's drawdown list: what the live disbursement proof places by.
        from apps.staff_management import scheme_live_feeds

        body["drawdown_list_rows"] = scheme_live_feeds.capture(actuals, who)
        return Response(body, status=201)

    def _banca(self, request, formulas, files):
        """The Banca DSR template and the insurance actuals workbook → every
        month's cards, each checked against the desk's own monthly_summary
        score; any card that differs refuses the whole load."""
        import datetime

        import openpyxl

        from apps.staff_management import banca_cards as bc

        try:
            values = openpyxl.load_workbook(files["template"], data_only=True)
            template = bc.read_template(formulas, values)
            actuals = bc.read_actuals(openpyxl.load_workbook(files["actuals"],
                                                             data_only=True))
            only = None
            raw = str(request.data.get("month", "")).strip()
            if raw:
                try:
                    asked = datetime.datetime.strptime(raw[:7], "%Y-%m").date()
                except ValueError:
                    return Response({"month": "Which month? e.g. 2026-10"}, status=400)
                only = asked.month
            by_month, mismatches = bc.compute_months(
                template, actuals, bc.desk_scores(values), only=only)
        except bc.BancaCardError as exc:
            return Response({"detail": str(exc)}, status=400)
        except Exception as exc:  # noqa: BLE001 - the message is for the reader
            return Response({"detail": f"Those workbooks could not be read: {exc}"},
                            status=400)
        year = template["year"]
        compared = sum(1 for cards in by_month.values() for _p, c in cards
                       if c.get("desk_score") is not None)
        body = {
            "applied": False, "book": "banca",
            "template_month": (datetime.date(year, int(template["month_count"]), 1)
                               .isoformat() if bc._num(template["month_count"]) else None),
            "months": [{"month": datetime.date(year, m, 1).isoformat(),
                        "cards": [{"sales_code": p.sales_code, "name": p.name,
                                   "card": "BANCA DSR", "joined": p.joined or 0,
                                   "total": c["total"], "total_error": "",
                                   "desk_score": c.get("desk_score"),
                                   "empty_lines": sum(1 for ln in c["lines"]
                                                      if ln.get("empty") and ln["weight"]),
                                   "not_loaded": []}
                                  for p, c in cards]}
                       for m, cards in by_month.items()],
            "not_placed": [],
            "desk_check": {"compared": compared, "differ": len(mismatches),
                           "differences": mismatches},
        }
        if mismatches:
            body["detail"] = (f"{len(mismatches)} card(s) do not give the score the "
                              f"desk's monthly_summary records, so nothing can be "
                              f"stored: " + "; ".join(mismatches[:5]))
            return Response(body, status=400)
        if not self._asked_to_apply(request):
            return Response(body)
        who = (request.user.get_full_name() or request.user.username).strip()
        body["saved"] = sum(bc.store(cards, datetime.date(year, m, 1), loaded_by=who)
                            for m, cards in by_month.items())
        body["applied"] = True
        return Response(body, status=201)


@extend_schema(tags=[_TAG])
class ScorecardActualsUploadView(_WorkbookUploadView):
    """Load one review month of the RM actuals workbook.

    On apply it also runs the scorecard for that month, so nobody has to
    remember a second step - the point of this screen is that the RM's card is
    up to date, not that a table got written.
    """

    def post(self, request):
        from datetime import datetime

        from apps.staff_management.scorecard_ingest import apply_actuals, read_actuals

        if not _may_load(request.user):
            return Response(
                {"detail": "Only an administrator can load the actuals."}, status=403)

        upload, bad = self._file(request)
        if bad is not None:
            return bad

        raw_month = str(request.data.get("eom_date", "")).strip()
        if not raw_month:
            return Response(
                {"eom_date": "Which month are these actuals for? e.g. 2026-08-01"},
                status=400)
        try:
            month = datetime.strptime(raw_month[:10], "%Y-%m-%d").date().replace(day=1)
        except ValueError:
            return Response(
                {"eom_date": f"{raw_month!r} is not a date. Use YYYY-MM-DD."},
                status=400)

        definitions = list(ScKpi.objects.filter(is_active=True))
        if not definitions:
            return Response(
                {"detail": "No KPIs are configured yet, so there is nothing to "
                           "read the workbook for."}, status=400)

        try:
            # The rosters, so a row whose SALES CODE CELL IS BLANK still
            # reaches its owner by name. Nine people in the sales template -
            # Anna Amasinde, Simon Waruingi, John Gichuki, Jane Imana and
            # five more, every one of them a head - have figures and no code,
            # and without this every figure of theirs is read and discarded.
            from apps.staff_management.cx_metrics import roster_names

            result = read_actuals(upload, month, definitions,
                                  names=roster_names())
        except Exception as exc:  # noqa: BLE001 - the message is for the reader
            return Response(
                {"file": f"That workbook could not be read: {exc}"}, status=400)

        found = {}
        for row in result.rows:
            found[row.kpi_code] = found.get(row.kpi_code, 0) + 1

        body = {
            "applied": False,
            "month": month.isoformat(),
            "figures": result.total,
            "people": result.people,
            "sheets_read": result.sheets_seen,
            "by_kpi": [{"kpi_code": k, "figures": n}
                       for k, n in sorted(found.items())],
            "not_configured": result.skipped,
            "could_not_read": result.unreadable,
            # People with figures and no sales code whose name no roster
            # matched either. Reported rather than dropped: these are real
            # figures and the only thing missing is one cell, which somebody
            # can fill in a minute once they know whose it is.
            "no_sales_code": [
                {"sheet": sheet, "row": row_number, "name": person,
                 "role": role, "figures": many}
                for sheet, row_number, person, role, many in result.unkeyed],
            "warnings": result.warnings,
        }

        if not self._asked_to_apply(request):
            return Response(body)

        who = (request.user.get_full_name() or request.user.username).strip()
        body["saved"] = apply_actuals(result, month, changed_by=who)
        body["applied"] = True

        # The live cards read the loaded figures directly; the old monthly
        # run is a stored snapshot beside them and is slow. A screen loading
        # January to August in one go asks to skip it rather than run it
        # eight times inside one request.
        if str(request.data.get("run", "true")).lower() in ("0", "false",
                                                             "no"):
            body["scorecard_run"] = False
            return Response(body, status=201)

        # And score it, so the card is current without a second action.
        try:
            EmployeeMonthlyPerformanceService.run_monthly_kpi_scorecard(
                month.isoformat())
            body["scorecard_run"] = True
        except Exception as exc:  # noqa: BLE001
            body["scorecard_run"] = False
            body["scorecard_error"] = str(exc)
        return Response(body, status=201)


@extend_schema(tags=[_TAG])
class ScorecardAllocationUploadView(_WorkbookUploadView):
    """Load the per-person targets from the scorecard workbook.

    Yearly rather than monthly: these are the numbers each RM is set for the
    year, and they come off the "Summary Allocation" sheet.
    """

    def post(self, request):
        from apps.staff_management.scorecard_ingest import (
            apply_allocation, apply_roster, read_allocation, read_roster)

        if not _may_load(request.user):
            return Response(
                {"detail": "Only an administrator can load the targets."}, status=403)

        upload, bad = self._file(request)
        if bad is not None:
            return bad

        raw_year = str(request.data.get("year", "")).strip()
        if not raw_year.isdigit():
            return Response(
                {"year": "Which performance year are these targets for? e.g. 2026"},
                status=400)
        year = int(raw_year)

        sheet = str(request.data.get("sheet", "")).strip() or "Summary Allocation"
        definitions = list(ScKpi.objects.filter(is_active=True)
                           .exclude(allocation_column=""))
        if not definitions:
            return Response(
                {"detail": "No KPI takes a per-person target yet, so there is "
                           "nothing to read the allocation sheet for."}, status=400)
        try:
            rows, warnings = read_allocation(upload, definitions, sheet)
        except Exception as exc:  # noqa: BLE001
            return Response(
                {"file": f"That workbook could not be read: {exc}"}, status=400)

        people = len({r["sales_code"] for r in rows})
        by_kpi = {}
        for row in rows:
            by_kpi[row["kpi_code"]] = by_kpi.get(row["kpi_code"], 0) + 1

        # The KPI's real name, so the screen stops inventing one from the
        # code. Title-casing `reduce_p_l_provisions_nill_provisions_loan_loss`
        # gives "Reduce P L Provisions Nill Provisions Loan Loss", and
        # `commercial_trade_group_synergies_23_0` gives "Commercial Trade
        # Group Synergies 23 0" - which is the group heading migration 0053
        # renamed away from, reappearing on a different screen because this
        # one never asked for the name.
        named = {k.kpi_code: (k.kpi_name or "").strip()
                 for k in ScKpi.objects.filter(kpi_code__in=by_kpi)}

        # The same workbook carries the roster, and the engine cannot score
        # anybody whose role it does not know - so both are loaded together
        # rather than leaving a second upload to be remembered.
        try:
            roster, roster_warnings = read_roster(upload)
        except Exception as exc:  # noqa: BLE001
            roster, roster_warnings = [], [f"List: could not be read: {exc}"]

        body = {
            "applied": False,
            "year": year,
            "targets": len(rows),
            "people": people,
            "by_kpi": [{"kpi_code": k, "kpi_name": named.get(k) or k,
                        "people": n}
                       for k, n in sorted(by_kpi.items())],
            "roster": len(roster),
            "roles": sorted({r["role"] for r in roster}),
            "warnings": warnings + roster_warnings,
        }
        if not self._asked_to_apply(request):
            return Response(body)

        who = (request.user.get_full_name() or request.user.username).strip()
        body["saved"] = apply_allocation(
            rows, year, source_label=upload.name, changed_by=who)

        # The roster is loaded alongside, and must not be able to lose the
        # targets. It could: an unwritable roster row raised out of this view
        # as a bare 500, and the 2,822 targets that had just read perfectly
        # went with it - the page said "Server Error (500)" and nobody could
        # tell that half the work had succeeded.
        #
        # The targets are already committed by the line above, so a roster
        # failure is reported beside them rather than thrown.
        try:
            body["roster_saved"] = apply_roster(roster, year, changed_by=who)
        except Exception as exc:  # noqa: BLE001
            body["roster_saved"] = {"error": str(exc)}
            body["warnings"] = body.get("warnings", []) + [
                f"The targets were saved. The roster was not: {exc}"]

        body["applied"] = True
        return Response(body, status=201)


@extend_schema(tags=[_TAG])
class ScorecardCardView(APIView):
    """The signed-in person's scorecard, shaped like the card they are sent.

    One call rather than three, because the page is one document: a header, the
    KPI lines grouped by perspective, and a total. Splitting it would mean the
    browser deciding how a scorecard is laid out, and the layout is not the
    browser's to decide.

    Scoped to the caller, and to the caller only: there is no ``sales_code``
    parameter to forget to check. A manager looking at somebody else is a
    different screen with a different gate.

    **Who the caller is** is resolved by
    ``live_scorecard.resolve_sales_code_for_user`` rather than by
    ``Profile.sales_code`` alone. That field is set for people who carry a
    sales book and for nobody else, so the 101 back-office people seeded onto
    cards by migration 0032 - the BOMs, the CSOs, the tellers, the RBO team
    leaders - all had a configured card and no way to open it.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        from datetime import date

        from apps.portfolio.models import Profile
        from apps.staff_management.models import (
            EmployeeRoleHistory, StaffEmployeeData)

        from apps.staff_management.live_scorecard import (
            no_card_for_user, resolve_sales_code_for_user)

        profile = Profile.objects.filter(user_id=request.user.id).first()
        sales_code, how = resolve_sales_code_for_user(request.user, profile)
        if not sales_code:
            # Everything that was tried is named. "Your profile has no sales
            # code" sent every back-office card holder to the wrong place -
            # their card was fine, and so was their profile; what was missing
            # was any link at all between the account and a roster row.
            return Response(no_card_for_user(request.user, profile))

        # ``?month=YYYY-MM`` builds the card FOR that month: the warehouse
        # asked for that closing, the targets pro-rated to that date, the
        # loaded figures read for that month.
        #
        # This view ignored the parameter entirely and always built the live
        # card, while download/ and card-for/ honoured it. So the month picker
        # on the page moved the downloaded workbook and left the card on
        # screen untouched - "I go to other months and nothing changes", which
        # is exactly what it did.
        month, bad = _month_asked_for(request)
        if bad is not None:
            return bad

        # Built from what the system already holds - the DMC roster for the
        # role and the targets, the warehouse for the actuals - so the card
        # exists without anybody uploading or running anything, and moves when
        # the warehouse moves. A stored run, if there is one, is a snapshot of
        # a closed month and is offered alongside rather than instead.
        from apps.staff_management.live_scorecard import build_card

        try:
            live = build_card(sales_code, profile, as_at=month)
        except Exception as exc:  # noqa: BLE001 - a broken read must not blank the page
            live = {"has_card": False, "reason": "live_failed",
                    "sales_code": sales_code,
                    "detail": f"Your card could not be computed: {exc}"}
        if live.get("has_card"):
            # Whether this month's card has been signed, and by whom. The page
            # needs it to know whether to offer the signature or show it, and
            # a signed card must not quietly present different figures from the
            # ones on the signed copy.
            from apps.staff_management.scorecard_signoff import period_for
            from .models import ScorecardSignoff

            # The signature belongs to the month being LOOKED AT, not to the
            # month that happens to have closed today. Reading the current
            # period against a card built for July would show July's figures
            # under September's signature.
            period = (f"{month.year:04d}-{month.month:02d}" if month
                      else period_for())
            signoff = ScorecardSignoff.objects.filter(
                sales_code=sales_code, period=period).first()
            live["signoff"] = _signoff_payload(signoff)
            live["signoff_period"] = period
            if signoff and signoff.signed_at and signoff.card:
                # Signed: serve the copy that was signed, and say so. Showing
                # live figures under a signature would mean the screen and the
                # signed document disagree.
                signed = dict(signoff.card)
                signed["live"] = False
                signed["signoff"] = live["signoff"]
                signed["signoff_period"] = period
                signed["matched_by"] = how
                signed["month"] = month.isoformat() if month else None
                signed["someone_elses_card"] = _is_someone_elses(
                    request.user, sales_code)
                return Response(signed)
            live["matched_by"] = how
            live["month"] = month.isoformat() if month else None
            live["someone_elses_card"] = _is_someone_elses(request.user, sales_code)
            return Response(live)

        rows = list(ScEmployeeMonthlyPerformance.objects
                    .filter(sales_code=sales_code)
                    .order_by("-eom_date", "kpi_order"))
        if not rows:
            # Nothing live and nothing stored: say which of the two failed,
            # since they are different problems.
            if live.get("reason"):
                return Response(live)
            role = EmployeeRoleHistory.objects.filter(
                sales_code=sales_code,
                start_date__lte=date.today(), end_date__gte=date.today()).first()
            if role is not None:
                reason, detail = "not_run", (
                    "Your card has not been generated yet. It is produced when "
                    "the month's actuals are loaded.")
            elif not EmployeeRoleHistory.objects.exists():
                # Nobody has a role, so this is not about this person. Saying
                # "you are not on a roster" to all 91 people on a roster they
                # ARE on is an accusation the tool is in no position to make.
                reason, detail = "roster_not_loaded", (
                    "The scorecard roster has not been loaded into the tool "
                    "yet, so no cards exist for anybody. Nothing is wrong with "
                    "your profile.")
            else:
                reason, detail = "no_role", (
                    "The roster is loaded but does not list your sales code, "
                    "so no card applies to you. Administration can check it "
                    "against the scorecard workbook.")
            return Response({"has_card": False, "reason": reason,
                             "detail": detail, "sales_code": sales_code})

        latest = rows[0].eom_date
        lines = [r for r in rows if r.eom_date == latest]

        staff = StaffEmployeeData.objects.filter(sales_code=sales_code).first()
        role = EmployeeRoleHistory.objects.filter(
            sales_code=sales_code, start_date__lte=latest).order_by("-start_date").first()
        role_name = ""
        if role:
            found = ScRole.objects.filter(role_code=role.role_code).first()
            role_name = found.role_name if found else role.role_code

        # Grouped the way the card groups them, in the order they are scored.
        perspectives, seen = [], {}
        for line in lines:
            name = line.mapping_category or "Other"
            if name not in seen:
                seen[name] = {"perspective": name, "weight": 0.0, "lines": []}
                perspectives.append(seen[name])
            bucket = seen[name]
            bucket["weight"] += float(line.kpi_weight or 0)
            bucket["lines"].append({
                "kpi_order": line.kpi_order,
                "kpi_code": line.kpi_code,
                "kpi_name": line.kpi_name,
                "measure_of_success": line.kpi_description,
                "weight": float(line.kpi_weight or 0),
                "prev_year_value": line.prev_year_value,
                "target": line.kpi_target,
                "curr_year_value": line.curr_year_value,
                "ytd_target": line.ytd_target,
                "ytd_actual": line.ytd_actual,
                "score": line.ytd_score,
                "weighted_score": line.ytd_weighted_score,
                "notes": line.notes,
            })

        total = sum(float(line.ytd_weighted_score or 0) for line in lines)

        # What the desk has not been able to configure yet, named rather than
        # left as a silently missing row - an RM who cannot see why a line is
        # absent assumes the tool lost it.
        pending = list(
            ScKpi.objects.filter(is_active=False)
            .exclude(not_configured_reason="")
            .values("kpi_code", "kpi_name", "not_configured_reason")[:40])

        return Response({
            "has_card": True,
            "staff": {
                "sales_code": sales_code,
                "name": (staff.staff_name if staff else "")
                        or (request.user.get_full_name() or request.user.username),
                "title": role_name or (staff.job_title if staff else ""),
                "branch": (staff.staff_unit if staff else "") or (
                    profile.branch if profile else ""),
            },
            "period": {"eom_date": latest, "label": latest.strftime("%B %Y")},
            "performance_score": round(total, 4),
            "perspectives": perspectives,
            "lines": len(lines),
            "not_configured": pending,
        })


# ── Signing and downloading a card ───────────────────────────────────────────


@extend_schema(tags=[_TAG])
class ScorecardHolderView(APIView):
    """Does the signed-in person hold a card at all? -> ``{holds_card, ...}``.

    The home screen asks this to decide whether to show a "My Scorecard"
    tile. "My Scorecard" was only ever a link on the RM, TL and Branch
    menus, and a teller, CSO or BOM is in none of those groups - so the 41
    tellers had a configured card, were recognised by my-card/, and had no
    link anywhere that reached it. They signed in to Customer 360 and nothing
    else.

    Only who the person is and which card they hold: no figures, so it is
    cheap enough to ask on every visit to home, unlike my-card/ itself.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        from apps.portfolio.models import Profile
        from apps.staff_management.live_scorecard import (
            resolve_person, resolve_sales_code_for_user)

        profile = Profile.objects.filter(user_id=request.user.id).first()
        code, _how = resolve_sales_code_for_user(request.user, profile)
        person = resolve_person(code) if code else None
        # A roster row with no card role is somebody the cards do not cover:
        # offering them "My Scorecard" only leads to a page saying so.
        if person is None or not person.role_code:
            return Response({"holds_card": False})
        return Response({
            "holds_card": True,
            "sales_code": person.sales_code,
            "role_code": person.role_code,
            "role_name": (ScRole.objects.filter(role_code=person.role_code)
                          .values_list("role_name", flat=True).first()
                          or person.role_code),
        })


def _own_sales_code(request):
    """The caller's own sales code, or "". Never taken from the request body:
    a card belongs to one person and there is no parameter to forget to check.

    ``Profile.sales_code`` first, then the identifiers the estate holds for
    somebody who carries no sales book - see
    ``live_scorecard.resolve_sales_code_for_user``. Every Team Leader, BOM,
    CSO and teller seeded onto a card by migration 0032 had a card and no way
    to reach it, because the profile field nobody fills in for them was the
    only thing that was ever consulted.
    """
    code, _how = _own_sales_code_and_how(request)
    return code


def _own_sales_code_and_how(request):
    """``(sales_code, how)`` - the code and the identifier that found it.

    The card says which one answered, because "we matched you on your work
    e-mail" is the difference between somebody trusting the card in front of
    them and wondering whose it is.
    """
    from apps.portfolio.models import Profile
    from apps.staff_management.live_scorecard import resolve_sales_code_for_user

    profile = Profile.objects.filter(user_id=request.user.id).first()
    return resolve_sales_code_for_user(request.user, profile)


def _is_someone_elses(user, sales_code):
    from apps.staff_management.live_scorecard import is_someone_elses_card

    return is_someone_elses_card(user, sales_code)


def _refuse_if_someone_elses(request, sales_code, doing):
    """A signature or a mail says the holder did it, so it cannot come from an
    account that only carries their code for checking. → a 403 response or None."""
    if not _is_someone_elses(request.user, sales_code):
        return None
    return Response(
        {"detail": f"This card belongs to the person named on it. You can check "
                   f"it, but only they can {doing} it."},
        status=status.HTTP_403_FORBIDDEN)


def _signoff_payload(signoff):
    if signoff is None:
        return None
    return {
        "period": signoff.period,
        "signed": bool(signoff.signed_at),
        "signed_by": signoff.signed_by_name,
        "signed_at": signoff.signed_at.isoformat() if signoff.signed_at else None,
        "owner_comment": signoff.owner_comment,
        "manager_signed": bool(signoff.manager_signed_at),
        "manager_signed_by": signoff.manager_signed_by_name,
        "manager_signed_at": (signoff.manager_signed_at.isoformat()
                              if signoff.manager_signed_at else None),
        "manager_comment": signoff.manager_comment,
        "performance_score": signoff.performance_score,
        "fully_signed": signoff.is_fully_signed,
        # So the page can say "you withdrew this on the 9th" rather than
        # showing an unsigned card with no explanation of why the signature
        # somebody remembers making has gone.
        "withdrawn": bool(signoff.withdrawn_at),
        "withdrawn_at": (signoff.withdrawn_at.isoformat()
                         if signoff.withdrawn_at else None),
        "withdrawn_by": signoff.withdrawn_by_name,
        "withdrawn_reason": signoff.withdrawn_reason,
    }


@extend_schema(tags=[_TAG])
class ScorecardSignView(APIView):
    """Sign your own card, or counter-sign as the line manager.

    Signing FREEZES the card. The live figures move every night, so a
    signature against them would attest to a document that reads differently an
    hour later; what is stored is the card as it was at the moment of signing,
    and that copy is what the download renders from afterwards.

    ``role=owner`` (the default) signs your own card. ``role=manager``
    counter-signs somebody else's, and is accepted only from the person the
    DMC roster names as their team leader — matched on name, because the roster
    records a line manager's NAME and not their user account.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request):
        from django.utils import timezone

        from apps.staff_management.live_scorecard import build_card, roster_row
        from apps.staff_management.scorecard_signoff import period_for
        from .models import ScorecardSignoff

        role = str(request.data.get("role") or "owner").strip().lower()
        comment = str(request.data.get("comment") or "").strip()
        signer = (request.user.get_full_name() or request.user.username).strip()

        if role == "owner":
            sales_code = _own_sales_code(request)
            if not sales_code:
                return Response(
                    {"detail": "Your profile has no sales code, so there is no "
                               "card to sign."},
                    status=status.HTTP_400_BAD_REQUEST)
            refused = _refuse_if_someone_elses(request, sales_code, "sign")
            if refused is not None:
                return refused
        else:
            sales_code = str(request.data.get("sales_code") or "").strip()
            if not sales_code:
                return Response(
                    {"detail": "sales_code is required to counter-sign."},
                    status=status.HTTP_400_BAD_REQUEST)
            row = roster_row(sales_code)
            # Either of the roster's two manager columns - see
            # live_scorecard.team_leader_of. Reading one and stopping is how
            # nobody can counter-sign anything.
            from apps.staff_management.live_scorecard import team_leader_of

            from apps.staff_management.reporting_lines import is_direct_report

            named = team_leader_of(row).strip().lower()
            # A manager signs the people the roster or a workbook's reporting
            # lines say are theirs. Anyone else counter-signing would make the
            # second signature worthless.
            if (not request.user.is_superuser and named != signer.lower()
                    and not is_direct_report(request.user, sales_code)):
                return Response(
                    {"detail": f"{sales_code} is not on your team, so you "
                               f"cannot counter-sign their card."},
                    status=status.HTTP_403_FORBIDDEN)

        card = build_card(sales_code)
        if not card.get("has_card"):
            return Response(card, status=status.HTTP_400_BAD_REQUEST)

        period = period_for()
        signoff, _ = ScorecardSignoff.objects.get_or_create(
            sales_code=sales_code, period=period)

        if role == "owner":
            # The owner's signature is what fixes the figures. A manager
            # counter-signing must not quietly re-freeze a different set.
            signoff.card = card
            signoff.performance_score = card.get("performance_score")
            signoff.scored_lines = card.get("scored_lines") or 0
            signoff.pending_lines = card.get("pending_lines") or 0
            signoff.signed_by = request.user
            signoff.signed_by_name = signer
            signoff.signed_at = timezone.now()
            signoff.owner_comment = comment
        else:
            if not signoff.signed_at:
                return Response(
                    {"detail": f"{sales_code} has not signed their own card "
                               f"for {period} yet, so there is nothing to "
                               f"counter-sign."},
                    status=status.HTTP_409_CONFLICT)
            signoff.manager_signed_by = request.user
            signoff.manager_signed_by_name = signer
            signoff.manager_signed_at = timezone.now()
            signoff.manager_comment = comment

        signoff.save()
        return Response({"signoff": _signoff_payload(signoff)},
                        status=status.HTTP_200_OK)


@extend_schema(tags=[_TAG])
class ScorecardUnsignView(APIView):
    """Withdraw your own signature, while it is still only yours.

    Signing is one button next to a long page, and people press it before
    they meant to - which is exactly what happened the first week this was
    live. Without a way back, the only remedy was somebody editing the
    database, and a figure that can only be corrected in the database is a
    figure nobody can trust.

    The rules are narrow on purpose:

    * **you may only withdraw your own.** The sales code comes from the
      signed-in profile, as it does for signing, so there is no parameter to
      forget to check.
    * **not once the line manager has counter-signed.** At that point the two
      of you have agreed a document, and one side cannot quietly take it
      back; a superuser can, because somebody has to be able to fix a
      genuine mistake, and it is recorded against their name.
    * **the frozen copy is kept, not deleted.** The card goes back to live
      figures, and the copy that was signed stays on the row with
      ``withdrawn_at`` set, because "this was signed and then withdrawn" is
      part of the record and deleting it would hide it.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request):
        from django.utils import timezone

        from apps.staff_management.scorecard_signoff import period_for
        from .models import ScorecardSignoff

        sales_code = _own_sales_code(request)
        if not sales_code:
            return Response(
                {"detail": "Your profile has no sales code, so there is no "
                           "signature to withdraw."},
                status=status.HTTP_400_BAD_REQUEST)
        refused = _refuse_if_someone_elses(request, sales_code, "withdraw")
        if refused is not None:
            return refused

        period = str(request.data.get("period") or period_for()).strip()
        signoff = ScorecardSignoff.objects.filter(
            sales_code=sales_code, period=period).first()
        if signoff is None or not signoff.signed_at:
            return Response(
                {"detail": f"You have not signed your card for {period}, so "
                           f"there is nothing to withdraw."},
                status=status.HTTP_409_CONFLICT)

        if signoff.manager_signed_at and not request.user.is_superuser:
            manager = signoff.manager_signed_by_name or "your line manager"
            return Response(
                {"detail": f"{manager} has already counter-signed this card, "
                           f"so it is an agreed document and you cannot "
                           f"withdraw it on your own. Ask them to reopen it."},
                status=status.HTTP_409_CONFLICT)

        who = (request.user.get_full_name() or request.user.username).strip()
        signoff.withdrawn_at = timezone.now()
        signoff.withdrawn_by_name = who
        signoff.withdrawn_reason = str(
            request.data.get("reason") or "").strip()[:255]
        # The signature comes off; the copy that was signed stays put.
        signoff.signed_at = None
        signoff.signed_by = None
        signoff.manager_signed_at = None
        signoff.manager_signed_by = None
        signoff.save()

        return Response({
            "withdrawn": True,
            "signoff": _signoff_payload(signoff),
            "detail": (f"Your signature for {period} has been withdrawn. The "
                       f"card is back to live figures and you can sign it "
                       f"again when it reads right."),
        }, status=status.HTTP_200_OK)


@extend_schema(tags=[_TAG])
class ScorecardDownloadView(APIView):
    """Download your card as the spreadsheet the desk sends.

    The SIGNED copy when there is one, so the file and the signature agree;
    the live figures otherwise, clearly marked unsigned on the sheet itself.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        from django.http import HttpResponse

        from apps.staff_management.live_scorecard import build_card
        from apps.staff_management.scorecard_signoff import (
            build_card_workbook, period_for)
        from .models import ScorecardSignoff

        sales_code = _own_sales_code(request)
        if not sales_code:
            return Response(
                {"detail": "Your profile has no sales code, so there is no "
                           "card to download."},
                status=status.HTTP_400_BAD_REQUEST)

        period = str(request.query_params.get("period") or period_for()).strip()
        signoff = ScorecardSignoff.objects.filter(
            sales_code=sales_code, period=period).first()

        # ``month=YYYY-MM`` downloads THAT month's card.
        #
        # Not a stored snapshot - the same computation anchored on that
        # month, so the warehouse is asked for that closing and the targets
        # are pro-rated to it. A month that has not closed is refused rather
        # than served half-done: a card for the month you are standing in
        # shows a few days of actuals against a few days of target, which
        # reads as a collapse in performance.
        month, bad = _month_asked_for(request)
        if bad is not None:
            return bad

        if signoff and signoff.signed_at and signoff.card and month is None:
            card = signoff.card
        else:
            card = build_card(sales_code, as_at=month)
            if not card.get("has_card"):
                return Response(card, status=status.HTTP_400_BAD_REQUEST)

        buffer = build_card_workbook(card, signoff)
        name = ((card.get("staff") or {}).get("name")
                or sales_code).replace(" ", "_")
        response = HttpResponse(
            buffer.read(),
            content_type="application/vnd.openxmlformats-officedocument"
                         ".spreadsheetml.sheet")
        # The month the card is FOR goes in the filename, so downloading
        # September and October does not produce two files with the same
        # name, one of which silently replaces the other in Downloads.
        stamp = f"{month:%Y-%m}" if month else period
        response["Content-Disposition"] = (
            f'attachment; filename="Scorecard_{name}_{stamp}.xlsx"')
        return response


class ScorecardSendView(APIView):
    """E-mail a scorecard - the button the desk asked for.

    GET  reports who it would go to, and why an address is missing, without
         sending anything. The button can then say "to Mary, cc Floyd" before
         anybody presses it.
    POST sends it, with the read-only workbook attached.

    Which card: your OWN by default, resolved from your profile, so there is
    no parameter to forget to check. An administrator may pass ``sales_code``
    to send somebody else's - a manager chasing a card that was never sent -
    and only an administrator, because a scorecard is a performance record and
    mailing one around is not a read.

    Which COPY: the signed one when there is one, so the file and the
    signature agree; the live figures otherwise, marked unsigned on the sheet.
    Exactly as the download does, and deliberately the same code path - a
    card that was e-mailed and a card that was downloaded must not be two
    different documents.
    """

    permission_classes = [IsAuthenticated]

    def _resolve(self, request):
        """→ ``(sales_code, card, signoff, period, error_response)``."""
        from apps.staff_management.live_scorecard import build_card
        from apps.staff_management.scorecard_signoff import period_for
        from .models import ScorecardSignoff

        asked = str(request.query_params.get("sales_code")
                    or request.data.get("sales_code") or "").strip()
        own = _own_sales_code(request)

        if asked and asked.upper() != (own or "").upper():
            if not _may_set_figures(request.user):
                return None, None, None, None, Response(
                    {"detail": "You can only send your own scorecard. "
                               "Administration can send anybody's."},
                    status=status.HTTP_403_FORBIDDEN)
            sales_code = asked
        else:
            sales_code = own

        if not sales_code:
            return None, None, None, None, Response(
                {"detail": "Your profile has no sales code, so there is no "
                           "card to send."},
                status=status.HTTP_400_BAD_REQUEST)
        if sales_code == own and request.method == "POST":
            refused = _refuse_if_someone_elses(request, sales_code, "send")
            if refused is not None:
                return None, None, None, None, refused

        period = str(request.query_params.get("period")
                     or request.data.get("period") or period_for()).strip()
        signoff = ScorecardSignoff.objects.filter(
            sales_code=sales_code, period=period).first()

        if signoff and signoff.signed_at and signoff.card:
            card = signoff.card
        else:
            card = build_card(sales_code)
            if not card.get("has_card"):
                return None, None, None, None, Response(
                    card, status=status.HTTP_400_BAD_REQUEST)
        return sales_code, card, signoff, period, None

    def get(self, request):
        from apps.staff_management import scorecard_email

        sales_code, card, signoff, period, error = self._resolve(request)
        if error is not None:
            return error

        to, cc, problems = scorecard_email.recipients_for(card)
        subject, body = scorecard_email.compose(card, signoff)
        return Response({
            "sales_code": sales_code, "period": period,
            "to": to, "cc": cc, "problems": problems,
            "can_send": bool(to),
            "is_signed": bool(getattr(signoff, "signed_at", None)),
            "subject": subject, "preview": body,
            "last_sent": self._history(sales_code, period),
        })

    def post(self, request):
        from apps.staff_management import scorecard_email

        sales_code, card, signoff, period, error = self._resolve(request)
        if error is not None:
            return error

        extra = request.data.get("to") or []
        if isinstance(extra, str):
            extra = [part for part in extra.replace(";", ",").split(",")]

        try:
            sent = scorecard_email.send_card(
                card, signoff, extra_to=extra,
                who=(getattr(request.user, "get_full_name", lambda: "")()
                     or getattr(request.user, "username", "")),
                request_user=request.user)
        except ValueError as exc:
            # No address. Not an error in the usual sense - it is a thing
            # somebody has to go and fix on the roster - so it comes back as
            # the reason rather than a stack trace.
            return Response({"detail": str(exc), "can_send": False},
                            status=status.HTTP_400_BAD_REQUEST)
        except Exception as exc:  # noqa: BLE001 - the reason is the answer
            return Response(
                {"detail": f"The mail server would not take it: {exc}"},
                status=status.HTTP_502_BAD_GATEWAY)

        recipients = [a for a in (sent.sent_to or "").split(", ") if a]
        copied = [a for a in (sent.sent_cc or "").split(", ") if a]
        return Response({
            "sent": True, "sales_code": sales_code, "period": period,
            "to": recipients, "cc": copied,
            "sent_at": sent.sent_at,
            "detail": (
                f"Sent to {', '.join(recipients)}"
                + (f", copying {', '.join(copied)}" if copied else "")
                + ("." if getattr(signoff, "signed_at", None)
                   else ", marked unsigned on the sheet.")),
            "last_sent": self._history(sales_code, period),
        })

    @staticmethod
    def _history(sales_code, period):
        from .models import ScScorecardDispatch

        return [
            {"sent_at": row.sent_at, "to": row.sent_to, "cc": row.sent_cc,
             "by": row.sent_by_name, "was_signed": row.was_signed}
            for row in ScScorecardDispatch.objects.filter(
                sales_code=sales_code, period=period)[:10]
        ]


@extend_schema(tags=[_TAG])
class ScorecardSendManyView(APIView):
    """Send a whole card's worth of people their own scorecard.

    This is the screen the desk asked for: one action, from
    Scorecards -> Cards -> Who holds them, that gets every individual their
    own card rather than somebody opening 91 pages.

    Two steps, and the second one has to say so
    ------------------------------------------
    A GET - or a POST without ``confirm`` - reports who WOULD receive it and
    who could not be addressed, and sends nothing. Only a POST carrying
    ``confirm: true`` sends. This is mail to real people about their own
    performance: it cannot be undone, and a mis-aimed bulk send is not a
    thing an apology fixes.

    Each person gets their OWN card, addressed to them and copying their own
    line manager, exactly as the single send does - the same code path, so a
    card sent in bulk is the same document as one sent on its own.

    Administration only. ``_may_set_figures`` rather than ``_may_load``,
    because ``is_staff`` is legacy noise in this estate and this mails
    everybody.
    """

    permission_classes = [IsAuthenticated]

    #: A ceiling, so a mistyped filter cannot mail the whole bank. The desk's
    #: largest card holds 41 people; 150 leaves room and still stops a runaway.
    MAX_AT_ONCE = 150

    def _people(self, request):
        """Who this request is about → ``[(sales_code, name), ...]``."""
        from apps.staff_management.live_scorecard import resolve_person
        from .models import ScRoleKpiMapping

        codes = request.data.get("sales_codes") or request.query_params.get(
            "sales_codes") or []
        if isinstance(codes, str):
            codes = [c.strip() for c in codes.split(",") if c.strip()]

        role = str(request.data.get("role_code")
                   or request.query_params.get("role_code") or "").strip()

        if not codes and role:
            # Everybody the rosters put on that card. Read through
            # resolve_person rather than off one roster, because three
            # different rosters answer for different people and the card
            # screen shows all three.
            from apps.staff_management.models import (
                BranchEmployeeDmcData, BranchFinalEmployeeDmcData,
                EmployeeRoleHistory)

            seen = set()
            for model in (BranchEmployeeDmcData, BranchFinalEmployeeDmcData):
                for row in model.objects.exclude(sales_code="").only(
                        "sales_code"):
                    seen.add((row.sales_code or "").strip())
            for row in EmployeeRoleHistory.objects.filter(
                    role_code=role).only("sales_code"):
                seen.add((row.sales_code or "").strip())
            codes = sorted(c for c in seen if c)

        out, unknown = [], []
        for code in dict.fromkeys(c.strip() for c in codes if c and c.strip()):
            person = resolve_person(code)
            if person is None or not person.role_code:
                unknown.append({"sales_code": code,
                                "why": "that sales code holds no card here"})
                continue
            if role and person.role_code != role:
                continue
            out.append((code, person.name))
        if role and not ScRoleKpiMapping.objects.filter(
                role_code=role).exists():
            return [], [{"sales_code": "", "why": f"no card called {role}"}]
        return out, unknown

    def _preview(self, request, people, unknown):
        from apps.staff_management import scorecard_email
        from apps.staff_management.live_scorecard import build_card

        ready, blocked = [], []
        for code, name in people:
            card = build_card(code)
            if not card.get("has_card"):
                blocked.append({"sales_code": code, "staff_name": name,
                                "why": card.get("reason")
                                or "no card could be built"})
                continue
            to, cc, problems = scorecard_email.recipients_for(card)
            if to:
                ready.append({"sales_code": code, "staff_name": name,
                              "to": to, "cc": cc})
            else:
                blocked.append({"sales_code": code, "staff_name": name,
                                "why": " ".join(problems)
                                or "no address on file"})
        return ready, blocked + list(unknown)

    def get(self, request):
        if not _may_view_figures(request.user):
            return Response(
                {"detail": "Only Administration can send scorecards out."},
                status=status.HTTP_403_FORBIDDEN)
        people, unknown = self._people(request)
        if len(people) > self.MAX_AT_ONCE:
            return Response(
                {"detail": f"That is {len(people)} people. The most this will "
                           f"send at once is {self.MAX_AT_ONCE} - narrow it to "
                           f"one card."},
                status=status.HTTP_400_BAD_REQUEST)
        ready, blocked = self._preview(request, people, unknown)
        return Response({
            "sent": False, "would_send": len(ready), "ready": ready,
            "blocked": blocked,
            "detail": (
                f"{len(ready)} person/people would be e-mailed their own "
                f"card"
                + (f"; {len(blocked)} cannot be addressed yet."
                   if blocked else ".")
                + " Nothing has been sent - send it again with confirm."),
        })

    def post(self, request):
        from apps.staff_management import scorecard_email
        from apps.staff_management.live_scorecard import build_card
        from .models import ScorecardSignoff
        from apps.staff_management.scorecard_signoff import period_for

        if not _may_set_figures(request.user):
            return Response(
                {"detail": "Only Administration can send scorecards out."},
                status=status.HTTP_403_FORBIDDEN)

        if str(request.data.get("confirm", "")).lower() not in ("1", "true",
                                                                 "yes"):
            return self.get(request)

        people, unknown = self._people(request)
        if not people:
            return Response(
                {"detail": "Nobody was named, and no card was chosen."},
                status=status.HTTP_400_BAD_REQUEST)
        if len(people) > self.MAX_AT_ONCE:
            return Response(
                {"detail": f"That is {len(people)} people. The most this will "
                           f"send at once is {self.MAX_AT_ONCE}."},
                status=status.HTTP_400_BAD_REQUEST)

        who = (getattr(request.user, "get_full_name", lambda: "")()
               or getattr(request.user, "username", ""))
        period = period_for()
        sent, failed = [], list(unknown)

        for code, name in people:
            try:
                signoff = ScorecardSignoff.objects.filter(
                    sales_code=code, period=period).first()
                card = (signoff.card
                        if signoff and signoff.signed_at and signoff.card
                        else build_card(code))
                if not card.get("has_card"):
                    failed.append({"sales_code": code, "staff_name": name,
                                   "why": card.get("reason")
                                   or "no card could be built"})
                    continue
                record = scorecard_email.send_card(
                    card, signoff, who=who, request_user=request.user)
                sent.append({"sales_code": code, "staff_name": name,
                             "to": record.sent_to, "cc": record.sent_cc})
            except Exception as exc:  # noqa: BLE001 - one failure must not
                # stop the other ninety. Each is a separate message to a
                # separate person, and the ones that went are recorded.
                failed.append({"sales_code": code, "staff_name": name,
                               "why": str(exc)})

        return Response({
            "sent": True, "count": len(sent), "sent_to": sent,
            "failed": failed,
            "detail": (f"Sent {len(sent)} scorecard(s)."
                       + (f" {len(failed)} could not be sent."
                          if failed else "")),
        })


# ── Administration: the figures the system cannot compute ────────────────────


@extend_schema(tags=[_TAG])
class ScorecardManualRowsView(APIView):
    """Which lines need a figure typed in, and what is already loaded.

    Administration reads this to see the work: one row per person per line
    that the warehouse cannot answer, with the figure if somebody has already
    loaded one. Pass ``?sales_code=`` for one person.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        from apps.staff_management.scorecard_manual import (
            MANUAL_ACTUALS, MANUAL_TARGETS, _default_month,
            rows_needing_a_figure)
        from .models import ScEmployeeKpiTarget, ScEmployeePerformanceActual

        if not _may_view_figures(request.user):
            return Response(
                {"detail": "Only an administrator can see everybody's "
                           "figures."}, status=403)

        month = _default_month()
        rows = rows_needing_a_figure(
            str(request.query_params.get("sales_code") or "").strip())

        targets = {(t.sales_code.strip().upper(), t.kpi_code): t.kpi_target
                   for t in ScEmployeeKpiTarget.objects.filter(
                       year=month.year)}
        actuals = {((a.sales_code or "").strip().upper(), a.kpi_code): a.kpi_value
                   for a in ScEmployeePerformanceActual.objects.filter(
                       eom_date=month)}

        out = []
        for row in rows:
            key = (row["sales_code"], row["kpi_code"])
            out.append({**row,
                        "target": targets.get(key) if row["needs_target"] else None,
                        "actual": actuals.get(key) if row["needs_actual"] else None})
        loaded = sum(1 for r in out
                     if r["target"] is not None or r["actual"] is not None)
        return Response({
            "month": month.isoformat(),
            "rows": out,
            "total": len(out),
            "loaded": loaded,
            "outstanding": len(out) - loaded,
            "manual_actual_kpis": MANUAL_ACTUALS,
            "manual_target_kpis": MANUAL_TARGETS,
        })


@extend_schema(tags=[_TAG])
class ScorecardManualTemplateView(APIView):
    """Download the template, generated from the roster.

    Pre-filled with who and which line, so the only thing to type is the
    number. A blank template that somebody has to match up by hand is how a
    figure ends up against the wrong sales code.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        from django.http import HttpResponse

        from apps.staff_management.scorecard_manual import build_template

        if not _may_view_figures(request.user):
            return Response(
                {"detail": "Only an administrator can load everybody's "
                           "figures."}, status=403)

        code = str(request.query_params.get("sales_code") or "").strip()
        buffer, count = build_template(code)
        name = f"Scorecard_figures_{code or 'all'}.xlsx"
        response = HttpResponse(
            buffer.read(),
            content_type="application/vnd.openxmlformats-officedocument"
                         ".spreadsheetml.sheet")
        response["Content-Disposition"] = f'attachment; filename="{name}"'
        response["X-Rows"] = str(count)
        return response


@extend_schema(tags=[_TAG])
class ScorecardManualUploadView(_WorkbookUploadView):
    """Load the filled template.

    Read and report first, write only on a second call with ``apply=true`` -
    these figures are part of what people are paid on, and an import that
    silently replaced them would be worse than no import.
    """

    def post(self, request):
        from apps.staff_management.scorecard_manual import (
            apply_upload, read_upload)

        if not _may_set_figures(request.user):
            return Response(
                {"detail": "Only an administrator can load the figures."},
                status=403)

        upload, bad = self._file(request)
        if bad is not None:
            return bad

        try:
            entries, problems = read_upload(upload)
        except Exception as exc:  # noqa: BLE001 - reported, not raised
            return Response(
                {"detail": f"That file could not be read: {exc}"}, status=400)

        preview = [{
            "row": e["row"], "sales_code": e["sales_code"],
            "kpi_code": e["kpi_code"], "target": e["target"],
            "actual": e["actual"], "month": e["month"].isoformat(),
        } for e in entries[:200]]

        if str(request.data.get("apply", "")).strip().lower() not in (
                "1", "true", "yes", "on"):
            return Response({
                "applied": False,
                "found": len(entries),
                "problems": problems,
                "preview": preview,
                "detail": (f"{len(entries)} figure(s) read and "
                           f"{len(problems)} problem(s) found. Nothing has "
                           f"been saved. Send the same file with apply=true "
                           f"to save."),
            })

        if not entries:
            return Response(
                {"applied": False, "found": 0, "problems": problems,
                 "detail": "There is nothing to save in that file."},
                status=400)

        who = (request.user.get_full_name() or request.user.username).strip()
        written = apply_upload(entries, who=who)
        return Response({
            "applied": True,
            "found": len(entries),
            "problems": problems,
            "written": written,
            "detail": (f"Saved {written['targets']} target(s) and "
                       f"{written['actuals']} actual(s). The cards show them "
                       f"on the next reload."),
        })


@extend_schema(tags=[_TAG])
class ScorecardManualEntryView(APIView):
    """Save one figure, for when a file is more trouble than it is worth.

    Same validation as the upload: a figure against a sales code nobody holds,
    or against a KPI that is not on that person's card, is refused rather than
    saved somewhere nothing reads.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request):
        from apps.staff_management.scorecard_manual import (
            MANUAL_ACTUALS, MANUAL_TARGETS, _default_month, _month_of,
            _number, apply_upload)
        from apps.staff_management.live_scorecard import resolve_person
        from .models import ScRoleKpiMapping

        if not _may_set_figures(request.user):
            return Response(
                {"detail": "Only an administrator can set these figures."},
                status=403)

        code = str(request.data.get("sales_code") or "").strip().upper()
        kpi = str(request.data.get("kpi_code") or "").strip()
        if not code or not kpi:
            return Response(
                {"detail": "sales_code and kpi_code are both required."},
                status=400)

        # All three rosters, not just the sales one. A teller is on none of
        # the sales tables, so resolving against them alone refused every
        # back-office figure.
        person = resolve_person(code)
        role = person.role_code if person else ""
        if not role:
            return Response(
                {"detail": f"{code} is on none of the rosters with a role "
                           f"that has a card."}, status=400)
        if not ScRoleKpiMapping.objects.filter(
                role_code=role, kpi_code=kpi).exists():
            return Response(
                {"detail": f"{kpi} is not on the {role} card, which is the "
                           f"card {code} is measured on."}, status=400)

        target = _number(request.data.get("target"))
        actual = _number(request.data.get("actual"))
        if target is not None and kpi not in MANUAL_TARGETS:
            return Response(
                {"detail": f"{kpi} takes its target from the DMC roster or the "
                           f"role's card, so one set here would be ignored."},
                status=400)
        if actual is not None and kpi not in MANUAL_ACTUALS:
            return Response(
                {"detail": f"{kpi} is computed from the warehouse, so an actual "
                           f"set here would never be used."}, status=400)
        if target is None and actual is None:
            return Response({"detail": "Give a target or an actual."},
                            status=400)

        month = _month_of(request.data.get("month")) or _default_month()
        who = (request.user.get_full_name() or request.user.username).strip()
        written = apply_upload([{
            "sales_code": code, "kpi_code": kpi, "target": target,
            "actual": actual, "month": month, "row": 0,
        }], who=who)
        return Response({"written": written, "month": month.isoformat()})


# ── Administration: the cards, who holds them, and anyone's card ─────────────


@extend_schema(tags=[_TAG])
class ScorecardCatalogueView(APIView):
    """Every configured card, or one of them in full.

    ``?role_code=`` returns that card's lines - weight, target, feed, this
    role's own wording, and whether the line is measured, loadable or
    stranded. Without it, a row per card.

    The cards were seeded and then existed only in the database, with nowhere
    to look at them. This is that place.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        from apps.staff_management.scorecard_catalogue import (
            cards, cards_without_holders)

        if not _may_view_figures(request.user):
            return Response(
                {"detail": "Only an administrator can see everybody's cards."},
                status=403)

        role = str(request.query_params.get("role_code") or "").strip()
        found = cards(role)
        if role and not found:
            return Response(
                {"detail": f"There is no card configured for {role}."},
                status=404)
        if role:
            return Response(found[0])

        by_family = {"sales": [], "back office": []}
        for card in found:
            by_family[card["family"]].append(card)
        return Response({
            "cards": found,
            "totals": {
                "cards": len(found),
                "sales": len(by_family["sales"]),
                "back_office": len(by_family["back office"]),
                "lines": sum(c["lines"] for c in found),
                "holders": sum(c["holders"] for c in found),
            },
            # Cards nobody holds. A question rather than a fault: seeding them
            # onto somebody would have been a guess.
            "without_holders": cards_without_holders(),
        })


@extend_schema(tags=[_TAG])
class ScorecardRosterView(APIView):
    """Who holds which card, across all three rosters.

    The sales DMC tables answer for RMs; ``employee_role_history`` answers for
    the back office, who are on no sales roster because that table is keyed on
    sales targets a teller does not have. Each row says which roster it came
    off, so a card can be traced to the list behind it.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        from apps.staff_management.scorecard_catalogue import roster

        if not _may_view_figures(request.user):
            return Response(
                {"detail": "Only an administrator can see the roster."},
                status=403)

        rows = roster(
            role_code=str(request.query_params.get("role_code") or "").strip(),
            search=str(request.query_params.get("search") or "").strip())
        limit = 500
        return Response({
            "total": len(rows),
            "shown": min(len(rows), limit),
            "rows": rows[:limit],
            "by_family": {
                "sales": sum(1 for r in rows if r["family"] == "sales"),
                "back_office": sum(1 for r in rows
                                   if r["family"] == "back office"),
            },
        })


@extend_schema(tags=[_TAG])
class ScorecardForPersonView(APIView):
    """Anyone's card, by sales code.

    The same card the person sees, computed the same way, for somebody who has
    to check it. ``my-card/`` stays the only route to your OWN card and takes
    no parameter; this one is separate and gated, so the two cannot be confused
    and there is no way to read a colleague's card through the personal route.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        from apps.staff_management.live_scorecard import build_card
        from apps.staff_management.reporting_lines import is_in_team

        code = str(request.query_params.get("sales_code") or "").strip()
        if not code:
            return Response({"detail": "sales_code is required."}, status=400)
        if not (_may_view_figures(request.user)
                or is_in_team(request.user, code)):
            return Response(
                {"detail": "You can open the cards of the people who report to "
                           "you. This one is not on your team."}, status=403)
        try:
            # Administration can look at a past month too, the same way
            # the person can download it.
            month, bad = _month_asked_for(request)
            if bad is not None:
                return bad
            return Response(build_card(code, as_at=month))
        except Exception as exc:  # noqa: BLE001 - reported, not a 500
            return Response(
                {"has_card": False, "reason": "live_failed",
                 "sales_code": code,
                 "detail": f"That card could not be computed: {exc}"})


@extend_schema(tags=[_TAG])
class MyTeamView(APIView):
    """The people under the signed-in manager, at every level, whichever line
    (branch, segment, zone, department, sector) they reach them by."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        from apps.staff_management.reporting_lines import team_for

        people = team_for(request.user)
        return Response({
            "people": people,
            "count": len(people),
            "direct": sum(1 for p in people if p["depth"] == 1),
        })


@extend_schema(tags=[_TAG])
class RoleTitlesView(APIView):
    """Every title a person can be given, for the role dropdowns."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        from apps.staff_management.reporting_lines import role_titles

        return Response({"titles": role_titles()})


@extend_schema(tags=[_TAG])
class ReportingLinesView(APIView):
    """See and load reporting lines.

    GET lists them, narrowed by ``kind``, ``unit`` or ``q``. POST takes a scorecard
    workbook, or a sheet with sales_code, line_kind and manager_name columns, which
    is how a new structure such as sectors comes in. As with the other loads, the
    first call only reports and a second call carrying ``apply`` saves.
    """

    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]
    MAX_BYTES = 40 * 1024 * 1024

    def get(self, request):
        from django.db.models import Q

        from apps.staff_management.models import ScReportingLine

        if not _may_view_figures(request.user):
            return Response({"detail": "Only an administrator can read this."},
                            status=403)
        rows = ScReportingLine.objects.filter(active=True)
        kind = str(request.query_params.get("kind") or "").strip().lower()
        unit = str(request.query_params.get("unit") or "").strip()
        needle = str(request.query_params.get("q") or "").strip()
        if kind:
            rows = rows.filter(line_kind=kind)
        if unit:
            rows = rows.filter(Q(unit_name__iexact=unit) | Q(unit_code__iexact=unit))
        if needle:
            rows = rows.filter(Q(person_name__icontains=needle)
                               | Q(person_code__icontains=needle)
                               | Q(manager_name__icontains=needle))
        return Response({
            "count": rows.count(),
            "kinds": sorted(set(ScReportingLine.objects.filter(active=True)
                                .values_list("line_kind", flat=True))),
            "lines": list(rows.values(
                "person_code", "person_name", "role_title", "line_kind",
                "unit_code", "unit_name", "manager_name", "manager_email",
                "source")[:2000]),
        })

    def post(self, request):
        from apps.staff_management import reporting_lines as lines

        if not _may_set_figures(request.user):
            return Response({"detail": "Only an administrator can load this."},
                            status=403)
        if str(request.data.get("from_loaded", "")).lower() in ("1", "true", "yes"):
            apply = str(request.data.get("apply", "")).lower() in ("1", "true", "yes")
            report = lines.refresh_from_loaded(apply=apply)
            if report is None:
                return Response({"file": "No scorecard workbook is loaded yet."}, status=400)
            return Response(report)
        upload = request.FILES.get("file")
        if upload is None:
            return Response({"file": "Choose the file first."}, status=400)
        if upload.size > self.MAX_BYTES:
            return Response({"file": "That file is larger than 40 MB."}, status=400)
        try:
            source, found = lines.lines_from_rows(lines.read_rows(upload))
            found = lines.use_branch_manager_page(found)
        except Exception as exc:  # noqa: BLE001 - the reason is the answer
            return Response({"file": f"That file could not be read: {exc}"},
                            status=400)
        if not found:
            return Response({"file": "That file holds no reporting lines."},
                            status=400)
        apply = str(request.data.get("apply", "")).lower() in ("1", "true", "yes")
        kinds = sorted({line["line_kind"] for line in found})
        lines.save(lines.lines_from_rosters(), "rosters", apply=apply)
        counts = lines.save(found, source, apply=apply,
                            kinds=kinds if source == "upload" else None)
        return Response({"applied": apply, "source": source, "kinds": kinds,
                         "lines": len(found), **counts})


def _review_rows():
    from apps.staff_management.management.commands.fix_sales_codes import plan

    rows = []
    for profile, person, verdict, proposed, evidence in plan():
        user = profile.user
        rows.append({
            "username": user.username,
            "name": user.get_full_name(),
            "email": user.email,
            "roles": sorted(user.groups.values_list("name", flat=True)),
            "branch": profile.branch or "",
            "segment": profile.segment or "",
            "last_login": user.last_login,
            "current_code": (profile.sales_code or "").strip(),
            "current_holder": person.name,
            "verdict": verdict,
            "proposed": proposed,
            "evidence": evidence,
        })
    return rows


@extend_schema(tags=[_TAG])
class SalesCodeReviewView(APIView):
    """Accounts carrying another person's code, and the buttons that correct them.

    A change is refused if the code has moved since the screen was read, or if the new
    code belongs to somebody with another name. Each one is kept for Undo.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        from apps.staff_management.models import ScSalesCodeChange

        if not _may_view_figures(request.user):
            return Response({"detail": "Only an administrator can open this."}, status=403)
        return Response({
            "rows": _review_rows(),
            "changes": [{
                "id": c.id, "username": c.username, "old_code": c.old_code,
                "new_code": c.new_code, "changed_by": c.changed_by,
                "changed_at": c.changed_at, "undone": bool(c.undone_at),
            } for c in ScSalesCodeChange.objects.all()[:100]],
        })

    def post(self, request):
        from django.contrib.auth.models import User

        from apps.portfolio.models import Profile
        from apps.staff_management.live_scorecard import is_someone_elses_card
        from apps.staff_management.models import ScSalesCodeChange

        if not _may_set_figures(request.user):
            return Response({"detail": "Only an administrator can change this."}, status=403)
        changes = request.data.get("changes")
        if not isinstance(changes, list) or not changes or len(changes) > 200:
            return Response({"detail": "Send between 1 and 200 changes."}, status=400)

        saved, refused = 0, []
        for change in changes:
            username = str((change or {}).get("username") or "")
            expected = str((change or {}).get("expected") or "").strip()
            new_code = str((change or {}).get("new_code") or "").strip().upper()
            user = User.objects.filter(username=username).first()
            profile = Profile.objects.filter(user=user).first() if user else None
            if profile is None:
                refused.append(f"{username}: no such account")
            elif (profile.sales_code or "").strip() != expected:
                refused.append(f"{username}: the code has changed since this page loaded")
            elif new_code and is_someone_elses_card(user, new_code):
                refused.append(f"{username}: {new_code} belongs to somebody else")
            else:
                Profile.objects.filter(pk=profile.pk).update(sales_code=new_code)
                ScSalesCodeChange.objects.create(
                    username=username, old_code=expected, new_code=new_code,
                    changed_by=request.user.username)
                saved += 1
        detail = f"Saved {saved}."
        if refused:
            detail += " Not saved: " + "; ".join(refused[:10]) + "."
        detail += " They should sign out and back in for Customer 360 to follow."
        return Response({"saved": saved, "refused": refused, "detail": detail})


@extend_schema(tags=[_TAG])
class SalesCodeUndoView(APIView):
    """Put one change back, unless the code has been changed again since."""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        from django.utils import timezone

        from apps.portfolio.models import Profile
        from apps.staff_management.models import ScSalesCodeChange

        if not _may_set_figures(request.user):
            return Response({"detail": "Only an administrator can change this."}, status=403)
        change = ScSalesCodeChange.objects.filter(
            pk=request.data.get("id"), undone_at__isnull=True).first()
        if change is None:
            return Response({"detail": "That change was not found, or is already undone."}, status=404)
        profile = Profile.objects.filter(user__username=change.username).first()
        if profile is None or (profile.sales_code or "").strip() != change.new_code:
            return Response({"detail": f"{change.username}'s code has changed again, "
                                       f"so this was left alone."}, status=409)
        Profile.objects.filter(pk=profile.pk).update(sales_code=change.old_code)
        change.undone_at = timezone.now()
        change.save(update_fields=["undone_at"])
        return Response({"detail": f"{change.username} is back on "
                                   f"{change.old_code or 'no code'}."})


@extend_schema(tags=[_TAG])
class CardReachView(APIView):
    """Who on a workbook no login reaches, and an account for one of them.

    One person at a time, and only for a code on a roster whose name fits the address,
    because the new account carries that code. The account has no roles and no
    password; the portfolio's account signal mails its welcome message.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        import re

        from apps.staff_management.management.commands.scorecard_reach import (
            _where_listed, logins_by_code, workbook_people)

        if not _may_view_figures(request.user):
            return Response({"detail": "Only an administrator can open this."}, status=403)
        people, missing = workbook_people()
        reached, _code_of = logins_by_code()
        out = []
        for person in people:
            if reached.get(person["code"]):
                continue
            note = _where_listed(person)
            found = re.search(r"[\w.+-]+@[\w.-]+", note)
            out.append({"code": person["code"], "name": person["name"],
                        "book": person["book"], "role": person["role"],
                        "note": note, "email": found.group(0) if found else ""})
        detail = f"{len(people) - len(out)} of {len(people)} can open their card."
        if missing:
            detail += f" Not loaded, so not checked: {', '.join(missing)}."
        return Response({"people": out, "detail": detail})

    def post(self, request):
        import re

        from django.contrib.auth.models import User

        from apps.portfolio.models import Profile
        from apps.staff_management.live_scorecard import resolve_person
        from apps.staff_management.models import ScSalesCodeChange

        if not _may_set_figures(request.user):
            return Response({"detail": "Only an administrator can do this."}, status=403)
        code = str(request.data.get("code") or "").strip().upper()
        email = str(request.data.get("email") or "").strip()
        username = email.split("@")[0].lower()
        person = resolve_person(code) if code else None
        if person is None:
            return Response({"detail": f"{code or 'That code'} is on no roster."}, status=400)
        if not re.fullmatch(r"[\w.+-]+@(hfcb|hfgroup)\.co\.ke", email, re.I):
            return Response({"detail": f"{email or 'That'} is not a bank address."}, status=400)
        wanted = set(re.findall(r"[a-z]+", username))
        if not wanted or not wanted & set(re.findall(r"[a-z]+", str(person.name).lower())):
            return Response({"detail": f"{email} does not look like {person.name}'s address, "
                                       f"so no account was made."}, status=400)
        if User.objects.filter(username__iexact=username).exists() or \
                User.objects.filter(email__iexact=email).exists():
            return Response({"detail": f"{username} already has an account. Set its code "
                                       f"on Users & Roles."}, status=409)
        words = str(person.name).split()
        user = User.objects.create_user(
            username=username, email=email,
            first_name=words[0] if words else "",
            last_name=" ".join(words[1:])[:150])
        Profile.objects.filter(user=user).update(sales_code=code)
        ScSalesCodeChange.objects.create(
            username=username, old_code="", new_code=code,
            changed_by=request.user.username)
        return Response({"detail": f"Created {username} with {code}. Add any module roles "
                                   f"on Users & Roles."}, status=201)


@extend_schema(tags=[_TAG])
class FeedProofView(APIView):
    """Which scorecard lines read live, and the button that proves more of them."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        from apps.staff_management import feed_proof

        if not _may_view_figures(request.user):
            return Response({"detail": "Only an administrator can open this."}, status=403)
        return Response({"status": feed_proof.status(), "summary": feed_proof.summary(),
                         "months": {b: feed_proof.closed_months(b) for b in feed_proof.BOOKS}})

    def post(self, request):
        from apps.staff_management import feed_proof

        if not _may_set_figures(request.user):
            return Response({"detail": "Only an administrator can run this."}, status=403)
        book = str(request.data.get("book") or "")
        if book not in feed_proof.BOOKS:
            return Response({"detail": "Choose a workbook."}, status=400)
        try:
            year, month = (int(p) for p in str(request.data.get("month")).split("-"))
            datetime_ok = 1 <= month <= 12 and 2000 < year < 2100
        except (TypeError, ValueError):
            datetime_ok = False
        if not datetime_ok:
            return Response({"detail": "Choose a closed month."}, status=400)
        if feed_proof._is_running(feed_proof.status()):
            return Response({"detail": "A run is already going. Wait for it to finish."},
                            status=409)
        months = feed_proof.closed_months(book)
        if f"{year}-{month:02d}" not in months:
            latest = months[-1] if months else "none"
            return Response({"detail": f"The desk has no figures for {year}-{month:02d} on "
                                       f"this workbook. Its latest month is {latest}."},
                            status=400)
        if not feed_proof.start(book, year, month, by=request.user.username):
            return Response({"detail": "A run is already going. Wait for it to finish."},
                            status=409)
        return Response({"detail": "Started."}, status=202)


class WeightedTatView(APIView):
    """The desk's monthly Weighted TAT Dashboard: which months are loaded, and
    loading one. Each month's Weighted TAT lines read the dashboard for it."""

    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def get(self, request):
        from apps.staff_management.models import BoWorkbookFile

        if not _may_view_figures(request.user):
            return Response({"detail": "Only an administrator can open this."}, status=403)
        rows = (BoWorkbookFile.objects.filter(kind__startswith="weighted_tat:")
                .order_by("-kind"))
        return Response({"months": [{
            "month": r.kind.split(":", 1)[1], "file_name": r.file_name,
            "loaded_by": r.loaded_by, "loaded_at": r.loaded_at,
            "people": len((r.payload or {}).get("people") or {}),
            "branches": len((r.payload or {}).get("branches") or {}),
            "skipped": (r.payload or {}).get("skipped") or {}} for r in rows]})

    def post(self, request):
        from apps.staff_management import weighted_tat

        if not _may_set_figures(request.user):
            return Response({"detail": "Only an administrator can load this."}, status=403)
        upload = request.FILES.get("file")
        if upload is None:
            return Response({"detail": "Choose the Weighted TAT Dashboard file."}, status=400)
        try:
            found = weighted_tat.read(upload)
        except Exception as exc:  # noqa: BLE001 - said back to the person loading it
            return Response({"detail": f"This file could not be read as a Weighted TAT "
                                       f"Dashboard: {exc}"}, status=400)
        if not found["people"] and not found["branches"]:
            return Response({"detail": "No weighted scores were found in this file."},
                            status=400)
        weighted_tat.save(found, upload.name, request.user.username)
        return Response({"month": found["month"].isoformat()[:7],
                         "people": len(found["people"]),
                         "branches": len(found["branches"]),
                         "sheets": found["sheets"], "skipped": found["skipped"]},
                        status=201)


class BranchAccountsView(APIView):
    """Finance's monthly Branch Accounts workbook: which year is loaded and to
    which month, and loading a new copy. The branch managers' Operating Profit
    line reads it (branch_accounts)."""

    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def get(self, request):
        from apps.staff_management.models import BoWorkbookFile

        if not _may_view_figures(request.user):
            return Response({"detail": "Only an administrator can open this."}, status=403)
        rows = (BoWorkbookFile.objects.filter(kind__startswith="branch_accounts:")
                .order_by("-kind"))
        return Response({"years": [{
            "year": (r.payload or {}).get("year"),
            "latest_month": (r.payload or {}).get("latest_month"),
            "branches": len((r.payload or {}).get("ytd") or {}),
            "file_name": r.file_name, "loaded_by": r.loaded_by,
            "loaded_at": r.loaded_at} for r in rows]})

    def post(self, request):
        from apps.staff_management import branch_accounts

        if not _may_set_figures(request.user):
            return Response({"detail": "Only an administrator can load this."}, status=403)
        upload = request.FILES.get("file")
        if upload is None:
            return Response({"detail": "Choose Finance's Branch Accounts workbook."}, status=400)
        try:
            found = branch_accounts.read(upload)
        except Exception as exc:  # noqa: BLE001 - said back to the person loading it
            return Response({"detail": f"This file could not be read as Finance's Branch "
                                       f"Accounts workbook: {exc}"}, status=400)
        if not found["ytd"] or not found["latest_month"]:
            return Response({"detail": "No branch PBT figures were found in this file."},
                            status=400)
        branch_accounts.save(found, upload.name, request.user.username)
        return Response({"year": found["year"], "latest_month": found["latest_month"],
                         "branches": len(found["ytd"]),
                         "branches_without_banca": found["branches_without_banca"]},
                        status=201)


class CxReturnsView(APIView):
    """The CX team's CRM LOGS and Data Update workbooks: which are loaded, and
    loading one. The back-office CRM and KYC lines read them (cx_returns)."""

    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def get(self, request):
        from apps.staff_management import cx_returns
        from apps.staff_management.models import BoWorkbookFile

        if not _may_view_figures(request.user):
            return Response({"detail": "Only an administrator can open this."}, status=403)
        rows = (BoWorkbookFile.objects.filter(kind__startswith="cx_return:")
                .order_by("kind"))
        out = []
        for r in rows:
            data = r.payload or {}
            filled = [int(m) for row in data.get("rows") or []
                      for m in (row.get("months") or {})]
            out.append({"kind": data.get("kind"),
                        "label": cx_returns.label_of(data) if data.get("kind") else r.kind, "part": data.get("part") or "",
                        "year": data.get("year"), "file_name": r.file_name,
                        "loaded_by": r.loaded_by, "loaded_at": r.loaded_at,
                        "rows": len(data.get("rows") or []),
                        "latest_month": max(filled) if filled else None})
        return Response({"returns": out})

    def post(self, request):
        from apps.staff_management import cx_returns

        if not _may_set_figures(request.user):
            return Response({"detail": "Only an administrator can load this."}, status=403)
        upload = request.FILES.get("file")
        if upload is None:
            return Response({"detail": "Choose the CRM LOGS or Data Update file."}, status=400)
        try:
            found = cx_returns.read(upload)
        except Exception as exc:  # noqa: BLE001 - said back to the person loading it
            return Response({"detail": f"This file could not be read: {exc}"}, status=400)
        if not found["rows"]:
            return Response({"detail": "No monthly figures were found in this file."},
                            status=400)
        cx_returns.save(found, upload.name, request.user.username)
        filled = [int(m) for row in found["rows"] for m in row["months"]]
        return Response({"kind": found["kind"], "label": cx_returns.label_of(found), "part": found.get("part") or "",
                         "year": found["year"], "rows": len(found["rows"]),
                         "latest_month": max(filled), "skipped": found["skipped"]},
                        status=201)


class ScorecardArchiveView(APIView):
    """The scorecard archive, read back (20 Nov 2026).

    Every month's cards are kept as read-only files on the old host
    (scorecard_archive). No shared folder is reachable from the server, so
    this is how they are opened from a PC:

    * ``GET archive/`` - the archived months;
    * ``GET archive/?period=2026-10`` - that month's cards;
    * ``GET archive/?period=2026-10&download=1`` - the whole month as a zip;
    * ``GET archive/?period=2026-10&file=<workbook>/<card>.xlsx`` - one card;
    * ``GET archive/?period=2026-10&summary=1`` - each group's summary, as the
      desk's summary sheets lay it out (``summary=xlsx`` for the Excel).

    Everybody's performance record is in here, so only those who may set the
    scorecard figures (``_may_set_figures``) may open it, and every download
    is logged with who took it.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        import logging

        from django.http import FileResponse, HttpResponse

        from apps.staff_management import scorecard_archive as sa

        if not _may_set_figures(request.user):
            return Response({"detail": "Only scorecard administrators may open "
                                       "the scorecard archive."}, status=403)
        period = (request.query_params.get("period") or "").strip()
        if not period:
            return Response({"months": sa.months(), "archive": sa.archive_dir()})
        log = logging.getLogger("scorecard.archive")
        summary = request.query_params.get("summary")
        if summary:
            # Each group's summary, as the desk's summary sheets lay it out.
            import re

            from apps.staff_management import scorecard_summaries as ss

            if not re.fullmatch(r"\d{4}-\d{2}", period):
                return Response({"detail": "period must be YYYY-MM"}, status=400)
            year, month = (int(x) for x in period.split("-"))
            if not 1 <= month <= 12:
                return Response({"detail": "period must be YYYY-MM"}, status=400)
            if summary == "xlsx":
                log.info("group summaries %s taken by %s", period,
                         request.user.username)
                response = HttpResponse(
                    ss.summaries_workbook(year, month),
                    content_type="application/vnd.openxmlformats-officedocument"
                                 ".spreadsheetml.sheet")
                response["Content-Disposition"] = (
                    f'attachment; filename="Group summaries {period}.xlsx"')
                return response
            return Response({"period": period,
                             "groups": ss.group_summaries(year, month)})
        try:
            if request.query_params.get("download"):
                body = sa.month_zip(period)
                log.info("archive zip %s taken by %s", period, request.user.username)
                response = HttpResponse(body, content_type="application/zip")
                response["Content-Disposition"] = (
                    f'attachment; filename="Scorecards {period}.zip"')
                return response
            rel = request.query_params.get("file")
            if rel:
                full = sa.archived_file(period, rel)
                log.info("archive file %s/%s taken by %s", period, rel,
                         request.user.username)
                return FileResponse(open(full, "rb"), as_attachment=True,
                                    filename=full.replace("\\", "/").rsplit("/", 1)[-1])
            return Response({"period": period, "cards": sa.month_cards(period)})
        except sa.ArchiveNotFound as exc:
            return Response({"detail": str(exc)}, status=404)
