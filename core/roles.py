"""
Canonical role registry — single source of truth for HF Group RBAC.

The LEGACY system (hf_group_project-master) expressed every role as a Django
``auth.Group``. There is NO custom user model and NO profile-based role flag —
authorisation was done purely with ``request.user.groups.filter(name=...)``.

To migrate users *without losing their defined roles*, the new backend keeps
those exact group names as the authoritative source of truth, and ALSO exposes a
coarser, forward-looking role tier (admin/manager/officer/customer) used by the
new ``api/v1/*`` feature endpoints. Both live side by side: the legacy group is
never thrown away, and the new tier is derived from it.

Whenever this mapping changes, only this file needs to change.
"""

# ---------------------------------------------------------------------------
# Legacy roles — the exact auth_group.name values used by the old project.
# Verified by grepping `groups.filter(name=...)` across every old app.
# ---------------------------------------------------------------------------
LEGACY_ROLES = (
    "ceo",
    "exco",
    "portfolio_mgt",
    "tl_portfolio",
    "branch_portfolio",
    "collection_mgt",
    "tl_collection",
    "rights_issue",
    "TLrights_issue",
    "hfdi_admin",
)

# Human-readable descriptions (used by seed_roles output / admin).
LEGACY_ROLE_DESCRIPTIONS = {
    "ceo": "Group CEO — full read access across all segments and branches.",
    "exco": "Executive committee — full read access across all segments.",
    "portfolio_mgt": "Portfolio management — manages the portfolio reallocation book.",
    "tl_portfolio": "Team leader, portfolio — segment-level portfolio oversight.",
    "branch_portfolio": "Branch portfolio — branch-level relationship managers.",
    "collection_mgt": "Collections management — manages the collections book.",
    "tl_collection": "Team leader, collections — segment-level collections oversight.",
    "rights_issue": "Rights issue — front-line rights issue users.",
    "TLrights_issue": "Team leader, rights issue — rights issue oversight.",
    "hfdi_admin": "HFDI administrator — HFDI module administration.",
}

# ---------------------------------------------------------------------------
# New forward-looking role tiers (used by core.permissions for api/v1/*).
# ---------------------------------------------------------------------------
ROLE_ADMIN = "admin"
ROLE_MANAGER = "manager"
ROLE_OFFICER = "officer"
ROLE_CUSTOMER = "customer"

ROLE_TIERS = (ROLE_ADMIN, ROLE_MANAGER, ROLE_OFFICER, ROLE_CUSTOMER)

# Tier precedence — higher index == more privilege. Used to pick the strongest
# tier when a user belongs to several legacy groups.
_TIER_RANK = {
    ROLE_CUSTOMER: 0,
    ROLE_OFFICER: 1,
    ROLE_MANAGER: 2,
    ROLE_ADMIN: 3,
}

# ---------------------------------------------------------------------------
# New-feature roles. These are NOT in the legacy backend but ARE expected by the
# current frontend (lib/roleNavConfig.tsx / types Permissions enum) for modules
# built in the new backend. Registering them means admins can assign them and
# the frontend nav lights up. They start with zero members after migration.
# ---------------------------------------------------------------------------
NEW_ROLES = (
    "staff_mgt",
    "exco_initiatives",
    "exco_initiatives_admin",
    "hfdi_officer",
    # Mortgage module — also seeded by apps/mortgages migration 0002; registered
    # here so they carry descriptions/tiers and are seeded like every other role.
    "mortgage_officer",
    "mortgage_manager",
    "mortgage_finance",
    "mortgage_admin",
    # Records & Registry module (apps/registry) — also seeded by its migration
    # 0002; registered here so they carry descriptions/tiers and seed uniformly.
    "registry_officer",
    "registry_supervisor",
    "archives_officer",
    # Strategy & Business Performance module (apps/business_performance) —
    # executive cockpit for the director; can set the department's targets.
    "business_performance",
    # Finance - Branch Performance Dashboard (DWH MVP2): reads the branch
    # P&L and loads the month's Branch Accounts workbook.
    "finance",
    # Finance - checker for annex classification adjustments (apps/finance):
    # approves, returns or rejects what a "finance" maker submits.
    "finance_checker",
    # Telesales / Referrals module (apps/referrals) — the groups themselves are
    # created by referrals migration 0002; registered here so they carry a
    # description and tier on the Users screen instead of rendering blank.
    "telesales_supervisor",
    "telesales_agent",
    # Referrals access is given, not assumed (Nov 2026): referrals migration
    # 0007 creates these. referrals_user is a member of staff who captures and
    # works referrals; postbank_referrer is the partner bank's team, confined
    # to the Referrals API by core/partner_access.py.
    "referrals_user",
    "postbank_referrer",
    # Customer 360 — a SEPARATE resource server on the shared host. It has no
    # Django app here: it trusts the JWT this backend mints and reads the
    # ``groups`` claim (see apps/authentication/token_serializers.py). Its own
    # registry, ``c360/roles.py``, defines exactly these two group names, so
    # registering them here is what lets an operator provision Customer 360
    # access from this Users screen. Keep the names byte-identical to that file.
    "c360_management",
    "c360_rm",
    # Service Desk (apps/service_desk) — the groups themselves are created by
    # its migrations; registered here so an administrator can put somebody on
    # the desk from the Users screen, and so the badge is not blank. The desk
    # also has its own Team screen, which edits exactly these two groups.
    "service_desk_manager",
    "service_desk_agent",
    # Design Briefs (apps.design_briefs) — the Marketing design board. The
    # groups themselves are created by its migration 0002; registered here so
    # an administrator can put somebody on the design team from the Users
    # screen, and so the badge is not blank.
    "marketing_admin",
    "marketing_designer",
    # Customer experience. The CX team maintain the contactability and
    # satisfaction figures two lines on every RM scorecard are scored on -
    # Portfolio Coverage (engagement) and Portfolio NPS. Until this group
    # existed those figures arrived as an e-mailed spreadsheet and an
    # administrator retyped them, so on most quarters both lines showed as
    # "not measured". Registered here so an administrator can put somebody on
    # the CX screen from the Users screen, and so the badge is not blank.
    "cx",
    # Internal Audit. Nine scorecard lines across eight roles read their
    # branch return - the audit score and the implementation rate - and it
    # used to arrive as a short table in a mail. Registered so an
    # administrator can put the audit team on their own screen rather than
    # filing the figures for them.
    "audit",
    # The Strategy team. Left out of the usage reports (see
    # apps/analytics/exclusions.py), and may carry another person's sales code
    # to check the data as they see it. It opens no module.
    "usage_report_excluded",
    # Read-only administrator (Nov 2026): opens every Administration screen,
    # and every save is refused (core.permissions). For testers and anyone who
    # must see how Administration works without being able to change it.
    "admin_viewer",
    # Large Cash Transactions dashboard (Nov 2026): customer-level cash of
    # KES 500,000 and above. Administrators see it; anybody else only once an
    # administrator puts them in this group (apps/large_cash/views.py).
    "large_cash_viewer",
    # Credit / ALM analytics (Dec 2026): deposit behaviour, portfolio vintage
    # and the restructured-loans vintage (apps/credit_alm). Administrators
    # see it; anybody else once an administrator puts them in this group.
    "credit_alm",
    # Asset Finance desk (Dec 2026): the asset-finance book, arrears, iApply
    # pipeline and financed assets, read live (apps/asset_finance).
    # Administrators see it; anybody else once an administrator puts them in
    # this group.
    "asset_finance",
)

NEW_ROLE_DESCRIPTIONS = {
    "staff_mgt": "Staff management / administration module.",
    "admin_viewer": "Administration, read-only: sees every Administration screen, cannot change anything.",
    "large_cash_viewer": "Large Cash Transactions — sees the daily dashboard of cash "
                         "deposits and withdrawals of KES 500,000 and above.",
    "credit_alm": "Credit / ALM analytics — deposit behaviour (core, behavioural maturity, "
                  "TD rollover and run-off), portfolio vintage and restructured-loans vintage; "
                  "uploads Credit's restructured listing and enters market rates.",
    "asset_finance": "Asset Finance desk — the asset-finance book, arrears by bucket, branch and "
                     "collector, the iApply pipeline and the assets financed, read live.",
    "exco_initiatives":"EXCO initiatives — regular user.",
    "exco_initiatives_admin": "EXCO initiatives — administrator.",
    "hfdi_officer": "HFDI module — officer (read-only dashboard).",
    "mortgage_officer": "Mortgage module — front-line officer.",
    "mortgage_manager": "Mortgage module — manager / approver.",
    "mortgage_finance": "Mortgage module — finance (disbursement).",
    "mortgage_admin": "Mortgage module — administrator.",
    "registry_officer": "Records & Registry — registry officer (issue/return files).",
    "registry_supervisor": "Records & Registry — team leader / officer-in-charge.",
    "archives_officer": "Records & Registry — archives officer (transfers/destruction).",
    "business_performance": "Strategy & Business Performance — executive cockpit + targets (director).",
    "finance": "Finance — Branch Performance Dashboard: branch P&L, loads the month's Branch Accounts.",
    "finance_checker": "Finance — checker: approves, returns or rejects annex classification adjustments.",
    "telesales_supervisor": "Telesales — supervisor; allocates referrals and sees the whole queue.",
    "telesales_agent": "Telesales — agent; works the referrals allocated to them.",
    "referrals_user": "Referrals — captures referrals and works the ones allocated to them.",
    "postbank_referrer": "Postbank (partner) — captures Postbank referrals and sees only "
                         "their own; this account opens nothing else.",
    "cx": "Customer experience — maintains the survey figures the RM "
          "scorecards read (contactability and satisfaction).",
    "audit": "Internal Audit — files the branch audit score and "
             "implementation rate the scorecards read.",
    "usage_report_excluded": "Strategy team — left out of the usage figures, and "
                             "may carry another person's sales code to check data.",
    # Wording mirrors c360/roles.py::C360_ROLE_DESCRIPTIONS.
    "c360_management": "Customer 360 — management / analytics (whole-book Level 1).",
    "c360_rm": "Customer 360 — relationship manager (own book).",
    "service_desk_manager": "Service Desk — desk lead; assigns, edits query types, SLAs and the team.",
    "service_desk_agent": "Service Desk — works the queue and answers queries.",
    "marketing_admin": "Design Briefs — Marketing department admin; assigns designers, reopens archived briefs, sees the reports.",
    "marketing_designer": "Design Briefs — designer; works the briefs allocated to them and sees the whole board.",
}

# Every role the system knows about (legacy + new).
ALL_ROLES = LEGACY_ROLES + NEW_ROLES
ALL_ROLE_DESCRIPTIONS = {**LEGACY_ROLE_DESCRIPTIONS, **NEW_ROLE_DESCRIPTIONS}

# ---------------------------------------------------------------------------
# Group name -> new tier.  Documented and intentionally conservative:
# executives/admins map to admin, *_mgt and team leaders to manager, and
# front-line groups to officer. Tune here only.
# ---------------------------------------------------------------------------
ROLE_TO_TIER = {
    # legacy
    "ceo": ROLE_ADMIN,
    "exco": ROLE_ADMIN,
    "hfdi_admin": ROLE_ADMIN,
    "portfolio_mgt": ROLE_MANAGER,
    "collection_mgt": ROLE_MANAGER,
    "tl_portfolio": ROLE_MANAGER,
    "tl_collection": ROLE_MANAGER,
    "TLrights_issue": ROLE_MANAGER,
    "branch_portfolio": ROLE_OFFICER,
    "rights_issue": ROLE_OFFICER,
    # new
    "exco_initiatives_admin": ROLE_ADMIN,
    "staff_mgt": ROLE_MANAGER,
    "exco_initiatives": ROLE_OFFICER,
    "hfdi_officer": ROLE_OFFICER,
    # mortgage
    "mortgage_admin": ROLE_ADMIN,
    "mortgage_manager": ROLE_MANAGER,
    "mortgage_finance": ROLE_MANAGER,
    "mortgage_officer": ROLE_OFFICER,
    # registry
    "registry_supervisor": ROLE_MANAGER,
    "registry_officer": ROLE_OFFICER,
    "archives_officer": ROLE_OFFICER,
    # strategy & business performance
    "business_performance": ROLE_MANAGER,
    "finance": ROLE_MANAGER,
    "finance_checker": ROLE_MANAGER,
    # telesales / referrals — apps/referrals gates on the group NAME, not on the
    # tier, so these entries only decide the badge shown on the Users screen.
    "telesales_supervisor": ROLE_MANAGER,
    "telesales_agent": ROLE_OFFICER,
    "referrals_user": ROLE_OFFICER,
    # Officer, the default, so nothing new is unlocked by a tier. What confines
    # a Postbank account is core/partner_access.py, not its tier.
    "postbank_referrer": ROLE_OFFICER,
    # Customer 360 — must match c360/roles.py::ROLE_TO_TIER, because Customer 360
    # resolves book scope from the tier: manager/admin → whole book, officer →
    # own book by sales_code. Nothing in THIS backend is gated on these two.
    "c360_management": ROLE_MANAGER,
    "c360_rm": ROLE_OFFICER,
    # Service desk — apps/service_desk gates on the group NAME, not the tier,
    # so these only decide the badge on the Users screen.
    "service_desk_manager": ROLE_MANAGER,
    "service_desk_agent": ROLE_OFFICER,
    # Design briefs — apps/design_briefs gates on the group NAME, not the
    # tier, so these only decide the badge on the Users screen.
    "marketing_admin": ROLE_MANAGER,
    "marketing_designer": ROLE_OFFICER,
    # Customer experience — the CX screen gates on the group NAME, not the
    # tier, so this only decides the badge on the Users screen. Manager
    # because the figures behind it are part of what people are paid on.
    "cx": ROLE_MANAGER,
    # Gated on the group NAME, not the tier - this only decides the badge.
    "audit": ROLE_MANAGER,
    # Officer is the default for any account, so this raises nobody's tier.
    "usage_report_excluded": ROLE_OFFICER,
    # Officer, the default: looking at Administration widens nobody's data scope.
    "admin_viewer": ROLE_OFFICER,
    # Gated on the group NAME, not the tier - this only decides the badge.
    "large_cash_viewer": ROLE_OFFICER,
    # Gated on the group NAME, not the tier - this only decides the badge.
    "credit_alm": ROLE_OFFICER,
    # Gated on the group NAME, not the tier - this only decides the badge.
    "asset_finance": ROLE_OFFICER,
}

# Backward-compatible alias (older imports referenced this name).
LEGACY_ROLE_TO_TIER = ROLE_TO_TIER


def tier_for_groups(group_names) -> str:
    """
    Return the strongest new-tier role implied by a collection of legacy group
    names. Falls back to ``officer`` (the old default for every authenticated
    portfolio RM) when no known legacy group is present.
    """
    best = None
    best_rank = -1
    for name in group_names:
        tier = ROLE_TO_TIER.get(name)
        if tier is None:
            continue
        rank = _TIER_RANK[tier]
        if rank > best_rank:
            best, best_rank = tier, rank
    return best or ROLE_OFFICER
