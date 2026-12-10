from django.urls import include, path

from core.script_trigger import ScriptTriggerAPIView

from . import views
from . import legacy_views as lv
from apps.staff_management import cost_views as cv
from . import dsr_views as dsr
from . import tl_views as tl
from . import targets_views as tv
from . import employee_master_views as emv
from . import branch_performance_views as bp
from . import commission_inputs as ci

urlpatterns = [
    # ── DMC performance targets (feed the target-vs-actual KPI tiles) ─────────
    path("dmc-targets/scopes/", tv.DmcTargetScopesView.as_view()),
    path("dmc-targets/",        tv.DmcTargetsView.as_view()),
    # ── Team leader ↔ branch mapping (Administration) ─────────────────────────
    path("team-leaders/reassign/",   tl.TeamLeaderReassignView.as_view()),
    path("team-leaders/upload-csv/", tl.TeamLeaderBranchUploadView.as_view()),
    path("team-leaders/<int:pk>/",   tl.TeamLeaderBranchDeleteView.as_view()),
    path("team-leaders/",            tl.TeamLeaderBranchListView.as_view()),
    path("team-leaders/upsert/",     tl.TeamLeaderBranchUpsertView.as_view()),
    # ── Legacy scorecard automation engine (parallel subsystem, sc_* tables) ──
    path("scorecard-automation/", include("apps.staff_management.scorecard_automation.urls")),
    path("branch-performance/upload/", bp.BranchPerformanceUploadView.as_view()),
    path("branch-performance/trial-balance/", bp.SapTrialBalanceView.as_view()),
    path("branch-performance/live/", bp.BranchLiveView.as_view()),
    path("branch-performance/", bp.BranchPerformanceView.as_view()),

    # ── Commission input files: emailed workbooks the DSR commission run reads ─
    path("commission-inputs/", ci.CommissionInputsView.as_view()),

    # ── DSR seller-code allocation (Administration module) ────────────────────
    path("dsr-role-team-leaders/",         dsr.DSRRoleTeamLeaderListView.as_view()),
    path("dsr-role-team-leaders/manage/",  dsr.DSRRoleTeamLeaderManageView.as_view()),
    path("dsr-role-team-leaders/<int:pk>/", dsr.DSRRoleTeamLeaderDetailView.as_view()),
    path("dsr-allocation-options/",     dsr.DSRAllocationOptionsView.as_view()),
    path("dsr-sales-codes/lookup/",     dsr.DSRSalesCodeLookupView.as_view()),
    path("dsr-sales-codes/allocate/",   dsr.DSRSalesCodeAllocateView.as_view()),
    path("dsr-sales-codes/upload-csv/", dsr.DSRSalesCodeCSVUploadView.as_view()),
    path("dsr-sales-codes/",            dsr.DSRSalesCodeListView.as_view()),
    path("dsr-sales-codes/<int:pk>/",   dsr.DSRSalesCodeDetailView.as_view()),

    # ── Existing staff endpoints ──────────────────────────────────────────────
    path("branch_managers/",  views.BranchManagersListView.as_view()),
    path("sales_staff/",      views.SalesStaffListView.as_view()),
    path("all_staff/",        views.AllStaffListView.as_view()),
    path("staff/<int:pk>/",   views.StaffDetailView.as_view()),

    # ── HR employee master (employee_table) — the full ~1,271-row roster the
    # Administration "All Employees" page reads. Same path the old backend used.
    path("employee-data/upload-csv/", emv.UploadAndProcessEmployeeData.as_view(),
         name="upload-employee-data"),
    path("employee-data/template/",   emv.EmployeeMasterTemplateView.as_view(),
         name="employee-data-template"),
    # One person at a time on employee_table: list/add, view/edit/delete.
    path("employee-data/",            emv.EmployeeRecordListCreateView.as_view(),
         name="employee-data-list"),
    path("employee-data/<int:pk>/",   emv.EmployeeRecordDetailView.as_view(),
         name="employee-data-detail"),

    # ── Staff master (old employees/ = staff_employee_data, NOT the DMC table) ─
    path("employees/upload-csv/", lv.StaffEmployeeCsvUploadView.as_view()),
    path("employees/search/",     lv.StaffEmployeeListCreateView.as_view()),
    path("employees/<int:pk>",    lv.StaffEmployeeDetailView.as_view()),
    path("employees/",            lv.StaffEmployeeListCreateView.as_view()),

    # ── Scorecard config: list/create, CSV upload, then detail ────────────────
    path("roles/",                       views.ScorecardRoleListCreateView.as_view()),
    path("roles/upload-csv/",            views.ScorecardRoleCsvUploadView.as_view()),
    path("roles/<int:pk>/",              views.ScorecardRoleDetailView.as_view()),
    path("kpis/",                        views.ScorecardKPIListCreateView.as_view()),
    path("kpis/upload-csv/",             views.ScorecardKPICsvUploadView.as_view()),
    path("kpis/<int:pk>/",               views.ScorecardKPIDetailView.as_view()),
    path("role-kpi-mappings/",           views.RoleKPIMappingListCreateView.as_view()),
    path("role-kpi-mappings/upload-csv/", views.RoleKPIMappingCsvUploadView.as_view()),
    path("role-kpi-mappings/<int:pk>/",  views.RoleKPIMappingDetailView.as_view()),

    # ── Performance actuals ───────────────────────────────────────────────────
    path("performance-actuals/",                               views.PerformanceActualListView.as_view()),
    path("performance-actuals/missing-actuals/",               views.MissingActualsView.as_view()),
    path("performance-actuals/missing-actuals-role-summary/",  views.MissingActualsRoleSummaryView.as_view()),

    # ── Monthly performance (list + automation) ───────────────────────────────
    path("employee-monthly-performance/",                      views.EmployeeMonthlyPerfListView.as_view()),
    path("employee-monthly-performance/run-scorecard/",        views.RunScorecardAllView.as_view()),
    path("employee-monthly-performance/run-scorecard/role/",   views.RunScorecardByRoleView.as_view()),
    path("employee-monthly-performance/run-scorecard/department/", views.RunScorecardByDeptView.as_view()),

    # ── Summaries ─────────────────────────────────────────────────────────────
    path("monthly-performance-summary/employees/",   views.PerfSummaryEmployeesView.as_view()),
    path("monthly-performance-summary/department/",  views.PerfSummaryDeptView.as_view()),
    path("monthly-performance-summary/role/",        views.PerfSummaryRoleView.as_view()),
    path("monthly-performance-summary/org-unit/",    views.PerfSummaryOrgUnitView.as_view()),
    # Individual RM scorecard (self) — per-KPI detail + monthly score series.
    path("monthly-performance-summary/rm/",          views.RMScorecardSummaryView.as_view()),
    path("monthly-performance-detail/self/",         views.RMScorecardSelfDetailView.as_view()),
    # Old shape: rows of rm_kpi_base_summary (list + create). The computed
    # deposit-trends aggregate remains available at rm-kpi-base-summary/computed/.
    path("rm-kpi-base-summary/",                     lv.RmKPIBaseSummaryListCreateView.as_view()),
    path("rm-kpi-base-summary/computed/",            views.RMKPIBaseSummaryView.as_view()),

    # ── Scorecard setup ───────────────────────────────────────────────────────
    path("setup-defaults/",                          views.SeedDefaultKPIConfigView.as_view()),

    # ── Automation trigger scripts ────────────────────────────────────────────
    # Run the real ETL report (which emails the output), exactly like the old
    # backend: the frontend POSTs `script_name` (multipart) and we invoke
    # `initiate_automation_report.sh <script_name>`. Same shared runner the HFDI
    # trigger buttons use. (Previously these were no-op stubs that faked success.)
    path("insurance-policy/trigger-script/",         ScriptTriggerAPIView.as_view()),
    path("drawdowns/trigger-script/",                ScriptTriggerAPIView.as_view()),
    path("trade-finance/trigger-script/",            ScriptTriggerAPIView.as_view()),
    path("weighted-sales/trigger-script/",           ScriptTriggerAPIView.as_view()),
    path("branch-deposit-movement/trigger-script/",  ScriptTriggerAPIView.as_view()),
    path("billable-transactions/trigger-script/",    ScriptTriggerAPIView.as_view()),

    # ══ Ported legacy staff_management resources ══════════════════════════════
    # NOTE: for each resource, the `upload-csv` / action paths are declared
    # BEFORE the `<int:pk>` detail path so they are not captured as a pk.

    # Branch DMC target data (managed → full CRUD + CSV)
    path("branch_employee_dmc_data/upload-csv/", lv.BranchEmployeeDmcCsvUploadView.as_view()),
    path("branch_employee_dmc_data/<int:pk>/",   lv.BranchEmployeeDmcDetailView.as_view()),
    path("branch_employee_dmc_data/",            lv.BranchEmployeeDmcListCreateView.as_view()),
    path("branch_final_employee_dmc_data/upload-csv/", lv.BranchFinalEmployeeDmcCsvUploadView.as_view()),
    path("branch_final_employee_dmc_data/<int:pk>/",   lv.BranchFinalEmployeeDmcDetailView.as_view()),
    path("branch_final_employee_dmc_data/",            lv.BranchFinalEmployeeDmcListCreateView.as_view()),

    # Branch department cost (Finance capture — the only source of per-branch
    # departmental cost; nothing in the warehouse carries one)
    path("branch-department-costs/upload-csv/", lv.BranchDepartmentCostCsvUploadView.as_view()),
    path("branch-department-costs/<int:pk>/",   lv.BranchDepartmentCostDetailView.as_view()),
    path("branch-department-costs/",            lv.BranchDepartmentCostListCreateView.as_view()),

    # Operating expense mapping (Finance capture - which expense line each GL
    # account rolls up to; the warehouse carries no such classification)
    path("operating-expense-mappings/upload-csv/", lv.OperatingExpenseMappingCsvUploadView.as_view()),
    path("operating-expense-mappings/<int:pk>/",   lv.OperatingExpenseMappingDetailView.as_view()),
    path("operating-expense-mappings/",            lv.OperatingExpenseMappingListCreateView.as_view()),

    # Drawdowns (managed Drawdown + warehouse DrawdownDaily read-only)
    path("drawdowns/upload-csv/",   lv.DrawdownCsvUploadView.as_view()),
    path("drawdowns/<int:pk>/",     lv.DrawdownDetailView.as_view()),
    path("drawdowns/",              lv.DrawdownListCreateView.as_view()),
    path("drawdown-daily/<int:pk>/", lv.DrawdownDailyDetailView.as_view()),
    path("drawdown-daily/",         lv.DrawdownDailyListView.as_view()),

    # Insurance policies (managed → full CRUD + CSV)
    path("insurance-policy/upload-csv/", lv.InsurancePolicyCsvUploadView.as_view()),
    path("insurance-policy/summary/",    lv.InsurancePolicySummaryView.as_view()),
    path("insurance-policy/<int:pk>/",   lv.InsurancePolicyDetailView.as_view()),
    path("insurance-policy/",            lv.InsurancePolicyListCreateView.as_view()),
    path("premium-types-mapping/upload-csv/", lv.PremiumTypeMappingCsvUploadView.as_view()),
    # `path:` not `str:` — the pk is the product NAME, which can contain a
    # slash ("MOTOR/PRIVATE"). upload-csv/ is listed ABOVE this on purpose:
    # `path:` is greedy and would otherwise swallow it.
    path("premium-types-mapping/<path:pk>/",  lv.PremiumTypeMappingDetailView.as_view()),
    path("premium-types-mapping/",            lv.PremiumTypeMappingListCreateView.as_view()),

    # Trade finance (managed → full CRUD + CSV)
    path("trade-finance/upload-csv/", lv.TradeFinanceCsvUploadView.as_view()),
    path("trade-finance/summary/",    lv.TradeFinanceSummaryView.as_view()),
    path("trade-finance/<int:pk>/",   lv.TradeFinanceDetailView.as_view()),
    path("trade-finance/",            lv.TradeFinanceListCreateView.as_view()),

    # Customer monthly FTP (managed → full CRUD + CSV)
    path("cust-monthly-ftp/upload-csv/", lv.CustMonthlyFtpCsvUploadView.as_view()),
    path("cust-monthly-ftp/<int:pk>/",   lv.CustMonthlyFtpDetailView.as_view()),
    path("cust-monthly-ftp/",            lv.CustMonthlyFtpListCreateView.as_view()),

    # Leave records (managed → full CRUD + CSV)
    path("leave-records/upload-csv/", lv.LeaveRecordCsvUploadView.as_view()),
    path("leave-records/<int:pk>/",   lv.LeaveRecordDetailView.as_view()),
    path("leave-records/",            lv.LeaveRecordListCreateView.as_view()),

    # Role history (managed → full CRUD + CSV)
    path("role-history/upload-csv/", lv.EmployeeRoleHistoryCsvUploadView.as_view()),
    path("role-history/<int:pk>/",   lv.EmployeeRoleHistoryDetailView.as_view()),
    path("role-history/",            lv.EmployeeRoleHistoryListCreateView.as_view()),

    # RM KPI base summary (managed → detail + refresh + CSV; list is the computed view above)
    path("rm-kpi-base-summary/refresh/",    lv.RmKPIBaseSummaryRefreshView.as_view()),
    path("rm-kpi-base-summary/upload-csv/", lv.RmKPIBaseSummaryCsvUploadView.as_view()),
    path("rm-kpi-base-summary/<int:pk>/",   lv.RmKPIBaseSummaryDetailView.as_view()),

    # Missing actuals + employee summary
    path("missing-actuals/",  lv.MissingEmployeeActualListView.as_view()),
    path("employee-summary/", lv.EmployeeSummaryView.as_view()),

    # Telesales (managed → full CRUD + CSV; sales-people/upload-csv → telesales staff)
    path("sales-people/upload-csv/", lv.TelesalesStaffCsvUploadView.as_view()),
    path("sales-people/<int:pk>/",   lv.TelesalesStaffDetailView.as_view()),
    path("sales-people/",            lv.TelesalesStaffListCreateView.as_view()),
    path("telesales-dormant-tills/upload-csv/", lv.TelesalesDormantTillsCsvUploadView.as_view()),
    path("telesales-dormant-tills/<int:pk>/",   lv.TelesalesDormantTillsDetailView.as_view()),
    path("telesales-dormant-tills/",            lv.TelesalesDormantTillsListCreateView.as_view()),

    # Warehouse reads (read-only — writes blocked by the DB router)
    path("products/upload-csv/",                lv.ProductMappingCsvUploadView.as_view()),
    path("products/<int:pk>/",                  lv.ProductDetailView.as_view()),
    path("products/",                           lv.ProductListView.as_view()),
    path("merchant-bank-tills-manual/<int:pk>/", lv.MerchantBankTillManualDetailView.as_view()),
    path("merchant-bank-tills-manual/",          lv.MerchantBankTillManualListView.as_view()),
    path("weighted-sales-daily-accounts/",       lv.DailySalesAccountsWithCtoListView.as_view()),
    path("weighted-sales-dormancy-converted/",   lv.DailyDormancyConvertedAccountListView.as_view()),
    path("iapply-loan-approvals/",               lv.IapplyLoanApprovalListView.as_view()),
    path("retail-allocated-portfolio/<int:pk>/", lv.RetailAllocatedPortfolioDetailView.as_view()),
    path("retail-allocated-portfolio/",          lv.RetailAllocatedPortfolioListView.as_view()),

    # Manual CSV uploads of warehouse datasets → write the REAL warehouse tables
    # (old backend behaviour: uploads must show in the list endpoints above).
    path("merchant-bank-tills-manual/upload-csv/",        lv.MerchantBankTillManualUploadCsvView.as_view()),
    path("weighted-sales-daily-accounts/upload-csv/",     lv.DailySalesAccountsWithCtoUploadCsvView.as_view()),
    path("weighted-sales-dormancy-converted/upload-csv/", lv.DailyDormancyConvertedAccountUploadCsvView.as_view()),
    path("retail-allocated-portfolio/upload-csv/",        lv.RetailAllocatedPortfolioUploadCsvView.as_view()),

    # ── Cost analysis ────────────────────────────────────────────────────────
    # What replaces the hard-coded cost constants on the CEO deck. The summary
    # is readable by anybody signed in, because the deck reads it; loading an
    # extract or changing a mapping is an administrator's action, gated in the
    # views themselves.
    path("costs/summary/",            cv.CostSummaryView.as_view()),
    path("costs/snapshots/",          cv.CostSnapshotsView.as_view()),
    path("costs/upload/",             cv.CostUploadView.as_view()),
    path("costs/load-from-lake/",     cv.CostTrinoLoadView.as_view()),
    path("costs/postings/",           cv.CostPostingListView.as_view()),
    path("costs/cost-centres/",       cv.CostCentreListCreateView.as_view()),
    path("costs/cost-centres/<int:pk>/", cv.CostCentreDetailView.as_view()),
    path("costs/subsidiaries/",       cv.SubsidiaryListCreateView.as_view()),
    path("costs/subsidiaries/<int:pk>/", cv.SubsidiaryDetailView.as_view()),
    path("costs/exclusions/",         cv.CostExclusionListCreateView.as_view()),
    path("costs/exclusions/<int:pk>/", cv.CostExclusionDetailView.as_view()),
]
