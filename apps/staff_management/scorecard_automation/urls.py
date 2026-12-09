from django.urls import path
from . import views
from .. import audit_views, cx_views, training_views, workbook_views

urlpatterns = [
    # KPI definitions
    path("kpis/", views.ScKpiListCreateView.as_view()),
    path("kpis/<int:pk>/", views.ScKpiDetailView.as_view()),

    # Roles
    path("roles/", views.ScRoleListCreateView.as_view()),
    path("roles/<int:pk>/", views.ScRoleDetailView.as_view()),

    # Role-KPI mappings
    path("role_kpi_mappings/", views.ScRoleKpiMappingListCreateView.as_view()),
    path("role_kpi_mappings/<int:pk>/", views.ScRoleKpiMappingDetailView.as_view()),

    # Performance actuals (inputs)
    path("performance_actuals/", views.ScEmployeePerformanceActualListCreateView.as_view()),
    path("performance_actuals/<int:pk>/", views.ScEmployeePerformanceActualDetailView.as_view()),

    # Computed monthly performance (outputs)
    path("monthly_performance/", views.ScEmployeeMonthlyPerformanceListView.as_view()),

    # The signed-in person's own card, laid out as the card is.
    path("my-card/", views.ScorecardCardView.as_view()),
    # Whether you hold a card at all - the home screen's "My Scorecard" tile.
    path("my-card/holder/", views.ScorecardHolderView.as_view()),

    # Signing freezes the figures; the download renders the signed copy when
    # there is one, and is marked unsigned when there is not.
    path("my-card/sign/", views.ScorecardSignView.as_view()),
    # Signing is one button beside a long page and people press it before they
    # meant to. Withdrawing is allowed while the signature is still only
    # yours - see the view for why that is where the line is.
    path("my-card/unsign/", views.ScorecardUnsignView.as_view()),
    path("my-card/download/", views.ScorecardDownloadView.as_view()),
    # One button. GET says who it would go to and why an address is missing;
    # POST sends it with the read-only workbook attached. The person's own
    # address is on the HR roster, NOT in the scorecard workbook - see the
    # note at the top of scorecard_email.
    path("my-card/send/", views.ScorecardSendView.as_view()),
    # Every individual on one card, in one action, from Scorecards -> Cards.
    # Reports who would receive it until the call carries confirm=true: this
    # is mail to real people about their own performance and cannot be undone.
    path("my-card/send-many/", views.ScorecardSendManyView.as_view()),
    # The month-by-month archive of every card, read back (zip or one card).
    path("archive/", views.ScorecardArchiveView.as_view()),

    # Loading the workbooks. Both read and report first; only a second call
    # with apply=true writes, and the actuals upload then runs the scorecard
    # itself so the RM's card is current without a second action.
    path("upload-actuals/", views.ScorecardActualsUploadView.as_view()),
    path("upload-allocation/", views.ScorecardAllocationUploadView.as_view()),
    # The Scheme cards: the template (roster) and the actuals workbook, one
    # month at a time, computed exactly as the template does.
    path("upload-scheme/", views.ScorecardSchemeUploadView.as_view()),

    # Administration: the figures the system cannot compute - the survey, the
    # learning system, HR, Audit - plus any target the DMC load has no column
    # for. Admin only, because this is what everybody is measured on.
    path("manual-figures/", views.ScorecardManualRowsView.as_view()),
    path("manual-figures/template/", views.ScorecardManualTemplateView.as_view()),
    path("manual-figures/upload/", views.ScorecardManualUploadView.as_view()),
    path("manual-figures/entry/", views.ScorecardManualEntryView.as_view()),

    # The desk's own scorecard workbook. The command needs the file on the
    # host, and the workbook lives on somebody's laptop - which is the step
    # that stops it being used. This is the upload.
    path("manual-figures/workbook/",
         workbook_views.ScorecardWorkbookUploadView.as_view()),
    # The back-office template: a row per person per measure, so one upload
    # fills every back-office card rather than ten.
    path("manual-figures/bo-actuals/",
         workbook_views.BoActualsUploadView.as_view()),
    # Finance's IFRS movement workbook, a month per call, into
    # loans_mom_ifrs_movement - whose only route in (the old CSV upload) was
    # never carried over, which is why it stopped at July 2025.
    path("manual-figures/ifrs-movement/",
         workbook_views.IfrsMovementUploadView.as_view()),
    # Aruti's leave balance list or employee listing - a snapshot per date.
    path("manual-figures/hr-report/",
         workbook_views.HrReportUploadView.as_view()),
    # Targets prorated for one person (joining, new role, acting, leave):
    # the workbook List's own proration columns, filled by an administrator.
    path("manual-figures/proration/",
         workbook_views.ProrationView.as_view()),
    # Property sales no feed carries (auction, facilitated) - credited to the
    # person's property line and their branch manager's.
    path("manual-figures/property-sales/",
         workbook_views.PropertySaleEntryView.as_view()),
    # Card layouts - lines, order, perspective, wording, weight - from the
    # sales or back-office scorecard workbook, so a new year's template
    # changes the cards by upload.
    path("manual-figures/card-layouts/",
         workbook_views.CardLayoutUploadView.as_view()),
    # People's OWN signed scorecards, many at a time. The master workbook
    # carries one card per role; everybody else's targets are on their own
    # file and exist nowhere else.
    path("manual-figures/scorecards/",
         workbook_views.ScorecardCardsUploadView.as_view()),

    # The CX team's own screen. Contactability and CSAT used to arrive as an
    # Excel somebody e-mailed round, which is why two lines on every RM card
    # were unscoreable; this is where CX keep them instead.
    path("cx/", cx_views.CxMetricsView.as_view()),
    path("cx/upload/", cx_views.CxUploadView.as_view()),
    path("cx/entry/", cx_views.CxEntryView.as_view()),
    path("cx/segments/", cx_views.CxSegmentsView.as_view()),

    # HR's monthly training return. A training line sits on all 22 cards and
    # none of them could be scored before this - the figures were in a
    # workbook that went round by e-mail.
    path("training/", training_views.TrainingReturnsView.as_view()),
    path("training/upload/", training_views.TrainingUploadView.as_view()),

    # Internal Audit's branch return. Nine card lines across eight roles read
    # it, and none of them could be scored - the figures arrived as a short
    # table in a mail. Takes a paste as readily as a file: it is eight rows.
    path("audit/", audit_views.AuditReturnsView.as_view()),
    path("audit/upload/", audit_views.AuditUploadView.as_view()),
    path("audit/entry/", audit_views.AuditEntryView.as_view()),

    # Administration: what cards exist, who holds them, and anyone's card.
    # The cards were seeded and then lived only in the database; these are
    # where to look at them.
    path("cards/", views.ScorecardCatalogueView.as_view()),
    path("roster/", views.ScorecardRosterView.as_view()),
    path("card-for/", views.ScorecardForPersonView.as_view()),
    # Reporting lines: who is on your team, what a person's title can be, and the
    # table itself. See apps/staff_management/reporting_lines.py.
    path("my-team/", views.MyTeamView.as_view()),
    path("role-titles/", views.RoleTitlesView.as_view()),
    path("reporting-lines/", views.ReportingLinesView.as_view()),
    # Same view without "line" in the address: the proxy in front of
    # ceo.hfcb.co.ke returns 502 for any path containing "line".
    path("reports-to/", views.ReportingLinesView.as_view()),
    # Fixing codes and reaching cards from the browser.
    path("feed-proof/", views.FeedProofView.as_view()),
    path("weighted-tat/", views.WeightedTatView.as_view()),
    # Finance's Branch Accounts workbook: the branch managers' Operating Profit.
    path("branch-accounts/", views.BranchAccountsView.as_view()),
    path("cx-returns/", views.CxReturnsView.as_view()),
    path("code-review/", views.SalesCodeReviewView.as_view()),
    path("code-review/undo/", views.SalesCodeUndoView.as_view()),
    path("card-reach/", views.CardReachView.as_view()),

    # Automation actions
    path("missing_actuals/refresh/", views.RefreshMissingActualsView.as_view()),
    path("run/", views.RunMonthlyScorecardView.as_view()),
]
