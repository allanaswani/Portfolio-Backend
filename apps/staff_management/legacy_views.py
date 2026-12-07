"""
Views for the legacy staff_management tables ported from hf_group_project-master.

- managed=True tables → full CRUD (list/create, retrieve/update/destroy) + CSV upload.
- managed=False tables → list/retrieve; ETL populates them, but the manual admin
  endpoints (create + CSV upload) write them too, exactly like the old backend.
  The router has no write opinion on unmanaged models, so those writes fall
  through to `default` — the same physical database in this deployment.
- Manual CSV uploads (merchant tills, weighted-sales daily accounts/dormancy,
  retail-allocated-portfolio) target the REAL warehouse tables with the old
  backend's per-dataset semantics — see the upload views at the bottom.
"""

import logging

import django_filters.rest_framework
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import generics, status
from rest_framework import serializers as drf_serializers
from rest_framework.filters import SearchFilter
from rest_framework.permissions import IsAuthenticated

from core.permissions import AdministrationWrites
from rest_framework.response import Response
from rest_framework.views import APIView

from core.pagination import StandardPagination
from core.search import ServerDownloadMixin
from core.csv_upload import AmendingCsvUploadView

from . import rm_kpi_base_summary_service
from .views import BaseCsvUploadView
from .models import (
    BranchEmployeeDmcData, BranchFinalEmployeeDmcData, Drawdown, DrawdownDaily,
    InsurancePolicy, TradeFinanceData, CustMonthlyFtp, DailySalesAccountsWithCto,
    DailyDormancyConvertedAccount, MerchantBankTillManualData, IapplyLoanApproval,
    Product, StaffEmployeeData, LeaveRecord, EmployeeRoleHistory, RmKPIBaseSummary,
    MissingEmployeeActual, TelesalesStaff, TelesalesDormantTillsAllocation,
    BranchDepartmentCost, PremiumTypeMapping, OperatingExpenseMapping,
)
from apps.portfolio.models import RetailAllocatedPortfolio
from .serializers import (
    BranchEmployeeDmcDataSerializer, BranchFinalEmployeeDmcDataSerializer,
    DrawdownSerializer, DrawdownDailySerializer, InsurancePolicySerializer,
    TradeFinanceDataSerializer, CustMonthlyFtpSerializer,
    DailySalesAccountsWithCtoSerializer, DailyDormancyConvertedAccountSerializer,
    MerchantBankTillManualDataSerializer, IapplyLoanApprovalSerializer,
    ProductSerializer, StaffEmployeeDataSerializer, LeaveRecordSerializer,
    EmployeeRoleHistorySerializer, RmKPIBaseSummarySerializer,
    MissingEmployeeActualSerializer, TelesalesStaffSerializer,
    TelesalesDormantTillsAllocationSerializer, BranchDepartmentCostSerializer,
    OperatingExpenseMappingSerializer,
    PremiumTypeMappingSerializer,
)

logger = logging.getLogger(__name__)

TAG = ["Staff Management — Legacy Data"]
DjangoFilterBackend = django_filters.rest_framework.DjangoFilterBackend


# ── Branch DMC target data (managed) ──────────────────────────────────────────

@extend_schema(tags=TAG)
class BranchEmployeeDmcListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = BranchEmployeeDmcDataSerializer
    pagination_class = StandardPagination
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ["sales_code", "brn_code", "staff_branch", "staff_zone", "team_leader", "active"]
    queryset = BranchEmployeeDmcData.objects.all().order_by("-id")


@extend_schema(tags=TAG)
class BranchEmployeeDmcDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = BranchEmployeeDmcDataSerializer
    queryset = BranchEmployeeDmcData.objects.all()


@extend_schema(tags=TAG)
class BranchEmployeeDmcCsvUploadView(AmendingCsvUploadView):
    """Upsert on (staff_pf_number, staff_role).

    **Not on sales_code.** The legacy uploader keyed on it, which meant a row
    carrying a code never matched the same person's existing row with a blank
    one - so uploading codes for staff who had none created a second row each
    time instead of filling the blank in. That is how Purity Zawadi ends up on
    the Sales team page twice, once with a code and once without.

    A sales code is something we are SETTING on a person, so it cannot also be
    part of deciding which person this is. PF number and role are.
    """

    model = BranchEmployeeDmcData
    serializer_class = BranchEmployeeDmcDataSerializer
    result_filename = "branch_employee_dmc_data_upload_results"
    # date_time_etl is an auto-filled ETL housekeeping column (default=now); the
    # old backend never required it in the CSV, so don't demand it here either.
    excluded_columns = ("id", "updated_at", "date_time_etl")

    def save_valid(self, row, serializer):
        data = serializer.validated_data
        pf = data.get("staff_pf_number")
        role = data.get("staff_role")
        if not pf:
            return {"staff_pf_number": "Required - it is how a person is matched."}

        existing = BranchEmployeeDmcData.objects.filter(
            staff_pf_number=pf, staff_role=role)
        count = existing.count()

        if count == 0:
            BranchEmployeeDmcData.objects.create(**data)
            return None

        # Duplicates already in the table from the old behaviour: update every
        # one rather than picking a winner, and say so on the results row.
        # update_or_create would raise MultipleObjectsReturned here and fail the
        # whole row, which would hide the problem instead of repairing it.
        for instance in existing:
            for field, value in data.items():
                setattr(instance, field, value)
            instance.save()

        if count > 1:
            row["note"] = (
                f"{count} existing rows for PF {pf} / {role} were updated - "
                f"duplicates from the previous upload behaviour. Run "
                f"`manage.py dedupe_sales_staff` to merge them.")
        return None


@extend_schema(tags=TAG)
class BranchFinalEmployeeDmcListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = BranchFinalEmployeeDmcDataSerializer
    pagination_class = StandardPagination
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ["sales_code", "brn_code", "staff_branch", "staff_zone", "team_leader", "active"]
    queryset = BranchFinalEmployeeDmcData.objects.all().order_by("-id")


@extend_schema(tags=TAG)
class BranchFinalEmployeeDmcDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = BranchFinalEmployeeDmcDataSerializer
    queryset = BranchFinalEmployeeDmcData.objects.all()


@extend_schema(tags=TAG)
class BranchFinalEmployeeDmcCsvUploadView(AmendingCsvUploadView):
    """Upsert on staff_branch — ported from legacy."""

    model = BranchFinalEmployeeDmcData
    serializer_class = BranchFinalEmployeeDmcDataSerializer
    result_filename = "branch_final_employee_dmc_data_upload_results"
    excluded_columns = ("id", "updated_at", "date_update_etl")

    def save_valid(self, row, serializer):
        data = serializer.validated_data
        BranchFinalEmployeeDmcData.objects.update_or_create(
            staff_branch=data.get("staff_branch"),
            defaults=data,
        )
        return None


# ── Drawdown (managed) + DrawdownDaily (warehouse, read-only) ──────────────────

@extend_schema(tags=TAG)
class DrawdownListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = DrawdownSerializer
    pagination_class = StandardPagination
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ["cust_id", "branch", "segment", "year_month", "unit_code"]
    queryset = Drawdown.objects.all().order_by("-id")


@extend_schema(tags=TAG)
class DrawdownDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = DrawdownSerializer
    queryset = Drawdown.objects.all()


@extend_schema(tags=TAG)
class DrawdownCsvUploadView(BaseCsvUploadView):
    # Write to DrawdownDaily (table ``drawdown_daily``) — the SAME table the list,
    # search, single-create and update all use (drawdown-daily/). The upload was
    # wired to the separate ``drawdown`` table (DrawdownSerializer), so uploaded
    # rows never appeared in the drawdowns screen. The whole UI (columns, create
    # form) is built on DrawdownDaily fields, so the uploaded CSV matches this.
    serializer_class = DrawdownDailySerializer


@extend_schema(tags=TAG)
class DrawdownDailyListView(ServerDownloadMixin, generics.ListCreateAPIView):
    # ListCreate (not List): the old drawdown-daily/ accepted POSTs from the
    # data-management screens. drawdown_daily is unmanaged, but DB_*/DW_* point
    # at the same physical database in this deployment, so the write lands in
    # the right table.
    # Newest-first: without ordering the list is oldest-first, so freshly-added
    # rows (highest id) land on the last page and look "missing" after a save.
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = DrawdownDailySerializer
    pagination_class = StandardPagination
    # Server search + paging + one-request download (QA DT-003, Dec 2026: the
    # screen crawled pages in the browser and stopped at 5,000 rows).
    filter_backends = [DjangoFilterBackend, SearchFilter]
    filterset_fields = ["cust_id", "unit_code", "id_product", "customer_segment"]
    search_fields = ["account_number", "cust_id", "customer_name", "salesperson", "product_desc",
                     "customer_segment"]
    queryset = DrawdownDaily.objects.all().order_by("-id")


@extend_schema(tags=TAG)
class DrawdownDailyDetailView(generics.RetrieveUpdateDestroyAPIView):
    # Retrieve + update + delete, like the old backend's DrawdownDailyView
    # (GET/PUT/DELETE). Editing (e.g. correcting a sales code) sent PUT here and
    # got 405 while this was a read-only RetrieveAPIView.
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = DrawdownDailySerializer
    queryset = DrawdownDaily.objects.all()

    def get_permissions(self):
        # A deleted drawdown cannot be brought back (drawdown_daily keeps no
        # history), so only Administration - the menu this page sits in - may
        # delete. Reading and editing are as they were.
        if self.request.method == "DELETE":
            from core.permissions import IsAdministrationUser

            return [IsAuthenticated(), IsAdministrationUser()]
        return super().get_permissions()

    def perform_destroy(self, instance):
        import logging

        # The row as it stood, so a delete can be traced and re-keyed if it
        # was a mistake.
        logging.getLogger(__name__).warning(
            "drawdown_daily %s deleted by %s: %s", instance.pk,
            self.request.user.get_username(),
            DrawdownDailySerializer(instance).data)
        instance.delete()


# ── Insurance policies (managed) ──────────────────────────────────────────────

@extend_schema(tags=TAG)
class InsurancePolicyListCreateView(ServerDownloadMixin, generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = InsurancePolicySerializer
    pagination_class = StandardPagination
    filter_backends = [DjangoFilterBackend, SearchFilter]   # QA DT-003: server paging, no 5,000 cap
    filterset_fields = ["branch", "code", "rm", "month", "year", "product", "underwriter"]
    search_fields = ["insured", "policy_no", "r_number", "sales_person", "code", "branch", "product", "rm"]
    queryset = InsurancePolicy.objects.all().order_by("-id")


@extend_schema(tags=TAG)
class InsurancePolicySummaryView(APIView):
    """GET insurance-policy/summary/ - policy count, premiums and sum insured over
    EVERY policy, and by product. The Business Performance Bancassurance tiles
    added these up in the browser from a list capped at 5,000 rows (QA DT-003)."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        from django.db.models import Count, Sum, Value
        from django.db.models.functions import Coalesce, NullIf, Trim

        qs = InsurancePolicy.objects.all()
        totals = qs.aggregate(policies=Count("id"), premiums=Sum("premiums"), sum_insured=Sum("sum_insured"))
        by_product = (qs.annotate(label=Coalesce(NullIf(Trim("product"), Value("")), Value("Other")))
                      .values("label").annotate(count=Count("id"), premiums=Sum("premiums"))
                      .order_by("-premiums"))
        money = lambda v: float(v or 0)
        return Response({
            "policies": totals["policies"],
            "premiums": money(totals["premiums"]),
            "sum_insured": money(totals["sum_insured"]),
            "by_product": [{"label": r["label"], "count": r["count"], "premiums": money(r["premiums"])}
                           for r in by_product],
        })


@extend_schema(tags=TAG)
class InsurancePolicyDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = InsurancePolicySerializer
    queryset = InsurancePolicy.objects.all()


@extend_schema(tags=TAG)
class InsurancePolicyCsvUploadView(AmendingCsvUploadView):
    """
    Replace-by-year load: delete existing rows for the upload's year, then insert.
    Parses dd/mm/YYYY dates and coerces money columns (blank → 0). Ported from legacy.

    Faithfulness note: the legacy view consumed the first data row via ``next(reader)``
    just to read its year, silently dropping it. ``before_rows`` reads the year from
    the full list, so every row is now imported.
    """

    model = InsurancePolicy
    serializer_class = InsurancePolicySerializer
    result_filename = "insurance_policy_upload_results"
    excluded_columns = ("id", "updated_at")
    _MONEY = ("sum_insured", "premiums", "paid", "balance", "commission")

    def before_rows(self, rows):
        if rows and rows[0].get("year"):
            InsurancePolicy.objects.filter(year=rows[0]["year"]).delete()

    def amend_row(self, row):
        row["starting_date"] = self.parse_date(row.get("starting_date"), "%d/%m/%Y", "%Y-%m-%d")
        row["ending_date"] = self.parse_date(row.get("ending_date"), "%d/%m/%Y", "%Y-%m-%d")
        for field in self._MONEY:
            row[field] = self.to_float(row.get(field))


# ── Premium type mapping (managed) ────────────────────────────────────────────
# What kind of product each insurance product IS. insurance_policies.product is
# free text typed per upload, so the classification cannot live on the policy
# row — it would be re-decided every load. This decides it once per product.

@extend_schema(tags=TAG)
class PremiumTypeMappingListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = PremiumTypeMappingSerializer
    pagination_class = StandardPagination
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ["product", "premium_type", "policy_category",
                        "vic_check", "life_policy_check"]
    queryset = PremiumTypeMapping.objects.all().order_by("product")


@extend_schema(tags=TAG)
class PremiumTypeMappingDetailView(generics.RetrieveUpdateDestroyAPIView):
    """Addressed BY PRODUCT NAME — ``product`` is the model's primary key,
    because the real table has no surrogate key. The route uses ``path:`` so a
    product containing a slash ("MOTOR/PRIVATE") still resolves; ``str:`` would
    404 on it. Who changed what is in the simple_history table."""

    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = PremiumTypeMappingSerializer
    queryset = PremiumTypeMapping.objects.all()


@extend_schema(tags=TAG)
class PremiumTypeMappingCsvUploadView(AmendingCsvUploadView):
    """Upsert on product, case-insensitively.

    Deliberately NOT the replace-by-year load the policy and trade-finance
    uploads use. Those are periodic extracts where the file IS the year; this is
    a reference list that grows. Emptying it because somebody uploaded five
    corrections would unclassify every other product, and nothing on the screen
    would say so.

    A product already in the table is updated in place, so re-uploading the same
    file is a no-op rather than a constraint violation.
    """

    model = PremiumTypeMapping
    serializer_class = PremiumTypeMappingSerializer
    result_filename = "premium_types_mapping_upload_results"
    # No surrogate key and no timestamps on this table — every column is a
    # column the uploader is expected to supply.
    excluded_columns = ()

    def amend_row(self, row):
        for field in ("product", "vic_check", "life_policy_check",
                      "premium_type", "policy_category"):
            row[field] = (row.get(field) or "").strip()

    def build_serializer(self, row):
        """Bind to the existing mapping when this product is already there.

        Binding the INSTANCE is what makes this an update; a row carrying an
        `id` would not, because there is no id on this table and it would be
        read-only anyway. It also lets the uniqueness check exclude the row
        being edited from the clash it looks for.

        Matched case-insensitively, so a file saying "IpP" corrects the "ipp"
        already mapped rather than adding a rival. The STORED spelling is then
        kept: `product` is the primary key, and letting the file rewrite it
        would make this a rename — a delete and an insert — when all the
        uploader meant was to correct the classification. A deliberate rename is
        the edit form's job, where it is one visible act.
        """
        instance = PremiumTypeMapping.objects.filter(
            product__iexact=row.get("product") or "").first()
        if instance is None:
            return self.serializer_class(data=row)
        row["product"] = instance.pk
        return self.serializer_class(instance, data=row)


# ── Trade finance (managed) ───────────────────────────────────────────────────

@extend_schema(tags=TAG)
class TradeFinanceListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = TradeFinanceDataSerializer
    pagination_class = StandardPagination
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ["originating_branch", "rm_code", "product_type", "segment", "month", "year", "currency"]
    queryset = TradeFinanceData.objects.all().order_by("-id")


@extend_schema(tags=TAG)
class TradeFinanceSummaryView(APIView):
    """GET trade-finance/summary/ - the trade book over EVERY record, in shillings.

    amount_fcy is in the guarantee's own currency, so the KES figure is
    amount_fcy x fx_rate exactly as the Trade Finance report computes amount_lcy
    (datawarehouse-etls trade_finance_report.py, lines 768 and 3194; a 0 rate
    gives 0 there too, and the upload already turns a blank rate into 1).
    Business Performance used to add
    USD, EUR and KES amounts together as shillings, and read a `balance` field
    the table does not have, so its balance tile and chart were always empty.
    ``?year=`` limits it to one year."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        from django.db.models import Count, DecimalField, ExpressionWrapper, F, Sum

        qs = TradeFinanceData.objects.all()
        if request.query_params.get("year"):
            qs = qs.filter(year=str(request.query_params["year"]).strip())
        kes = ExpressionWrapper(F("amount_fcy") * F("fx_rate"),
                                output_field=DecimalField(max_digits=38, decimal_places=6))
        qs = qs.annotate(amount_kes=kes)
        totals = qs.aggregate(facilities=Count("id"), amount_kes=Sum("amount_kes"),
                              commission_kes=Sum("commission_lcy"))
        money = lambda v: round(float(v or 0), 2)
        by_product = (qs.values("product_type").annotate(count=Count("id"), amount_kes=Sum("amount_kes"))
                      .order_by("-amount_kes"))
        by_currency = (qs.values("currency").annotate(count=Count("id"), amount_fcy=Sum("amount_fcy"),
                                                      amount_kes=Sum("amount_kes"))
                       .order_by("-amount_kes"))
        return Response({
            "facilities": totals["facilities"],
            "amount_kes": money(totals["amount_kes"]),
            "commission_kes": money(totals["commission_kes"]),
            "by_product": [{"label": (r["product_type"] or "").strip() or "Other", "count": r["count"],
                            "amount_kes": money(r["amount_kes"])} for r in by_product],
            "by_currency": [{"currency": (r["currency"] or "").strip().upper() or "KES", "count": r["count"],
                             "amount_fcy": money(r["amount_fcy"]), "amount_kes": money(r["amount_kes"])}
                            for r in by_currency],
        })


@extend_schema(tags=TAG)
class TradeFinanceDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = TradeFinanceDataSerializer
    queryset = TradeFinanceData.objects.all()


@extend_schema(tags=TAG)
class TradeFinanceCsvUploadView(AmendingCsvUploadView):
    """
    Replace-by-year load: delete rows for the upload's year, then insert. Coerces
    money/rate columns (blank → 0, fx_rate blank → 1). Ported from legacy.
    (Same first-row fix as InsurancePolicyCsvUploadView.)
    """

    model = TradeFinanceData
    serializer_class = TradeFinanceDataSerializer
    result_filename = "trade_finance_data_upload_results"
    excluded_columns = ("id", "updated_at")
    _MONEY = ("amount_fcy", "commission_lcy", "cash_cover_amount", "cash_cover_percentage")

    def before_rows(self, rows):
        if rows and rows[0].get("year"):
            TradeFinanceData.objects.filter(year=rows[0]["year"]).delete()

    def amend_row(self, row):
        for field in self._MONEY:
            row[field] = self.to_float(row.get(field))
        row["fx_rate"] = self.to_float(row.get("fx_rate"), default=1.0)

    def post(self, request, *args, **kwargs):
        # The upload replaces the year's rows with new ones, and the Trade
        # Register reads its own entries: without this the register kept only
        # what was typed into it (77 rows against Administration's 856).
        response = super().post(request, *args, **kwargs)
        if response.status_code < 400:
            from apps.trade_register.mirror import mirror_trade_finance
            try:
                mirror_trade_finance()
            except Exception:  # noqa: BLE001 - the upload itself succeeded
                logger.exception("Trade register mirror after TF upload failed")
        return response


# ── Customer monthly FTP (managed) ────────────────────────────────────────────

@extend_schema(tags=TAG)
class CustMonthlyFtpListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = CustMonthlyFtpSerializer
    pagination_class = StandardPagination
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ["cust_cif", "current_year"]
    queryset = CustMonthlyFtp.objects.all().order_by("-id")


@extend_schema(tags=TAG)
class CustMonthlyFtpDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = CustMonthlyFtpSerializer
    queryset = CustMonthlyFtp.objects.all()


@extend_schema(tags=TAG)
class CustMonthlyFtpCsvUploadView(BaseCsvUploadView):
    serializer_class = CustMonthlyFtpSerializer


# ── Weighted-sales warehouse reads (read-only) ────────────────────────────────

@extend_schema(tags=TAG)
class DailySalesAccountsWithCtoListView(ServerDownloadMixin, generics.ListAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = DailySalesAccountsWithCtoSerializer
    pagination_class = StandardPagination
    filter_backends = [DjangoFilterBackend, SearchFilter]   # QA DT-003: server paging, no 5,000 cap
    filterset_fields = ["cust_cif", "brn_code", "sale_code", "customer_segment", "account_status"]
    search_fields = ["acc_num", "cust_cif", "full_name", "sale_code", "customer_segment", "account_status"]
    # A fixed order, or a page can repeat or skip rows between requests.
    queryset = DailySalesAccountsWithCto.objects.all().order_by("-id")


@extend_schema(tags=TAG)
class DailyDormancyConvertedAccountListView(ServerDownloadMixin, generics.ListAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = DailyDormancyConvertedAccountSerializer
    pagination_class = StandardPagination
    filter_backends = [DjangoFilterBackend, SearchFilter]   # QA DT-003: server paging, no 5,000 cap
    filterset_fields = ["cust_cif", "brn_code", "customer_segment", "current_status"]
    search_fields = ["acc_num", "cust_cif", "full_name", "customer_segment", "current_status", "action_user"]
    queryset = DailyDormancyConvertedAccount.objects.all().order_by("-id")


@extend_schema(tags=TAG)
class MerchantBankTillManualListView(generics.ListCreateAPIView):
    # Old endpoint was list+create (MerchantBankTillListCreateView).
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = MerchantBankTillManualDataSerializer
    pagination_class = StandardPagination
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ["seller_code", "sellercode", "current_branch", "brn_zone", "staff_role"]
    queryset = MerchantBankTillManualData.objects.all().order_by("-id")


@extend_schema(tags=TAG)
class MerchantBankTillManualDetailView(generics.RetrieveUpdateDestroyAPIView):
    # Retrieve + update + delete, like the old backend's MerchantBankTillDetailView.
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = MerchantBankTillManualDataSerializer
    queryset = MerchantBankTillManualData.objects.all()


@extend_schema(tags=TAG)
class IapplyLoanApprovalListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = IapplyLoanApprovalSerializer
    pagination_class = StandardPagination
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ["branch", "product_category", "customer_id", "segment", "month", "open_closed"]
    queryset = IapplyLoanApproval.objects.all()


@extend_schema(tags=TAG)
class ProductListView(generics.ListCreateAPIView):
    # Old endpoint was list+create (product mapping admin screen).
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = ProductSerializer
    pagination_class = StandardPagination
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ["code", "product_map", "focus", "sme_pb"]
    queryset = Product.objects.all().order_by("-id")


@extend_schema(tags=TAG)
class ProductDetailView(generics.RetrieveUpdateAPIView):
    # Retrieve + update — the admin "Update" button PUTs here (was GET-only, 405).
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = ProductSerializer
    queryset = Product.objects.all()


@extend_schema(tags=TAG)
class ProductMappingCsvUploadView(APIView):
    """Upsert product_mapping rows from a CSV (keyed on ``code``). Ports the old
    backend's ProductCSVUploadView.

    Unlike the ETL warehouse datasets (which upload to managed *_upload mirrors),
    product_mapping is app-owned reference/config data — the FD product
    classification and the CEO fixed-deposit summaries read it live — so the
    upload writes straight to it. Each row runs in its own savepoint so one bad
    row doesn't abort the batch, and a results ZIP (successful/failed) is returned.
    """

    permission_classes = [IsAuthenticated, AdministrationWrites]
    REQUIRED = ["code", "product_description", "product_map", "focus", "sme_pb"]

    def post(self, request, *args, **kwargs):
        import csv, io, zipfile
        from django.db import connection, transaction
        from django.http import HttpResponse

        f = request.FILES.get("file")
        if not f:
            return Response({"error": "No file uploaded"}, status=status.HTTP_400_BAD_REQUEST)
        if not f.name.lower().endswith(".csv"):
            return Response({"error": "File must be a CSV"}, status=status.HTTP_400_BAD_REQUEST)
        try:
            decoded = f.read().decode("utf-8-sig", errors="replace").splitlines()
        except Exception as e:
            return Response({"error": f"Could not read file: {e}"}, status=status.HTTP_400_BAD_REQUEST)

        reader = csv.DictReader(decoded)
        fieldnames = reader.fieldnames or []
        missing = [c for c in self.REQUIRED if c not in fieldnames]
        if missing:
            return Response({"error": f"Missing columns in CSV: {missing}"}, status=status.HTTP_400_BAD_REQUEST)

        success_buf, fail_buf = io.StringIO(), io.StringIO()
        sw = csv.DictWriter(success_buf, fieldnames=fieldnames)
        fw = csv.DictWriter(fail_buf, fieldnames=list(fieldnames) + ["error"])
        sw.writeheader(); fw.writeheader()
        created = updated = 0

        for row in reader:
            code = (row.get("code") or "").strip()
            if not code:
                row["error"] = "Missing 'code'"; fw.writerow(row); continue
            # loan_* columns are optional in the CSV — blank/absent leaves them NULL.
            _opt = lambda k: ((row.get(k) or "").strip() or None)
            vals = [row.get("product_description"), row.get("product_map"),
                    row.get("focus"), row.get("sme_pb"),
                    _opt("loan_category"), _opt("loan_security"), _opt("loan_collateral")]
            try:
                with transaction.atomic(), connection.cursor() as cur:
                    cur.execute(
                        "UPDATE product_mapping SET product_description=%s, product_map=%s, "
                        "focus=%s, sme_pb=%s, loan_category=%s, loan_security=%s, "
                        "loan_collateral=%s WHERE code=%s",
                        vals + [code],
                    )
                    if cur.rowcount == 0:
                        cur.execute(
                            "INSERT INTO product_mapping (code, product_description, product_map, "
                            "focus, sme_pb, loan_category, loan_security, loan_collateral, "
                            "date_created) VALUES (%s,%s,%s,%s,%s,%s,%s,%s, now())",
                            [code] + vals,
                        )
                        created += 1
                    else:
                        updated += 1
                sw.writerow(row)
            except Exception as e:
                row["error"] = str(e); fw.writerow(row)

        resp = HttpResponse(content_type="application/zip")
        resp["Content-Disposition"] = 'attachment; filename="product_mapping_upload_results.zip"'
        with zipfile.ZipFile(resp, "w") as zf:
            zf.writestr("successful_records.csv", success_buf.getvalue())
            zf.writestr("failed_records.csv", fail_buf.getvalue())
        resp["X-Records-Created"] = str(created)
        resp["X-Records-Updated"] = str(updated)
        return resp


# ── Staff master / leave / role history (managed) ─────────────────────────────

@extend_schema(tags=TAG)
class StaffEmployeeListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = StaffEmployeeDataSerializer
    pagination_class = StandardPagination
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ["sales_code", "department", "staff_unit", "staff_org_unit", "employee_category", "is_active"]
    queryset = StaffEmployeeData.objects.all()


@extend_schema(tags=TAG)
class StaffEmployeeDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = StaffEmployeeDataSerializer
    queryset = StaffEmployeeData.objects.all()


@extend_schema(tags=TAG)
class StaffEmployeeCsvUploadView(BaseCsvUploadView):
    serializer_class = StaffEmployeeDataSerializer


@extend_schema(tags=TAG)
class LeaveRecordListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = LeaveRecordSerializer
    pagination_class = StandardPagination
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ["sales_code", "leave_type"]
    queryset = LeaveRecord.objects.all()


@extend_schema(tags=TAG)
class LeaveRecordDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = LeaveRecordSerializer
    queryset = LeaveRecord.objects.all()


@extend_schema(tags=TAG)
class LeaveRecordCsvUploadView(BaseCsvUploadView):
    serializer_class = LeaveRecordSerializer


@extend_schema(tags=TAG)
class EmployeeRoleHistoryListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = EmployeeRoleHistorySerializer
    pagination_class = StandardPagination
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ["sales_code", "role_code", "role_status"]
    queryset = EmployeeRoleHistory.objects.all()


@extend_schema(tags=TAG)
class EmployeeRoleHistoryDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = EmployeeRoleHistorySerializer
    queryset = EmployeeRoleHistory.objects.all()


@extend_schema(tags=TAG)
class EmployeeRoleHistoryCsvUploadView(BaseCsvUploadView):
    serializer_class = EmployeeRoleHistorySerializer


# ── RM KPI base summary (managed) ─────────────────────────────────────────────

@extend_schema(tags=TAG)
class RmKPIBaseSummaryListCreateView(generics.ListCreateAPIView):
    """Old rm-kpi-base-summary/ — lists the rm_kpi_base_summary rows (and accepts
    POSTs from the admin screen), matching RmKPIBaseSummaryListCreateView in the
    old backend. The computed PortfolioRmDepositTrends aggregate the new backend
    served here had a different shape."""
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = RmKPIBaseSummarySerializer
    pagination_class = StandardPagination
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ["sales_code", "kpi_code"]
    queryset = RmKPIBaseSummary.objects.all()


@extend_schema(tags=TAG)
class RmKPIBaseSummaryDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = RmKPIBaseSummarySerializer
    queryset = RmKPIBaseSummary.objects.all()


@extend_schema(tags=TAG)
class RmKPIBaseSummaryCsvUploadView(AmendingCsvUploadView):
    """
    Upsert RM KPIs from a long-form CSV (one row per KPI), keyed on
    (sales_code, eom_date, kpi_code). Ported from the legacy upsert uploader.
    """

    model = RmKPIBaseSummary
    serializer_class = RmKPIBaseSummarySerializer
    result_filename = "rm_kpi_base_summary_upload_results"

    def save_valid(self, row, serializer):
        rm_kpi_base_summary_service.upsert_rm_kpi_base_summary(serializer.validated_data)
        return None


@extend_schema(tags=TAG)
class RmKPIBaseSummaryRefreshView(APIView):
    """
    Recompute ``rm_kpi_base_summary`` from ``customer_allocation_base`` — the legacy
    pivot that derives six RM KPIs per rm_code and upserts them as long-form rows.
    """
    permission_classes = [IsAuthenticated, AdministrationWrites]

    def post(self, request):
        result = rm_kpi_base_summary_service.bulk_insert_from_kpi_query()
        return Response({
            "status": "completed",
            "message": "RM KPI base summary recomputed from customer_allocation_base.",
            "inserted": result["inserted"],
            "error_count": len(result["errors"]),
            "errors": result["errors"][:50],
            "rows": RmKPIBaseSummary.objects.count(),
            "triggered_at": timezone.now().isoformat(),
        })


# ── Missing actuals (managed) ─────────────────────────────────────────────────

@extend_schema(tags=TAG)
class MissingEmployeeActualListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = MissingEmployeeActualSerializer
    pagination_class = StandardPagination
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ["sales_code", "role_code", "kpi_code", "eom_date"]
    queryset = MissingEmployeeActual.objects.all()


# ── Employee summary (StaffEmployeeData aggregate) ────────────────────────────

@extend_schema(tags=TAG)
class EmployeeSummaryView(APIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]

    def get(self, request):
        from django.db.models import Count
        qs = StaffEmployeeData.objects.all()
        total = qs.count()
        active = qs.filter(is_active=True).count()
        by_dept = list(
            qs.values("department").annotate(count=Count("id")).order_by("-count")
        )
        by_category = list(
            qs.values("employee_category").annotate(count=Count("id")).order_by("-count")
        )
        return Response({
            "total": total,
            "active": active,
            "inactive": total - active,
            "by_department": by_dept,
            "by_category": by_category,
        })


# ── Telesales (managed) ───────────────────────────────────────────────────────

@extend_schema(tags=TAG)
class TelesalesStaffListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = TelesalesStaffSerializer
    pagination_class = StandardPagination
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ["sales_code", "branch", "role", "team_leader"]
    queryset = TelesalesStaff.objects.all()


@extend_schema(tags=TAG)
class TelesalesStaffDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = TelesalesStaffSerializer
    queryset = TelesalesStaff.objects.all()


@extend_schema(tags=TAG)
class TelesalesStaffCsvUploadView(BaseCsvUploadView):
    serializer_class = TelesalesStaffSerializer


@extend_schema(tags=TAG)
class TelesalesDormantTillsListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = TelesalesDormantTillsAllocationSerializer
    pagination_class = StandardPagination
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ["sellercode", "code", "branch", "allocated_seller_person"]
    queryset = TelesalesDormantTillsAllocation.objects.all()


@extend_schema(tags=TAG)
class TelesalesDormantTillsDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = TelesalesDormantTillsAllocationSerializer
    queryset = TelesalesDormantTillsAllocation.objects.all()


@extend_schema(tags=TAG)
class TelesalesDormantTillsCsvUploadView(BaseCsvUploadView):
    serializer_class = TelesalesDormantTillsAllocationSerializer


# ── Retail allocated portfolio (portfolio app, warehouse, read-only) ──────────

@extend_schema(tags=TAG)
class RetailAllocatedPortfolioListView(generics.ListCreateAPIView):
    # Old endpoint was list+create (allocation admin screen posts new rows).
    permission_classes = [IsAuthenticated, AdministrationWrites]
    pagination_class = StandardPagination
    # Server-side search so the (large) allocation base can be paged instead of
    # pulled whole and filtered in the browser. `?search=` matches the text columns;
    # `?sales_code=` / `?main_segment=` are exact filters.
    filter_backends = [SearchFilter, DjangoFilterBackend]
    search_fields = ["customer_name", "sales_code", "rm_name", "main_segment"]
    filterset_fields = ["sales_code", "main_segment"]

    def get_serializer_class(self):
        from apps.portfolio.models import RetailAllocatedPortfolio
        from rest_framework import serializers as drf

        class _Serializer(drf.ModelSerializer):
            class Meta:
                model = RetailAllocatedPortfolio
                fields = "__all__"

        return _Serializer

    def get_queryset(self):
        from apps.portfolio.models import RetailAllocatedPortfolio
        return RetailAllocatedPortfolio.objects.all().order_by("cust_id")


@extend_schema(tags=TAG)
class RetailAllocatedPortfolioDetailView(generics.RetrieveUpdateAPIView):
    """Read one allocation row, and reallocate it.

    This was ``RetrieveAPIView``, so the Update Allocation dialog on
    /management/portfolio-allocations sent its PUT and got **405 Method Not
    Allowed** every time. The dialog has always been able to open, fill and
    submit; the endpoint behind it simply had no write half.

    DELETE is deliberately still absent. A customer whose allocation row is
    removed does not become unallocated, they vanish from the allocation base
    altogether - out of every RM's book and off every scorecard that reads it.
    Reallocation is the operation this screen is for.
    """

    permission_classes = [IsAuthenticated, AdministrationWrites]

    def get_serializer_class(self):
        from apps.portfolio.models import RetailAllocatedPortfolio
        from rest_framework import serializers as drf

        class _Serializer(drf.ModelSerializer):
            class Meta:
                model = RetailAllocatedPortfolio
                fields = "__all__"
                # The warehouse stamps this; a client must not set it, and
                # ``perform_update`` below writes it on every reallocation so
                # there is a record of when a book changed hands.
                read_only_fields = ("updated_at",)

        return _Serializer

    def get_queryset(self):
        from apps.portfolio.models import RetailAllocatedPortfolio
        return RetailAllocatedPortfolio.objects.all()

    def perform_update(self, serializer):
        """Move EVERY row this customer has, not just the one that was opened.

        ``retail_allocated_portfolio`` has no unique key on ``cust_id`` - the
        ETL can leave a customer with several rows, which is the fan-out this
        codebase has already been bitten by twice. Updating only the row whose
        ``id`` the dialog happened to load would leave the customer's other
        rows pointing at the previous RM, so the book would read as split:
        some queries would find the new owner, the DISTINCT ones would find
        whichever row sorted first, and the scorecards either side would
        disagree about whose customer this is.

        So the reallocation is applied to the whole customer. The row that was
        opened is saved through the serializer as usual, and the siblings are
        brought with it.
        """
        from django.utils import timezone

        from apps.portfolio.models import RetailAllocatedPortfolio

        row = serializer.save(updated_at=timezone.now())

        moved = 0
        if row.cust_id is not None:
            siblings = (RetailAllocatedPortfolio.objects
                        .filter(cust_id=row.cust_id)
                        .exclude(pk=row.pk))
            moved = siblings.update(
                sales_code=row.sales_code, rm_name=row.rm_name,
                email=row.email, branch=row.branch,
                main_segment=row.main_segment, updated_at=row.updated_at)

        # Surfaced on the response so the screen can say "this customer had
        # four rows and all four moved" rather than appearing to half-work.
        self._siblings_moved = moved
        self._base_moved = self._move_allocation_base(row)

    @staticmethod
    def _move_allocation_base(row):
        """Carry the reallocation into ``customer_allocation_base``.

        TWO TABLES, AND NOTHING JOINED THEM.

        This dialog writes ``retail_allocated_portfolio``. The Portfolio
        Reallocation screens - the customer page, its header, its search -
        read ``customer_allocation_base``, which is a different table
        altogether. So a customer moved here kept reading "Allocated:
        Unmanaged" on the reallocation page afterwards, and not for a moment:
        for ever. It was reported as the change "not taking effect
        immediately", but there was no delay involved and no cache. The two
        halves of the same screenfull were never connected.

        Only the CURRENT allocation is written. The ``*_prev`` columns are the
        ETL's own snapshot of the previous state and are left exactly alone -
        the reallocation history people read comes from
        ``portfolio_customer_transfer_history``, not from these, and
        overwriting an ETL column to make a page look right is how a feed
        starts lying.

        ``cust_id`` is numeric on one table and text on the other, so the
        match is made on the text form. Failure here is reported, never
        raised: the allocation itself has already been saved, and losing that
        because a mirror could not be written would be the worse outcome.
        """
        if row.cust_id is None:
            return 0
        try:
            from apps.portfolio_management_enrichment.models import (
                CustomerAllocationBase)

            return (CustomerAllocationBase.objects
                    .filter(cust_id=str(row.cust_id).strip())
                    .update(rm_code=row.sales_code or "",
                            rm_name=row.rm_name or "",
                            rm_branch_code=row.branch or "",
                            main_segment=row.main_segment or ""))
        except Exception:  # noqa: BLE001 - see the docstring
            return 0

    def update(self, request, *args, **kwargs):
        response = super().update(request, *args, **kwargs)
        moved = getattr(self, "_siblings_moved", 0)
        if isinstance(response.data, dict):
            response.data["rows_also_updated"] = moved
            # So the screen can say the reallocation reached the Portfolio
            # Reallocation pages too, rather than leaving somebody to find out
            # by opening one.
            response.data["allocation_base_updated"] = getattr(
                self, "_base_moved", 0)
        return response


# ══════════════════════════════════════════════════════════════════════════════
# Manual CSV uploads of warehouse datasets → the REAL warehouse tables
# ──────────────────────────────────────────────────────────────────────────────
# The old backend wrote these tables directly, and the list endpoints read them —
# so uploads must land there or the uploaded data never shows. The models are
# unmanaged, but DB_* and DW_* point at the same physical database in this
# deployment, so ORM writes (which fall through the router to `default`) hit the
# same tables ETL maintains. Semantics are ported 1:1 from the old backend:
#   • weighted-sales daily accounts / dormancy — FULL REPLACE (delete all, insert CSV)
#   • merchant bank tills                      — per-row UPDATE keyed on `id`
#   • retail allocated portfolio               — UPSERT on cust_id
# Each returns the legacy results-ZIP via AmendingCsvUploadView.
# ══════════════════════════════════════════════════════════════════════════════

@extend_schema(tags=TAG)
class DailySalesAccountsWithCtoUploadCsvView(AmendingCsvUploadView):
    """Old DailySalesAccountsWithCtoCSVUploadView: delete ALL rows, insert the CSV."""

    model = DailySalesAccountsWithCto
    serializer_class = DailySalesAccountsWithCtoSerializer
    result_filename = "weighted_sales_daily_accounts_upload_results"
    excluded_columns = ("id", "etl_date_updated")

    def before_rows(self, rows):
        DailySalesAccountsWithCto.objects.all().delete()


@extend_schema(tags=TAG)
class DailyDormancyConvertedAccountUploadCsvView(AmendingCsvUploadView):
    """Old DailyDormancyConvertedAccountCSVUploadView: delete ALL rows, insert the CSV."""

    model = DailyDormancyConvertedAccount
    serializer_class = DailyDormancyConvertedAccountSerializer
    result_filename = "weighted_sales_dormancy_converted_upload_results"
    excluded_columns = ("id", "etl_date_updated")

    def before_rows(self, rows):
        DailyDormancyConvertedAccount.objects.all().delete()


@extend_schema(tags=TAG)
class MerchantBankTillManualUploadCsvView(AmendingCsvUploadView):
    """Old MerchantBankTillService.bulk_create_from_csv: per-row UPDATE keyed on
    ``id`` — a row whose id doesn't exist in the table fails with
    "Record not found." (the old uploader never created new rows)."""

    model = MerchantBankTillManualData
    serializer_class = MerchantBankTillManualDataSerializer
    result_filename = "merchant_bank_till_manual_upload_results"

    def required_columns(self):
        # The old uploader had no column gate — it updates whatever fields the
        # CSV carries for each `id`.
        return []

    def build_serializer(self, row):
        row_id = (row.get("id") or "").strip()
        instance = MerchantBankTillManualData.objects.filter(pk=row_id).first() if row_id else None
        if instance is None:
            raise ValueError("Record not found.")
        return self.serializer_class(instance=instance, data=row, partial=True)


class _RetailAllocatedPortfolioRowSerializer(drf_serializers.ModelSerializer):
    class Meta:
        model = RetailAllocatedPortfolio
        exclude = ("id",)


@extend_schema(tags=TAG)
class RetailAllocatedPortfolioUploadCsvView(AmendingCsvUploadView):
    """Old RetailAllocatedPortfolioCSVUploadView: upsert on cust_id straight into
    retail_allocated_portfolio."""

    model = RetailAllocatedPortfolio
    serializer_class = _RetailAllocatedPortfolioRowSerializer
    result_filename = "retail_allocated_portfolio_upload_results"
    excluded_columns = ("id", "updated_at")

    def save_valid(self, row, serializer):
        RetailAllocatedPortfolio.objects.update_or_create(
            cust_id=serializer.validated_data.get("cust_id"),
            defaults=serializer.validated_data,
        )
        return None


# ── Branch department cost (manually captured — no warehouse source) ───────────
# The organisation has no cost table at any grain: the "costs per department"
# figures on the CEO deck are hard-coded constants in the frontend with no branch
# dimension. These endpoints are the capture point for the real numbers, so the
# branch Staff & Costs page can show a measured figure instead of an apportioned
# guess. See apps/staff_management/models.py::BranchDepartmentCost.


@extend_schema(tags=TAG)
class BranchDepartmentCostListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = BranchDepartmentCostSerializer
    pagination_class = StandardPagination
    filter_backends = [DjangoFilterBackend, SearchFilter]
    filterset_fields = ["branch", "department", "year", "month"]
    search_fields = ["branch", "department", "notes"]
    queryset = BranchDepartmentCost.objects.all()

    def perform_create(self, serializer):
        data = serializer.validated_data
        # Upsert: re-submitting a month corrects it rather than stacking a second
        # row that would silently double the department's cost.
        obj, _ = BranchDepartmentCost.objects.update_or_create(
            branch=data["branch"], department=data["department"],
            year=data["year"], month=data["month"],
            defaults={**data, "updated_by": self.request.user.get_username()},
        )
        serializer.instance = obj


@extend_schema(tags=TAG)
class BranchDepartmentCostDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = BranchDepartmentCostSerializer
    queryset = BranchDepartmentCost.objects.all()

    def perform_update(self, serializer):
        serializer.save(updated_by=self.request.user.get_username())


@extend_schema(tags=TAG)
class BranchDepartmentCostCsvUploadView(AmendingCsvUploadView):
    """CSV: branch, department, year, month, amount[, staff_cost, other_cost, notes].

    Upserts on (branch, department, year, month), so Finance can re-send a
    corrected month without creating duplicates.
    """

    model = BranchDepartmentCost
    serializer_class = BranchDepartmentCostSerializer
    result_filename = "branch_department_cost_upload_results"
    excluded_columns = ("id", "updated_at", "updated_by")

    def required_columns(self):
        return ["branch", "department", "year", "month", "amount"]

    def amend_row(self, row):
        # Excel exports money as "1,234,567.00"; the serializer would reject it.
        for field in ("amount", "staff_cost", "other_cost"):
            value = row.get(field)
            if isinstance(value, str):
                cleaned = value.replace(",", "").replace('"', "").strip()
                # amount is NOT NULL with a 0 default; the optional split
                # columns are nullable, so a blank there stays blank.
                row[field] = cleaned or ("0" if field == "amount" else None)
        return row

    def save_valid(self, row, serializer):
        data = serializer.validated_data
        BranchDepartmentCost.objects.update_or_create(
            branch=data["branch"], department=data["department"],
            year=data["year"], month=data["month"],
            defaults={**data, "updated_by": self.request.user.get_username()},
        )
        return None


# -- Operating expense mapping (Finance's GL -> expense line spreadsheet) ------
# The companion of BranchDepartmentCost on the same screen: that table says how
# much a department spent, this one says which expense line a GL account belongs
# to. It has lived in Finance's "Operating_expenses_mapping.xlsx" and nothing in
# the warehouse carries the classification, so these endpoints are the capture
# point. See apps/staff_management/models.py::OperatingExpenseMapping.


@extend_schema(tags=TAG)
class OperatingExpenseMappingListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = OperatingExpenseMappingSerializer
    pagination_class = StandardPagination
    filter_backends = [DjangoFilterBackend, SearchFilter]
    filterset_fields = ["gl", "expense_type", "outflow_type"]
    search_fields = ["gl", "expense_type", "operating_expense", "actual_gl_name"]
    queryset = OperatingExpenseMapping.objects.all()

    def perform_create(self, serializer):
        data = serializer.validated_data
        # Upsert on gl: re-sending an account re-tags it rather than stacking a
        # second row, which would put the same money on two expense lines.
        obj, _ = OperatingExpenseMapping.objects.update_or_create(
            gl=data["gl"],
            defaults={**data, "updated_by": self.request.user.get_username()},
        )
        serializer.instance = obj


@extend_schema(tags=TAG)
class OperatingExpenseMappingDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsAuthenticated, AdministrationWrites]
    serializer_class = OperatingExpenseMappingSerializer
    queryset = OperatingExpenseMapping.objects.all()

    def perform_update(self, serializer):
        serializer.save(updated_by=self.request.user.get_username())


@extend_schema(tags=TAG)
class OperatingExpenseMappingCsvUploadView(AmendingCsvUploadView):
    """CSV or XLSX: gl, expense_type, operating_expense[, outflow_type, actual_gl_name].

    Upserts on ``gl``, so Finance can re-upload the whole spreadsheet after
    editing it and every account is re-tagged in place. Accounts the new sheet
    no longer mentions are LEFT ALONE rather than deleted -- a re-upload is a
    correction, and treating an absent row as a deletion would let a filtered
    export silently empty the mapping.
    """

    model = OperatingExpenseMapping
    serializer_class = OperatingExpenseMappingSerializer
    result_filename = "operating_expense_mapping_upload_results"
    excluded_columns = ("id", "updated_at", "updated_by")

    def required_columns(self):
        # outflow_type is blank for 32 of the 249 accounts in Finance's own
        # sheet and actual_gl_name for 22, so neither is demanded of the file.
        return ["gl", "expense_type", "operating_expense"]

    def amend_row(self, row):
        # Blank optional columns are stored as "" (the model's default), never
        # as the text "None"; the serializer rejects null for a non-null field.
        for field in ("outflow_type", "actual_gl_name"):
            row[field] = str(row.get(field) or "").strip()
        return row

    def save_valid(self, row, serializer):
        data = serializer.validated_data
        OperatingExpenseMapping.objects.update_or_create(
            gl=data["gl"],
            defaults={**data, "updated_by": self.request.user.get_username()},
        )
        return None
