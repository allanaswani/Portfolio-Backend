"""An RM's scorecard built from what the system already holds.

No upload, and nothing to remember to run. Everything a card needs is already
in the platform, in three places:

**Who they are and what they are measured on** — the DMC roster carries, per
``sales_code``: ``staff_role``, ``staff_branch``, ``team_leader``, ``active``
and ``start_date``. There is no second roster to load.

**Their targets** — ``branch_employee_dmc_data``, the PER-PERSON DMC table.
Every ``target_*`` column on it is read, and the columns are asked of the
database rather than of the Django model, because that table is ETL-fed and the
file can carry a column this repo has not declared. See :func:`_target_columns`.

**Their actuals** — read per ``sales_code`` from the tables the rest of the
platform already reads: ``daily_balance_movement`` and
``loan_daily_balance_movement`` for deposit and asset GROWTH;
``portfolio_rm_revenue`` + ``cust_monthly_ftp`` + ``loans_mom_ifrs_movement``
for income and loan loss; ``drawdown_daily`` for disbursements;
``insurance_policies`` joined to ``premium_types_mapping`` for bancassurance
premiums; ``trade_finance_data`` for trade income and trade volume.

So the card is computed when it is asked for, from data that moves on its own.
Reload the page tomorrow and the deposit line has moved, because
``daily_balance_movement`` has.

Three rules that were got wrong before and are worth stating
────────────────────────────────────────────────────────────

**1. The targets come off the per-person table, not the branch one.** There are
two DMC tables and they are a different grain —
``branch_final_employee_dmc_data`` is ONE ROW PER BRANCH. Reading it for an RM
scored an SME RM against a 14 million disbursement target where their own card
says 270 million. ``targets.py`` has encoded the right order since August.

**2. Each line's target is pro-rated to that line's own as-at date.** A balance
as at 30 September against a target pro-rated to 9 October charges the RM nine
days of plan they were never given the chance to earn. This also reproduces the
manual card: on the eight Q3 cards the YTD target is the annual figure times
8/12, and 31 August is day 243 of 365 — 0.6658 against 0.6667, a difference of
one part in 750.

**3. A figure that is missing is not zero.** A KPI whose actual exists nowhere
— NPS, mystery shopping, training hours, leave, covenant tracking, branch audit
— is returned as *pending* with the reason. So is a target the individual plan
does not carry. Scoring somebody nought on a number nobody has is worse than
leaving the line blank, and the person can see at a glance which half of their
card is live.

The weights and the grouping come from ``sc_role_kpi_mappings``, seeded from
the eight role cards, so a line carries the weight it carries on the card.
"""

from __future__ import annotations

import calendar
import datetime
import re
from dataclasses import dataclass

#: What the DMC roster calls a role -> the seeded ScRole.role_code. Matched on
#: a folded form, because the same role is written several ways across the two
#: DMC tables ("SME RM", "Sme Rm", "SME  RM").
ROLE_ALIASES = {
    "sme rm": "sme_rm",
    "sme arm": "sme_arm",
    "sme bbc": "sme_bbc",
    "sme bbc rm": "sme_bbc",
    "pb rm": "pb_rm",
    "personal banking rm": "pb_rm",
    "pb arm": "pb_arm",
    "pb bbc": "pb_bbc",
    "ultimate rm": "ultimate_rm",
    "snr rm": "ultimate_rm",
    "diaspora rm": "diaspora_rm",
    "diaspora arm": "diaspora_arm",
    "mortgage business arm": "mortgage_business_arm",
    "mortgage arm": "mortgage_business_arm",
    "commercial rm": "commercial_rm",
    "commercial rm trade": "commercial_rm_trade",
    "commercial rm- trade": "commercial_rm_trade",
    "commercial trade rm": "commercial_rm_trade",
    # The heads (migration 0060). Their titles as the actuals workbook, the
    # scorecard workbook and the HR roster write them.
    "sme head": "sme_head",
    "head of sme": "sme_head",
    "head of sme and commercial": "sme_head",
    "head of sme banking": "sme_head",
    "trade head": "trade_head",
    "head of trade finance": "trade_head",
    "head of trade": "trade_head",
    "pb head": "pb_head",
    "head of personal banking": "pb_head",
    "head of sales and ib": "sales_ib_head",
    "head of sales and institutional banking": "sales_ib_head",
    "head of branch business": "branch_business_head",
    "head of commercial": "head_commercial",
    "head of commercial banking": "head_commercial",
}


def fold(text):
    return " ".join(str(text or "").replace("-", " ").split()).strip().lower()


def role_code_for(staff_role):
    """The scorecard role for a DMC ``staff_role``, or None.

    None rather than a guess: being scored against the wrong card is worse
    than not being scored, and the page says which it is.
    """
    folded = fold(staff_role)
    if folded in ROLE_ALIASES:
        return ROLE_ALIASES[folded]
    # "SME RM - Nairobi" and the like: take the longest alias the role starts
    # with, so "sme bbc" wins over "sme" and nothing matches on a bare word.
    for alias in sorted(ROLE_ALIASES, key=len, reverse=True):
        if folded.startswith(alias + " ") or folded == alias:
            return ROLE_ALIASES[alias]
    return None


# ─────────────────────────────────────────────────────────────────────────────
# What each KPI line is, in terms the system already has
# ─────────────────────────────────────────────────────────────────────────────


#: The most any line can score. 120% on all eight cards, for every line where
#: a card shows a figure above its target - except the two customer-survey
#: lines, which stop at full marks. See ``Source.cap``.
SCORE_CAP = 1.2


@dataclass(frozen=True)
class Source:
    """Where one KPI's target and actual come from."""

    #: Column on the DMC roster holding the year's target.
    target_field: str = ""
    #: Key into what :func:`live_actuals` returns.
    actual_key: str = ""
    #: Larger is better. Loan loss and the provision lines are the exceptions.
    higher_is_better: bool = True
    #: Counted in whole units rather than money, so the pro-rated target is a
    #: whole number too — "589.578 new customers" means nothing.
    counted: bool = False
    #: Pass or fail against the target rather than scored in proportion to it.
    #: PAR is the one line the cards treat this way, and the seven that carry
    #: it are unanimous: at or under 2.5% scores full marks, over it scores
    #: nothing, and there is no middle value anywhere.
    threshold: bool = False
    #: The most this line may score. 1.2 everywhere but the customer-survey
    #: lines - see the CX registrations below for the count that decided it.
    cap: float = SCORE_CAP
    #: Why this line cannot be scored, when it cannot.
    pending: str = ""
    #: What to say when the figure IS there but no target is. The generic
    #: message blames the DMC row, which is wrong for a line whose target is
    #: missing for a reason of its own - the dormancy rate being the case this
    #: was added for.
    #: A TOLERANCE BAND, in the line's own units. Full marks at or inside
    #: the target, HALF marks within ``band`` of it, nothing beyond. The
    #: account-opening cards are scored this way and the sheet says so::
    #:
    #:     =IF(H15<=G15, 1, IF(AND(H15>G15, H15<=G15+1), 0.5, 0))
    #:
    #: Nought means "not banded" and the line is scored in proportion as
    #: before. See :func:`score_for`.
    band: float = 0.0
    no_target_reason: str = ""


#: A line nothing here can compute, and what to DO about it.
#:
#: The old wording stopped at "measured outside the warehouse", which is true
#: and leaves the reader at a dead end - it reads as "this will never work".
#: These lines are not broken: they are counts somebody keeps (covenants
#: reviewed, accounts planned, leave cleared, an audit score), and there is a
#: screen for exactly that. Naming it turns a dead end into one action.
_NOT_IN_WAREHOUSE = (
    "No system here holds this one — it is a count somebody keeps, like the "
    "audit return, the learning system or a branch's own tally. Administration "
    "enters it under Scorecards → Figures to load, and it then shows here "
    "marked as entered rather than measured.")

#: Weighted Sales has a source - it is a score off the Weighted Sales
#: Dashboard, not a tally anybody keeps - so it gets its own wording rather
#: than the "no system here holds this one" line, which is untrue of it and
#: sends whoever reads it to a screen that cannot fix it.
_WEIGHTED_SALES_PENDING = (
    "This is your productivity on the Weighted Sales Dashboard, which scores "
    "eleven sales lines together. The dashboard is not yet read into this "
    "card, so the figure is not shown rather than estimated.")

#: Seeded kpi_code -> Source. The codes are slugs of the cards' own wording, so
#: several codes mean the same measure on different cards and share a source.
SOURCES = {}


def _register(codes, source):
    for code in codes:
        SOURCES[code] = source


# ── Balance sheet: GROWTH, not position ──────────────────────────────────────
# Every deposit line on every card is a growth line ("Grow by 43% of the Dec
# book Balance"), and target_deposits_value is a growth target — the old tool
# compared it against the YTD movement, not the balance.
_register(
    ["grow_deposits", "deposit_growth", "deposit_growth_liab_growth_ntb_liab",
     "deposits_portfolio", "deposits_portfolio_ntb"],
    Source(target_field="target_deposits_value", actual_key="deposit_growth"))

_register(
    ["asset_growth"],
    Source(target_field="target_asset_growth_value", actual_key="asset_growth"))

# Energy & Water is a SECTOR cut of deposits. The sector is not on the balance
# table, so the RM's total growth would be the wrong number for it.
_register(
    ["deposits_energy_water"],
    Source(target_field="target_deposits_value",
           pending="This line is the Energy & Water sector only. The balance "
                   "tables carry no sector, so the figure cannot be cut out of "
                   "the RM's total deposit growth."))

# ── Disbursements ────────────────────────────────────────────────────────────
_register(
    ["drawdowns", "net_loan_disbursments", "net_asset_disbursements",
     "diaspora_net_disbursements", "ultimate_rm_net_disbursements"],
    Source(target_field="target_loan_disbursement", actual_key="drawdowns"))

# The two mortgage lines are the market-rate / non-market-rate split, and the
# DMC roster carries a target for each. drawdown_daily carries no FLAG, but it
# carries the rate itself - ``final_interest`` on every drawdown - so the split
# is made on that, the way the drawdown report makes it. See
# :data:`MARKET_RATE_FROM`.
_register(
    ["net_mortgage_sales_10_commercial_rate_mortgages"],
    Source(target_field="target_mortgage_mrkt_rate",
           actual_key="mortgage_commercial"))
_register(
    ["net_mortgage_sales_10_non_commercial_rate_mortgages"],
    Source(target_field="target_mortgage_non_mrkt_rate",
           actual_key="mortgage_non_commercial"))

#: A MORTGAGE drawn at this rate or above (percent a year) is market rate;
#: below it, non-market. Copied from the bank's own drawdown report,
#: ``drawdown_report_correct.py``::
#:
#:     (PRODUCT_CATEGORY == "MORTGAGE") & (FINAL_INTEREST >= 10): "MARKET RATE",
#:     (PRODUCT_CATEGORY == "MORTGAGE") & (FINAL_INTEREST < 10): "NON_MARKET RATE"
#:
#: and PRODUCT_CATEGORY is ``product_mapping.loan_category`` on the product
#: id. (The scheme cards' "Commercial" is a different measure - any loan
#: above 9.5% - and is not this.)
MARKET_RATE_FROM = 10.0

# ── Customers ────────────────────────────────────────────────────────────────
_register(
    ["new_business_banking_customers", "personal_banking_new_customers"],
    Source(target_field="target_new_customers", actual_key="new_customers",
           counted=True))

# These two are new customers ABOVE A TURNOVER FLOOR, and the one on the
# Ultimate card is new customers holding more than two products. The roster
# target is the plain new-customer count, so scoring the plain count against it
# would pass unqualified customers off as qualified ones.
# The turnover floor is the point of these two lines, and it is answerable:
# daily_sales_accounts_with_cto carries the customer's CREDIT TURNOVER
# (cust_cto) beside the account it opened. Counted distinct on the customer -
# one customer opening three accounts is one new customer.
_register(
    ["new_customer_min_turnover_of_10m"],
    Source(actual_key="new_customers_10m", counted=True))
_register(
    ["new_customer_min_turnover_of_50m"],
    Source(actual_key="new_customers_50m", counted=True))
# "> 2 Active Products". This was refused for want of a product count per new
# customer. The count is on the feed after all - ``daily_sales_accounts_with_cto``
# carries ``prod_id`` beside the account - so a customer's product count is the
# number of DISTINCT prod_id on their rows, and this line is the customers whose
# count clears two.
_register(
    ["ultimate_rm_new_customers"],
    Source(target_field="target_new_customers", counted=True,
           actual_key="new_customers_multi_product"))

_register(
    ["active_customers"],
    Source(target_field="target_active_new_customers", counted=True,
           pending="\"Active\" here is two months of activity on the account. "
                   "The warehouse has the customer list but no activity flag "
                   "to apply that test to."))

# weighted_sales_daily_report.py's funded focus accounts (line 3877), see
# weighted_sales_new_customers.focus_by_seller.
_register(
    ["cross_sell_new_casa_accounts_focus_accounts"],
    Source(target_field="target_focus_accounts", actual_key="focus_accounts",
           counted=True))

# ── Income ───────────────────────────────────────────────────────────────────
# Two different formulas, and the cards state both:
#   Direct Portfolio Contribution = GII - IE + NFI
#   Income Contribution / Operating Profit = GII - IE + NFI (+/-) FTP - Loan Loss
_register(
    ["direct_portfolio_contribution"],
    Source(target_field="target_pbt_revenue",
           actual_key="direct_portfolio_contribution"))
_register(
    ["income_contribution", "income_contribution_portfolio_ntb",
     "operating_profit"],
    Source(target_field="target_pbt_revenue", actual_key="income_contribution"))

# ── Loan loss / provisions — coming in UNDER is good ─────────────────────────
_register(
    ["loan_loss", "reduce_p_l_provisions_nil_provisions_loan_loss",
     "reduce_p_l_provisions_nill_provisions_loan_loss"],
    Source(target_field="target_loan_provisions",
           actual_key="loan_loss_charge", higher_is_better=False))

# ── Trade finance ────────────────────────────────────────────────────────────
# Income and VOLUME are different columns on both sides. They were previously
# both pointed at the income target, which scored a volume of hundreds of
# millions against a commission target of a few million.
_register(
    ["trade_income"],
    Source(target_field="target_trade_finance_income",
           actual_key="trade_income"))
_register(
    ["trade_finance_volume", "trade_volume"],
    Source(target_field="target_trade_finance_value",
           actual_key="trade_volume"))

# ── Bancassurance ────────────────────────────────────────────────────────────
# The cards split banca two ways and say which is which in the measure of
# success: the "VIC Premiums" lines read "life policies as per assigned
# target", and the "Group Synergies" lines read "non-life as per assigned
# Target". The DMC roster carries exactly that split —
# target_banca_life / target_banca_non_life — and premium_types_mapping
# classifies each product with life_policy_check = "life". So the life /
# non-life axis is the one both sides can express, and it is the one used.
# Both read VIC only (Britam, Britam Life), as the desk's VIC tables do.
_register(
    ["business_banking_vic_premiums", "personal_banking_vic_premiums",
     "vic_premium"],
    Source(target_field="target_banca_life", actual_key="vic_life"))
_register(
    ["group_synergies_20_0", "group_synergies_25_0",
     "commercial_trade_group_synergies_23_0",
     "personal_banking_group_synergies_23_0"],
    Source(target_field="target_banca_non_life", actual_key="vic_non_life"))
_register(
    ["commercial_vic_premiums"],
    Source(target_field="target_banca_value", actual_key="vic_total"))

# "Renewals and other banca products" — the RESIDUAL of the book, and that
# is what makes it safe to count.
#
# This line used to be refused, on the grounds that no column records which
# products are "other" and that the cards carrying it already have a life line
# and a non-life line, so reading it as either would double-count one of them.
# That was the wrong way round. What "other" MEANS does not have to be named
# to be measured: the two lines beside it count the premiums they can
# classify, and this line is everything they do not. total - life - non_life
# cannot double-count either of them, whatever "other" turns out to be, and
# the three together come to the whole book exactly once.
#
# In practice the residual is the premiums on products with no
# ``premium_types_mapping`` row - which the reader was already counting and
# reporting as "counted in the total only". That count had nowhere to go.
_register(
    ["other_bancassurance_premiums"],
    Source(target_field="target_banca_value", actual_key="banca_other"))

# "Bancassurance Premiums - Renewals and other banca products": the
# NON-VIC paid premiums only (stated by the business 11 Nov 2026). The VIC
# premiums have their own lines; all products read 11.6m against the desk's
# 4.0m for Eubert Ogaro in September, and non-VIC was the closest of the
# candidate definitions the September proof tried.
_register(
    ["bancassurance_premiums"],
    Source(target_field="target_banca_value", actual_key="banca_non_vic"))

# ── Active customers, and digital adoption ───────────────────────────────────
# Both are a COUNT over the RM's own book, and both state their target as a
# rate on the person's own prior-year count - "Increase by active customers
# 20%", "Increase portfolio by 50%". The signed cards carry the prior year in
# the 2025 FY column (42 -> 50.4 at 20%; 197 -> 287.29 at 50%), which is the
# same shape as "grow by 43% of the Dec book balance" and goes through the
# same rate_on_base rung. Migration 0044 sets those rates.
#
# These were reported as having no feed. They have one, and it is the
# lake's own: delta.gold_db.active_channels, mirrored into Postgres by
# ``active_channels``. See that module for why it is a mirror and not a
# read on the card path.
# NOT bo_active_customers: that is the BRANCH's active-customer count, and a
# branch manager has no allocated book for this reader to count over. It stays
# on the back-office template, which carries a figure per branch.
# No ``target_field``. ``target_active_new_customers`` is on the BRANCH table
# only, so naming it here would send somebody looking for a column that was
# never going to carry an RM's own figure. The target is the rate the card
# states on the person's own prior-year count - migration 0044 - and the
# ladder reaches it directly.
_register(
    ["active_customers"],
    Source(actual_key="active_customers", counted=True))
_register(
    ["digital_adoption"],
    Source(actual_key="digital_adoption", counted=True))

#: Which reader produces each rate-target BASE.
#:
#: A base is a by-product: ``deposit_growth`` returns the growth AND the
#: December book it grew from, because one read answers both. So a card whose
#: target is "grow by 43% of the Dec book balance" needs that reader to run
#: even if nothing on the card reads ``deposit_growth`` itself. Without this
#: the skip in ``live_actuals`` would quietly remove the base and the line
#: would report that it has no target.
_READERS_BEHIND_A_BASE = {
    "december_deposit_book": {"deposit_growth"},
    "december_loan_book": {"asset_growth"},
    "last_year_active_customers": {"active_customers"},
    "last_year_digital_customers": {"digital_adoption"},
    # NOT "loan_loss": the base is produced by its own reader, registered
    # under "_last_year_loan_loss". Mapping it to the wrong key removed that
    # reader from every card and the line reported "no base to work from".
    "last_year_loan_loss": {"_last_year_loan_loss"},
    "december_aum_book": {"portfolio_aum"},
}

# ── Property (HFCB Properties) ───────────────────────────────────────────────
# The roster carries the unit plan. The CRM's amounts-sold feed has no
# customer id, phone or e-mail, so a sale cannot be tied back to an RM; that is
# an upstream gap recorded in docs/property-holdings-etl-gap.md.
# The HFDI sales return the weighted-sales dashboard is built from records the
# staff member who sold each unit, so a unit CAN be tied to a person - by name
# rather than by code, which is why the reader checks the name is on the return
# at all before reporting a nil as a nil.
_register(
    ["number_of_property"],
    Source(target_field="target_properties", actual_key="property_units",
           counted=True))
_register(
    ["value_of_property_sales"],
    Source(actual_key="property_value"))

# ── Staff engagement ─────────────────────────────────────────────────────────
# Training was the one line on EVERY card that nothing could score - seven
# sales roles here, five on personal_banking_training and all ten back-office
# roles on bo_training_hours below. It is read from HR's monthly training
# return now; see :mod:`apps.staff_management.training`, which reproduces all
# four calibration cards exactly.
# Capped at full marks, and here the cards are UNANIMOUS: two of them score a
# training line above its target - Business Banking at 36 hours against 32 and
# Commercial-Trade at 69 against 32 - and both wrote exactly 1.0. No training
# line on any card scores above full marks. (Contrast the survey lines above,
# where the same cap had to be argued from a 6-to-5 count.)
_register(
    ["business_banking_training", "personal_banking_training"],
    Source(target_field="target_training_hours", counted=True,
           actual_key="training_hours", cap=1.0))

# ─────────────────────────────────────────────────────────────────────────────
# The back-office (non-sales) cards
# ─────────────────────────────────────────────────────────────────────────────
#
# Ten cards: branch operations managers, customer service officers, tellers,
# cash tellers and the retail back office. Seeded by migration 0031 from
# ``2026_BO_Non_Sales_Scorecards - Q2 with_updated_targets.xlsb``.
#
# Every code is keyed on the FEED its card names, so ``bo_nps`` is the NPS
# sheet and ``bo_kyc`` is the KYC sheet. That makes this list short: one entry
# per feed, not one per card line.
#
# These are OPERATIONS staff, and most of what they are measured on is a
# control or a service measure rather than a balance: audit scores, turnaround,
# KYC cleanup, complaints logged, operation losses, cash management. Almost
# none of that is in a warehouse table, which is why so many of these are
# loaded rather than computed - and that is a statement about where the data
# lives, not a gap in this card.

# ── what the platform already measures ───────────────────────────────────
# Provisions: the same loan-loss figure the RM card scores, and the same
# direction. The BOM's card calls it NPL Management.
_register(["bo_pl_charge"],
          Source(actual_key="loan_loss", higher_is_better=False))

# New and funded accounts, off the new-account return the RM card now uses.
_register(["bo_casa"],
          Source(actual_key="new_accounts", counted=True))
# "New Diaspora customers" is "> 2 Active Products" on the desk's card, the
# same measure as the Ultimate RM's "New customers": the qualified count, not
# every account opened (31 Dec 2026).
_register(["bo_new_customers"],
          Source(actual_key="new_customers_multi_product", counted=True))

# Loan turnaround, from iApply. ``bo_branch_loan_tat`` is a number of days
# against an SLA, and lower is better; the diaspora card's Weighted_TAT line is
# the share inside the standard.
_register(["bo_branch_loan_tat"],
          Source(actual_key="tat_days", higher_is_better=False))
_register(["bo_weighted_tat"], Source(actual_key="weighted_tat"))

# Property, from both returns - the HFDI sales return and affordable housing.
_register(["bo_hfcb_properties_volume"],
          Source(actual_key="property_units", counted=True))
_register(["bo_hfcb_properties_value"], Source(actual_key="property_value"))

# Bancassurance. The cards split VIC three ways and name a sheet for each, and
# the life/non-life pair is the axis premium_types_mapping can express - the
# same reading as the RM cards, and the same open question about whether VIC
# means Britam rather than life.
# The back-office VIC lines are "Gross volume": the number of VIC (Britam)
# policies with paid premiums, as the BO template's VIC, VIC_Life and
# VIC_Non_Life sheets record them (policies, 0-9 a person by August). They
# read every banca premium's VALUE before (99,736.63 against a target of 4),
# which scored 200% on any sale. The RM and branch cards keep their premium
# values - those lines are written in premiums.
_register(["bo_vic"], Source(actual_key="vic_count"))
_register(["bo_vic_life"], Source(actual_key="vic_life_count"))
_register(["bo_vic_non_life"], Source(actual_key="vic_non_life_count"))

# ── measured, but not for a person ───────────────────────────────────────
# Account-opening turnaround, from iApply's ACCOUNTS trail.
#
# These were refused on the grounds that iApply carries LOAN turnaround and
# pointing an account-opening line at it would put a loan figure against an
# account-opening target. That is true of
# ``iapply_loan_approvals_data_dump``, which is where tat_days reads. It is
# NOT true of ``iapply_accounts_tat``, the account application trail, which
# is what the desk's own accounts-TAT report reads - see
# ``apps.staff_management.account_opening``.
#
# A number of DAYS, and lower is better: the cards say "PB AO TAT OF 1 Day".
# The turnaround is per APPLICATION, so a branch's figure is not dragged by
# an application that went round the houses.
#
# Scored as a TOLERANCE BAND of one day, which is what the sheet does::
#
#     =IF(H15<=G15, 1, IF(AND(H15>G15, H15<=G15+1), 0.5, 0))
#
# At or inside the target day, full marks; within one day of it, half; beyond
# that, nothing. In proportion instead, a TAT of 6.76 days against a 1 day
# target scored 1/6.76 = 14.8%, which hands partial credit for a service
# standard missed by nearly six days.
_register(["bo_account_opening_pb"],
          Source(actual_key="ao_tat_pb", higher_is_better=False,
                 band=1.0, cap=1.0))
_register(["bo_account_opening_bb"],
          Source(actual_key="ao_tat_bb", higher_is_better=False,
                 band=1.0, cap=1.0))
_register(["bo_account_opening_ub"],
          Source(actual_key="ao_tat_ub", higher_is_better=False,
                 band=1.0, cap=1.0))
# SME and business banking are the same population - ``core.segments`` reads
# BUSINESS BANKING, SME, SMALL ENTERPRISES and MEDIUM ENTERPRISES as one
# segment - so this line differs from the BB one only in its target, five
# days against one, which is already on the card.
_register(["bo_account_opening_sme"],
          Source(actual_key="ao_tat_sme", higher_is_better=False,
                 band=1.0, cap=1.0))

# ── the control and service measures ─────────────────────────────────────
# Each names the return it comes from, because "measured elsewhere" without
# saying where is what sends somebody asking three people.
for _code, _where in (
    ("bo_nps", "the customer survey"),
    ("bo_crm", "the CRM complaint log"),
    ("bo_kyc", "the KYC cleanup return"),
    ("bo_branch_audit_branch_audit", "Internal Audit"),
    ("bo_branch_audit_resolution", "Internal Audit - repeat findings resolved"),
    ("bo_branch_audit_compliance", "Internal Audit - compliance score"),
    ("bo_diaspora_audit", "Internal Audit - the diaspora return"),
    ("bo_branch_audit_cash_management", "Internal Audit - cash management"),
    ("bo_cash_management", "the cash management return"),
    ("bo_operation_lossess", "the operational loss and fraud register"),
    ("bo_trx_errors", "the transaction error return"),
    ("bo_rbo_account_errors", "the back-office returns register"),
    ("bo_trx_productivity", "the teller transaction count"),
    ("bo_sales_productivity", "the team productivity return"),
    ("bo_training_hours", "the learning system"),
    ("bo_leave_management", "HR"),
    ("bo_events", "the branch events return"),
    ("bo_branch_rtgs", "the RTGS channel return"),
    ("bo_digital_activation", "the digital activation return"),
    ("bo_digital_customers", "the digital onboarding return"),
    ("bo_active_customers", "the active-customer count"),
):
    SOURCES[_code] = Source(pending=(
        f"Measured in {_where}, which is not a table this platform reads. "
        f"Administration loads it on the Figures to load screen."))

# ── the lines whose own card does not say where the figure comes from ────
# Migration 0031 seeds these inactive and records what each card claims. They
# are listed here as well so the card gives a reason rather than falling
# through to a generic one, and so the invariant test keeps holding.
for _code, _why in (
    ("bo_account_errors",
     "the card names a sheet called Account_Errors, which the actuals "
     "template does not have. Trx_Errors and RBO_Account_Errors both exist "
     "and either could be meant, so neither is assumed."),
    ("bo_bbm_financials",
     "the card names BBM_Financials, which is not one of the template's 37 "
     "feeds."),
    ("bo_deposit_growth",
     "the card names Deposit_Growth, and the template has no deposits sheet "
     "at all."),
    ("bo_cost",
     "the card names Cost. There is no operating-cost data anywhere in this "
     "warehouse, so this cannot come from a feed as things stand."),
    ("bo_npl",
     "the card names NPL. PL_Charge is what every other NPL line on these "
     "cards reads, and the difference is not explained."),
    ("bo_rbo_monthly_summ",
     "the card names RBO_Monthly_Summ, which is a summary sheet in the "
     "scorecard workbook rather than a feed."),
    ("bo_npl_reduce_p_l_provisions_from_diaspora",
     "diaspora provisions specifically. The provision figure is not cut by "
     "diaspora anywhere this platform reads."),
    ("bo_customer_feedback_nil_client_complaints",
     "client complaints, which are a return somebody keeps."),
    ("bo_customer_feedback_achieve_5_client_compliments",
     "client compliments, which are a return somebody keeps."),
    ("bo_customer_feedback_achieve_3_ultimate_banking_client_co",
     "Ultimate Banking client compliments, a return somebody keeps."),
    ("bo_customer_feedback_achieve_3_diaspora_banking_client_co",
     "Diaspora Banking client compliments, a return somebody keeps."),
    ("bo_customer_journey_document_and_approve_the_customer_ser",
     "whether the customer service journey has been documented and approved "
     "- a yes or no somebody records, not a figure."),
    ("bo_tds_track_ub_term_deposit_renewals",
     "Ultimate Banking term-deposit renewals tracked."),
    ("bo_term_deposits_track_diaspora_term_deposit_renewals_ret",
     "Diaspora term-deposit renewals tracked."),
    ("bo_tools_achieve_tat_of_1_day_for_mobile_banking_onboardi",
     "mobile banking onboarding turnaround, which is not in iApply."),
):
    SOURCES[_code] = Source(pending=(
        f"No live source: {_why} Administration loads it on the Figures to "
        f"load screen."))

# ── Dormancy ─────────────────────────────────────────────────────────────────
# Five back-office cards carry this at 8-10%. The reactivations ARE in the
# warehouse - one row per account brought back, with a branch code and a date -
# so the figure is read and shown.
#
# It is NOT scored, and that is the honest answer rather than a gap. The cards
# measure a "Branch Dormancy score", which is a RATE: the BOM card states 0.53,
# the CSO card 0.31, the Ultimate CSO card 0.19. A rate needs a denominator -
# the accounts that were dormant to begin with - and the only dormancy table in
# this estate holds the CONVERTED accounts, which is the numerator. There is no
# dormant-account base anywhere, and ``accounts.account_status`` is a
# current-state column, so it cannot say what was dormant in January either.
#
# So the count is shown with its own as-at and the line says what is missing.
# Scoring a count of reactivations against a target of 0.384 would read as
# 31,000%, and inventing the denominator would be worse than either.
# The dormant base IS held - the accounts still dormant in ``accounts``, plus
# the ones already brought back this year, which are no longer dormant and so
# invisible to the first half. Added together they are what the reactivations
# are a rate OF. See ``_dormant_base``.
_register(
    ["bo_re_activation"],
    Source(actual_key="dormancy_rate",
           no_target_reason=(
               "The rate is measured here now. The TARGET is not a shared "
               "one - the cards carry 38.4%, 22.3%, 13.8% and 100% on "
               "different people - so it comes from that person's own signed "
               "scorecard. Administration loads it under Scorecards "
               "→ Figures to load.")))

# ── Internal Audit ───────────────────────────────────────────────────────────
# Nine lines across eight roles, and not one of them could be scored: the
# figures arrive as a short table from Internal Audit and nothing held it.
#
# **The score is LOWER-IS-BETTER.** 1.65 is a grade, not a quantity - "Annual
# audit score of 1.65" means achieve 1.65 or better, and better is smaller.
# The Diaspora card settles it: 1.6337 against a target of 1.65 scores full
# marks, and read the other way round the branches with the worst audits would
# come top.
#
# **Capped at full marks.** That card is the only calibration point this line
# has, and it wrote exactly 1.0 for an actual that beat its target. A graded
# control score is not a sales target: beating it by a hundredth should not pay
# 120%. Scored in proportion rather than pass/fail, so a near miss reads as a
# near miss - 1.70 against 1.65 is 97%, not nought.
_register(
    ["audit", "bo_branch_audit_branch_audit", "bo_diaspora_audit"],
    Source(actual_key="audit_score", higher_is_better=False, cap=1.0))

# Implementation of what the audit asked for: 85% or better, and better is
# larger. No card states a score for this line, so it keeps the ordinary cap.
_register(
    ["bo_branch_audit_resolution"],
    Source(actual_key="audit_implementation"))

# ── Customer experience: the survey lines ────────────────────────────────────
# Both of these used to be unscoreable, because the figures arrived as an Excel
# the CX team e-mailed round. They now live in ``cx_rm_metric``, which CX
# maintain themselves - see :mod:`apps.staff_management.cx_metrics`.
#
# **The NPS line is fed by CSAT.** The line on the card is called Portfolio
# NPS; the figure behind it is the RM's own CSAT from CX's Satisfaction sheet,
# which is what the business scores. The per-segment NPS in CX's summary sheet
# is a different measure and is not per RM, so it cannot score a personal card.
#
# **Both stop at full marks, not 120%.** Six card lines across the eight Q3
# cards score a survey measure ABOVE its target, and the cards do not agree
# what to do about it: three wrote exactly 1.0 (Ultimate_RM NPS, Diaspora NPS,
# Personal_Banking coverage), one wrote 1.2 (Personal_Banking NPS, two lines
# below a coverage line the same card capped at 1.0), one applied no cap and
# wrote 1.667 (Mortgage_Business NPS), and one landed at 1.111 under no cap
# (Commercial NPS).
#
# Counted over all nine numeric survey lines, a cap of 1.0 reproduces six, 1.2
# reproduces five and no cap reproduces five - so 1.0 wins, but by one line.
# What settles it is that 1.0 is the only cap more than one card applied here,
# and that the instruction for an RM the measure does not apply to is "give
# FULL MARKS" rather than give 120%. ``tests_scorecard_calibration`` counts
# this off the cards and names the three it does not match; changing this
# number and ``CX_CAP`` there is the whole of the other decision.
_register(
    ["nps", "portfolio_nps", "portfolo_nps"],
    Source(actual_key="cx_csat", cap=1.0))
_register(
    ["portfolio_coverage_engagement"],
    Source(actual_key="cx_contactability", cap=1.0))

# The back-office training line reads the same return as the sales cards. All
# ten back-office roles carry it, and the return's main sheet covers tellers,
# branch operations managers and customer service officers by name and PF.
# There is no DMC row behind a back-office card, so the target comes off the
# role's own card rather than a roster column.
SOURCES["bo_training_hours"] = Source(actual_key="training_hours",
                                      counted=True, cap=1.0)

#: Everything else the warehouse has no figure for. Listed rather than left to
#: fall through, so the reason on the card is specific.
#: Portfolio Management AUM is the deposit book plus the loan book - see the
#: ``aum`` reader in :func:`live_actuals`. It was on the list below, which
#: told people to have Administration type in a figure the platform already
#: computes both halves of on the same card.
SOURCES["portfolio_management_aum_dec_previous_year"] = Source(
    actual_key="portfolio_aum",
    # The FIGURE is measured. The TARGET is not a shared one and no DMC column
    # carries it - it is per person, which is why this code was already in
    # ``scorecard_manual.MANUAL_TARGETS`` before the figure was wired. It
    # comes off the Summary Allocation sheet, where 90 people have one, and
    # Administration can correct it under Figures to load. Saying so here is
    # what keeps the card's message true: the old wording claimed the FIGURE
    # had to be typed in, which was never so.
    no_target_reason=(
        "The figure is measured here now - your deposit book plus your loan "
        "book. The TARGET is per person rather than per role, so it comes "
        "off the Summary Allocation sheet, and Administration can correct it "
        "under Scorecards → Figures to load."))

for _code in (
    "leave_management", "audit", "errors",
    "banking_covenant_tracking_should_be_in_iapply",
    "tooling_and_account_planning_all_customers", "digital_adoption",
):
    SOURCES.setdefault(_code, Source(pending=_NOT_IN_WAREHOUSE))

#: Leave IS held now - Aruti's Employee Leave Balance List, loaded under
#: Figures to load. The share of available annual leave taken, against the
#: card's target of 1 ("clear leave days before EOY"). Full marks at most:
#: nobody clears more than all of their leave. See hr_reports.leave_cleared.
for _code in ("leave_management", "bo_leave_management"):
    SOURCES[_code] = Source(actual_key="leave_cleared", cap=1.0)

#: Errors IS held - it is the iApply TAT report's returned applications, as a
#: share of the seller's applications. See :mod:`.loan_applications`.
#:
#: PASS/FAIL, like PAR. Every card states it as a ceiling - "< 5 %" on
#: Mortgage_Business, BDM_Mortgages and Home_Loan_Specialist alike - and the
#: scheme cards score their own "< 5%" line (NPL) as exactly that:
#: =IF(AND(H<=0.05,H>=0),1,0). Scored in proportion, an error rate of nought
#: would divide into the target and pay the 120% cap for a line that only
#: asks you to stay under a limit.
SOURCES["errors"] = Source(actual_key="loan_application_errors",
                           higher_is_better=False, threshold=True)

#: The heads' lines (migration 0060). A head's figure is the DEPARTMENT's -
#: SME's deposits, Trade's commission, the branches' revenue - and nothing here
#: adds a department up from one person's code, which is all a head's card
#: has. So each says where its figure comes from instead of reading the head's
#: own (empty) book: the 2026 actuals workbook, which already carries most of
#: them on the head's own row, or Figures to load.
_HEAD_PENDING = (
    "A head is measured on the department's total, which comes from the "
    "actuals workbook: Administration loads it under Scorecards → Actuals, "
    "and it then shows here. A figure the workbook does not carry is entered "
    "under Scorecards → Figures to load.")
_HEAD_COUNTED = {"head_new_customers", "head_focus_accounts",
                 "head_active_customers", "head_digital_migration",
                 "head_new_schemes", "head_training"}
_HEAD_LOWER = {"head_npl", "head_sla", "head_cost_management",
               "head_interest_expense"}
for _code in (
        "head_revenue", "head_pbt", "head_trade_income",
        "head_trade_interest_income", "head_commitment_fees",
        "head_deposit_growth", "head_total_deposit_book", "head_asset_growth",
        "head_loan_book", "head_trade_loans_growth", "head_trade_volume",
        "head_disbursement", "head_new_customers", "head_focus_accounts",
        "head_active_customers", "head_digital_migration",
        "head_strategic_initiatives", "head_npl", "head_nps", "head_sla",
        "head_branch_audit", "head_cost_management", "head_training",
        "head_productivity", "head_interest_expense",
        "head_unutilized_scheme_funds", "head_new_schemes",
        "head_scheme_deposit_growth", "head_ib_growth",
        "head_pb_dsr_disbursement", "head_sme_dsr_disbursement",
        "head_dsr_productivity", "head_scheme_rm_productivity"):
    SOURCES[_code] = Source(
        pending=_HEAD_PENDING,
        higher_is_better=_code not in _HEAD_LOWER,
        counted=_code in _HEAD_COUNTED,
        # Survey and training lines stop at full marks on every card that
        # carries them; see the CX and training registrations above.
        cap=1.0 if _code in ("head_nps", "head_training") else SCORE_CAP)

#: Weighted Sales is NOT "a count somebody keeps", which is what it used to
#: say here, and the generic message sent people to the wrong screen.
#:
#: It is a productivity SCORE off the Weighted Sales Dashboard, and the
#: workbook spells out both halves of it:
#:
#: * the "Weighted Sales Dashboard" sheet defines it - eleven component lines
#:   (New Customers, Focus Accounts Vol, Other Accounts Vol, New Account Value,
#:   Funding rate, Short/Long term Approval and Disbursement, Dormancy,
#:   Merchants sign ups, Tills sign up, Nyumba Yangu Account Val, Banca
#:   Premiums), each weighted and each with its own PER-MONTH target, and the
#:   weights differ by role: Branch, DSR, BBC and RM each have a column. The
#:   weights sum to 1.0;
#: * the per-person figure is on the role summary sheets. On
#:   ``SME_BBC_RM_Summary`` column 8 is this person's weighted, capped Weighted
#:   Sales contribution and the perspective is worth 30%, so column 8 / 0.30 is
#:   their productivity. Francis Miriti's five perspective scores
#:   (0.0763 + 0.3049 + 0.05 + 0.1346 + 0.0679) sum to his printed total of
#:   0.6336, which is what confirms column 8 is that and not something else.
#:
#: Most of the eleven components already have a reader in this module - new
#: accounts and their value and funding off ``daily_sales_accounts_with_cto``,
#: dormancy off ``daily_dormancy_converted_accounts``, premiums off the
#: insurance feed - so computing it here is a real option rather than a
#: rewrite. It is not done yet, and until it is the card should say which of
#: the two it is waiting for rather than naming a screen that will not fix it.
#:
#: It is read now - not computed here. The report computes the score and the
#: ETL saves it per seller into ``weighted_sales_seller_scores``; see
#: :mod:`.weighted_sales`. Recomputing eleven lines and their per-role weights
#: in a second place would only give two answers to compare.
for _code in ("weighted_sales", "weighted_sales_dashboard"):
    SOURCES[_code] = Source(actual_key="weighted_sales_score")

#: PAR is a ratio against a threshold, not an amount against a plan. The roster
#: carries an NPL amount (``target_npl``), which is a different measure, so
#: nothing is scored rather than scoring a percentage against a shilling value.
#: PAR is a RATIO against a threshold, and the threshold is 2.5% on all seven
#: cards that carry it - which is a role target, not a DMC column. The ratio
#: itself is arrears over book, both out of `loans` over this RM's allocated
#: customers. Smaller is better.
SOURCES["par"] = Source(actual_key="par", higher_is_better=False,
                        threshold=True)

#: Turnaround is in iApply: total_bank_tat is the bank's own time, which is
#: what the card measures - `tat` includes waiting on the customer, and holding
#: an RM to that is holding them to somebody else's delay.
#: The desk's TAT (Loan) is loan_tat_iapply_automation.py's seller view for the
#: month (see loan_tat_seller), not the year's total bank TAT, which read 80-93
#: days against the desk's 12-23 on the September 2026 proof.
SOURCES["tat_loan"] = Source(actual_key="tat_seller_month", higher_is_better=False)
# Weighted TAT is the desk's Weighted TAT Dashboard (weighted_tat): the ETL's
# weighted_tat_scores, else a dashboard loaded on Live feeds. Reading the share
# of loans inside an SLA instead gave 0% on the September 2026 proof.
for _code in ("weigted_tat",
              "weigted_tat_sla_service_standards_query_response_time"):
    SOURCES[_code] = Source(actual_key="weighted_tat")


# ─────────────────────────────────────────────────────────────────────────────
# Reading the warehouse
# ─────────────────────────────────────────────────────────────────────────────


def last_closed_month_end(today=None):
    """The last date a monthly warehouse feed can honestly be current to.

    The income, premium and trade feeds are monthly loads with no row date, so
    a figure from them is year-to-date to the end of the last CLOSED month. The
    target is pro-rated to the same date, which is what makes the two
    comparable — and what makes the result agree with the card the desk sends.
    """
    today = today or datetime.date.today()
    first = today.replace(day=1)
    return first - datetime.timedelta(days=1)


def _drawdowns_ytd(sales_code, year, up_to=None):
    """Net drawdowns this year for one RM → (value, as-at date).

    ``drawdown_daily`` stamps the seller two ways — ``salesperson`` and
    ``loan_officer_id`` — and which is populated varies, so both are tried
    rather than assuming one.

    ``up_to`` is the month end a NAMED-MONTH card is for. Without it this read
    the whole year to date, so a September card showed drawdowns "as at 22 Oct
    2026" - three weeks of October counted into September. Filtering on the
    YEAR was never enough on its own: a year is not a month.
    """
    from django.db import connection

    sql = """
        SELECT COALESCE(SUM(net_drawdown), 0), MAX(drawdown_dt)
        FROM drawdown_daily
        WHERE EXTRACT(YEAR FROM drawdown_dt) = %s
          AND (TRIM(salesperson) ILIKE %s OR TRIM(loan_officer_id) ILIKE %s)
          AND (%s IS NULL OR drawdown_dt <= %s)
    """
    code = sales_code.strip()
    with connection.cursor() as cur:
        cur.execute(sql, [year, code, code, up_to, up_to])
        row = cur.fetchone()
    return float(row[0] or 0), row[1]


def _mortgage_split_ytd(sales_code, year, up_to=None):
    """Net drawdowns this year split by rate → ``(commercial, non_commercial,
    latest)``.

    MORTGAGE products only - ``product_mapping.loan_category`` on the product
    id, exactly as the drawdown report decides it - and the same seller match
    as :func:`_drawdowns_ytd`. A drawdown with no rate recorded is in neither
    half rather than guessed into one.
    """
    rows = mortgage_drawdowns(sales_code, year, up_to=up_to)
    commercial = sum(r["net"] for r in rows if r["market"])
    non_commercial = sum(r["net"] for r in rows if not r["market"])
    latest = max((r["on"] for r in rows), default=None)
    return float(commercial), float(non_commercial), latest


#: drawdown_report_correct.py's own sales-code corrections, applied to
#: SALESPERSON before anything is credited.
DRAWDOWN_CODE_FIXES = {"AL3116": "AKL3116", "SK3539": "SKK3539",
                       "DI3498": "DKI3498", "PK3453": "PMK3453",
                       "SC3568": "SJC3568", "DWN3998": "DN3998"}


#: Where check_mortgage_rule stores which products the desk counts as a
#: mortgage sale: {"secured_loans": bool, ...}.
MORTGAGE_RULE_KIND = "mortgage_rule"


def mortgage_counts_secured_loans():
    """True when the proof found the desk counts SECURED loans (a secured
    business loan, say) in the mortgage lines, not only MORTGAGE products."""
    from .workbook_cards import saved

    return bool((saved(MORTGAGE_RULE_KIND) or {}).get("secured_loans"))


def mortgage_drawdowns(sales_code, year, up_to=None, secured_loans=None):
    """One seller's mortgage drawdowns this year, exactly as the drawdown
    report's Mortgage_Mrkt_Rate_Sales / Mortgage_Non_Mrkt_Rate_Sales sheets
    take them (drawdown_report_correct.py) → [{on, net, rate, market,
    product, salesperson, loan_officer}]:

    * staff loans out - ``customer_segment`` or ``product_desc`` containing
      STAFF, and GLK1744's rows;
    * credited on SALESPERSON (trimmed, with the report's code corrections)
      only - never the loan officer;
    * MORTGAGE by product_mapping.loan_category on the product id, compared
      as numbers (the report's merge), market rate from 10%.
    """
    from django.db import connection

    if secured_loans is None:
        secured_loans = mortgage_counts_secured_loans()
    code = sales_code.strip().upper()
    spelt = [code] + [k for k, v in DRAWDOWN_CODE_FIXES.items() if v == code]
    sql = r"""
        SELECT d.drawdown_dt, d.net_drawdown, d.final_interest, d.id_product,
               d.salesperson, d.loan_officer_id
        FROM drawdown_daily d
        JOIN product_mapping pm
          ON regexp_replace(TRIM(pm.code::text), '\.0+$', '')
           = regexp_replace(TRIM(d.id_product::text), '\.0+$', '')
        WHERE (TRIM(pm.loan_category) = 'MORTGAGE'
               OR (%s AND UPPER(TRIM(COALESCE(pm.loan_security, ''))) = 'SECURED'))
          AND d.drawdown_dt >= %s AND d.drawdown_dt < %s
          AND UPPER(TRIM(d.salesperson)) = ANY(%s)
          AND UPPER(TRIM(d.salesperson)) <> 'GLK1744'
          AND COALESCE(d.customer_segment, 'MASS') NOT ILIKE '%%STAFF%%'
          AND COALESCE(d.product_desc, '') NOT ILIKE '%%STAFF%%'
          AND (%s::date IS NULL OR d.drawdown_dt <= %s::date)
        ORDER BY d.drawdown_dt
    """
    with connection.cursor() as cur:
        cur.execute(sql, [bool(secured_loans), datetime.date(year, 1, 1),
                          datetime.date(year + 1, 1, 1), spelt, up_to, up_to])
        found = cur.fetchall()
    return [{"on": on, "net": float(net or 0), "rate": rate,
             "market": rate is not None and float(rate) >= MARKET_RATE_FROM,
             "product": product, "salesperson": sp, "loan_officer": lo}
            for on, net, rate, product, sp, lo in found
            # A drawdown with no rate is in neither half, as in the report.
            if rate is not None]


def _premiums_ytd(sales_code, year, up_to=None):
    """Bancassurance premiums for one RM this year → total, life, non-life,
    and the residual.

    ``insurance_policies.product`` is free text, so the life classification
    comes from ``premium_types_mapping`` — the table that decides it once per
    product. A product with no mapping row is counted in the TOTAL but in
    neither half, because guessing which half it belongs in is how a premium
    ends up scored against the wrong line.

    Those unclassified premiums are the "renewals and other banca products"
    line, which is why the residual is returned rather than only reported:
    ``total - life - non_life`` is what neither classified line counts, so the
    three partition the book and none of them can double another.

    The sales person is stamped in three different columns across the loads
    (``code``, ``rm``, ``sales_person``), so all three are matched.
    """
    from django.db import connection

    sql = """
        SELECT
            COALESCE(SUM(p.premiums), 0) AS total,
            COALESCE(SUM(CASE WHEN LOWER(TRIM(COALESCE(m.life_policy_check, '')))
                                   = 'life' THEN p.premiums END), 0) AS life,
            COALESCE(SUM(CASE WHEN m.product IS NOT NULL
                               AND LOWER(TRIM(COALESCE(m.life_policy_check, '')))
                                   <> 'life' THEN p.premiums END), 0) AS non_life,
            COUNT(*) FILTER (WHERE m.product IS NULL) AS unmapped,
            MAX(p.starting_date) FILTER (
                WHERE p.starting_date <= COALESCE(%s, CURRENT_DATE)) AS latest
        FROM insurance_policies p
        LEFT JOIN premium_types_mapping m
               ON LOWER(TRIM(m.product)) = LOWER(TRIM(p.product))
        WHERE TRIM(p.year) = %s
          AND UPPER(TRIM(%s)) IN (UPPER(TRIM(COALESCE(p.code, ''))),
                                  UPPER(TRIM(COALESCE(p.rm, ''))),
                                  UPPER(TRIM(COALESCE(p.sales_person, ''))))
          -- A named-month card counts only policies written by that month end.
          -- Without this a September card read VIC premiums "as at 15 Oct
          -- 2026" and scored October's sales as September's.
          AND (%s IS NULL OR p.starting_date <= %s)
    """
    code = sales_code.strip()
    with connection.cursor() as cur:
        cur.execute(sql, [up_to, str(year), code, up_to, up_to])
        total, life, non_life, unmapped, latest = cur.fetchone()
    total = float(total or 0)
    life = float(life or 0)
    non_life = float(non_life or 0)
    # Clamped at nought: a credit note can in principle push the residual
    # negative, and a negative "other" would be read as the RM having sold
    # something back rather than as an artefact of the arithmetic.
    other = max(total - life - non_life, 0.0)
    return total, life, non_life, other, int(unmapped or 0), latest


def _trade_ytd(sales_code, year):
    """Trade finance commission and volume for one RM this year.

    Volume is the facility amount brought to shillings with the rate recorded
    on the row, because the register is kept in the facility's own currency and
    the target is a shilling figure.
    """
    from django.db import connection

    sql = """
        SELECT COALESCE(SUM(commission_lcy), 0),
               COALESCE(SUM(amount_fcy * COALESCE(NULLIF(fx_rate, 0), 1)), 0)
        FROM trade_finance_data
        WHERE TRIM(year) = %s
          AND UPPER(TRIM(COALESCE(rm_code, ''))) = UPPER(TRIM(%s))
    """
    with connection.cursor() as cur:
        cur.execute(sql, [str(year), sales_code.strip()])
        commission, volume = cur.fetchone()
    return float(commission or 0), float(volume or 0)


#: The two unit-level property feeds, both keyed on the staff member's NAME.
#:
#: They are the SAME DATA in two shapes, and that is the thing to get right
#: here. Column for column:
#:
#:   weighted_dashboard_manual_sales_table   project_name, unit_name,
#:       unit_status, staff_name, payment_mode, lead_id, unit_value,
#:       total_payments, prev_year_paid_amounts, curr_year_paid_amounts,
#:       perc_paid, booking_date, sale_month, etl_date_updated
#:
#:   hfdi_projects_inventory_sales_data      project_name, unit_name,
#:       unit_status, staff_name, unit_value, payment_mode, booking_date,
#:       sale_month, total_payments, perc_paid, perc_paid_prev_month,
#:       prev_year_paid_amounts, curr_year_paid_amounts, jan_paid_amount …
#:
#: One is the HFDI sales return the weighted-sales dashboard is built from; the
#: other is the HFCB Properties CRM inventory. **Adding them would count every
#: unit twice**, so they are UNIONed and de-duplicated on (project, unit).
PROPERTY_UNIT_TABLES = (
    "weighted_dashboard_manual_sales_table",
    "hfdi_projects_inventory_sales_data",
)


#: Postgres expressions for the first and last word of a name. Kept because
#: they are cheap to filter on; the decision is made on the token SET below.
_FIRST = "UPPER(split_part(TRIM({0}), ' ', 1))"
_LAST = "UPPER(regexp_replace(TRIM({0}), '^.*\\s', ''))"


def name_tokens(name):
    """A name as a set of words, upper case, punctuation dropped.

    Order is deliberately thrown away, and the affordable-housing return is
    why. Its ``assisted_by`` column holds names as whoever typed them:
    ``Mugambi  stephen`` with two spaces, ``Evans  oduor``, ``Stanley mwangi
    ithage``. Some are written surname first and some given name first, in the
    same column of the same file.

    Comparing the first and last words fails on every reversed one - STEPHEN
    MUGAMBI against Mugambi stephen shares both words and matches neither end
    - so the words themselves are what get compared.
    """
    import re as _re

    cleaned = _re.sub(r"[^A-Za-z ]", " ", str(name or "").upper())
    return {word for word in cleaned.split() if len(word) > 1}


def names_agree(one, other):
    """Do two spellings name the same person?

    True when the word sets are equal, or when one is contained in the other
    and they share at least TWO words. Two is the floor on purpose: one shared
    word makes every Joseph in the bank the same Joseph.

    This is a comparison, not a decision - the caller still requires the match
    to be unique before using it.
    """
    mine, theirs = name_tokens(one), name_tokens(other)
    if not mine or not theirs:
        return False
    if mine == theirs:
        return True
    return len(mine & theirs) >= 2 and (mine <= theirs or theirs <= mine)


def resolve_feed_name(tables, column, name):
    """How a feed spells this person's name → ``(spelling, how, candidates)``.

    ``candidates`` are the names that GENUINELY resemble this person and could
    not be chosen between - never the SQL prefilter's hits.

    That distinction was a real fault. The prefilter below matches on either
    end of the name, so "Jane Karathe" pulls back every Jane in the feed, and
    returning that list had the card telling her it held "somebody very like
    Jane Karathe - Jane Gitiya, Jane Kihika". Those are two different women
    who share a first name. A shared first name is not a near miss, and
    reporting it as one turns a plain nil into a spelling hunt that cannot
    end.

    The roster and the property feeds do not agree on middle names. The DMC
    roster carries the full legal name because HR does — ``ABED KIPKOECH
    LELGO``, whose sales code AKL3116 is built from all three initials — and
    the HFDI and CRM returns carry what the salesperson types, which is
    ``Abed Lelgo``. Matched exactly, those are two different people, and the
    card then says he sold nothing.

    So: the exact spelling first, and failing that the one candidate whose
    FIRST and LAST words both match. ``how`` is ``"exact"``, ``"first-last"``
    or ``""``.

    The uniqueness test is what keeps this safe. If two people in the feed
    share a first and last name — which happens, and is precisely when
    guessing is most expensive — nothing is matched and both are returned in
    ``candidates`` for a human to settle. Crediting one person's property
    sales to another is worse than crediting them to nobody.
    """
    from django.db import connection

    name = " ".join((name or "").split()).strip()
    present = [t for t in tables if _table_columns(t)]
    if not name or not present:
        return "", "", []

    parts = [f'SELECT DISTINCT TRIM("{column}") AS nm FROM "{t}" '
             f'WHERE "{column}" IS NOT NULL AND TRIM("{column}") <> \'\''
             for t in present]
    sql = f"""
        WITH names AS ({' UNION '.join(parts)})
        SELECT nm, (UPPER(nm) = UPPER(%s)) AS is_exact
        FROM names
        WHERE UPPER(nm) = UPPER(%s)
           OR {_FIRST.format('nm')} = {_FIRST.format('%s')}
           OR {_LAST.format('nm')} = {_LAST.format('%s')}
           OR {_FIRST.format('nm')} = {_LAST.format('%s')}
           OR {_LAST.format('nm')} = {_FIRST.format('%s')}
    """
    with connection.cursor() as cur:
        cur.execute(sql, [name] * 6)
        rows = cur.fetchall()

    if not rows:
        return "", "", []
    exact = [nm for nm, is_exact in rows if is_exact]
    if exact:
        # Matched. There is nothing ambiguous left to report.
        return exact[0], "exact", []

    # The SQL above is a cheap filter on the two ends of the name. The
    # decision is made here on the words themselves, because the
    # affordable-housing return writes some names surname-first - see
    # names_agree.
    agreed = [nm for nm, _ in rows if names_agree(nm, name)]
    distinct = sorted({" ".join(nm.split()).upper() for nm in agreed})
    if len(distinct) == 1:
        return agreed[0], "same words", []
    # Either several names agree and none can be chosen - a real spelling to
    # settle - or NONE agreed, and then this list is empty and the caller is
    # free to read the absence as a nil. The prefilter's hits never appear
    # here: sharing one end of a name is not resembling somebody.
    return "", "", distinct


def _table_rows(table):
    """Roughly how many rows a table holds, or 0 if it is absent.

    Deliberately an estimate from the planner statistic rather than a count:
    this is asked of three warehouse tables on every card build, and the
    question is only ever "does this feed hold anything", which an estimate
    answers as well as a scan.
    """
    from django.db import connection

    if not _table_columns(table):
        return 0
    try:
        with connection.cursor() as cur:
            cur.execute(
                "SELECT GREATEST(reltuples::bigint, 0) FROM pg_class "
                "WHERE relname = %s", [table])
            row = cur.fetchone()
            estimate = int(row[0]) if row else 0
            if estimate:
                return estimate
            # reltuples is -1 on a table that has never been analysed, and 0
            # on a genuinely empty one. One cheap probe settles it.
            cur.execute(f'SELECT 1 FROM "{table}" LIMIT 1')
            return 1 if cur.fetchone() else 0
    except Exception:  # noqa: BLE001 - an unreadable feed counts as absent
        return 0


def seller_spellings(sales_code, staff_pf=""):
    """Every name the property feeds might carry for this SALES CODE.

    The property unit feeds carry no code column - ``staff_name`` is all they
    have - so "map them on the sales code" has to go through a table that
    holds both. One already does, and the desk already maintains it through a
    screen and a CSV upload: ``afh_seller_mapping``, whose ``staff_id`` is
    the sales code or the PF number, with the staff member's own ``name`` and
    the ``afh_name`` the form was filled in with.

    It was being used for the affordable-housing half of the property line
    only. The same row answers for the HFDI and CRM unit feeds, because it is
    the same person and the same question: which spellings are theirs. So one
    mapping now serves all three feeds, and a spelling added to fix affordable
    housing fixes the unit feeds at the same time.

    Returns a list of spellings, never ``None``. Empty when the mapping has
    nothing for this code, which leaves the name matching exactly as it was.
    """
    from django.db import transaction

    from apps.hfdi.models import AFHSellerMapping

    code = (sales_code or "").strip()
    pf = str(staff_pf or "").strip()
    keys = [k for k in (code, pf) if k]
    if not keys:
        return []

    out = []
    try:
        with transaction.atomic():
            rows = (AFHSellerMapping.objects
                    .filter(staff_id__in=keys)
                    .values_list("name", "afh_name"))
            for proper, typed in rows:
                for spelling in (proper, typed):
                    text = " ".join(str(spelling or "").split()).strip()
                    if text and not any(
                            text.upper() == seen.upper() for seen in out):
                        out.append(text)
    except Exception:  # noqa: BLE001 - an absent mapping must not blank a
        # card. Without it the name matching stands, which is where this
        # started, so failing quiet here loses nothing that was working.
        return []
    return out


def _property_sales_ytd(staff_name, year, sales_code="", staff_pf=""):
    """HFDI and CRM property this person sold → (units, value, seen, latest).

    Read across BOTH unit-level feeds and de-duplicated, because they hold the
    same units in two shapes — see :data:`PROPERTY_UNIT_TABLES`. Summing them
    would double every unit and every shilling, which on a line scored against
    a target of two units would read as four.

    De-duplicated on ``(project_name, unit_name)`` folded, keeping the most
    recently sold copy. A row whose ``unit_name`` is blank is NOT collapsed —
    two different units sharing an empty name are still two units, and merging
    them would under-count instead.

    Both feeds are keyed on the staff member's NAME rather than a code, which
    is the whole reason for ``seen``: a name spelt differently on the roster
    than on the feed reads as nil sales, and so does somebody who genuinely
    sold nothing. Those two must never look the same on a scorecard, so the
    name is looked for across every year before a nil is reported as a nil.

    A table that is not present is skipped rather than fatal: the CRM feed is
    an unmanaged mirror and is absent from a test database.
    """
    from django.db import connection

    name = " ".join((staff_name or "").split()).strip()
    if not name:
        return None, None, False, None, []

    present = [table for table in PROPERTY_UNIT_TABLES
               if _table_columns(table)]
    if not present:
        return None, None, False, None, []

    # Mapped by SALES CODE first - see seller_spellings. These are spellings
    # somebody has stated belong to this code, so they are trusted ahead of
    # anything matched by resemblance.
    accepted = [name]
    for spelling in seller_spellings(sales_code, staff_pf):
        if not any(spelling.upper() == seen.upper() for seen in accepted):
            accepted.append(spelling)

    # How these feeds spell him, which is not always how the roster does.
    #
    # The CANDIDATES are kept. ``resolve_feed_name`` already works out which
    # names in the feed look like this person's and refuses to pick one when
    # two could be him - and this threw that away, so the card could only say
    # "on none of the three property feeds" when what it actually knew was
    # "the feed holds ABED K. LELGO and ABED LELGO and I would not choose".
    # Those two statements go to different people and only one of them can be
    # acted on.
    spelling, _how, candidates = resolve_feed_name(
        PROPERTY_UNIT_TABLES, "staff_name", name)
    if spelling and not any(spelling.upper() == seen.upper()
                            for seen in accepted):
        accepted.append(spelling)

    branches, params = [], []
    for index, table in enumerate(present):
        branches.append(f"""
            SELECT UPPER(TRIM(COALESCE(project_name, ''))) AS project,
                   UPPER(TRIM(COALESCE(unit_name, ''))) AS unit,
                   unit_value,
                   COALESCE(sale_month, booking_date) AS sold_on,
                   {index} AS feed,
                   ROW_NUMBER() OVER () AS rn
            FROM {table}
            WHERE UPPER(TRIM(COALESCE(staff_name, ''))) = ANY(%s)
        """)
        # Every accepted spelling, upper-cased and trimmed to match the
        # column expression. ANY() rather than a chain of ORs so one bind
        # parameter carries however many spellings the mapping holds.
        params.append([s.strip().upper() for s in accepted])

    sql = f"""
        WITH everything AS ({' UNION ALL '.join(branches)}),
        keyed AS (
            SELECT *,
                   CASE WHEN unit = '' THEN 'row:' || feed || ':' || rn
                        ELSE 'unit:' || project || '|' || unit END AS dedupe
            FROM everything
        ),
        one_per_unit AS (
            SELECT DISTINCT ON (dedupe) dedupe, unit_value, sold_on
            FROM keyed
            ORDER BY dedupe, sold_on DESC NULLS LAST, feed
        )
        SELECT COUNT(*) FILTER (WHERE EXTRACT(YEAR FROM sold_on) = %s),
               COALESCE(SUM(unit_value) FILTER (
                   WHERE EXTRACT(YEAR FROM sold_on) = %s), 0),
               COUNT(*),
               MAX(sold_on) FILTER (WHERE EXTRACT(YEAR FROM sold_on) = %s)
        FROM one_per_unit
    """
    with connection.cursor() as cur:
        cur.execute(sql, params + [year, year, year])
        units, value, ever, latest = cur.fetchone()
    # ``near`` is the spellings in the feed that resemble this person but
    # were not unique enough to choose between. Empty when the name matched,
    # and empty when the feed holds nothing like it at all - which is the
    # difference between "fix the spelling" and "he sold none".
    near = [] if ever else sorted({" ".join(c.split()) for c in candidates})
    return (int(units or 0), float(value or 0), bool(ever), latest, near)


#: Property sales no feed carries, entered by Administration on Figures to
#: load (Dec 2026): Hannah Muthoni's auction sale (Karuku Court, 13.55m),
#: Charline Audrey's facilitated Bongo Gardens plot. Kept as a stored file
#: {SALES CODE: [entry, ...]} like proration - no table, no migration.
PROPERTY_ENTRIES = "property_sales_entered"


def entered_property_sales(sales_code="", year=None, up_to=None, branch=""):
    """Entered property sales → (units, value, latest date, entries): the
    person's (by sales code), or - with ``branch`` - every entry whose
    person's branch is that branch, for a branch manager's card. Sold in
    ``year``, on or before ``up_to``."""
    from . import workbook_cards as wc

    try:
        stored = wc.saved(PROPERTY_ENTRIES) or {}
    except Exception:  # noqa: BLE001 - no entries store: nothing entered
        return 0, 0.0, None, []
    code = (sales_code or "").strip().upper()
    want = _afh_branch_key(branch) if branch else None
    picked = []
    for owner, rows in stored.items():
        for e in rows or []:
            try:
                sold = datetime.date.fromisoformat(str(e.get("date"))[:10])
            except ValueError:
                continue
            if year and sold.year != year:
                continue
            if up_to and sold > up_to:
                continue
            if want is not None:
                if _afh_branch_key(e.get("branch")) != want:
                    continue
            elif owner.upper() != code:
                continue
            picked.append(dict(e, sold=sold))
    units = len(picked)
    value = sum(float(e.get("amount") or 0) for e in picked)
    latest = max((e["sold"] for e in picked), default=None)
    return units, value, latest, picked


#: Statuses the bank's AFH Applications report does not count as submitted
#: (``afh_applications.py``: ``submitted = status not in cancelled/declined``).
AFH_NOT_SUBMITTED = {"cancelled", "declined"}

#: Lines that are a year-to-date count kept by hand (target 12 a year): a
#: figure loaded for one month stands on later months of the year until a
#: newer one is loaded. Monthly figures (NPS, productivity) are NOT carried.
CARRIED_LOADED_COUNTS = (
    "tooling_and_account_planning_all_customers",
    "banking_covenant_tracking_should_be_in_iapply",
)
#: The report's HFCB Limited subsidiary, before and after its own renaming.
AFH_BANK_SUBSIDIARY = {"HFC", "HFCB LIMITED"}


def _afh_branch_key(text):
    """'River Road', 'Riverroad', 'RIVER ROAD BRANCH' -> 'RIVERROAD'.

    A branch's other spellings fold to one key through the aliases the branch
    feeds already use (bb_live_feeds.TEMPLATE_BRANCH / PLACE_ALIAS): the BM
    workbook's 'Harambee' and the mapping's 'Harambee Avenue Branch' are the
    report's 'Harambee Ave' (Anthony Ombati AMO1009, Dec 2026: the AFH report
    showed 4 for Harambee Ave and his card 0); Sameer Park, TRM likewise."""
    from .bb_live_feeds import PLACE_ALIAS, TEMPLATE_BRANCH

    text = re.sub(r"\bbranch\b", " ", str(text or ""), flags=re.I)
    key = re.sub(r"[^a-z]", "", text.lower())
    key = TEMPLATE_BRANCH.get(key, key)
    return PLACE_ALIAS.get(key, key).upper()


def _afh_counted_applications(year, up_to=None, with_dates=False):
    """Affordable-housing applications as the bank's AFH Applications report
    counts them (``hfcb_properties_reports/afh_applications.py``):

    * one row per applicant - names compared lower-case with spaces
      collapsed, keeping the latest timestamp and then the highest deposit;
    * only applications from ``year`` (the de-duplication comes first);
    * cancelled and declined applications left out.

    -> [(assisted_by lower-case, unit_price)].
    """
    from apps.hfdi.models import AffordableHousingApplication

    latest = {}
    for name, ts, deposits, price, status, by in (
            AffordableHousingApplication.objects.values_list(
                "name", "timestamp", "deposits", "unit_price", "status",
                "assisted_by")):
        key = " ".join(str(name or "").strip().lower().split())
        rank = (ts is not None, ts.timestamp() if ts else 0.0,
                deposits is not None, float(deposits or 0))
        if key not in latest or rank >= latest[key][0]:
            latest[key] = (rank, ts, price, status, by)
    out = []
    for _, ts, price, status, by in latest.values():
        if ts is None or ts.year != year:
            continue
        # A named month's card counts the applications made by its end.
        if up_to is not None and ts.date() > up_to:
            continue
        if str(status or "").strip().lower() in AFH_NOT_SUBMITTED:
            continue
        if with_dates:
            # (assisted_by, unit_price, the application's date) - the
            # HFCB-Properties live card needs the month.
            out.append((str(by or "").lower(), float(price or 0), ts.date()))
        else:
            out.append((str(by or "").lower(), float(price or 0)))
    return out


def _afh_property_ytd(sales_code, staff_name, year, staff_pf="", branch="",
                      up_to=None):
    """Affordable-housing units this person assisted -> (units, value, known).

    The second half of the property line, and the half that reaches bank
    staff. The HFDI sales return names the property ADVISOR who sold the unit;
    affordable housing names whoever ASSISTED the buyer, which is how a branch
    RM earns the Group Synergies credit.

    Counted exactly as the bank's AFH Applications report counts them - see
    :func:`_afh_counted_applications` - and credited the way it credits them:
    ``assisted_by`` is free text, and ``afh_seller_mapping`` resolves it to a
    member of staff on ``lower(afh_name) = lower(assisted_by)``.

    Which mapping rows are this person's: the ``staff_id`` against the sales
    code or the PF number; failing that, the mapping's ``name`` agreeing with
    the roster name word for word in any order (:func:`names_agree`), and only
    when it points at one person. Jackline Ariya (River Road) had two
    October applications on the report and 0 on her card: her row's name is
    "Jackline Ariya" against the roster's longer name, and Luke Murimi Njagi's
    four were lost to a double space in his row's name.

    ``branch`` (a branch manager's card) counts the branch instead, as the
    report's branch table does: applications credited to mapping rows whose
    ``org_unit`` is the branch, HFCB Limited staff only. River Road's six.

    ``known`` says whether the person (or branch) is on the mapping at all:
    somebody missing from it reads as nil, and so does somebody who assisted
    nobody.
    """
    from apps.hfdi.models import AFHSellerMapping

    maps = list(AFHSellerMapping.objects.values_list(
        "staff_id", "afh_name", "name", "staff_subsidiary", "org_unit"))
    if branch:
        want = _afh_branch_key(branch)
        mine = [m for m in maps
                if want and _afh_branch_key(m[4]) == want
                and str(m[3] or "").strip().upper() in AFH_BANK_SUBSIDIARY]
    else:
        pf = str(staff_pf or "").strip()
        keys = {k.upper() for k in (sales_code.strip(), pf,
                                    f"{pf}.0" if pf.isdigit() else "") if k}
        mine = [m for m in maps
                if str(m[0] or "").strip().upper() in keys]
        if not mine and staff_name:
            agree = [m for m in maps if names_agree(m[2], staff_name)]
            people = {frozenset(name_tokens(m[2])) for m in agree}
            mine = agree if len(people) == 1 else []
    names = {str(m[1] or "").lower() for m in mine if m[1]}
    if not names:
        return 0, 0.0, False
    hits = [price for by, price in _afh_counted_applications(year, up_to)
            if by in names]
    return len(hits), float(sum(hits)), True


def _new_accounts_ytd(sales_code, year, turnover_floor=None,
                      product_floor=None):
    """New customers this person opened this year → (count, latest open date).

    ``daily_sales_accounts_with_cto`` is the new-account return, one row per
    account, carrying ``sale_code``, the customer's open date and - the part
    nothing was using - ``cust_cto``, the customer's CREDIT TURNOVER.

    That is what makes "New Customer (Min Turnover of 10M)" answerable: pass
    ``turnover_floor`` and only customers at or above it are counted. Counted
    DISTINCT on the customer, because one customer opening three accounts is
    one new customer.
    """
    from django.db import connection

    floor_clause = "AND cust_cto >= %s" if turnover_floor else ""
    params = [year, sales_code.strip()]
    if turnover_floor:
        params.append(turnover_floor)

    if product_floor is None:
        sql = f"""
            SELECT COUNT(DISTINCT cust_cif), MAX(cust_open_date)
            FROM daily_sales_accounts_with_cto
            WHERE EXTRACT(YEAR FROM cust_open_date) = %s
              AND UPPER(TRIM(COALESCE(sale_code, ''))) = UPPER(TRIM(%s))
              {floor_clause}
        """
    else:
        # "> 2 Active Products" on the Ultimate RM card. This used to be
        # refused on the grounds that product count per new customer was not
        # on the feed. It is: the same row carries ``prod_id``, so the number
        # of products a customer holds is the count of DISTINCT prod_id on
        # their rows, and the qualifying customers are the ones where that
        # count clears the floor.
        #
        # Grouped first and counted after, because COUNT(DISTINCT cust_cif)
        # with a HAVING on a different column would filter groups of the
        # wrong grain. DISTINCT prod_id, not COUNT(*): a customer opening two
        # accounts of the same product holds one product, not two.
        sql = f"""
            SELECT COUNT(*), MAX(opened) FROM (
                SELECT cust_cif, MAX(cust_open_date) AS opened
                FROM daily_sales_accounts_with_cto
                WHERE EXTRACT(YEAR FROM cust_open_date) = %s
                  AND UPPER(TRIM(COALESCE(sale_code, ''))) = UPPER(TRIM(%s))
                  {floor_clause}
                GROUP BY cust_cif
                HAVING COUNT(DISTINCT prod_id) > %s
            ) qualifying
        """
        params.append(product_floor)
    with connection.cursor() as cur:
        cur.execute(sql, params)
        count, latest = cur.fetchone()
    return int(count or 0), latest


def _dormancy_ytd(brn_code, year):
    """Accounts reactivated in this branch this year → ``(count, as_at)``.

    ``daily_dormancy_converted_accounts`` is one row per account that was
    brought back from dormancy, carrying ``brn_code`` and
    ``reactivation_date``. Counted by branch because the card's line is a
    BRANCH measure - it sits on the branch operations manager, the customer
    service officers and the cash centre teller.

    ``action_user`` is on the table too, and is deliberately not used: there
    is nothing here to say whether it holds a sales code, a PF number or a
    Windows login, and attributing a reactivation to the wrong person is
    worse than attributing it to the branch, which is who the card measures.

    Returns ``(None, None)`` when the branch has no code, because counting
    nought reactivations for a branch nobody can identify would read as a
    branch that reactivated nothing.
    """
    from django.db import connection

    code = str(brn_code or "").strip()
    if not code:
        return None, None

    sql = """
        SELECT COUNT(*), MAX(reactivation_date)
        FROM daily_dormancy_converted_accounts
        WHERE TRIM(brn_code::text) = TRIM(%s)
          AND EXTRACT(YEAR FROM reactivation_date) = %s
    """
    with connection.cursor() as cur:
        cur.execute(sql, [code, year])
        count, latest = cur.fetchone()
    return int(count or 0), latest


def _dormant_base(branch, brn_code, year):
    """Accounts this branch could have reactivated this year -> ``(n, how)``.

    The card's line is a RATE - reactivations over accounts that WERE dormant
    - and the denominator was said to be held nowhere. It is held, in two
    halves that have to be added:

    * the accounts still dormant now, from ``accounts.account_status``;
    * the accounts that were dormant and have since been brought back, which
      are exactly the rows in ``daily_dormancy_converted_accounts``. They are
      no longer dormant, so the first half cannot see them - and they are the
      numerator, so leaving them out would score a branch against a
      denominator that excludes everything it achieved.

    Branch matching is the awkward part and is deliberately loose. ``accounts``
    carries a branch NAME (``current_branch``, falling back to
    ``opening_branch``) while the reactivation feed carries a numeric
    ``brn_code``, and the roster writes the name as "REHANI BRANCH" where the
    account may say "Rehani". The word BRANCH is stripped from both sides and
    the comparison folded, which is what makes those two meet.

    Returns ``(None, reason)`` rather than a number whenever the branch cannot
    be identified or nothing matched: a rate over a denominator that silently
    came back as nought is worse than no rate at all.
    """
    from django.db import connection

    name = str(branch or "").strip()
    code = str(brn_code or "").strip()
    if not name and not code:
        return None, ("the roster records no branch against your sales code, "
                      "and this is a branch measure")

    still_dormant = 0
    if name:
        try:
            with connection.cursor() as cur:
                cur.execute("""
                    SELECT COUNT(*)
                    FROM accounts a
                    WHERE UPPER(REPLACE(TRIM(COALESCE(NULLIF(TRIM(
                              a.current_branch), ''), a.opening_branch)),
                              ' BRANCH', ''))
                          = UPPER(REPLACE(TRIM(%s), ' BRANCH', ''))
                      AND UPPER(COALESCE(a.account_status, ''))
                          LIKE '%%DORMANT%%'
                """, [name])
                still_dormant = int(cur.fetchone()[0] or 0)
        except Exception as exc:  # noqa: BLE001 - reported, never raised
            return None, f"the dormant account base could not be read: {exc}"

    brought_back = 0
    if code:
        try:
            with connection.cursor() as cur:
                cur.execute("""
                    SELECT COUNT(*)
                    FROM daily_dormancy_converted_accounts
                    WHERE TRIM(brn_code::text) = TRIM(%s)
                      AND EXTRACT(YEAR FROM reactivation_date) = %s
                """, [code, year])
                brought_back = int(cur.fetchone()[0] or 0)
        except Exception as exc:  # noqa: BLE001
            return None, f"the reactivation feed could not be read: {exc}"

    base = still_dormant + brought_back
    if not base:
        return None, (f"no dormant accounts are recorded against "
                      f"{name or code}, so there is nothing for the "
                      f"reactivations to be a rate OF")
    return base, (f"{brought_back} of {base} ({still_dormant} still dormant, "
                  f"{brought_back} brought back)")


#: Back-office cards whose turnaround is the WHOLE bank's: the retail back
#: office opens accounts for every branch from head office, so there is no
#: one branch whose applications are theirs.
BANK_WIDE_BO = ("bo_rbo", "bo_tl_rbo")


def bo_scope(role_code, brn_code):
    """Whose applications a back-office card's turnaround lines read, once
    the holder's own code has found none → ``(branch_code, bank_wide, whose)``
    or None.

    Both iApply readers key on the SELLER. A branch operations manager, a
    teller or the RBO team is never the seller, so on every BOM card "TAT
    (Loan)" and on every RBO card both Account Opening lines (15% each) had
    nothing to find - "No figure yet" for EVERY holder in scorecard_coverage.
    The cards measure the branch's turnaround ("Branch loan TAT") and, for
    the RBO, the bank's; both tables carry the numeric branch code.

    Only a fallback: anyone whose own code does find applications keeps
    exactly the figure they had.
    """
    role = (role_code or "").strip()
    if not role.startswith("bo_"):
        return None
    if role in BANK_WIDE_BO:
        return None, True, "the bank's"
    code = str(brn_code or "").strip()
    if code.isdigit():
        return int(code), False, "your branch's"
    return None


def _tat_ytd(sales_code, year, sla_days=7, branch_code=None, bank_wide=False):
    """Loan turnaround for this person's applications this year.

    ``branch_code`` / ``bank_wide`` read the branch's or the bank's
    applications instead of the person's own - for a back-office card, whose
    holder is never the seller. See :func:`bo_scope`.

    → ``(average_days, share_within_sla, applications, latest)``

    ``iapply_loan_approvals_data_dump`` carries ``seller_code`` and
    ``total_bank_tat``. In the iApply report (loan_tat_iapply_automation.py)
    that is every step of the application added up - each step the gap since
    the previous action, the first since creation, closing steps counted 0 -
    across ALL stages, not only the branch; for an open application, creation
    to the latest recorded action. It does not take out time waiting on the
    customer. ``manage.py loan_tat_trail <application>`` shows the steps.

    Both figures are returned because the cards ask for both: "TAT (Loan)" is
    a number of days against a 7-day target, and "Weigted TAT" is the share of
    applications inside the standard against a 100% target.
    """
    from django.db import connection

    sql = """
        SELECT AVG(total_bank_tat), COUNT(*),
               COUNT(*) FILTER (WHERE total_bank_tat <= %s),
               MAX(creation_date)
        FROM iapply_loan_approvals_data_dump
        WHERE EXTRACT(YEAR FROM creation_date) = %s
          AND {who}
          AND total_bank_tat IS NOT NULL
    """
    if bank_wide:
        who, key = "TRUE", []
    elif branch_code not in (None, ""):
        who, key = "branch = %s", [int(branch_code)]
    else:
        who = "UPPER(TRIM(COALESCE(seller_code, ''))) = UPPER(TRIM(%s))"
        key = [sales_code.strip()]
    sql = sql.replace("{who}", who)
    with connection.cursor() as cur:
        cur.execute(sql, [sla_days, year] + key)
        average, total, within, latest = cur.fetchone()
    if not total:
        return None, None, 0, None
    return (float(average), float(within) / float(total), int(total),
            latest.date() if hasattr(latest, "date") else latest)


def _two_month_active(sales_code, year, upto=None, digital=False):
    """Customers of this RM active in TWO consecutive months.

    → ``{year: (count, as_at)}``, or ``{"error": reason}``.

    Two feeds, the better one first.

    1. ``registration_activity`` - the desk's own routine registration data,
       a 1/0 flag per customer per month. It is the better answer because it
       reaches back to December 2025, so the PRIOR-YEAR count that a "grow
       by 20%" target is applied to can actually be read.
    2. ``active_channels`` - the lake's feed, through a Postgres mirror. It
       only reaches January 2026, so it can give this year's figure and
       never last year's.

    The second is tried when the first is not on this database at all. A
    feed that IS there and answers nothing is left to answer nothing: that
    is a real figure, and falling through to another feed would quietly
    report a different measure under the same name.

    Before either, this reconstructed the measure from ``transaction_diary``
    with a self-join over the bank's whole transaction history, per line per
    year - work both feeds had already done, and slow enough on the real
    table that the lines reported "that figure could not be read".
    """
    from . import active_channels, registration_activity

    # ``upto`` was declared on this function and never used - Pylance found
    # it. Both feeds reduce to "the latest qualifying pair in the year", so
    # without it a September card reported a September-October pair.
    found = registration_activity.two_month_active(
        sales_code, year, digital=digital, upto=upto)
    if "error" not in found:
        return found

    # Only when the registration data is absent, not when it is empty.
    if "not on this database" not in found["error"]:
        return found
    return active_channels.two_month_active(
        sales_code, year, digital=digital, upto=upto)


#: The grades that count as AT RISK. Confirmed by the business on
#: 2026-10-21: "SUBSTD, DOUBTFUL and LOSS only".
#:
#: The IFRS book carries seven grades - NORMAL, WATCH, SUBSTD, DOUBTFUL,
#: LOSS, AUCTION SHORTFALLS and N_A - and the choice moves the number a long
#: way. Counting everything that is not NORMAL gives a bank-wide PAR of
#: 30.62% for September 2026; these three give the figure the cards carry.
AT_RISK_GRADES = ("SUBSTD", "DOUBTFUL", "LOSS")


def _ifrs_position(sales_code, as_at=None):
    """PAR and the provisions charge for this person's book.

    -> ``(par_ratio, pl_charge, gross, month)``, or ``(None, None, None,
    reason)`` when the book cannot be read.

    Both come off ``loans_mom_ifrs_movement``, which is the IFRS movement
    workbook the finance desk maintains: one row per loan per month, carrying
    the grade, the gross balance and the P&L charge. It is the only place
    either figure exists at the right grain - PAR used to be computed as
    arrears over book out of ``loans``, which is a different measure wearing
    the same name, and the provisions charge was being derived from the
    income components rather than read.

    THREE joins, in this order, and each one matters:

    * the allocation, DE-DUPLICATED. ``retail_allocated_portfolio`` has no
      unique customer, and a customer allocated twice would count twice in
      both halves of a ratio;
    * ``loans``, to get from a customer to their loan accounts, because the
      IFRS book is keyed on the loan account and carries no sales code;
    * the IFRS book itself, for ONE month - the latest closing on or before
      the date asked for, so a September card reads September and not
      whatever has since been loaded.

    Returns the reason rather than a number whenever the book is empty for
    that month. A ratio over a denominator that silently came back as nought
    is worse than no ratio.
    """
    from django.db import connection

    code = (sales_code or "").strip()
    if not code:
        return None, None, None, "no sales code"

    asked = as_at or datetime.date.today()
    grades = list(AT_RISK_GRADES)
    sql = """
        WITH mine AS (
            SELECT DISTINCT cust_id
            FROM retail_allocated_portfolio
            WHERE cust_id IS NOT NULL
              AND UPPER(TRIM(COALESCE(sales_code, ''))) = UPPER(TRIM(%s))
        ),
        my_loans AS (
            SELECT DISTINCT TRIM(l.loan_account_no) AS account
            FROM loans l
            JOIN mine ON mine.cust_id = l.cust_id
            WHERE l.loan_account_no IS NOT NULL
              AND TRIM(l.loan_account_no) <> ''
        ),
        closing AS (
            SELECT MAX(eom_date) AS eom
            FROM loans_mom_ifrs_movement
            WHERE eom_date <= %s
        )
        SELECT COALESCE(SUM(m.current_gross), 0),
               COALESCE(SUM(m.current_gross)
                        FILTER (WHERE UPPER(TRIM(COALESCE(m.current_grade,
                                     ''))) = ANY(%s)), 0),
               COALESCE(SUM(m.pl_charge), 0),
               (SELECT eom FROM closing)
        FROM loans_mom_ifrs_movement m
        JOIN my_loans ON my_loans.account = TRIM(m.lns_account)
        WHERE m.eom_date = (SELECT eom FROM closing)
    """
    try:
        with connection.cursor() as cur:
            cur.execute(sql, [code, asked, grades])
            gross, at_risk, charge, month = cur.fetchone()
    except Exception as exc:  # noqa: BLE001 - reported, never raised
        return None, None, None, f"the IFRS loan book could not be read: {exc}"

    gross = float(gross or 0)
    if not gross:
        return None, None, None, (
            "none of your allocated customers' loans are on the IFRS book "
            f"for {month:%b %Y}" if month else
            "the IFRS loan book holds nothing for this period")
    return (float(at_risk or 0) / gross, float(charge or 0), gross, month)


def _figure(value, as_at=None, label=None, problem=None, failed=False):
    """One figure, with its own as-at and its own reason for being absent.

    ``failed`` separates "the read broke" from "there is honestly nothing
    there". Both leave the line unscored, but only the first is a fault to
    chase, and telling somebody the warehouse is broken when their opening
    balance simply was never loaded sends them to the wrong person.
    """
    return {"value": value, "as_at": as_at, "as_at_label": label,
            "problem": problem, "failed": failed}


def live_actuals(sales_code, staff_name="", staff_pf="", branch="",
                 brn_code="", wanted=None, as_at=None, role_code=""):
    """Every figure the warehouse can give for this RM.

    ``wanted`` is the set of actual_keys the person's own card reads. A reader
    whose keys are ALL outside it is skipped, because running it would be a
    warehouse query for a line that is not on the page.

    This is not a micro-optimisation. Every reader used to run for every card
    - a teller's card paid for the trade-finance register, a commercial RM's
    paid for the dormancy feed - and once two reads over the whole
    transaction history joined the list, the slowest cards ran past the
    worker's 120-second limit. A killed worker returns no response at all, so
    the page renders blank rather than reporting anything. Passing ``None``
    keeps the old behaviour of reading everything, which is what the
    diagnostic commands want.

    ``staff_pf`` is the PF number off the roster row. It is needed because
    HR's training return keys on the PF and not always on the sales code -
    the roster has Charles Muchiri as CMM4236 and the return has CM4236.

    ``branch`` is needed for the audit lines, which are the one measure on
    the card that belongs to a place rather than a person. ``brn_code`` is
    the same idea for dormancy, which the warehouse keys on the code rather
    than the name.

    Each entry is ``{"value", "as_at", "as_at_label", "problem"}``. ``as_at``
    is a real date, because the target is pro-rated to it.

    Every read is wrapped in its own savepoint. Postgres aborts the whole
    transaction on a failed statement, so without one a single missing
    warehouse column takes down every later read as well and the card goes
    blank.
    """
    from services import portfolio_service as svc

    # ``as_at`` is the month this card is FOR. Everything downstream hangs
    # off it - the year a target is read for, the closing the warehouse is
    # asked about, the date a target is pro-rated to - so a September card
    # reads September and not whatever has happened since.
    #
    # Defaulting to the last CLOSED month, not to today: a card built on the
    # 3rd would otherwise show two days of a month against a target
    # pro-rated to two days, which is noise rather than performance.
    #
    # 17 Dec 2026: the live card now reads TODAY, not the last closed month.
    # Everyone a workbook holds already did (build_card passes today), so a
    # roster-only card - MG3929 - showed income, IFRS, property and Weighted
    # TAT "as at 30 Nov" beside colleagues read to 17 Dec. Readers that date
    # a figure by their own data (the IFRS month, the activity feed's month,
    # HR's training return, Aruti's leave report) still say how far that data
    # reaches, and the target is pro-rated to the line's own date.
    today = as_at or datetime.date.today()
    year = today.year
    monthly = today
    # %-d is a glibc extension and raises on Windows, so the day is formatted
    # by hand - this module is imported by the test suite on both.
    monthly_label = f"as at {monthly.day} {monthly:%b %Y}"
    out = {}

    def attempt(key_or_fn, fn=None):
        from django.db import transaction

        keys = ([key_or_fn] if isinstance(key_or_fn, str) else list(key_or_fn))
        # Nothing on this card reads any of these, so there is nothing to go
        # and fetch. Absent from ``out`` is exactly what an unread key
        # already was for a card that did not carry it.
        if wanted is not None and not (set(keys) & wanted):
            return
        try:
            with transaction.atomic():
                result = fn()
        except Exception as exc:  # noqa: BLE001 - reported, not raised
            for key in keys:
                out[key] = _figure(None, problem=str(exc), failed=True)
            return
        if isinstance(key_or_fn, str):
            out[key_or_fn] = result
        else:
            out.update(result)

    # ── Deposit and asset GROWTH ──────────────────────────────────────────
    # The opening balance is kept as well as the growth: it is the BASE a rate
    # target is applied to ("Grow by 43% of the Dec book Balance"), so the one
    # read answers both halves of the line.
    bases = {}
    # Why a base could not be read, keyed like ``bases``. Created HERE, beside
    # ``bases``, because the readers below write to it the moment ``attempt``
    # calls them. It used to be created further down, at the loan-loss read,
    # so the active-customer and digital readers - which run first - raised
    # NameError on it whenever last year's count was missing. ``attempt``
    # swallowed that, which blanked THIS year's figure as well and left the
    # card saying only "that figure could not be read".
    base_problems = {}

    def growth(table, base_name):
        # A September card must not read yesterday's balance. rm_growth walks
        # a ladder of month-end columns with two "yesterday" rungs on top of
        # it; given a month, it starts at that month instead.
        g = svc.rm_growth(table, sales_code, as_at=as_at)
        if g["base"] is not None:
            bases[base_name] = g["base"]
        elif g["problem"]:
            base_problems[base_name] = g["problem"]
        return _figure(g["growth"], g["as_at"], g["as_at_label"], g["problem"])

    attempt("deposit_growth",
            lambda: growth("daily_balance_movement", "december_deposit_book"))
    attempt("asset_growth",
            lambda: growth("loan_daily_balance_movement",
                           "december_loan_book"))

    # ── Assets under management ───────────────────────────────────────────
    #
    # AUM is the DEPOSIT book plus the LOAN book, per RM. This line was listed
    # as one no system here holds, and the card told people to have
    # Administration type it in - on a figure that is two sums this platform
    # already makes for the deposit-growth and asset-growth lines on the same
    # card. The only thing missing was the addition.
    #
    # The POSITION, not the growth: "AUM (Dec previous year)" is a balance
    # grown from last December's closing AUM, so the actual is the book as it
    # stands and the base is the two December closings added together.
    def aum():
        deposits = svc.rm_growth("daily_balance_movement", sales_code,
                                 as_at=as_at)
        loans = svc.rm_growth("loan_daily_balance_movement", sales_code,
                              as_at=as_at)

        halves = [deposits, loans]
        # Both halves have to be readable. Reporting deposits alone as "AUM"
        # would understate the book by the whole loan portfolio and the number
        # would look plausible, which is the worst kind of wrong.
        broken = [h["problem"] for h in halves if h["problem"]]
        if broken:
            return _figure(None, problem=(
                f"AUM is the deposit book plus the loan book and one of them "
                f"could not be read: {broken[0]}"))
        if any(h["position"] is None for h in halves):
            return _figure(None, problem=(
                "AUM is the deposit book plus the loan book, and one of them "
                "has no balance for you - so the two cannot be added"))

        # The base, for the rate target: December's deposit close plus
        # December's loan close. Only when BOTH are there, for the same
        # reason.
        if all(h["base"] is not None for h in halves):
            bases["december_aum_book"] = float(
                deposits["base"] + loans["base"])

        total = float(deposits["position"] + loans["position"])
        # As at the OLDER of the two readings: the sum is only as complete as
        # the half that is furthest behind, and dating it to the newer one
        # would claim a currency it does not have.
        dates = [h["as_at"] for h in halves if h["as_at"]]
        at = min(dates) if dates else monthly
        return _figure(total, at, (
            f"deposit book + loan book, as at {at.day} {at:%b %Y}"))

    attempt("portfolio_aum", aum)

    # ── Active customers, and digital adoption ────────────────────────────
    # The prior-year count is kept as a BASE as well as the figure, because
    # the target is a rate on it - exactly as the deposit and asset books are
    # handled above, and for the same reason: one read answers both halves.
    def two_month(key, base_name, digital):
        def read():
            # ONE read covers both years: this year for the figure, last
            # year for the base a rate target is applied to.
            found = _two_month_active(sales_code, year, digital=digital,
                                      upto=as_at)
            if "error" in found:
                # The base needs the reason too. Without it the card printed
                # "...and that figure could not be read." and stopped, which
                # is the one wording that cannot be acted on - the feed's own
                # error was in ``problem`` and never reached the line.
                base_problems[base_name] = found["error"]
                return _figure(None, problem=found["error"])

            prior = found.get(year - 1)
            if prior and prior[0]:
                bases[base_name] = float(prior[0])
            else:
                # Say WHY, rather than leaving the card to report only that
                # the figure "could not be read". The lake's feed does not
                # currently reach back a year, and the person reading this
                # needs to know that the answer is a workbook load or an ETL
                # backfill - not a retry.
                from . import active_channels

                span = active_channels.coverage()
                if (span["rows"] and span["first_month"]
                        and span["first_month"].year >= year):
                    base_problems[base_name] = (
                        f"the activity feed starts at "
                        f"{span['first_month']:%b %Y} and so does not reach "
                        f"{year - 1}")
                elif span["rows"] and span["first_month"]:
                    # The feed DOES reach last year. It said "starts at Jan
                    # 2025 and so does not reach 2025" here - which reads as
                    # nonsense, because the true reason is that this book
                    # had no customer active in two consecutive months of
                    # last year in the feed.
                    base_problems[base_name] = (
                        f"{NO_ACTIVITY_LAST_YEAR} {year - 1} in the activity "
                        f"feed")
                else:
                    base_problems[base_name] = (
                        "the customer activity feed has not been loaded yet "
                        "- run load_active_channels")

            this_year = found.get(year)
            if this_year is None:
                return _figure(0, monthly, (
                    f"no two consecutive months of activity on this book in "
                    f"{year}"))
            count, at = this_year
            at = at or monthly
            label = (f"active in {at:%b} and the month before, as at "
                     f"{at.day} {at:%b %Y}")
            if digital:
                label = f"on a digital channel, {label}"
            return _figure(count, at, label)
        return read

    attempt("active_customers",
            two_month("active_customers", "last_year_active_customers",
                      digital=False))
    attempt("digital_adoption",
            two_month("digital_adoption", "last_year_digital_customers",
                      digital=True))

    # ── Dormancy reactivations, by BRANCH ─────────────────────────────────
    def dormancy():
        count, latest = _dormancy_ytd(brn_code, year)
        if count is None:
            blank = _figure(None, problem=(
                "the roster records no branch code against your sales code, "
                "and this is a branch measure"))
            return {"dormancy_reactivations": blank, "dormancy_rate": blank}

        label = (f"reactivations to {latest:%d %b %Y}" if latest
                 else f"reactivations in {year}")
        counted = _figure(float(count), latest, label)

        # The RATE, which is what the card actually scores: reactivations
        # over the accounts that were dormant to begin with.
        base, how = _dormant_base(branch, brn_code, year)
        if base is None:
            rate = _figure(None, problem=how)
        else:
            rate = _figure(count / base, latest, how)
        return {"dormancy_reactivations": counted, "dormancy_rate": rate}

    attempt(("dormancy_reactivations", "dormancy_rate"), dormancy)

    # ── Internal Audit, by BRANCH ─────────────────────────────────────────
    # The only measure here that is not personal. One row serves every person
    # in the branch, which is why a branch name spelt differently from the
    # roster takes the score away from all of them at once rather than from
    # one card - and why the match is exact or a UNIQUE prefix, never a loose
    # one. See apps.staff_management.audit_returns.
    def audit():
        from . import audit_returns

        # The return that had closed by the card's month, not whichever is
        # newest. Internal Audit report quarterly and load late, so a
        # September card was being given a Q4 return the moment one arrived.
        period = audit_returns.latest_period(as_at=as_at)
        # The branch's latest audit stands until it is audited again: the
        # newest closed return that names it, which need not be the newest.
        found = (audit_returns.latest_for_branch(branch, as_at=as_at)
                 if period else None)
        if found is None:
            if not period:
                why = ("Internal Audit's return has not been loaded yet. "
                       "Administration \u2192 Scorecards \u2192 Audit returns "
                       "is where that happens"
                       if audit_returns.latest_period() is None else
                       f"Internal Audit have loaded no return that had closed "
                       f"by {(as_at or datetime.date.today()):%b %Y}, so this "
                       f"card's period has none to read")
            elif not (branch or "").strip():
                why = ("the roster records no branch against your sales code, "
                       "and this is a branch measure")
            else:
                why = (f"the {period} audit return does not cover "
                       f"{branch}. It is keyed on the branch name, so this is "
                       f"either a branch Internal Audit did not report or a "
                       f"name spelt differently from the roster - the Audit "
                       f"returns screen names both")
            return {"audit_score": _figure(None, problem=why),
                    "audit_implementation": _figure(None, problem=why)}

        label = f"{found['branch']} audit, {found['period']}"
        if found["period"] != period:
            label += (f" - the latest audit of this branch; the {period} "
                      f"return does not include it, so this score stands")
        return {
            "audit_score": _figure(
                found["audit_score"], None, label,
                problem=None if found["audit_score"] is not None else
                f"{label} carries no score"),
            "audit_implementation": _figure(
                found["implementation"], None, label,
                problem=None if found["implementation"] is not None else
                f"{label} carries no implementation rate"),
        }

    attempt(["audit_score", "audit_implementation"], audit)

    # ── Training hours, from HR's monthly return ──────────────────────────
    # The as-at is the last month the return covers FOR THIS PERSON, not
    # today: six months of hours scored against a full year's target is a
    # miss that belongs to the return, not to the person.
    def training():
        from . import training as returns

        hours, as_at, problem = returns.ytd_hours(sales_code, staff_pf, year)
        if hours is None:
            return _figure(None, problem=problem)
        label = (f"training return to {as_at:%b %Y}" if as_at
                 else "the training return")
        return _figure(hours, as_at, label)

    attempt("training_hours", training)

    # ── Leave cleared, from Aruti's leave balance report ──────────────────
    def leave():
        from . import hr_reports

        upto = as_at or datetime.date.today()
        share, at, label, problem = hr_reports.leave_cleared(staff_pf, upto)
        if share is None:
            return _figure(None, problem=problem)
        return _figure(share, at, label)

    attempt("leave_cleared", leave)

    # ── Last year's provision, which is this year's Loan Loss TARGET ──────
    # Not history. Every card that carries the Loan Loss line states its
    # target as a reduction on the person's OWN prior-year provision -
    # Commercial and Commercial-Trade at 20%, Ultimate at two thirds - so
    # this read is what gives that line a target at all. The per-person DMC
    # table has no provision column, and the branch table's one is the
    # BRANCH's allowance, which is not a person's.
    def last_year_provision():
        value, problem = svc.rm_loan_loss(sales_code, year - 1)
        if value is None:
            base_problems["last_year_loan_loss"] = problem
        else:
            bases["last_year_loan_loss"] = value
        # Not a figure anybody is scored on - it is the base of a target - so
        # it is reported only through the target, never as an actual.
        return _figure(None, problem=problem or "")

    attempt("_last_year_loan_loss", last_year_provision)

    # ── Income ────────────────────────────────────────────────────────────
    def revenue():
        # Last year's income (the off-sheet base) is NOT read here: a full
        # year of revenue + FTP + IFRS movement on every card made cards time
        # out. build_card reads it only for somebody off the sheet
        # (last_year_income below).
        # The card's month, not the year to date as of today (see rm_income_ytd).
        parts = svc.rm_income_ytd(sales_code, monthly)
        gii = parts["interest_income"]
        # Interest expense is stored NEGATIVE, so "GII - IE" subtracted a
        # negative and ADDED the expense: 366.5m for an RM whose desk figure is
        # 96.7m (September 2026). Taken as a size, whatever its stored sign.
        ie = abs(parts["interest_expenses"])
        nfi = parts["nfi"]
        ftp = parts["ftp"]
        # Loan loss arrives NEGATED - a provision CHARGE is a negative number -
        # so adding it IS subtracting the loss: "(+/-)FTP - Loan Loss".
        loss = parts["loan_loss"]
        return {
            "direct_portfolio_contribution": _figure(
                gii - ie + nfi, monthly, monthly_label),
            "income_contribution": _figure(
                gii - ie + nfi + ftp + loss, monthly, monthly_label),
            # The card's Loan Loss line is the provision CHARGED, which is the
            # negation again, floored at nil: a net RELEASE is not a negative
            # provision, it is nil provisions, which is the line's own target.
            "loan_loss": _figure(max(0.0, -loss), monthly, monthly_label),
        }

    attempt(("direct_portfolio_contribution", "income_contribution",
             "loan_loss"), revenue)

    # ── Customers ─────────────────────────────────────────────────────────
    # weighted_sales_daily_report.py's count (see weighted_sales_new_customers):
    # funded new customers by the month they opened, January to the card's
    # month. accounts.opened_by, read before, gave 104 against the desk's 86
    # (September 2026 proof). Funded is today's balance, as in the report.
    def new_customers():
        from . import weighted_sales_new_customers as wnc

        found = wnc.new_customers_by_seller(today)
        if found is None:
            from .feed_cache import PREPARING

            return _figure(None, problem=PREPARING)
        count = found.get(sales_code.strip().replace(" ", "").upper(), 0)
        return _figure(count, today,
                       f"weighted sales report, funded new customers to "
                       f"{today:%b %Y}")

    attempt("new_customers", new_customers)

    def focus_accounts():
        from . import weighted_sales_new_customers as wnc

        found = wnc.focus_accounts_by_seller(today)
        if found is None:
            from .feed_cache import PREPARING

            return _figure(None, problem=PREPARING)
        count = found.get(sales_code.strip().replace(" ", "").upper(), 0)
        return _figure(count, today,
                       f"weighted sales report, funded focus accounts to "
                       f"{today:%b %Y}")

    attempt("focus_accounts", focus_accounts)

    # ── Disbursements ─────────────────────────────────────────────────────
    def drawdowns():
        # weighted_sales_daily_report.py's net_drawdown_table (see
        # weighted_sales_drawdowns): salesperson only, staff and SBP0001 out.
        # Matching loan_officer_id too read 173.6m against the desk's 101.7m.
        from . import weighted_sales_drawdowns as wsd

        found = wsd.net_drawdowns_by_seller(today)
        if found is None:
            from .feed_cache import PREPARING

            return _figure(None, problem=PREPARING)
        value = found.get(sales_code.strip().replace(" ", "").upper(), 0.0)
        return _figure(value, today,
                       f"weighted sales report, net drawdowns to {today:%b %Y}")

    attempt("drawdowns", drawdowns)

    # ── Mortgage sales, split at the commercial rate ──────────────────────
    def mortgage_split():
        commercial, non_commercial, at = _mortgage_split_ytd(
            sales_code, year, up_to=as_at)
        when = f", as at {at.day} {at:%b %Y}" if at else ""
        rate = f"{MARKET_RATE_FROM:g}%"
        return {
            "mortgage_commercial": _figure(
                commercial, at, f"mortgages drawn at {rate} or above{when}"),
            "mortgage_non_commercial": _figure(
                non_commercial, at, f"mortgages drawn below {rate}{when}"),
        }

    attempt(("mortgage_commercial", "mortgage_non_commercial"), mortgage_split)

    # ── Bancassurance ─────────────────────────────────────────────────────
    def premiums():
        total, life, non_life, other, unmapped, latest = _premiums_ytd(
            sales_code, year, up_to=as_at)
        # The as-at comes off the newest policy on the book rather than the
        # calendar: the premium load is monthly, and dating it to today would
        # slice the target past the figure.
        at = latest or monthly
        label = f"as at {at.day} {at:%b %Y}"
        if unmapped:
            label += (f" - {unmapped} polic{'y' if unmapped == 1 else 'ies'} "
                      f"with no product classification, counted in the total "
                      f"only")
        return {
            "banca_total": _figure(total, at, label),
            "banca_life": _figure(life, at, label),
            "banca_non_life": _figure(non_life, at, label),
            # The residual, and the label says so: on a card that also
            # carries a life line and a non-life line, this is the rest of
            # the book and not a second reading of either.
            "banca_other": _figure(
                other, at,
                f"{label} - the premiums the life and non-life lines "
                f"beside this one do not count"),
        }

    attempt(("banca_total", "banca_life", "banca_non_life", "banca_other"),
            premiums)

    # ── VIC premiums ──────────────────────────────────────────────────────
    # The desk's VIC lines are bancassurance_report.py's RMs_and_BBCs_VIC
    # tables: Britam and Britam Life only, paid premiums, the policies
    # de-duplicated and the Britam Holdings ones spread over the year - the
    # rules the branch cards' proven feed already follows. Every premium on
    # the book (banca_*) read 15,293,137.18 for Abed Lelgo's September
    # against the desk's 6,806,352.
    def vic():
        from django.core.cache import cache

        from . import bb_live_feeds

        upto = as_at or today
        key = f"banca_by_seller:{upto.isoformat()}"
        sellers = cache.get(key)
        if sellers is None:
            sellers = bb_live_feeds.banca_by_seller(
                upto.year, upto.month, 120_000, as_at=upto)
            cache.set(key, sellers, 3600)
        # Every code the person sells under, a former DSR code too (linked
        # by PF - loan_applications.seller_codes): Sarah Nzeli's non-life
        # policies are under DSR224, her card under SN3521.
        from .loan_applications import seller_codes

        row = {"vic_life": 0.0, "vic_non_life": 0.0, "non_vic": 0.0,
               "all": 0.0, "vic_life_n": 0, "vic_non_life_n": 0}
        codes = seller_codes(sales_code)
        # A former code's policies count only from the month this role's
        # targets count from: before it they were the former role's sales,
        # against the former role's targets. Michael Gitonga (MG3929, PB ARM
        # from Sep 2026) was credited DSR353's January-August premiums
        # against a September-December target (31 Dec 2026).
        before = {}
        first = roster_started(roster_row(sales_code)) if len(codes) > 1 else None
        if first is not None and first.year == upto.year and first < upto:
            prior_end = first - datetime.timedelta(days=1)
            pkey = f"banca_by_seller:{prior_end.isoformat()}"
            before = cache.get(pkey)
            if before is None:
                before = bb_live_feeds.banca_by_seller(
                    prior_end.year, prior_end.month, 120_000, as_at=prior_end)
                cache.set(pkey, before, 3600)
        for c in codes:
            earlier = (before.get(c) or {}) if c != codes[0] else {}
            for k, v in (sellers.get(c) or {}).items():
                row[k] = row.get(k, 0) + v - (earlier.get(k) or 0)
        count_label = (f"VIC (Britam) policies with paid premiums, as at "
                       f"{upto.day} {upto:%b %Y}")
        label = f"VIC (Britam) paid premiums, as at {upto.day} {upto:%b %Y}"
        return {
            "vic_life": _figure(row["vic_life"], upto, label),
            "vic_non_life": _figure(row["vic_non_life"], upto, label),
            "vic_total": _figure(row["vic_life"] + row["vic_non_life"], upto,
                                 label),
            "banca_paid_all": _figure(
                row["all"], upto,
                f"paid premiums, all products, as at {upto.day} {upto:%b %Y}"),
            "banca_non_vic": _figure(
                row.get("non_vic", 0.0), upto,
                f"paid premiums, non-VIC products, as at {upto.day} {upto:%b %Y}"),
            "vic_life_count": _figure(row.get("vic_life_n", 0), upto, count_label),
            "vic_non_life_count": _figure(row.get("vic_non_life_n", 0), upto,
                                          count_label),
            "vic_count": _figure(row.get("vic_life_n", 0)
                                 + row.get("vic_non_life_n", 0), upto, count_label),
        }

    attempt(("vic_life", "vic_non_life", "vic_total", "banca_paid_all",
             "banca_non_vic", "vic_life_count", "vic_non_life_count",
             "vic_count"), vic)

    # ── Trade finance ─────────────────────────────────────────────────────
    def trade():
        commission, volume = _trade_ytd(sales_code, year)
        return {"trade_income": _figure(commission, monthly, monthly_label),
                "trade_volume": _figure(volume, monthly, monthly_label)}

    attempt(("trade_income", "trade_volume"), trade)

    # ── HFDI property, which is the Group Synergies perspective ───────────
    def property_sales():
        """Group Synergies property, from BOTH returns.

        The HFDI sales return names the advisor who SOLD a unit; affordable
        housing names whoever ASSISTED the buyer. A branch RM earns the
        synergy credit the second way, which is why reading only the first
        told most of them they were not on the return.

        A person has to be findable on at least one of the two before a nil is
        reported as a nil: missing from both reads exactly like assisting
        nobody, and those must not look the same on a scorecard.
        """
        # The sales code and the PF go in too: afh_seller_mapping holds the
        # spellings these feeds carry against one or the other, which is how
        # a feed with no code column is still keyed on the code.
        hfdi_units, hfdi_value, on_return, latest, near = _property_sales_ytd(
            staff_name, year, sales_code=sales_code, staff_pf=staff_pf)
        # A branch manager's card counts the branch, as the AFH report's
        # branch table does; everyone else counts their own.
        afh_branch = branch if role_code == "bbm" else ""
        afh_units, afh_value, mapped = _afh_property_ytd(
            sales_code, staff_name, year, staff_pf=staff_pf,
            branch=afh_branch)
        # Sales no feed carries (auction, facilitated), entered on Figures to
        # load - the person's own, or the branch's on a branch manager's card.
        ent_units, ent_value, ent_latest, _ = entered_property_sales(
            sales_code, year, up_to=as_at, branch=afh_branch)

        if not on_return and not mapped and not ent_units:
            # Absent from all three. That used to be reported as "no figure",
            # on the ground that a name spelt differently reads the same as
            # somebody who sold nothing. It is time to be less cautious,
            # because the two can now be told apart:
            #
            #   * names are matched on their WORDS, in any order, so the
            #     middle-name and surname-first spellings that caused this
            #     no longer miss;
            #   * the feeds can be asked whether they hold anything at all.
            #
            # A feed carrying thousands of units that does not mention this
            # person means they sold none. Reporting that as "no figure"
            # leaves the line unscored for ever and quietly drags the card -
            # a nil they can challenge is better than a blank they cannot.
            #
            # The honest exception is a feed that is EMPTY. Then absence
            # proves nothing, and the old answer is still the right one.
            populated = any(
                _table_rows(table) for table in
                list(PROPERTY_UNIT_TABLES) + ["affordable_housing_applications"]
            )
            if not populated:
                why = ("no property feed holds any data at all, so this "
                       "cannot be told apart from sales nobody has loaded")
                return {"property_units": _figure(None, problem=why),
                        "property_value": _figure(None, problem=why)}

            if near:
                # The feeds DO hold names like this one. That is a spelling to
                # reconcile, not a nil to accept, and scoring it nought would
                # bury the one fact that fixes it. Reported as no figure, the
                # way an unreadable feed is, with the candidates named.
                why = (f"the property feeds spell somebody very like "
                       f"{staff_name or sales_code} - "
                       f"{', '.join(near[:4])}"
                       f"{' and more' if len(near) > 4 else ''} - but not "
                       f"closely enough to be sure it is the same person. "
                       f"These feeds are keyed on the NAME, so until the "
                       f"spellings agree this cannot be told apart from "
                       f"selling nothing")
                return {"property_units": _figure(None, problem=why),
                        "property_value": _figure(None, problem=why)}

            label = (f"nil - no property feed holds any name like "
                     f"{staff_name or sales_code}")
            return {"property_units": _figure(0.0, monthly, label),
                    "property_value": _figure(0.0, monthly, label)}

        units = (hfdi_units or 0) + afh_units + ent_units
        value = (hfdi_value or 0) + afh_value + ent_value
        at = latest or ent_latest or monthly
        where = " and ".join(
            part for part in (
                "HFDI sales" if on_return else "",
                (f"affordable housing ({branch} branch)" if afh_branch
                 else "affordable housing") if mapped else "",
                (f"{ent_units} sale{'s' if ent_units != 1 else ''} entered by "
                 f"Administration (not on the CRM or Boma Yangu)") if ent_units else "")
            if part)
        label = f"{where}, as at {at.day} {at:%b %Y}"
        return {"property_units": _figure(units, at, label),
                "property_value": _figure(value, at, label)}

    attempt(("property_units", "property_value"), property_sales)

    # ── New customers, and the two turnover-qualified counts ──────────────
    def new_accounts():
        count, latest = _new_accounts_ytd(sales_code, year)
        at = latest or monthly
        out_ = {"new_accounts": _figure(count, at, f"as at {at.day} {at:%b %Y}")}

        # The qualified new-customer lines - turnover of 10M / 50M and
        # "> 2 Active Products" - on the weighted sales report's own new
        # customers (new to bank, funded, not closed, credited to the seller
        # on the customer's first account), for every card that has them.
        # Read straight off the table they counted unfunded and closed
        # accounts and existing customers: three empty accounts were "three
        # active products" (Faith Muthinja FM4424, 31 Dec 2026).
        from . import weighted_sales_new_customers as wnc

        found = wnc.qualified_new_customers_by_seller(today)
        keys = (("new_customers_10m", "10m"), ("new_customers_50m", "50m"),
                ("new_customers_multi_product", "multi"))
        if found is None:
            from .feed_cache import PREPARING

            for key, _ in keys:
                out_[key] = _figure(None, problem=PREPARING)
            return out_
        mine = found.get(sales_code.strip().replace(" ", "").upper()) or {}
        label = f"weighted sales report's new customers to {today:%b %Y}"
        for key, part in keys:
            out_[key] = _figure(int(mine.get(part) or 0), today, label)
        return out_

    attempt(("new_accounts", "new_customers_10m", "new_customers_50m",
             "new_customers_multi_product"), new_accounts)

    # ── Loan turnaround, from iApply ──────────────────────────────────────
    # A back-office holder is never the seller; see :func:`bo_scope`.
    scope = bo_scope(role_code, brn_code)

    def turnaround():
        days, within, applications, latest = _tat_ytd(sales_code, year)
        whose = ""
        if not applications:
            # The summarised dump has no row for this seller - every Mortgage
            # ARM on the coverage run. The raw trail the iApply report itself
            # reads usually does. Share-within-SLA is not on the trail, so
            # only the days are filled from it.
            from . import loan_applications as la

            try:
                trail = la.seller_applications(sales_code, year, up_to=as_at)
            except la.LoanTrailUnavailable:
                trail = None
            if trail and trail["applications"] and trail["tat_days"] is not None:
                at = trail["latest"] or monthly
                label = (f"{trail['applications']} application"
                         f"{'' if trail['applications'] == 1 else 's'} on the "
                         f"iApply trail, as at {at.day} {at:%b %Y}")
                return {"tat_days": _figure(trail["tat_days"], at, label),
                        "tat_within_sla": _figure(None, problem=(
                            "only the days are on the iApply trail for this "
                            "sales code, not the share inside the standard"))}
        if not applications and scope is not None:
            branch_code, bank_wide, whose = scope
            days, within, applications, latest = _tat_ytd(
                sales_code, year, branch_code=branch_code,
                bank_wide=bank_wide)
        if not applications:
            why = ("no loan applications with a recorded bank turnaround for "
                   + (f"{whose} applications" if whose else "this sales code")
                   + " this year")
            return {"tat_days": _figure(None, problem=why),
                    "tat_within_sla": _figure(None, problem=why)}
        at = latest or monthly
        label = (f"{applications} {whose + ' ' if whose else ''}application"
                 f"{'' if applications == 1 else 's'}, as at "
                 f"{at.day} {at:%b %Y}")
        return {"tat_days": _figure(days, at, label),
                "tat_within_sla": _figure(within, at, label)}

    attempt(("tat_days", "tat_within_sla"), turnaround)

    # ── Weighted TAT: the desk's dashboard, by sales code ─────────────────
    def weighted():
        from . import weighted_tat

        if not as_at:
            # The live card: the ETL rewrites the running month every
            # morning, so read it rather than stopping at the closed month
            # (asked 17 Dec 2026 - "they should read live").
            running = datetime.date.today()
            found = weighted_tat.from_etl(running, code=sales_code)
            if found is not None:
                return _figure(found, running, (
                    f"Weighted TAT Dashboard, {running:%B %Y} to date "
                    f"({running.day} {running:%b %Y})"))
        # Nothing for the running month yet (the 1st, before the ETL): the
        # month just closed.
        month = monthly if as_at else last_closed_month_end(monthly)
        found = weighted_tat.score(month, code=sales_code)
        if found is None:
            return _figure(None, problem=(
                f"no Weighted TAT for this sales code for {month:%B %Y}: the "
                f"dashboard ETL has not run for it and no dashboard was loaded"))
        return _figure(found, month, f"Weighted TAT Dashboard, {month:%B %Y}")

    attempt("weighted_tat", weighted)

    # ── TAT (Loan), the iApply TAT report's seller view for the card's month ──
    def seller_tat():
        from . import loan_tat_seller

        from .loan_applications import seller_codes

        codes = seller_codes(sales_code)
        found = loan_tat_seller.tat_for_codes(codes, monthly.year, monthly.month)
        if found is None:
            from .feed_cache import PREPARING

            return {"tat_seller_month": _figure(None, problem=PREPARING)}
        if not found[1]:
            return {"tat_seller_month": _figure(None, problem=(
                f"no loan actions under this sales code in {monthly:%B %Y} on "
                f"the iApply loan TAT report"))}
        former = [c for c in found[1] if c != codes[0]]
        return {"tat_seller_month": _figure(
            found[0], monthly,
            f"iApply loan TAT report, seller view, {monthly:%B %Y}"
            + (f" (includes former code {', '.join(former)})" if former else ""))}

    attempt(("tat_seller_month",), seller_tat)

    # ── Application errors: what iApply sent back ─────────────────────────
    def application_errors():
        from . import loan_applications as la

        try:
            trail = la.seller_applications(sales_code, year, up_to=as_at)
        except la.LoanTrailUnavailable as exc:
            return _figure(None, problem=str(exc))
        if not trail["applications"]:
            return _figure(None, problem=(
                f"no loan applications on the iApply trail under this sales "
                f"code in {year}"))
        at = trail["latest"] or monthly
        return _figure(trail["error_rate"], at, (
            f"{trail['returned']} of {trail['applications']} application"
            f"{'' if trail['applications'] == 1 else 's'} returned, as at "
            f"{at.day} {at:%b %Y}"))

    attempt("loan_application_errors", application_errors)

    # ── Weighted Sales, off the dashboard the report already scores ───────
    def weighted_sales():
        from . import weighted_sales as ws

        score, at, label, problem = ws.seller_score(sales_code, upto=as_at)
        return _figure(score, at, label, problem)

    attempt("weighted_sales_score", weighted_sales)

    # ── Account-opening turnaround, by segment ────────────────────────────
    # A different feed from the loan turnaround above, and a different
    # measure: iapply_accounts_tat is the ACCOUNT application trail.
    def account_opening():
        from . import account_opening as ao

        out_ = {}
        try:
            # One pass over the trail for all four segments: the table is
            # 611k rows and nothing indexes SellerCode, so a query per
            # segment meant four scans for every card built.
            found = ao.turnarounds(sales_code, year)
            whose = ""
            if scope is not None and not any(
                    seen for _d, seen, _l in found.values()):
                branch_code, bank_wide, whose = scope
                found = ao.turnarounds(sales_code, year,
                                       branch_code=branch_code,
                                       bank_wide=bank_wide)
            for segment, (days, applications, latest) in found.items():
                key = f"ao_tat_{segment}"
                if not applications:
                    out_[key] = _figure(None, problem=(
                        f"no account-opening applications "
                        + (f"in {whose} book" if whose
                           else "under this sales code")
                        + f" in {year} for that segment"))
                    continue
                at = latest or monthly
                out_[key] = _figure(
                    days, at,
                    f"{applications} {whose + ' ' if whose else ''}account"
                    f"{'' if applications == 1 else 's'} opened, average "
                    f"turnaround to {at.day} {at:%b %Y}")
        except ao.AccountOpeningUnavailable as exc:
            return {f"ao_tat_{seg}": _figure(None, problem=str(exc))
                    for seg in ("pb", "bb", "ub", "sme")}
        return out_

    attempt(("ao_tat_pb", "ao_tat_bb", "ao_tat_ub", "ao_tat_sme"),
            account_opening)

    # ── Portfolio at risk, and the provisions charge ──────────────────────
    # Both off the IFRS movement book, which is where the business keeps
    # them. One read, two figures, so a card never shows a PAR from one
    # month beside a charge from another.
    def ifrs():
        ratio, charge, gross, month = _ifrs_position(sales_code, monthly)
        if ratio is None:
            why = month if isinstance(month, str) else "the book is empty"
            blank = _figure(None, problem=why)
            return {"par": blank, "loan_loss_charge": blank}

        label = (f"{'/'.join(AT_RISK_GRADES).lower()} over a book of "
                 f"{gross:,.0f}, as at {month:%b %Y}")
        return {
            "par": _figure(ratio, month, label),
            "loan_loss_charge": _figure(
                charge, month, f"provisions charged to {month:%b %Y}"),
        }

    attempt(("par", "loan_loss_charge"), ifrs)

    # ── Customer experience, from what CX maintain ────────────────────────
    # Contactability and CSAT for one RM, for the newest period CX have loaded
    # THAT HAD CLOSED BY THIS CARD'S MONTH. Quarterly, so the as-at is the
    # quarter's own end rather than the last closed month - the target is not
    # pro-rated for these lines anyway (they are in FULL_YEAR_TARGETS: 60% is
    # 60% in March and in December).
    def cx():
        from . import cx_metrics

        # The survey that had closed by the card's month. This read the newest
        # period CX had loaded, whatever month the card was for, so a June
        # card carried Q3 figures. It also assigned to a local called
        # ``as_at`` further down, which made the enclosing ``as_at`` - the
        # card's own month - unreachable from in here; that local is now
        # ``at``.
        period = cx_metrics.latest_period(as_at=as_at)
        row = cx_metrics.for_rm(sales_code, period) if period else None
        if row is None and period:
            # Not surveyed: the branch's figure, as asked 17 Dec 2026.
            avg = cx_metrics.branch_average(period, brn_code=brn_code,
                                            branch=branch)
            if avg is not None:
                at = cx_period_end(period)
                where = (branch or "your branch").title()
                out_ = {}
                for key, field, n in (("cx_contactability", "contactability", "contact_n"),
                                      ("cx_csat", "csat", "csat_n")):
                    label = (f"{where} average, CX survey {period} ({avg[n]} RM"
                             f"{'' if avg[n] == 1 else 's'} surveyed there; "
                             f"CX did not survey you)")
                    out_[key] = _figure(
                        avg[field], at, label,
                        problem=None if avg[field] is not None else
                        f"CX survey {period} has no {field} figure for anyone "
                        f"at {where}")
                return out_
        if row is None:
            if not period:
                why = ("the CX team have not loaded a survey period yet. "
                       "Administration → Scorecards → Customer "
                       "experience is where that happens."
                       if cx_metrics.latest_period() is None else
                       f"CX have loaded no survey period that had closed by "
                       f"{(as_at or datetime.date.today()):%b %Y}, so this "
                       f"card's period has none to read.")
            else:
                why = (f"the CX survey for {period} does not include you, and "
                       f"nobody CX surveyed is on your branch to take its "
                       f"average from. CX key their return on the RM's NAME, "
                       f"so this is either an RM they did not survey or a "
                       f"name spelt differently from the roster - the "
                       f"Customer experience screen names both.")
            return {"cx_contactability": _figure(None, problem=why),
                    "cx_csat": _figure(None, problem=why)}

        label = f"CX survey, {row['period']}"
        if row["full_marks"]:
            # Not a figure. CX have marked this RM one the measure does not
            # apply to, and the card honours that as a rule rather than
            # inventing a percentage for it.
            marked = _figure(None, cx_period_end(row["period"]),
                             f"{label} — {row['note'] or 'full marks'}")
            marked["full_marks"] = True
            return {"cx_contactability": dict(marked), "cx_csat": dict(marked)}

        at = cx_period_end(row["period"])
        return {
            "cx_contactability": _figure(
                row["contactability"], at, label,
                problem=None if row["contactability"] is not None else
                f"{label} has no contactability figure for you"),
            "cx_csat": _figure(
                row["csat"], at, label,
                problem=None if row["csat"] is not None else
                f"{label} has no CSAT figure for you"),
        }

    attempt(["cx_contactability", "cx_csat"], cx)

    # Not a figure anybody is scored on - the bases a rate target multiplies,
    # and why any of them could not be read.
    out.pop("_last_year_loan_loss", None)
    out["_bases"] = bases
    out["_base_problems"] = base_problems

    # ── PAR, Deposit Growth, Errors: the definition the proof chose ───────
    # No report computes these per RM; the sales proof tries every candidate
    # against the desk and stores the one that reproduces it (rm_definitions).
    # Where one is stored it replaces the reader above for that line.
    from . import rm_definitions

    picked = rm_definitions.chosen()
    for sheet, (_compute, key) in rm_definitions.CANDIDATES.items():
        if sheet not in picked:
            continue

        def chosen_line(sheet=sheet):
            from .feed_cache import PREPARING

            found = rm_definitions.value(sheet, sales_code, monthly)
            if found == "preparing":
                return _figure(None, problem=PREPARING)
            if found is None:
                return _figure(None, problem=(
                    f"no figure for this sales code under the definition the "
                    f"proof chose ({picked[sheet]})"))
            return _figure(found, monthly, f"{picked[sheet]}, {monthly_label}")

        attempt(key, chosen_line)

    return out


def period_at_or_before(periods, as_at=None):
    """The newest of ``periods`` that had CLOSED by ``as_at``.

    ``periods`` are strings in the two shapes this estate stores - ``2026-Q3``
    and ``2026-09`` - and :func:`cx_period_end` already turns either into the
    date it ended on.

    Without ``as_at`` the newest period wins, which is what a live card wants.

    With one, a period that ended AFTER the card's month is not eligible. The
    CX survey and Internal Audit's return both used to answer with whatever
    was newest whatever month was asked for, so a June card was scored on the
    Q3 survey - figures from after the period it claims to report. September
    happened to be right only because Q3 ends on 30 September.

    None when nothing had closed by then: a card for a month before the first
    survey has no survey, and saying so is better than lending it a later one.
    """
    eligible = []
    for period in periods:
        if not period:
            continue
        ends = cx_period_end(period)
        if ends is None:
            # Unparseable, so it cannot be placed in time. Allowed through
            # only on a live card, where "newest" is the whole rule.
            if as_at is None:
                eligible.append((period, None))
            continue
        if as_at is None or ends <= as_at:
            eligible.append((period, ends))
    if not eligible:
        return None
    # Newest by string, which sorts correctly for both shapes - the reason
    # the period is stored that way. See cx_metrics.latest_period.
    return max(eligible, key=lambda pair: pair[0])[0]


def cx_period_end(period):
    """The last day of a CX period - ``2026-Q2`` or ``2026-06``.

    The as-at date a survey figure carries. It is the period's end, not the
    day it was loaded: a Q2 score is a Q2 score whenever CX get round to
    typing it in.
    """
    text = str(period or "")
    try:
        year = int(text[:4])
    except ValueError:
        return None
    rest = text[5:]
    if rest.upper().startswith("Q"):
        month = int(rest[1]) * 3
    else:
        try:
            month = int(rest)
        except ValueError:
            return None
    if not 1 <= month <= 12:
        return None
    last = calendar.monthrange(year, month)[1]
    return datetime.date(year, month, last)


# ─────────────────────────────────────────────────────────────────────────────
# Targets
# ─────────────────────────────────────────────────────────────────────────────

STAFF_TABLE = "branch_employee_dmc_data"
BRANCH_TABLE = "branch_final_employee_dmc_data"


def _table_columns(table):
    """Every column the TABLE actually has, asked of the database.

    Not taken from the Django model. Both DMC tables are ETL-fed and the file
    can carry a column this repo has not declared yet; reading the model's
    field list would then report "no target set" for a target that is sitting
    right there in the row. It also runs the other way: a production table can
    be MISSING something the model declares — these tables have no ``id``
    sequence on some hosts — and naming a column that is not there fails the
    whole statement, which would blank the card rather than one line.

    pg_attribute via to_regclass, the same call everything else in this
    codebase uses for a warehouse table.
    """
    from django.db import connection

    with connection.cursor() as cur:
        cur.execute(
            "SELECT attname FROM pg_attribute "
            "WHERE attrelid = to_regclass(%s) AND attnum > 0 "
            "AND NOT attisdropped", [table])
        return {r[0].lower() for r in cur.fetchall()}



def roster_target_row(sales_code):
    """This person's target row → ``(values, table, columns)``.

    ``values`` maps every ``target_*`` column on that table to its value for
    this sales code; ``columns`` is what the table carries, so a target that is
    absent can be told apart from one that is NULL.

    **The per-person table leads.** There are two DMC tables and they are a
    different grain:

    * ``branch_employee_dmc_data`` — ~786 rows, ONE PER SALES PERSON, upserted
      on (pf number, sales code, role). This is an individual's plan.
    * ``branch_final_employee_dmc_data`` — 22 rows, ONE PER BRANCH, upserted on
      ``staff_branch`` alone and held by that branch's BBM.

    The branch table is read only when the per-person table has no row for this
    sales code at all — which is the BBM case, where their personal row IS the
    branch row. It is never used to fill a gap in somebody's individual plan:
    handing an RM their branch's revenue target would read as a few percent and
    paint a fully performing RM red.

    **Not even for a column the per-person table does not carry.** This was
    tried and reverted. ``target_pbt_revenue``, ``target_asset_growth_value``,
    ``target_loan_provisions`` and ``target_active_new_customers`` exist only
    on the branch table, and reading them across for anybody whose sales code
    appears there looked like it was rescuing 33 stranded lines. It was not:
    the branch row carries the BRANCH's figures - 900m of revenue where the
    RM's own disbursement plan is 270m - so every RM in that branch would have
    been scored against their whole branch. An absent column is not a gap to
    fill from a different grain; it means this platform does not hold that
    person's target, and the card says so. See
    ``test_a_branch_only_target_is_not_lent_to_an_rm``.

    Where those targets DO come from is the scorecard workbook, per person,
    and they are not a shared rate either: the three signed Q3 cards grow
    revenue by 8.33 %, 18.33 % and 20 % respectively.
    """
    from django.db import connection

    code = sales_code.strip()
    for table in (STAFF_TABLE, BRANCH_TABLE):
        present = _table_columns(table)
        columns = {c for c in present if c.startswith("target_")}
        if not columns:
            continue
        ordered = sorted(columns)
        # Newest row last-in wins, but only where there is an id to order by:
        # these tables have no id sequence on some hosts, and naming a column
        # that is not there fails the statement and blanks the whole card.
        order = " ORDER BY id DESC" if "id" in present else ""
        sql = (f"SELECT {', '.join(ordered)} FROM {table} "
               f"WHERE UPPER(TRIM(sales_code)) = UPPER(TRIM(%s))"
               f"{order} LIMIT 1")
        with connection.cursor() as cur:
            cur.execute(sql, [code])
            row = cur.fetchone()
        if row is not None:
            return dict(zip(ordered, row)), table, columns
    return {}, "", set()


def _same_role(a, b):
    """Two roster titles for the same card - a respelling ("MORTGAGE BUSINESS
    ARM" -> "MORTGAGE ARM", CO4115) is not a change of role."""
    if " ".join(str(a or "").upper().split()) == " ".join(str(b or "").upper().split()):
        return True
    card = card_role_for(a)
    return card is not None and card == card_role_for(b)


def targets_set_for_former_role(sales_code):
    """``(former role, the change's date)`` when this person's own Sales Staff
    row still carries the targets planned for a role they have since left;
    otherwise None.

    A role change or promotion rewrites the row's role (``record_role_change``,
    ``set_sales_staff_row``, the roster screen) and leaves its ``target_*``
    figures as they were. Those figures are the plan for the FORMER role:
    Michael Gitonga's row (DSR353 -> MG3929, PB DSR -> PB ARM from September
    2026) kept the PB DSR plan, so his PB ARM card was scored against a DSR's
    drawdowns and deposits and read 120% on eight lines (31 Dec 2026). Read
    off the row's own history: the last version under another role, and no
    target changed since then. A target loaded after the change is the new
    role's plan, and the row is used as it stands.
    """
    from .models import BranchEmployeeDmcData

    row = (BranchEmployeeDmcData.objects
           .filter(sales_code__iexact=(sales_code or "").strip())
           .order_by("-id").first())
    if row is None:
        return None
    fields = [f.name for f in BranchEmployeeDmcData._meta.fields
              if f.name.startswith("target_")]
    versions = list(row.history.order_by("history_date", "history_id"))
    if not versions:
        return None
    # A figure written outside the app (an ETL statement) leaves no history:
    # if the row now differs from its last recorded version, it was re-planned.
    last = versions[-1]
    if any(getattr(last, f) != getattr(row, f) for f in fields):
        return None
    before = None
    for i in range(len(versions) - 1, -1, -1):
        if not _same_role(versions[i].staff_role, row.staff_role):
            before = i
            break
    if before is None:
        return None
    changed = versions[before + 1]
    if any(getattr(v, f) != getattr(versions[before], f)
           for v in versions[before + 1:] for f in fields):
        return None
    return str(versions[before].staff_role or "").strip(), changed.history_date


def role_roster_targets(role, fields, exclude_code=""):
    """{field: (value, holders with it, holders with a figure)}: the target the
    branch DMC roster sets for a ROLE, where its holders share one figure.

    What every other holder of the role is given, read off the same per-person
    table their own cards read. Only a figure a majority of the role's active
    holders carry is the role's; where the desk set the line person by person
    there is no role figure and the field is left out.
    """
    from django.db import connection

    present = _table_columns(STAFF_TABLE)
    out = {}
    for field in fields:
        if field not in present:
            continue
        with connection.cursor() as cur:
            cur.execute(
                f"SELECT {field}, COUNT(*) FROM {STAFF_TABLE} "
                f"WHERE UPPER(REGEXP_REPLACE(TRIM(staff_role), '\\s+', ' ', 'g')) = %s "
                f"AND COALESCE(active, 1) = 1 AND {field} IS NOT NULL "
                f"AND UPPER(TRIM(sales_code)) <> UPPER(TRIM(%s)) "
                f"GROUP BY {field} ORDER BY COUNT(*) DESC",
                [" ".join(str(role or "").upper().split()), exclude_code or ""])
            rows = cur.fetchall()
        holders = sum(n for _, n in rows)
        if rows and rows[0][1] * 2 > holders:
            out[field] = (rows[0][0], rows[0][1], holders)
    return out


def roster_row(sales_code):
    """The row that names this person's role, branch and team leader.

    The per-person table first, for the same reason targets are read from it
    first; the branch table behind it so a BBM still gets a card.
    """
    from .models import BranchEmployeeDmcData, BranchFinalEmployeeDmcData

    for model in (BranchEmployeeDmcData, BranchFinalEmployeeDmcData):
        row = (model.objects.filter(sales_code__iexact=sales_code.strip())
               .order_by("-id").first())
        if row is not None:
            return row
    return None


#: KPIs whose target is NOT pro-rated: a threshold is a threshold all year.
#: NPS of 60% does not become 45% because it is September, and PAR's 2.5%
#: ceiling does not loosen. Pro-rating these is the one thing that would make
#: a threshold line meaningless.
FULL_YEAR_TARGETS = {
    "par", "nps", "portfolio_nps", "portfolo_nps",
    "portfolio_coverage_engagement", "audit", "errors",
    "tat_loan", "weigted_tat",
    "weigted_tat_sla_service_standards_query_response_time",
    "weighted_sales", "weighted_sales_dashboard", "leave_management",
    # The heads' thresholds: a rate or a rating that holds all year.
    "head_nps", "head_productivity", "head_dsr_productivity",
    "head_scheme_rm_productivity", "head_branch_audit", "head_npl",
    "head_sla", "head_interest_expense", "head_strategic_initiatives",
}

#: The back-office thresholds, read off those cards rather than decided from a
#: KPI's name: a line whose PER-MONTH figure and YTD figure are the same number
#: - or whose target is written as a limit, "< 2 Days" - is a ceiling or a
#: standard that holds all year, not something that accrues. Migration 0031
#: carries the same list and explains how it was arrived at.
FULL_YEAR_TARGETS |= {
    "bo_account_opening_bb",
    "bo_account_opening_pb",
    "bo_account_opening_sme",
    "bo_account_opening_ub",
    "bo_active_customers",
    "bo_branch_audit_branch_audit",
    "bo_branch_audit_cash_management",
    "bo_branch_audit_compliance",
    "bo_branch_audit_resolution",
    "bo_branch_loan_tat",
    "bo_branch_rtgs",
    "bo_cash_management",
    "bo_customer_feedback_nil_client_complaints",
    "bo_customer_journey_document_and_approve_the_customer_ser",
    "bo_diaspora_audit",
    "bo_digital_activation",
    "bo_npl_reduce_p_l_provisions_from_diaspora",
    "bo_nps",
    "bo_operation_lossess",
    "bo_rbo_account_errors",
    "bo_rbo_monthly_summ",
    "bo_re_activation",
    "bo_sales_productivity",
    "bo_tds_track_ub_term_deposit_renewals",
    "bo_tools_achieve_tat_of_1_day_for_mobile_banking_onboardi",
    "bo_trx_errors",
    "bo_trx_productivity",
    "bo_weighted_tat",
}

def _no_target_reason(from_the_sheet, off_the_sheet=False):
    """What to tell somebody whose line has no target - by WHERE it lives.

    Two different screens fix two different problems, and naming the wrong
    one wastes the reader's time. A line whose target comes off the Summary
    Allocation sheet is not fixed on Figures-to-load, however many times
    somebody types into it.

    ``off_the_sheet``: the sheet is loaded and this person is not on it at all
    (Valary Simiyu, VS3759, PB ARM Rehani - on the DMC roster, absent from the
    Q3 workbook's List and Summary Allocation). Reloading the sheet changes
    nothing; the desk has to add them.
    """
    if from_the_sheet and off_the_sheet:
        return ("No target is set for this line: you are not on the desk's "
                "Summary Allocation sheet, which is where this line's target "
                "is set. The scorecard desk adds you there; the line is "
                "scored once that sheet is loaded again.")
    if from_the_sheet:
        return ("No target is set for this line yet. It comes from the "
                "workbook's Summary Allocation sheet - Administration loads "
                "it under Scorecards \u2192 Allocation sheet. If the sheet "
                "has been loaded already it needs loading again, because "
                "this line's target is worked out when the file is read.")
    return ("No target is set for this line yet. Administration sets it "
            "under Scorecards \u2192 Figures to load.")


#: Feeds that are NOT warehouse reads, and so are not overridden by a figure
#: somebody loaded.
#:
#: A loaded figure beats the warehouse, because a warehouse read can be
#: wrong and there was otherwise no way to correct it. These four are a
#: different thing entirely: each is another team's own return, maintained on
#: their own screen - CX keep the survey, HR the training hours, Internal
#: Audit the audit score. They are already somebody's considered figure, and
#: a second hand-typed one must not quietly replace them.
#:
#: The rule this preserves is in
#: ``tests_scorecard_manual.test_cx_beats_a_figure_somebody_typed_in``: a
#: typed figure is used where CX have none, which keeps a card completable in
#: a quarter CX have not loaded, and CX's own figure wins once it is there.
OWNER_MAINTAINED_KEYS = {
    "cx_csat",            # Customer experience screen
    "cx_contactability",  # Customer experience screen
    "training_hours",     # Training returns screen
    "audit_score",        # Audit returns screen
}

#: Lines whose YTD target is a slice of the GROWTH, not of the year-end level.
#:
#: The warehouse gives these lines a MOVEMENT as the actual - Abed Lelgo's
#: asset growth is -3,192,001.99 and Faith Muthinja's is -39,217,958.87, each
#: a change over the year, not a balance. Scoring a movement against a balance
#: is arithmetically meaningless: Abed's -3.2m was being put against
#: 1,736,021,628.99 and Faith's -39m against 465,452,137.67, and both can only
#: ever come out at 0%. The target has to be a movement too.
#:
#: The workbook agrees, to the cent. On the Commercial sheet (Juspher
#: Muriithi, Q3_Aug_26, so eight months of twelve elapsed):
#:
#:     Asset Growth   growth 160,510,204.00 x 8/12 = 107,006,802.67
#:     Grow Deposits  growth 417,600,000.00 x 8/12 = 278,400,000.00
#:
#: and those are exactly the YTD targets it prints. Prorating the LEVEL would
#: have given 1,168,467,340.30 and 342,361,375.98.
#:
#: Deliberately NOT here: Direct Portfolio Contribution, the income lines and
#: Loan Loss. Their actual is a cumulative flow, not a movement, and the same
#: sheet prorates them off the LEVEL - Juspher's DPC is 277,856,513.63 x 8/12
#: = 185,237,675.75, which is what it prints. Putting them in this set would
#: break the lines that currently work.
#:
#: The sheets are not perfectly consistent with each other: Commercial_trade
#: prorates its "Deposits(Portfolio)" off the level while Commercial prorates
#: "Grow Deposits" off the growth. The rule followed here is the one that
#: holds regardless - match the target to what the ACTUAL actually measures.
GROWTH_PRORATED = {
    "asset_growth",
    "deposit_growth",
    "deposit_growth_liab_growth_ntb_liab",
    "deposits_portfolio",
    "deposits_portfolio_ntb",
    "grow_deposits",
}

#: The only lines a NEGATIVE target makes sense on. Loan loss and provisions
#: are held positive on the sheets and printed negative, so a target below
#: nought is correct for them and nothing else.
#:
#: Faith Muthinja's card showed an Income Contribution target of
#: -39,917,032.92. A target to earn less than nothing cannot be met or missed,
#: and it came from adding a growth to a base that was itself negative. Her
#: signed card sets 4,168,000.50. A negative here is a broken input, not a
#: target, and the card says so rather than scoring against it.
MAY_BE_NEGATIVE = {
    "loan_loss",
    "reduce_p_l_provisions_nil_provisions_loan_loss",
    "reduce_p_l_provisions_nill_provisions_loan_loss",
    "reduce_p_l_provisions_nill_provisions_loan_los",
}

#: What a ``target_base`` names, in terms of what the warehouse can give.
#: Each is one of this person's OWN figures - the point of a rate target is
#: that the number is theirs, not the role's.
TARGET_BASES = {
    "december_loan_book": "asset_growth",
    "december_deposit_book": "deposit_growth",
    # Assets under management: the deposit book PLUS the loan book, which is
    # what the line is called after - "AUM (Dec previous year)".
    "december_aum_book": "portfolio_aum",
}


#: Rate bases the Summary Allocation sheet holds per person, and how they are
#: measured on the allocated portfolio for somebody it does not carry:
#: base name -> (allocated_book_bases key, how the card words it).
ALLOCATED_BOOK_BASES = {
    "last_year_active_customers": (
        "customers", "the {v:,.0f} customers allocated to you (the sheet's Count)"),
    "december_loan_book": (
        "december_loan_book", "your allocated customers' December loan book of {v:,.0f}"),
}


#: The Summary Allocation sheet's target rules, for somebody it does not carry
#: (Valary Simiyu, VS3759, PB ARM Rehani: on the DMC roster, absent from the
#: Q3 workbook). Measured on the Q3 2026 sheet, 10 Nov 2026:
#:   income   "2024 (Income+(FTP-LoanLoss))" -> 2025 target: x1.2 for all 72
#:            positive bases, x0.8 for all 16 negative - i.e. base + 20% of |base|,
#:            the same for every role;
#:   loan loss 2025 -> 2026: x0.8 for all 68 positive (a charge), x1.2 for all
#:            20 negative - base - 20% of |base|.
#: actual key -> (base name, sign of the 20% step, how the card says it).
OFF_SHEET_RULES = {
    "income_contribution": ("last_year_income", 1,
                            "last year's income contribution of {b:,.0f} grown "
                            "20%, the Summary Allocation sheet's rule for every "
                            "role (you are not on the sheet)"),
    "loan_loss_charge": ("last_year_loan_loss", -1,
                         "last year's provisions of {b:,.0f} reduced 20%, the "
                         "Summary Allocation sheet's rule (you are not on the "
                         "sheet)"),
}


def off_sheet_target(rule, base):
    """(target, how) from an OFF_SHEET_RULES entry and the person's base."""
    _name, sign, how = rule
    return base + sign * 0.2 * abs(base), how.format(b=base)


# last_year_income's answer when the book was read and had nothing in the year.
NO_INCOME_LAST_YEAR = "no revenue, FTP or provisions on your book in"
# The activity feed reaches last year and this book had nobody active in it:
# a base READ and found zero, like the income one (not a feed that is missing).
NO_ACTIVITY_LAST_YEAR = "no customer on your book was active in two consecutive months of"
#: Bases read and found zero: the bank's rule sets no target on such a line,
#: and the card is scored on the rest of its weight (Jackson Nyawa, JN3696).
ZERO_BASE_ANSWERS = (NO_INCOME_LAST_YEAR, NO_ACTIVITY_LAST_YEAR)


def last_year_income(sales_code, year):
    """(value, problem): the person's Income Contribution for ``year`` - the
    base of the off-sheet income target. ``year`` is closed, so the answer is
    kept for a day; only somebody off the Summary Allocation sheet asks."""
    from django.core.cache import cache

    from services import portfolio_service as svc

    key = f"last_year_income:{sales_code.strip().upper()}:{year}"
    kept = cache.get(key)
    if kept is not None:
        return tuple(kept)
    from django.db import transaction

    try:
        # Its own savepoint: this runs outside live_actuals' guarded reads, and
        # a failed read must not leave the whole request's transaction aborted.
        with transaction.atomic():
            prior = svc.rm_income_ytd(sales_code, datetime.date(year, 12, 31))
    except Exception as exc:  # noqa: BLE001 - reported on the line, not kept
        return None, f"{type(exc).__name__}: {exc}"
    if any(prior.values()):
        found = (prior["interest_income"] - abs(prior["interest_expenses"])
                 + prior["nfi"] + prior["ftp"] + prior["loan_loss"], "")
    else:
        found = (None, f"{NO_INCOME_LAST_YEAR} {year}")
    cache.set(key, list(found), 86400)
    return found


def role_target(mapping, bases):
    """The role's target for one line → (value, how it was arrived at).

    Third rung of the ladder, and the narrowest. It is only ever reached when
    the person has no figure of their own, and it means one of two things:

    * an absolute that is genuinely the same for everybody on the card - PAR
      2.5%, NPS 60%, 48 training hours, 2 property units;
    * a RATE on one of the person's own figures, where the card states the
      target that way: "Grow by 43% of the Dec book Balance". The rate is the
      role's, the base is theirs, so the target still comes out per person.

    Migration 0029 cleared every other role target, because 0027 had filled
    them from the eight calibration cards and for the financial lines that
    meant one named RM's own closing balance. Read as a role target, every SME
    RM in the bank would have been scored against Charles Muchiri's book.
    """
    target = mapping.kpi_target
    if target is None:
        return None, ""
    basis = getattr(mapping, "target_basis", "") or ""
    if not basis:
        return float(target), "the target on your role's card"

    if basis == "rate_on_base":
        base_name = getattr(mapping, "target_base", "") or ""
        base = bases.get(base_name)
        if base is None:
            return None, ""
        if base_name in GROW_THE_BASE:
            # "2 month active (increase by 20%)": last year's count GROWN by
            # the rate - the rule the allocation sheet applies to everybody on
            # it (migration 0057; Charles Muchiri 60 -> 72, Alice Kamau 42 ->
            # 50.4 on their signed cards). The rate alone was the target here:
            # Valary Simiyu, 1 active customer in 2025, was set 0.2.
            return float(base) * (1 + float(target)), (
                f"your {base_name.replace('_', ' ')} of {base:,.0f} plus "
                f"{float(target) * 100:.0f}%, as your card states it")
        return float(target) * base, (
            f"{float(target) * 100:.0f}% of your {base_name.replace('_', ' ')} "
            f"of {base:,.0f}, as your card states it")
    return None, ""


#: Bases a rate GROWS (the target is the base plus the rate), rather than
#: bases a rate is taken OF (Asset Growth: 43% of the December book is the
#: growth asked for). Active Customers and Digital Adoption, whose measure of
#: success says "increase by 20%" / "increase portfolio by 50%".
GROW_THE_BASE = {"last_year_active_customers", "last_year_digital_customers"}


@dataclass(frozen=True)
class Person:
    """Who somebody is, and which card they hold."""

    sales_code: str = ""
    name: str = ""
    role_code: str = ""
    branch: str = ""
    team_leader: str = ""
    #: Which roster answered. On the card, so a figure can be traced to the
    #: list it came off.
    roster: str = ""
    #: The DMC row, when there is one. Back-office staff have none, and their
    #: targets come off the role's card instead.
    dmc_row: object = None
    #: When this person STARTED in the role this year, or None for somebody
    #: who has held it all year. ``scorecard_ingest.apply_roster`` works it
    #: out from the List sheet's ``prorate_new`` column and says what it is
    #: for: "prorate_new becomes the role's start date, because that is what
    #: the engine prorates from". The engine then never read it. See
    #: :func:`prorate_to`.
    started: object = None


#: The ``List`` sheet's job titles for back-office staff, as
#: ``staff_employee_data.job_title`` spells them. Only used when the role
#: history has nothing - the roster is the authority, this is the fallback for
#: somebody who joined since it was loaded.
BO_TITLE_ALIASES = {
    "branch operations manager": "bo_bom",
    "bom": "bo_bom",
    "customer service officer": "bo_cso",
    "cso": "bo_cso",
    "customer service officer - ultimate banking": "bo_cso_ub",
    "customer service officer ultimate banking": "bo_cso_ub",
    "customer service manager - diaspora banking": "bo_csm_diaspora",
    "customer service manager diaspora banking": "bo_csm_diaspora",
    "teller": "bo_teller",
    "cash teller": "bo_cash_teller",
    "cash centre teller": "bo_cash_centre_teller",
    "cash center teller": "bo_cash_centre_teller",
    "cash_centre teller": "bo_cash_centre_teller",
    "cash_center teller": "bo_cash_centre_teller",
    "retail back office officer": "bo_rbo",
    "rbo": "bo_rbo",
    "team leader: account opening (retail back office)": "bo_tl_rbo",
    "team leader - retail back office": "bo_tl_rbo",
    # As the back-office workbook's List sheet writes them. The cards themselves
    # are the same ones the long titles above lead to.
    "cso_ub": "bo_cso_ub",
    "csm_db": "bo_csm_diaspora",
    "cash_center": "bo_cash_centre_teller",
    "cash_centre": "bo_cash_centre_teller",
    "tl_rbo": "bo_tl_rbo",
}


def bo_role_for(job_title):
    """The back-office card for an HR job title, or None. None rather than a
    guess, for the same reason :func:`role_code_for` returns None."""
    folded = fold(job_title)
    if folded in BO_TITLE_ALIASES:
        return BO_TITLE_ALIASES[folded]
    for alias in sorted(BO_TITLE_ALIASES, key=len, reverse=True):
        if folded.startswith(alias + " ") or folded == alias:
            return BO_TITLE_ALIASES[alias]
    # "Senior Teller", "Relief Teller", "Teller II": a teller by any other
    # title is still a teller, and the cash centre's is its own card. Only
    # the WORD teller - nothing here matches a fragment of another title.
    words = folded.replace("/", " ").split()
    if "teller" in words or "tellers" in words:
        if "cash" in words and ({"centre", "center"} & set(words)):
            return "bo_cash_centre_teller"
        return "bo_teller"
    return None


def card_role_for(title):
    """The card for ANY role title - sales first, then back office → code or
    None.

    The DMC roster's ``staff_role`` was read through :func:`role_code_for`
    alone, which knows only the sales roles. Every teller on that roster who
    was not among the 41 the back-office workbook seeded - JWR3503 among
    them - was told "There is no scorecard for your role on the branch DMC
    roster" while the teller card sat configured. Use this wherever a role
    title is turned into a card.
    """
    return role_code_for(title) or bo_role_for(title) or _configured_role(title)


def _configured_role(title):
    """A card set up after this code was written: its name on ``sc_roles`` is its
    title. This is what lets a new team get a card with no release. Exact match
    only, and only asked when the titles above found nothing."""
    from .scorecard_automation.models import ScRole

    text = " ".join(str(title or "").split())
    if not text:
        return None
    return (ScRole.objects.filter(role_name__iexact=text)
            .values_list("role_code", flat=True).first())


def started_in_role(sales_code, year=None):
    """When this person started their current role THIS YEAR, or None.

    ``None`` means they have held it since 1 January, which is the ordinary
    case and the one that changes nothing.

    24 of the 91 people on the desk's roster are not full-year - joiners and
    role changers - and the List sheet records it in ``prorate_new``.
    ``apply_roster`` turns that into a start date on ``employee_role_history``
    for exactly this purpose.
    """
    import datetime

    from .models import EmployeeRoleHistory

    year = year or datetime.date.today().year
    start = (EmployeeRoleHistory.objects
             .filter(sales_code__iexact=(sales_code or "").strip(),
                     start_date__year=year)
             .order_by("-start_date")
             .values_list("start_date", flat=True).first())
    if start is None or start <= datetime.date(year, 1, 1):
        return None
    return start


def is_branch_manager_title(title):
    """A branch manager's title (BBM, Branch Business Manager, Branch
    Manager)? Their targets are never prorated (15 Dec 2026)."""
    folded = fold(title)
    return (folded == "bbm" or folded.startswith("bbm ")
            or folded.startswith("branch business manager")
            or folded.startswith("branch manager"))


def roster_started(row):
    """The first month the target counts, from the DMC roster row's
    start_date → a date, or None for a full year or a branch manager.

    The roster's start_date is already the desk's month-after rule for a
    joiner (employed 1 or 14 Sep 2026 -> start 1 Oct 2026), so a start on the
    1st counts from that month and a later day from the next month."""
    if row is None or is_branch_manager_title(getattr(row, "staff_role", "")):
        return None
    from .workbook_cards import counted_from

    first = counted_from(getattr(row, "start_date", None))
    if first is None or first <= datetime.date(first.year, 1, 1):
        return None
    return first


def allocated_customers(sales_code):
    """How many customers are allocated to this sales code → int.

    One COUNT, so a card can say ONCE that somebody has no book instead of
    reporting it twelve times in twelve different wordings.

    Anthony Kiarie's card is why. AKN3152 is on the branch DMC roster, and
    nothing is allocated to him in retail_allocated_portfolio - he is on the
    workbook's legacy Sheet1 and not on the current List of 91, and he holds
    no customers in Portfolio_Data either. So his card reported, separately:

        "no balances in daily_balance_movement for 2026"
        "your last year active customers could not be read"
        "your last year digital customers could not be read"
        "your december loan book could not be read"
        "no loan applications with a recorded bank turnaround"
        ... and the property, drawdown and banca lines at nought

    Twelve symptoms of one fact, each true, none of them the diagnosis. A
    reader has to hold all twelve in their head to arrive at "this person has
    no book", and most will instead conclude the tool is broken.
    """
    from django.db import connection, transaction

    code = (sales_code or "").strip()
    if not code:
        return 0
    try:
        with transaction.atomic(), connection.cursor() as cur:
            cur.execute("""
                SELECT COUNT(DISTINCT cust_id)
                FROM retail_allocated_portfolio
                WHERE TRIM(sales_code::text) = TRIM(%s)
                  AND cust_id IS NOT NULL
            """, [code])
            return int(cur.fetchone()[0] or 0)
    except Exception:  # noqa: BLE001 - a diagnosis that cannot be made must
        # not cost the card. -1 says "not known", which the caller reports as
        # nothing at all rather than as "no customers".
        return -1


def resolve_person(sales_code):
    """Who this sales code belongs to and which card they hold, or None.

    Three rosters, most specific first, because one roster does not cover
    everybody:

    1. **the DMC roster** - sales staff, with their targets on the row. This
       answers for every RM, ARM and BBC and is tried first because it brings
       the targets with it.
    2. **``employee_role_history``** - who holds which card, which is where the
       back-office roster lives. A teller is not on the DMC roster at all: that
       table is the sales roster, keyed on sales code and carrying sales
       targets, and a teller has neither. Seeded from the workbook's own
       ``List`` sheet by migration 0032, and correctable through the API that
       was already there.
    3. **``staff_employee_data``** by job title - the fallback for somebody who
       joined since the roster was loaded. It carries both a sales code and a
       job title, which is the only bridge in this estate between a person and
       a non-sales role.

    Returns ``None`` when no roster knows the code, which the card reports as
    its own reason rather than as an empty page.
    """
    code = (sales_code or "").strip()
    if not code:
        return None

    # 0. the Scheme scorecard workbook. Its List sheet is the authority for
    # who holds a Scheme card - it is what the desk's own macro walks - and a
    # stored card says so. Asked first, because a Scheme RM may also sit on a
    # sales roster under a title that would put them on the wrong card.
    from django.db import transaction

    from . import scheme_cards

    try:
        # In its own savepoint: before migration 0061 runs the table is not
        # there, and that must not take every other card down with it.
        with transaction.atomic():
            scheme = scheme_cards.stored_for(code)
    except Exception:  # noqa: BLE001
        scheme = None
    if scheme is not None:
        return Person(
            sales_code=code, name=scheme.staff_name,
            role_code=scheme_cards.ROLE_CODES.get(scheme.sheet, scheme.sheet),
            branch="Head Office",
            roster="the Scheme scorecard workbook")

    # 0a. the Banca DSR scorecard workbook, for the same reason: its List is
    # who holds a Banca DSR card.
    from . import banca_cards

    try:
        with transaction.atomic():      # before migration 0068: no table yet
            banca = banca_cards.stored_for(code)
    except Exception:  # noqa: BLE001
        banca = None
    if banca is not None:
        return Person(
            sales_code=code, name=banca.staff_name,
            role_code=banca_cards.ROLE_CODE, branch="Insurance",
            roster="the Banca DSR scorecard workbook")

    # 0b. the back-office scorecards workbook, for the same reason: its List
    # is what the desk's macro walks, and it names a teller's branch as the
    # desk does (Bob Waigwa is Kitengela there and Komarock on the DMC
    # roster - and Kitengela's productivity target is the one he signed).
    from . import workbook_cards as bo_workbook

    try:
        with transaction.atomic():
            bo = bo_workbook.stored_for(code)
    except Exception:  # noqa: BLE001 - before migration 0063
        bo = None
    if bo is not None:
        return Person(
            sales_code=code, name=bo.staff_name,
            role_code=bo_workbook.ROLE_CODES.get(bo.sheet, bo.sheet),
            branch=bo.branch,
            roster="the back-office scorecards workbook")

    # 0c. the branch business workbook's List - the branch managers.
    try:
        with transaction.atomic():
            bm = bo_workbook.stored_for(code,
                                        book=bo_workbook.BRANCH_BUSINESS)
    except Exception:  # noqa: BLE001 - before migration 0064
        bm = None
    if bm is not None:
        return Person(
            sales_code=code, name=bm.staff_name, role_code="bbm",
            branch=bm.branch,
            roster="the branch business scorecards workbook")

    # 0d. the retail back office workbook's List - credit analysts, product
    # managers, sector RMs and trade.
    try:
        with transaction.atomic():
            rbo = bo_workbook.stored_for(code, book=bo_workbook.RETAIL_BO)
    except Exception:  # noqa: BLE001
        rbo = None
    if rbo is not None:
        return Person(
            sales_code=code, name=rbo.staff_name,
            role_code=bo_workbook.rbo_role_code(rbo.sheet),
            branch=rbo.branch, roster=bo_workbook.RBO_ROSTER)

    # 0e. the institutional banking workbook's List - IB RMs and the head.
    try:
        with transaction.atomic():
            ib = bo_workbook.stored_for(code, book=bo_workbook.IB)
    except Exception:  # noqa: BLE001
        ib = None
    if ib is not None:
        return Person(
            sales_code=code, name=ib.staff_name,
            role_code=bo_workbook.IB_ROLE_CODES.get(ib.sheet, ib.sheet),
            branch=ib.branch, roster=bo_workbook.IB_ROSTER)

    # 0f. the HFDI master scorecard's staff_list - keyed by staff_id (PF).
    try:
        with transaction.atomic():
            hfdi = bo_workbook.stored_for(code, book=bo_workbook.HFDI)
    except Exception:  # noqa: BLE001
        hfdi = None
    if hfdi is not None:
        return Person(
            sales_code=code, name=hfdi.staff_name,
            role_code=bo_workbook.HFDI_ROLE_CODES.get(hfdi.sheet, hfdi.sheet),
            branch=hfdi.branch, roster=bo_workbook.HFDI_ROSTER)

    # 1. the sales roster
    row = roster_row(code)
    if row is not None:
        role = card_role_for(row.staff_role)
        if role is not None:
            # The DMC roster has no start date on it. The role history
            # does, so it is asked even when the DMC row answered for the
            # role - a joiner is a joiner whichever list names them.
            return Person(
                sales_code=code, name=row.staff_name or "", role_code=role,
                branch=row.staff_branch or row.staff_unit or "",
                team_leader=team_leader_of(row),
                roster="the branch DMC roster", dmc_row=row,
                # The role history (seeded from the desk's List) first; else
                # the roster's own start_date, so a move, promotion or new
                # role prorates without anybody typing it (15 Dec 2026).
                started=(None if role == "bbm" else
                         started_in_role(code) or roster_started(row)))

    # 2. the role history - the roster the workbook's own List sheet fills
    #
    # This used to be filtered to ``role_code__startswith="bo_"``, which threw
    # away the larger half of this table. ``scorecard_ingest.apply_roster``
    # writes EVERY person on the workbook's List sheet here - 91 of them, with
    # role codes like ``sme_rm`` and ``pb_bbc``, not just ``bo_*`` - and its
    # own comment says why: "the engine walks StaffEmployeeData and reads each
    # person's role from EmployeeRoleHistory, so both have to carry these 91
    # people or nobody gets scored."
    #
    # The ``bo_`` filter meant a salesperson on the List roster but NOT on the
    # branch DMC tables - a head-office RM, a commercial RM, anybody at H/O -
    # fell through all three branches and was told their code "is on none of
    # the three rosters" while sitting on one of them. The DMC roster is still
    # tried first above, so this changes nothing for anybody it already
    # answered; it only stops discarding the people it never did.
    from .models import EmployeeRoleHistory, StaffEmployeeData

    held = (EmployeeRoleHistory.objects
            .filter(sales_code__iexact=code)
            .exclude(role_code="")
            .order_by("-start_date").first())
    staff = StaffEmployeeData.objects.filter(sales_code__iexact=code).first()
    if held is not None:
        # The seeded rows keep name, branch, zone and line manager in notes,
        # because employee_role_history has nowhere else for them. Live data
        # from staff_employee_data wins where it exists.
        parts = [piece.strip() for piece in (held.notes or "").split("|")]
        parts += [""] * (4 - len(parts))
        return Person(
            sales_code=code,
            name=(getattr(staff, "staff_name", "") or parts[0] or ""),
            role_code=held.role_code,
            branch=(getattr(staff, "staff_unit", "") or parts[1] or ""),
            team_leader=parts[3] or "",
            # Named for what it is, since this table now answers for sales
            # roles as well: "the back-office roster" on a commercial RM's
            # card would send them to the wrong person to get it corrected.
            roster=("the back-office roster"
                    if held.role_code.startswith("bo_")
                    else "the scorecard roster"),
            started=(held.start_date
                     if held.start_date
                     and held.start_date > datetime.date(
                         held.start_date.year, 1, 1)
                     else None))

    # 3. the HR record, by job title - SALES titles as well as back-office
    #
    # This asked ``bo_role_for`` only, so the HR roster could answer for a
    # teller and never for an RM. That is why a salesperson who is not on the
    # branch DMC tables had to be loaded from the workbook's List sheet before
    # the platform would admit they existed - and loading a spreadsheet to see
    # a person is the thing this is meant to replace.
    #
    # ``role_code_for`` is the SAME mapping the DMC roster's ``staff_role``
    # goes through, so nothing new is invented here: a job title reading
    # "snr RM" resolves to ultimate_rm on the HR record exactly as it does on
    # a DMC row. The back-office mapping is still tried FIRST, so every
    # person this already answered for is answered identically.
    if staff is not None:
        role = card_role_for(staff.job_title)
        if role is not None:
            return Person(
                sales_code=code, name=staff.staff_name or "", role_code=role,
                branch=staff.staff_unit or staff.department or "",
                roster="your HR record")

    # Known to the DMC roster but holding a role no card covers - reported
    # separately from "nobody has heard of this code", because they are
    # different problems with different owners.
    if row is not None:
        return Person(sales_code=code, name=row.staff_name or "",
                      role_code="", branch=row.staff_branch or "",
                      roster="the branch DMC roster", dmc_row=row)
    if staff is not None:
        return Person(sales_code=code, name=staff.staff_name or "",
                      role_code="", branch=staff.staff_unit or "",
                      roster="your HR record")
    return None


#: The identifiers this estate actually holds for a person, and the order they
#: are trusted in. Each is an EXACT match on something that identifies one
#: human; nothing here matches on a fragment, and the one route that could be
#: ambiguous - a person's name - has to resolve to exactly one row or it is not
#: used at all. See :func:`resolve_sales_code_for_user`.
_SELF_LOOKUPS = (
    "your profile",
    "the back-office roster",
    "your work e-mail on the HR roster",
    "your sign-in name against the HR roster's e-mail",
    "your sign-in name as a sales code",
    "your sign-in name as a PF number",
    "your name on the HR roster",
)


def _words(text):
    return set(re.findall(r"[a-z0-9]+", str(text or "").lower()))


def _account_words(user):
    """Every word that names this account's holder."""
    return (_words(getattr(user, "username", ""))
            | _words(getattr(user, "first_name", ""))
            | _words(getattr(user, "last_name", "")))


def name_fits_account(user, name):
    """Could a card's name belong to this account?

    One shared word is enough, because names vary across the bank's records: HR
    has Stacy Mwenda where the address says stacy.kendi. It cannot prove who
    somebody is. It only catches the case that matters: silas.abudho's profile
    carrying LJB1656, Lilian Biwott's code, which opened her card for him.

    Only a firstname.lastname login can be judged. A login like "fj" or a PF
    number says nothing about its owner's name, so it is not held against them:
    locking somebody out of their own card would be the opposite mistake.

    The Strategy team is exempt. They put other people's sales codes on their
    own profiles on purpose, to check the data as that person sees it.
    """
    from apps.analytics.exclusions import EXCLUDED_GROUP

    if user.groups.filter(name=EXCLUDED_GROUP).exists():
        return True
    return _name_is_on_account(user, name)


def _name_is_on_account(user, name):
    """The check itself, with nobody exempt. See :func:`name_fits_account`."""
    # "BM Nyeri" on a workbook is a post, not a person, so it says nothing about
    # whose account this is. Clement Gitau holds that card.
    if str(name or "").strip().upper().startswith("BM "):
        return True
    words = _words(name)
    login = re.findall(r"[a-z]+", str(getattr(user, "username", "") or "").lower())
    if not words or len(login) < 2:
        return True
    return bool(words & _account_words(user))


def is_someone_elses_card(user, sales_code):
    """Is this code on the account for checking, rather than the account's own?

    The Strategy team may open such a card to verify the data, but a signature or a
    mail from them would say the holder did it, so signing and sending ask this.
    """
    person = resolve_person(sales_code) if sales_code else None
    return person is not None and not _name_is_on_account(user, person.name)


def _workbook_code_for(user, profile=None):
    """The code of the one workbook person this account's name is → code or "".

    The workbooks name the card holders, and many have an account named
    firstname.lastname whose profile is blank or holds their PF number in place
    of a sales code. Every word of that name must be in the workbook's name. If
    that leaves more than one code, the one whose digits are the profile's PF
    number wins, and otherwise none does: guessing here shows somebody another
    person's card.
    """
    from django.db import transaction

    from .models import BoScorecard, SchemeScorecard

    wanted = _words(getattr(user, "username", ""))
    if len(wanted) < 2:
        wanted = (_words(getattr(user, "first_name", ""))
                  | _words(getattr(user, "last_name", "")))
    if len(wanted) < 2:
        return ""
    try:
        with transaction.atomic():
            rows = set(BoScorecard.objects.values_list("sales_code", "staff_name")
                       .distinct())
            rows |= set(SchemeScorecard.objects
                        .values_list("sales_code", "staff_name").distinct())
    except Exception:  # noqa: BLE001 - before the migrations that make them
        return ""
    codes = {code.strip().upper() for code, name in rows
             if wanted <= _words(name)}
    if len(codes) > 1:
        held = str(getattr(profile, "sales_code", "") or "").strip()
        codes = {c for c in codes
                 if held.isdigit() and re.sub(r"\D", "", c) == held}
    return codes.pop() if len(codes) == 1 else ""


def resolve_sales_code_for_user(user, profile=None):
    """Which card belongs to the person signed in - ``(sales_code, how)``.

    ``("", "")`` when nothing identifies them.

    **``Profile.sales_code`` was the only route, and it is the one identifier
    nobody fills in for a person who does not carry a sales book.** Migration
    0032 seeded 101 back-office people onto cards - 25 BOMs, 41 tellers, 25
    CSOs, the RBO team leaders - and every one of them opened their scorecard
    to "your profile has no sales code", on a card that exists, is configured,
    and has their name on it. The card was never the problem; being recognised
    was.

    So the profile is tried first, because an explicitly set sales code is a
    deliberate statement about who somebody is, and then the identifiers that
    are actually populated for everybody else. Order matters: the earlier an
    identifier appears, the more specific it is to one person.

    **Every candidate is checked against the rosters before it is accepted.**
    This used to return the profile's code the moment it found one, and a
    profile code is typed in by hand from whatever roster was open at the
    time. A retired code - and the desk's workbook is full of them, the same
    person appearing as AL3116 in the old ranked sheet and AKL3116 on the
    current List sheet - dead-ended the whole thing: the person was told their
    code is on no roster while their work e-mail would have found them on the
    HR roster two lines further down. A candidate nothing holds a card for is
    no longer allowed to stop the search; it is only used as the answer if
    nothing better turns up, so the screen can still name which code it tried.

    Nothing here guesses. Every lookup is an exact match, and any lookup that
    finds more than one person is discarded rather than resolved arbitrarily -
    showing somebody else's scorecard is far worse than showing none.
    """
    from .models import EmployeeRoleHistory, StaffEmployeeData

    def one(queryset):
        """The single row, or None if there is none or more than one."""
        rows = list(queryset[:2])
        return rows[0] if len(rows) == 1 else None

    #: ``(code, how)`` in order of trust. Collected rather than returned from,
    #: because the most trusted identifier is not always the one that holds a
    #: card - see the docstring.
    candidates = []

    def offer(code, how):
        code = (code or "").strip()
        if code and not any(code.upper() == c.upper() for c, _h in candidates):
            candidates.append((code, how))

    def rejected(code):
        """A code whose card names somebody else - see name_fits_account."""
        person = resolve_person(code)
        return person is not None and not name_fits_account(user, person.name)

    profile_code = str(getattr(profile, "sales_code", "") or "").strip()
    if profile_code and not rejected(profile_code):
        offer(profile_code, _SELF_LOOKUPS[0])
    if not candidates or resolve_person(candidates[0][0]) is None:
        offer(_workbook_code_for(user, profile), "your name on a scorecard workbook")

    username = (getattr(user, "username", "") or "").strip()
    email = (getattr(user, "email", "") or "").strip()

    # The roster table is keyed on a code shaped like EKN1329, which is what a
    # branch operations person has instead of a sales code. If the sign-in
    # name IS that code, there is nothing further to look up.
    if username:
        held = one(EmployeeRoleHistory.objects.filter(sales_code__iexact=username))
        if held is not None:
            offer(held.sales_code, _SELF_LOOKUPS[1])

    # The HR roster is the bridge for everybody else: it carries the e-mail,
    # the PF number, the name and the sales code on one row.
    attempts = []
    if email:
        attempts.append((StaffEmployeeData.objects.filter(staff_email__iexact=email),
                         _SELF_LOOKUPS[2]))
    if username:
        # AD names are firstname.lastname and the address is the same thing at
        # the bank's domain, so this catches a person whose User row was
        # created without an e-mail on it.
        attempts.append(
            (StaffEmployeeData.objects.filter(
                staff_email__istartswith=f"{username}@"), _SELF_LOOKUPS[3]))
        attempts.append(
            (StaffEmployeeData.objects.filter(sales_code__iexact=username),
             _SELF_LOOKUPS[4]))
        if username.isdigit():
            attempts.append(
                (StaffEmployeeData.objects.filter(staff_pf_number=int(username)),
                 _SELF_LOOKUPS[5]))

    full_name = " ".join(part for part in (
        (getattr(user, "first_name", "") or "").strip(),
        (getattr(user, "last_name", "") or "").strip()) if part).strip()
    if full_name:
        # Last, and only when it names exactly one serving employee. Two people
        # share a name often enough that this cannot be allowed to pick one.
        attempts.append(
            (StaffEmployeeData.objects.filter(
                staff_name__iexact=full_name, is_active=True), _SELF_LOOKUPS[6]))

    # The sales roster - Administration's Sales Staff page. It carries the PF
    # number, the address and the sales code on one row, and was never asked,
    # so somebody on that page could still be told nothing identifies them.
    from django.db import transaction

    from .models import BranchEmployeeDmcData, BranchFinalEmployeeDmcData

    roster = []
    # The Sales Staff page, then the Branch Managers page.
    for model in (BranchEmployeeDmcData, BranchFinalEmployeeDmcData):
        if email:
            roster.append(model.objects.filter(staff_email__iexact=email))
        if username:
            roster.append(model.objects.filter(staff_email__istartswith=f"{username}@"))
        if profile_code.isdigit():
            roster.append(model.objects.filter(staff_pf_number=int(profile_code)))
        if username.isdigit():
            roster.append(model.objects.filter(staff_pf_number=int(username)))
    try:
        with transaction.atomic():
            for queryset in roster:
                # By code, not by row. The old uploader left the same person on
                # several rows, one of them often with a blank code, and counting
                # rows gave up on somebody the roster plainly identifies.
                codes = {str(code).strip().upper() for code in
                         queryset.values_list("sales_code", flat=True)[:20]
                         if str(code or "").strip()}
                if len(codes) == 1:
                    offer(codes.pop(), "the sales roster")
    except Exception:  # noqa: BLE001 - a roster missing here must not stop the rest
        pass

    for queryset, how in attempts:
        staff = one(queryset)
        if staff is None:
            continue
        offer(staff.sales_code, how)
        # Recognised, but the HR row may carry no sales code, or one no roster
        # holds. The roster table may still know them by their own code, so
        # that is offered too rather than giving up on a person we have
        # positively identified.
        by_name = one(EmployeeRoleHistory.objects.filter(
            notes__istartswith=f"{(staff.staff_name or '').strip()} |"))
        if by_name is not None:
            offer(by_name.sales_code, self_how(how))

    for code, how in candidates:
        if resolve_person(code) is not None:
            return code, how

    # Nothing we hold is on a roster. The most trusted candidate is still
    # returned, because "AA3104 is on no roster" is something Administration
    # can act on and "we could not work out who you are" is not.
    return candidates[0] if candidates else ("", "")


def self_how(how):
    """The phrasing for a person found through the HR roster but keyed on the
    back-office roster's own code. Kept separate so the card can say which
    of the two answered, rather than implying the HR row carried the code."""
    return f"{how}, then the back-office roster"


def no_card_for_user(user, profile=None):
    """What to tell somebody nothing identifies - a payload, not an exception.

    Named in full rather than "no sales code", because the person reading it
    has to be able to hand it to whoever can fix it, and "your profile has no
    sales code" sent every Team Leader to the wrong place.
    """
    return {
        "has_card": False,
        "reason": "not_identified",
        "detail": (
            "We could not work out which scorecard is yours. Your account is "
            "not linked to anybody on the sales roster, the back-office "
            "roster or the HR roster. Administration can fix this on the "
            "Users screen by putting your sales code on your profile, or by "
            "making sure your work e-mail on the HR roster matches the one on "
            "your account."),
        "tried": list(_SELF_LOOKUPS),
        "username": (getattr(user, "username", "") or ""),
        "email": (getattr(user, "email", "") or ""),
    }


def brn_code_for(sales_code, dmc_row=None):
    """This person's branch CODE, or ``""``.

    The warehouse keys dormancy on ``brn_code`` rather than the branch name.
    The DMC row carries it; a back-office person has no DMC row, so the code
    is looked up from any roster row sharing their branch - which is sound,
    because the measure being read is the branch's and not theirs.
    """
    from django.db import transaction

    from .models import BranchEmployeeDmcData, BranchFinalEmployeeDmcData

    if dmc_row is not None:
        found = str(getattr(dmc_row, "brn_code", "") or "").strip()
        if found:
            return found

    from .models import StaffEmployeeData

    try:
        with transaction.atomic():
            staff = StaffEmployeeData.objects.filter(
                sales_code__iexact=(sales_code or "").strip()).first()
            branch = str(getattr(staff, "staff_unit", "") or "").strip()
            if not branch:
                return ""
            for model in (BranchEmployeeDmcData, BranchFinalEmployeeDmcData):
                row = (model.objects
                       .filter(staff_branch__iexact=branch)
                       .exclude(brn_code__isnull=True)
                       .values_list("brn_code", flat=True).first())
                if row:
                    return str(row).strip()
    except Exception:  # noqa: BLE001 - costs a figure, not the card
        return ""
    return ""


def team_leader_of(dmc_row):
    """The line manager's name off a DMC row, from either column.

    The per-person roster carries BOTH ``team_leader_name`` and
    ``team_leader``, with nothing in the schema to say which the ETL fills -
    and the branch roster carries only ``team_leader``. Reading one of them
    and stopping is how a card ends up with a blank line manager and nobody
    able to counter-sign it, which is a silent failure of the whole sign-off.

    ``team_leader_name`` is preferred because its name says it holds a name;
    ``team_leader`` is the fallback. If one of them turns out to hold a code
    rather than a name, the name column still wins and the code column simply
    never matches a signer - which is the safe way round.
    """
    if dmc_row is None:
        return ""
    for field in ("team_leader_name", "team_leader"):
        found = str(getattr(dmc_row, field, "") or "").strip()
        if found:
            return found
    return ""


def pf_for(sales_code, dmc_row=None):
    """This person's PF number, or ``""``.

    Needed because HR's training return keys on the PF rather than the sales
    code, and the two estates do not always spell a code the same way.

    The DMC row carries it when there is one. A back-office person has no DMC
    row - ``employee_role_history`` has no PF column either - so the HR record
    is asked next, and a teller the HR extract has not reached is matched on
    their sales code alone.
    """
    from django.db import transaction

    from .models import StaffEmployeeData

    if dmc_row is not None:
        found = str(getattr(dmc_row, "staff_pf_number", "") or "").strip()
        if found:
            return found
    code = (sales_code or "").strip()
    if not code:
        return ""
    try:
        # Its own savepoint: an absent HR table must cost a training figure,
        # not the whole card.
        with transaction.atomic():
            staff = StaffEmployeeData.objects.filter(
                sales_code__iexact=code).first()
    except Exception:  # noqa: BLE001 - reported by the line, not raised
        return ""
    return str(getattr(staff, "staff_pf_number", "") or "").strip()


def prorate_to(annual, as_at=None, counted=False, since=None):
    """An annual target sliced to the date the ACTUAL is as at.

    ``since`` is the date this person STARTED the role, when that is later
    than 1 January. The slice is then measured from their start rather than
    from the turn of the year, because a target for twelve months of work
    cannot be asked of somebody who has been there for six.

    Peter Muriungi is the case. His List row carries ``prorate_new = 9``, so
    he began in April. His card asked 22,500,000 x 9.871/12 = 18,508,064 of
    him at the end of October - nine months and a half of plan, against seven
    months of tenure. From April the same slice is 6/12 at a September
    closing, and that is what he is actually accountable for. 24 of the 91
    people on the roster are in his position.

    The DENOMINATOR stays 12. The annual figure is the year's target for the
    role, and a joiner is answerable for the part of the year they were there
    - not for the whole of it compressed into their months. Scaling by their
    own months instead would hand a five-month joiner the full annual plan.

    ELAPSED MONTHS, which is what the bank's own sheets use.

    This used to be elapsed days of the year, on the stated grounds that at a
    month end - when the desk builds the card - it came to the same answer as
    months/12. It does not. At 31 August, days give 243/365 = 0.665753 and
    months give 8/12 = 0.666667: a seventh of a percent, which on a
    1.75-billion asset-growth target is 146,585 shillings.

    The sheets settle it. Juspher Muriithi's Commercial card is Q3_Aug_26 and
    prints, to the cent:

        Trade Income    9,600,000.00 x 8/12 =   6,400,000.00
        DPC           277,856,513.63 x 8/12 = 185,237,675.75
        Asset Growth  160,510,204.00 x 8/12 = 107,006,802.67  (of the GROWTH)
        Grow Deposits 417,600,000.00 x 8/12 = 278,400,000.00  (of the GROWTH)

    Every one is months/12. None is days/365.

    Mid-month, the current month counts by the fraction of itself elapsed, so
    the slice still moves daily and lands exactly on months/12 at each month
    end - which is the only date the desk actually reads.

    Counts are rounded to whole units. Money is not.
    """
    if annual is None:
        return None
    as_at = as_at or datetime.date.today()
    if isinstance(as_at, datetime.datetime):
        as_at = as_at.date()
    import calendar
    in_month = calendar.monthrange(as_at.year, as_at.month)[1]
    months = (as_at.month - 1) + (as_at.day / in_month)

    if since is not None:
        if isinstance(since, datetime.datetime):
            since = since.date()
        # Only within the same year, and only when it is actually later than
        # the turn of it. A start date from a previous year says they have
        # been here all of this one.
        if since.year == as_at.year and since > datetime.date(as_at.year, 1, 1):
            start_months = (since.month - 1) + (
                (since.day - 1) / calendar.monthrange(since.year, since.month)[1])
            months = max(0.0, months - start_months)

    sliced = float(annual) * (months / 12)
    if not counted:
        return sliced
    # Rounded to whole units - but a positive target never to nothing: 1 a
    # year at October rounded to 0, and a target of 0 cannot be scored
    # (Valary Simiyu, 30 active customers against 0, no score).
    whole = float(round(sliced))
    return 1.0 if whole == 0 and sliced > 0 else whole


# ─────────────────────────────────────────────────────────────────────────────
# The card
# ─────────────────────────────────────────────────────────────────────────────


def score_for(actual, target, higher_is_better, threshold=False,
              cap=SCORE_CAP, band=0.0):
    """How far a line got, clamped to 0 … ``cap`` (1.2 for almost every line).

    ``1 + (actual - target) / abs(target)``, which is plain ``actual / target``
    whenever the target is positive, and still means what it should when the
    target is NEGATIVE. That case is real: one Personal Banking card carries an
    income contribution target of -73.3m against an actual of -37.2m, and the
    card scores it 120% — the RM lost half as much as the plan allowed. A bare
    ratio reads 0.51 there and would mark a line that beat its plan as a
    half-miss.

    Checked line by line against the eight Q3 2026 cards: this reproduces 88 of
    the 109 lines that state both a target and an actual, and every one of the
    21 it does not is pinned in
    ``tests_scorecard_calibration.CardCalibrationTests`` with the reason. They
    are not a rule this gets wrong — they are places the eight cards disagree
    with EACH OTHER. NPS is capped at 1.0 on two cards and left to run to 1.667
    on a third; loan loss is capped at 1.0 on one and 1.2 on another. Where
    there is no single manual answer, one rule applied to everybody is the only
    version that can be defended to the person whose bonus depends on it.
    """
    if actual is None or not target:
        return None
    if band:
        # A TOLERANCE BAND. Three outcomes, no middle ground inside them:
        # full marks at or inside the target, half marks within ``band`` of
        # it, nothing beyond. The account-opening sheet writes it out::
        #
        #     =IF(H15<=G15, 1, IF(AND(H15>G15, H15<=G15+1), 0.5, 0))
        #
        # Scored in proportion instead, a PB account-opening TAT of 6.76 days
        # against a target of 1 day came out at 1/6.76 = 14.8% - partial
        # credit for a standard missed by nearly six days. The band gives it
        # nought, which is what the card the desk sends gives it.
        #
        # Capped at 1.0, not 1.2: the formula's best outcome is 1, and there
        # is no way to beat a standard you have merely met.
        inside = actual <= target if not higher_is_better else actual >= target
        if inside:
            return min(1.0, cap)
        edge = (target + band) if not higher_is_better else (target - band)
        within = actual <= edge if not higher_is_better else actual >= edge
        return 0.5 if within else 0.0
    if threshold:
        # Met or not met. Scoring a threshold in proportion would hand partial
        # credit for a limit that was broken.
        met = actual >= target if higher_is_better else actual <= target
        return cap if met else 0.0
    if higher_is_better:
        raw = 1 + (actual - target) / abs(target)
    else:
        # Smaller is better, measured on magnitudes: nil is the best possible
        # outcome, not a division by zero. The provision lines are literally
        # titled "Nil provisions".
        raw = cap if not actual else (abs(target) / abs(actual))
    return max(0.0, min(cap, raw))


def build_card(sales_code, profile=None, as_at=None):
    """The card: a closed month as the desk sent it, the open month live.

    For anyone a scorecards workbook holds, the open month is the workbook's
    own rules over today's warehouse figures (workbook_cards.live_card);
    everybody else gets the engine's card as before.
    """
    from django.db import transaction

    from . import workbook_cards

    # An HFDI person's card is kept under their staff_id (the Master
    # Scorecard has no sales codes); they and the screens use their sales
    # code (Linda Makena: LM4122, card under 4122).
    from .hfdi_live import hfdi_card_code

    sales_code = hfdi_card_code(sales_code) or sales_code
    off = workbook_cards.off_card(sales_code, as_at)
    if off is not None:
        return {"has_card": False, "reason": "no_card", "sales_code": sales_code,
                "detail": "There is no scorecard for you from "
                          f"{off.get('from') or 'now'}: "
                          f"{off.get('reason') or 'you are no longer in a scored role'}."}
    if as_at is None:
        # No month asked for is the month in progress. For somebody a
        # workbook holds, the last closed month is already a stored card -
        # so "now" is today, live.
        try:
            with transaction.atomic():
                held = next((r for r in (
                    workbook_cards.stored_for(sales_code, book=b)
                    for b in workbook_cards.SPECS) if r is not None), None)
        except Exception:  # noqa: BLE001 - before migration 0063
            held = None
        # Never sent a card but held by a workbook all the same - a List
        # holder the desk has not sent one yet, or a roster branch manager on
        # the branch's card (Monica Kamau, MK4474, shown November on 16 Dec).
        if held is not None or workbook_cards.holds_workbook_card(sales_code):
            as_at = datetime.date.today()
    card = _engine_card(sales_code, profile=profile, as_at=as_at)
    if as_at is None and str(
            (card.get("staff") or {}).get("role_code") or "") in workbook_cards.ROSTER_SHEETS:
        # A back-office role on the roster but on no List gets the role's
        # workbook card (roster_holder), so its open month is today as well.
        as_at = datetime.date.today()
        card = _engine_card(sales_code, profile=profile, as_at=as_at)
    if card.get("live") or not card.get("has_card"):
        try:
            with transaction.atomic():
                scored = workbook_cards.live_card(sales_code, card, as_at)
        except Exception:  # noqa: BLE001 - never lose the card over this
            import logging

            logging.getLogger(__name__).exception(
                "live workbook card failed for %s", sales_code)
            scored = None
        if scored is not None:
            return scored
    if as_at is None and card.get("has_card") and card.get("live"):
        # The engine's live card reads today. A line that has not moved past
        # the month just closed keeps that month as it closed (the workbook
        # cards' rule, 11 Nov 2026; asked again 17 Dec 2026 for MG3929).
        closed_end = last_closed_month_end()
        try:
            with transaction.atomic():
                closed = _engine_card(sales_code, profile=profile, as_at=closed_end)
        except Exception:  # noqa: BLE001 - the live card stands on its own
            closed = None
        if closed and closed.get("has_card"):
            card = hold_closed_month(card, closed, closed_end)
    return card


#: Month rates, not running totals: they move both ways (11 Nov 2026 - the
#: Weighted TAT dashboard and the TAT report are exempt from the hold).
MOVES_BOTH_WAYS = {"weighted_tat", "tat_seller_month", "tat_days", "tat_within_sla"}


def hold_closed_month(live, closed, closed_end):
    """``live`` with every line whose live score is below (or missing beside)
    the closed month's score replaced by the closed month's line, totals
    recomputed. Lines pair by perspective and KPI code."""
    import copy

    def num(v):
        return isinstance(v, (int, float)) and not isinstance(v, bool)

    pool = {}
    for p in closed.get("perspectives", []):
        for ln in p["lines"]:
            pool.setdefault((p["perspective"], ln.get("kpi_code")), []).append(ln)
    out = copy.deepcopy(live)
    total = scored_w = unscored_w = na_w = 0.0
    scored = pending = 0
    for p in out.get("perspectives", []):
        for i, ln in enumerate(p["lines"]):
            same = pool.get((p["perspective"], ln.get("kpi_code"))) or []
            then = same.pop(0) if same else None
            source = SOURCES.get(ln.get("kpi_code"))
            if (then is not None
                    and getattr(source, "actual_key", None) not in MOVES_BOTH_WAYS
                    and num(then.get("score"))
                    and (not num(ln.get("score"))
                         or then["score"] > ln["score"] + 1e-9)):
                kept = copy.deepcopy(then)
                kept["as_at"] = (f"{then.get('as_at') or ''} - as the month closed "
                                 f"({closed_end.day} {closed_end:%b %Y}); nothing "
                                 f"since scores higher").lstrip(" -")
                kept["held_closed_month"] = True
                p["lines"][i] = ln = kept
            weight = ln.get("weight") or 0.0
            if num(ln.get("weighted_score")):
                total += ln["weighted_score"]
                scored += 1
                scored_w += weight
            elif ln.get("pending_label") == "Not applicable":
                na_w += weight
            else:
                pending += 1
                unscored_w += weight
    out.update({"performance_score": round(total / (1 - na_w) if 0 < na_w < 1 else total, 4),
                "not_applicable_weight": round(na_w, 4), "scored_lines": scored,
                "pending_lines": pending, "scored_weight": round(scored_w, 4),
                "unscored_weight": round(unscored_w, 4)})
    return out


def _engine_card(sales_code, profile=None, as_at=None, warehouse_only=False):
    """The whole card for one RM.

    ``warehouse_only`` leaves out every loaded figure, so each line shows
    only what the warehouse itself read - what sales_live_feeds compares
    with the desk's template to decide which lines may run live.

    ``as_at`` is the month END the card is for - 30 September for a
    September card. Omitted, the card is the live one and reads the last
    closed month.

    A past month is not a snapshot anybody stored. It is the same
    computation anchored on that month: the warehouse asked for that
    closing, the targets pro-rated to that date, the loaded figures read for
    that month. That is what makes "download September" mean September
    rather than "today, labelled September".
    """
    from .scorecard_automation.models import ScKpi, ScRole, ScRoleKpiMapping

    person = resolve_person(sales_code)
    if person is None or not person.role_code:
        from . import workbook_cards

        try:
            waiting = workbook_cards.waiting_on(sales_code)
        except Exception:  # noqa: BLE001 - before migration 0063
            waiting = None
        if waiting:
            return {"has_card": False, "reason": "workbook_not_computed",
                    "sales_code": sales_code, "detail": waiting}
    if person is None:
        return {"has_card": False, "reason": "not_on_any_roster",
                "sales_code": sales_code,
                "detail": "Your sales code is on none of the three rosters - "
                          "the branch DMC roster, the back-office roster, or "
                          "your HR record. Administration maintains those."}
    if not person.role_code:
        held = str(getattr(person.dmc_row, "staff_role", "") or "").strip()
        listed = f'"{held}"' if held else "with no role"
        return {"has_card": False, "reason": "role_has_no_card",
                "sales_code": sales_code,
                "role_on_roster": held,
                "detail": f"{person.name or sales_code} is on {person.roster} "
                          f"{listed}, and no scorecard is set up for that. "
                          f"The cards cover the RM, ARM and "
                          f"BBC roles on the sales side, and the branch "
                          f"operations, customer service, teller and back "
                          f"office roles."}

    role_code = person.role_code
    row = person.dmc_row

    # The Scheme cards are the desk's workbook computed exactly - stored per
    # month by load_scheme_cards - not the live engine. See scheme_cards.
    from . import scheme_cards

    if role_code in scheme_cards.ROLE_CODES.values():
        record = scheme_cards.stored_for(sales_code, as_at=as_at)
        if record is None:
            return {"has_card": False, "reason": "scheme_month_not_loaded",
                    "sales_code": sales_code,
                    "detail": "Your Scheme scorecard for this month has not "
                              "been loaded yet. Administration loads the "
                              "Scheme template and actuals workbook under "
                              "Scorecards."}
        live = scheme_cards.live_payload(record, as_at or datetime.date.today())
        return live or scheme_cards.card_payload(record, asked=as_at)

    # The Banca DSR cards likewise: the desk's workbook, stored per month.
    from . import banca_cards

    if role_code == banca_cards.ROLE_CODE:
        record = banca_cards.stored_for(sales_code, as_at=as_at)
        if record is None:
            return {"has_card": False, "reason": "banca_month_not_loaded",
                    "sales_code": sales_code,
                    "detail": "Your Banca DSR scorecard for this month has not "
                              "been loaded yet. Administration loads the Banca "
                              "DSR template and the insurance actuals workbook "
                              "under Scorecards."}
        # A month after the desk's newest card: the proven lines read live by
        # the insurance report's rules (banca_live_feeds), the rest the desk's.
        from . import banca_live_feeds

        try:
            live = banca_live_feeds.live_payload(record, as_at or datetime.date.today())
        except Exception:  # noqa: BLE001 - never lose the card over a live read
            import logging

            logging.getLogger(__name__).exception("live Banca card failed for %s",
                                                  sales_code)
            live = None
        return live or banca_cards.card_payload(record, asked=as_at)

    # The back-office cards likewise, for whoever the workbook's List holds:
    # its own formulas over the actuals template, stored per month on load.
    # Anyone the List does not name falls through to the live engine.
    # A month the desk has closed is the card it sent; the month still open
    # is computed below and scored by the workbook in build_card.
    # Asked for the warehouse alone, it must not answer with that card: the proof then
    # compares the desk with itself, and every line "matches" (6 Nov 2026: 23 lines).
    if (person.roster == "the back-office scorecards workbook" and as_at
            and not warehouse_only):
        from . import workbook_cards as bo_workbook

        record = bo_workbook.stored_month(sales_code, as_at.replace(day=1),
                                          bo_workbook.BACK_OFFICE)
        if record is not None:
            return bo_workbook.card_payload(record, asked=as_at)

    # The retail back office cards likewise: a month the desk ran is its card.
    if person.roster == "the retail back office scorecards workbook" and as_at \
            and not warehouse_only:
        from . import workbook_cards as bo_workbook

        record = bo_workbook.stored_month(sales_code, as_at.replace(day=1),
                                          bo_workbook.RETAIL_BO)
        if record is not None:
            return bo_workbook.card_payload(record, asked=as_at)

    # The institutional banking and HFDI cards likewise: a month its
    # template has.
    if person.roster in ("the institutional banking scorecards workbook",
                         "the HFDI master scorecard workbook") and as_at \
            and not warehouse_only:
        from . import workbook_cards as bo_workbook

        record = bo_workbook.stored_month(
            sales_code, as_at.replace(day=1),
            bo_workbook.IB if "institutional" in person.roster else bo_workbook.HFDI)
        if record is not None:
            return bo_workbook.card_payload(record, asked=as_at)

    # A sales month the desk has closed - its actuals template loaded - is the
    # sales workbook's own card for that month: its formulas over the
    # template, the score the desk's run gives. The month still open has no
    # template yet, and is the live card below. Asked for the warehouse alone,
    # a closed month is computed like an open one, so it can be compared.
    if as_at is not None and not warehouse_only:
        from django.db import transaction

        from . import workbook_cards

        closed = None
        for book in (workbook_cards.SALES, workbook_cards.BRANCH_BUSINESS):
            try:
                with transaction.atomic():
                    closed = workbook_cards.stored_month(
                        sales_code, as_at.replace(day=1), book)
            except Exception:  # noqa: BLE001 - before migration 0064
                closed = None
            if closed is not None:
                break
        if closed is not None:
            return workbook_cards.card_payload(closed, asked=as_at)

    mappings = list(ScRoleKpiMapping.objects.filter(role_code=role_code)
                    .order_by("kpi_order"))
    if not mappings:
        return {"has_card": False, "reason": "role_not_configured",
                "sales_code": sales_code,
                "detail": f"The {role_code} card has no KPI lines configured."}

    # Only the feeds this card has a line for. See ``live_actuals``: reading
    # all of them for every card is what pushed the slowest ones past the
    # worker timeout, and a killed worker renders as a blank page.
    wanted = set()
    for mapping in mappings:
        source = SOURCES.get(mapping.kpi_code)
        if source is not None and source.actual_key:
            wanted.add(source.actual_key)
    # The bases a rate target is applied to are produced by the SAME readers
    # as their figures, so a line whose target is "43% of your Dec book" needs
    # that reader to run even when its own actual is read elsewhere.
    for mapping in mappings:
        base = (getattr(mapping, "target_base", "") or "")
        wanted |= _READERS_BEHIND_A_BASE.get(base, set())
        # The off-sheet rules' bases too: the loan-loss base has its own reader.
        source = SOURCES.get(mapping.kpi_code)
        rule = OFF_SHEET_RULES.get(source.actual_key) if source else None
        if rule:
            wanted |= _READERS_BEHIND_A_BASE.get(rule[0], set())

    actuals = live_actuals(sales_code, person.name, pf_for(sales_code, row),
                           person.branch, brn_code_for(sales_code, row),
                           wanted=wanted, as_at=as_at,
                           role_code=person.role_code)

    # Reading the plan gets the same savepoint treatment as reading the
    # warehouse. A failure here used to come out as a blank page, and a blank
    # scorecard reads as "the tool lost my card" - every line saying it has no
    # target, with the error on it, is a page somebody can act on.
    from django.db import transaction

    target_problem = ""
    try:
        with transaction.atomic():
            targets, target_table, target_columns = roster_target_row(sales_code)
    except Exception as exc:  # noqa: BLE001 - reported on every line
        targets, target_table, target_columns = {}, "", set()
        target_problem = str(exc)

    # A role changer's row still holding the FORMER role's plan: those figures
    # are not this role's targets. The role's own figure, as the roster sets
    # it for the role's other holders, takes their place (targets_set_for_former_role).
    former_role, role_target_words = None, {}
    row_role = getattr(row, "staff_role", "") if row is not None else ""
    if targets and target_table == STAFF_TABLE and row is not None:
        try:
            with transaction.atomic():
                former_role = targets_set_for_former_role(sales_code)
                if former_role:
                    shared = role_roster_targets(row.staff_role, list(targets),
                                                 exclude_code=sales_code)
        except Exception:  # noqa: BLE001 - keep the row as it stands
            former_role = None
        if former_role:
            title = " ".join(str(row.staff_role or "").split())
            targets = {f: (shared[f][0] if f in shared else None) for f in targets}
            for f, (_v, n, m) in shared.items():
                role_target_words[f] = (
                    f"{f}: the {title} target the branch DMC roster sets for "
                    f"{n} of the {m} {title}s (your row's figure was your "
                    f"{former_role[0]} target)")

    # How big this person's book is, asked ONCE. A card whose every
    # book-measuring line is empty should say why at the top rather than
    # twelve times down the page - see allocated_customers.
    book_size = allocated_customers(sales_code)

    bases = actuals.pop("_bases", {})
    base_problems = actuals.pop("_base_problems", {})

    # A target somebody allocated to this person by hand, which sits above the
    # role's and below their own DMC column.
    from .scorecard_automation.models import ScEmployeeKpiTarget

    allocations, allocation_bases = {}, {}
    try:
        with transaction.atomic():
            allocations, allocation_bases = {}, {}
            for row in ScEmployeeKpiTarget.objects.filter(
                    sales_code__iexact=sales_code.strip(),
                    year=(as_at or datetime.date.today()).year):
                allocations[row.kpi_code] = float(row.kpi_target)
                # The sheet's "2025 FY" column. Needed to recover the GROWTH -
                # the allocation stores the year's LEVEL, and a growth-measured
                # line has to be scored against the growth.
                base = getattr(row, "base_value", None)
                if base not in (None, ""):
                    allocation_bases[row.kpi_code] = float(base)
    except Exception:  # noqa: BLE001 - an absent table must not blank the card
        allocations, allocation_bases = {}, {}
    # The sheet is loaded for the year but holds nothing for this person.
    off_the_sheet = False
    if not allocations:
        try:
            with transaction.atomic():
                off_the_sheet = ScEmployeeKpiTarget.objects.filter(
                    year=(as_at or datetime.date.today()).year).exists()
        except Exception:  # noqa: BLE001 - as above
            off_the_sheet = False

    # Figures an administrator loaded for the lines the system cannot measure.
    # Read for the last CLOSED month, which is the month a manual return is
    # for; an older figure is not carried forward, because a survey score from
    # four months ago presented as this month's is worse than a blank.
    from .scorecard_automation.models import ScEmployeePerformanceActual

    # The row is keyed on the first of the month; the figure is AS AT its last
    # day, and that is the date the target is sliced to.
    # For a past month, the figures loaded FOR THAT MONTH - not the newest
    # ones. A September card that showed October's loaded figures would be
    # neither month.
    loaded_as_at = (as_at if as_at
                    else last_closed_month_end(datetime.date.today()))
    loaded_month = loaded_as_at.replace(day=1)
    loaded_actuals = {}
    from .scorecard_cards import SIGNED_CARD

    from_a_signed_card = set()
    loaded_from = {}   # kpi_code -> the earlier month a carried count was entered for
    try:
        if warehouse_only:
            raise LookupError("loaded figures left out")
        with transaction.atomic():
            for row in ScEmployeePerformanceActual.objects.filter(
                    sales_code__iexact=sales_code.strip(),
                    eom_date=loaded_month):
                loaded_actuals[row.kpi_code] = float(row.kpi_value)
                # Only a figure off this person's own SIGNED CARD outranks
                # the warehouse. Anything else - typed into Figures-to-load,
                # or carried in on a bulk template - is a convenience for
                # lines nothing can measure, and only fills a blank.
                if (getattr(row, "source", "") or "") == SIGNED_CARD:
                    from_a_signed_card.add(row.kpi_code)
            # A year-to-date count somebody keeps by hand holds until a newer
            # one is entered: Abed Lelgo's account plans typed for one month
            # vanished from every later card, as each month read only its own
            # rows (9 Dec 2026).
            for row in (ScEmployeePerformanceActual.objects
                        .filter(sales_code__iexact=sales_code.strip(),
                                kpi_code__in=CARRIED_LOADED_COUNTS,
                                eom_date__lt=loaded_month,
                                eom_date__year=loaded_month.year)
                        .order_by("eom_date")):
                if row.kpi_code in loaded_actuals and row.kpi_code not in loaded_from:
                    continue
                loaded_actuals[row.kpi_code] = float(row.kpi_value)
                loaded_from[row.kpi_code] = row.eom_date
    except Exception:  # noqa: BLE001 - an absent table must not blank the card
        loaded_actuals, loaded_from = {}, {}

    role = ScRole.objects.filter(role_code=role_code).first()

    # The seeded definitions carry the card's own wording. Without them a line
    # renders as its slug - "Group Synergies 20 0" - which is not what anybody
    # is measured on.
    named = {k.kpi_code: k for k in ScKpi.objects.filter(
        kpi_code__in=[m.kpi_code for m in mappings])}

    # The allocated portfolio's bases, read once per card and only when a
    # rate line has no base of its own (see ALLOCATED_BOOK_BASES).
    allocated_book = None
    # Bases read and found to be zero (a book that started this year): the
    # line has no target by the bank's rule and is left off the card.
    zero_bases = {}

    perspectives, seen = [], {}
    total = 0.0
    live_lines = pending_lines = 0
    # The WEIGHT behind those counts, not just how many lines. A line nobody
    # can measure contributes nothing to the total, so a card carrying three
    # of them is quietly scored out of less than it appears to be - Abed
    # Lelgo's Commercial RM card sums its lines to 102.5% of weight while
    # 12.5% of it has no source, and his 65.66% reads as though he failed
    # those lines rather than as though they could not be put to him. The
    # workbook does not leave them blank: on the Commercial sheet the same
    # three carry hand-entered figures. Until somebody enters his, the card
    # should at least say what it was able to score.
    scored_weight = unscored_weight = 0.0
    na_weight, na_names = 0.0, []

    for mapping in mappings:
        source = SOURCES.get(mapping.kpi_code, Source(pending=_NOT_IN_WAREHOUSE))
        weight = float(mapping.kpi_weight or 0)
        field = source.target_field

        # ── the target ladder ─────────────────────────────────────────
        # 1. a per-person figure: the allocation sheet, or this person's own
        #    SIGNED CARD, whichever was loaded for them
        # 2. their column on the per-person DMC row
        # 3. the role's own target - a shared threshold, or a rate on one of
        #    this person's own figures
        #
        # The per-person figure LEADS, and that is a deliberate reversal. The
        # DMC column used to win, which meant a card could disagree with the
        # document its owner had signed and there was no way to correct it:
        # Faith Muthinja's deposits target read -682,993,663.92 where her
        # signed card says 35,000,000, and her Income Contribution read "no
        # target" where her card sets 4,168,000.50. The allocation sheet and
        # the signed cards are what the business agreed; the DMC load is an
        # ETL feed. Asked for directly on 2026-10-21.
        #
        # Nothing is hidden by this: ``target_source`` on every line says
        # which rung answered, so a figure that came from a card says so.
        raw_target = targets.get(field) if field else None

        # Whether the figure is a LEVEL or already a GROWTH depends entirely
        # on which rung answered, so the rung is remembered. A per-person
        # figure is the year's level; a DMC growth column is already a growth.
        # Is this line's target a RATE on one of the person's own figures?
        # It decides what the allocation sheet's value even means for this
        # line, so it has to be known before the ladder, not after it.
        rate_basis = (getattr(mapping, "target_basis", "") or "") == "rate_on_base"
        base_name = getattr(mapping, "target_base", "") or ""

        # On a rate line the sheet carries the BASE, never the target.
        #
        # "Increase by active customers 20%" is 20% of the size of this
        # person's own book, and the book size is on the allocation sheet as
        # ``Count``. Faith Muthinja's is 117, and her signed card reads
        # 2025 FY 117, GROWTH 23.4, 2026 FY 140.4 - which is 117 x 1.2. The
        # sheet has no column holding 140.4 anywhere; it holds the 117, and
        # the 20% comes from the role. Reading the sheet's number as a target
        # would have put 82 on her card, which is neither figure.
        #
        # The warehouse still leads: this fills the base only where no feed
        # could produce one, which is the usual case for a prior YEAR the
        # mirrors do not reach back to.
        line_bases = bases
        if rate_basis and base_name and bases.get(base_name) is None:
            from_sheet = allocations.get(mapping.kpi_code)
            if from_sheet is not None:
                line_bases = {**bases, base_name: from_sheet}
        # Not on the sheet, and no base of their own (a joiner): the base the
        # sheet would hold, measured on the portfolio allocated to them now -
        # its customer Count, its December loan book (see
        # svc.allocated_book_bases). Jackson Nyawa (JN3696) had Active
        # Customers and Asset Growth with no target although a portfolio is
        # allocated to him.
        base_from_allocation = ""
        if (rate_basis and base_name in ALLOCATED_BOOK_BASES
                and line_bases.get(base_name) is None
                and mapping.kpi_code not in allocations):
            if allocated_book is None:
                from django.db import transaction

                from services import portfolio_service as svc

                # Its own savepoint: a table missing here must cost this base,
                # not abort the request's transaction for every later read.
                try:
                    with transaction.atomic():
                        allocated_book = svc.allocated_book_bases(
                            sales_code, (as_at or datetime.date.today()).year - 1)
                except Exception as exc:  # noqa: BLE001 - reported on the line
                    allocated_book = {"problems": {"_": str(exc)}}
            key, words = ALLOCATED_BOOK_BASES[base_name]
            value = allocated_book.get(key)
            if value:
                line_bases = {**line_bases, base_name: float(value)}
                base_from_allocation = words.format(v=float(value))
            elif allocated_book.get("problems"):
                base_problems.setdefault(base_name, "; ".join(
                    allocated_book["problems"].values()))
            if not value and key in (allocated_book.get("zero") or ()):
                zero_bases[base_name] = allocated_book["problems"].get(
                    key, "the base is zero")

        fy_target, target_how, target_is_a_level = None, "", False
        allocated = allocations.get(mapping.kpi_code)
        if allocated is not None:
            fy_target = allocated
            target_how = "your own allocated target"
            target_is_a_level = True

        if fy_target is None and raw_target not in (None, ""):
            fy_target = float(raw_target)
            target_how = (role_target_words.get(field)
                          or f"{field} on your {target_table} row")

        if fy_target is None:
            fy_target, target_how = role_target(mapping, line_bases)
            if fy_target is not None and base_from_allocation:
                target_how = (f"{target_how} - {base_from_allocation}, as the "
                              f"Summary Allocation sheet would hold it (you are "
                              f"not on the sheet)")

        # Not on the Summary Allocation sheet: the sheet's own rule on this
        # person's own last year (see OFF_SHEET_RULES).
        if fy_target is None and mapping.kpi_code not in allocations:
            rule = OFF_SHEET_RULES.get(source.actual_key)
            if (rule and rule[0] == "last_year_income"
                    and "last_year_income" not in bases
                    and "last_year_income" not in base_problems):
                value, problem = last_year_income(
                    sales_code, (as_at or datetime.date.today()).year - 1)
                if value is None:
                    base_problems["last_year_income"] = problem
                    if str(problem).startswith(NO_INCOME_LAST_YEAR):
                        zero_bases["last_year_income"] = problem
                else:
                    bases["last_year_income"] = value
                line_bases = {**line_bases, "last_year_income": value}
            if rule and line_bases.get(rule[0]) is not None:
                fy_target, target_how = off_sheet_target(rule, line_bases[rule[0]])

        # A target of nought is not a target. It is how the cards say "this
        # line does not apply to this role" - Mortgage Business carries a
        # property target of 0 - and scoring against it would divide by zero.
        if fy_target == 0:
            fy_target, target_how = None, ""

        # Absent from the table is a different problem from NULL in the row,
        # and the two need different people to fix them. Neither matters once
        # the ladder has found a target.
        target_missing = (bool(field) and not target_problem
                          and fy_target is None
                          and field not in target_columns)

        figure = actuals.get(source.actual_key) if source.actual_key else None
        unwired = bool(source.actual_key) and figure is None
        actual = figure["value"] if figure else None
        # ``line_as_at``, NOT ``as_at``. This loop used to assign straight
        # over the ``as_at`` PARAMETER - the month the whole card is for - so
        # by the time the payload was built at the bottom of this function
        # ``as_at`` held whatever date the LAST KPI line happened to carry.
        # On Abed Lelgo's September card that last line is PAR, whose IFRS
        # feed stops at July 2025, and the card footed itself "Performance
        # score for July 2025" while every line above it correctly said
        # "as at 30 Sep 2026". Signing it would have frozen a September card
        # labelled with a date fourteen months earlier.
        line_as_at = figure["as_at"] if figure else None
        as_at_label = figure["as_at_label"] if figure else None
        problem = figure["problem"] if figure else None
        failed = bool(figure.get("failed")) if figure else False

        # A rule rather than a figure. CX mark some RMs "give full marks" on
        # the survey lines because the measure does not apply to them - TSC
        # scheme RMs, whose customers CX do not survey. That cannot go through
        # the actual ladder: there is no percentage, and inventing one would
        # make a decision somebody took indistinguishable from a measurement.
        full_marks = bool(figure.get("full_marks")) if figure else False

        # The actual ladder, and it is only two rungs: what the system can
        # measure, then what an administrator has loaded for the lines it did
        # not - the survey, the learning system, HR, Audit.
        #
        # The warehouse ALWAYS wins. A figure loaded by hand can never
        # overwrite a measured one, so a stale upload cannot quietly replace a
        # live number; and the card says which of the two it used, so a loaded
        # figure is never mistaken for a measured one.
        #
        # The rung is open to EVERY line, not only the ones nothing here can
        # measure. Restricting it to those sounded like a safety rail and was
        # the opposite: a line we measure on the wrong key - branch loan
        # turnaround, read from iApply on a seller code a branch manager does
        # not have - produced nothing AND refused the figure somebody had
        # loaded for it. Since the warehouse still wins wherever it answers,
        # opening the rung costs nothing and only ever fills a blank.
        warehouse_said = None

        # A loaded figure WINS, where there is one.
        #
        # This used to fill only a blank line, on the reasoning that a live
        # warehouse read beats a typed number. That reasoning fails on the
        # lines where the warehouse read is simply wrong: Faith Muthinja's
        # card showed Portfolio NPS at 100% where her signed card records
        # 42.9%, and her Reduce P&L provisions at nought where it records
        # -4,114,068.64. There was no way to correct either, because the
        # warehouse always won.
        #
        # A loaded figure is somebody's deliberate statement for a CLOSED
        # month - the query above reads only ``last_closed_month_end`` - so it
        # is the more considered of the two, not the staler. Where no figure
        # was loaded the warehouse is used exactly as before.
        #
        # What the warehouse said is kept rather than thrown away, so a
        # disagreement can be seen instead of silently resolved.
        owner_answered = (actual is not None
                          and source.actual_key in OWNER_MAINTAINED_KEYS)

        # A loaded ZERO does not override a figure the warehouse found.
        #
        # Nought is not a statement. It is what an empty cell becomes when a
        # template is saved, and these templates ship pre-filled with zeros -
        # so a loaded nought almost always means "nobody typed anything here",
        # not "this person sold nothing". Letting it win blanked lines the
        # warehouse had read perfectly well: Faith Muthinja's VIC Premiums
        # showed 0 against a warehouse figure of 468,067.25, her Net
        # Disbursements 0 against 36,663,806.28, and her card fell to 27.8%
        # on figures that were sitting right there. "why are you putting zeros
        # yet they are there and they are read".
        #
        # A loaded nought still fills a line the warehouse could NOT read,
        # which is the case it was always for. It simply cannot displace a
        # real figure.
        loaded = loaded_actuals.get(mapping.kpi_code)

        # Two different strengths of loaded figure, and telling them apart is
        # the whole point of recording where one came from.
        #
        # A SIGNED CARD is the agreed record and outranks the warehouse. A
        # figure from anywhere else only fills a line the warehouse could not
        # read - which is the rule that held before any of this, and the one
        # that stops a stray upload burying a good live read. Faith Muthinja
        # had Asset Growth at -46,208,895.05 over a warehouse -39,095,632.82,
        # Deposits at 1,875,794.36 over -14,450,155.80, TAT at 1 over 0.2 and
        # PAR at 0.07 over 0.29 - and not one matched her signed card either.
        #
        # A nought never outranks anything, whatever it came from: it is what
        # an empty cell becomes when a template is saved.
        signed = mapping.kpi_code in from_a_signed_card
        loaded_says_something = (
            loaded is not None
            and (loaded != 0 or actual is None)
            and (signed or actual is None))

        if loaded_says_something and not owner_answered:
            if actual is not None and actual != loaded:
                warehouse_said = actual
            actual = loaded
            line_as_at = loaded_as_at
            as_at_label = f"loaded by Administration for {loaded_as_at:%b %Y}"
            if mapping.kpi_code in loaded_from:
                as_at_label = (f"loaded by Administration for "
                               f"{loaded_from[mapping.kpi_code]:%b %Y}, the latest "
                               f"entered; it holds until a newer one is")
            problem = None
            failed = False
            unwired = False

        # Where this line's target is SUPPOSED to come from, which decides
        # what to tell somebody when it is missing. A line fed by the
        # allocation sheet is not fixed on the Figures-to-load screen, and
        # saying so sends people to the wrong place - Faith Muthinja's Income
        # Contribution said "Administration sets it under Figures to load"
        # when what it needs is the Summary Allocation sheet loading again.
        from_the_sheet = bool(
            (getattr(named.get(mapping.kpi_code), "allocation_column", "")
             or "").strip())

        # A target to earn less than nothing cannot be met or missed. It
        # comes of adding a growth to a base that was itself negative, and it
        # is a broken input rather than a target - so it is dropped here and
        # the line reports no target, instead of scoring against it.
        if (fy_target is not None and fy_target < 0
                and mapping.kpi_code not in MAY_BE_NEGATIVE):
            fy_target, target_how = None, ""

        # The GROWTH, where this line is measured as one - but ONLY where the
        # target that won is a LEVEL that has to be turned into one.
        #
        # The two rungs of the ladder mean different things, and this is the
        # whole of the bug it replaces. The ALLOCATION stores the year's level
        # beside the base it grew from, so its growth is the difference. The
        # DMC column does not: `target_deposits_value` and
        # `target_asset_growth_value` are ALREADY growth targets, never
        # balances. Subtracting an allocation base from a DMC growth mixes two
        # sources that were never the same quantity, and on Faith Muthinja's
        # card it produced a deposits target of -682,993,663.92 - against
        # which an actual of -14,450,155.80 scored 120%, rewarding her for
        # shrinking the book.
        #
        # So the subtraction is gated on the target being a level. A DMC
        # growth is prorated exactly as it stands.
        growth_target = None
        if (mapping.kpi_code in GROWTH_PRORATED and fy_target is not None
                and target_is_a_level):
            base_level = allocation_bases.get(mapping.kpi_code)
            if base_level is not None:
                growth_target = fy_target - base_level

        # A threshold holds all year; everything else is sliced to the date
        # its own actual is as at.
        #
        # A growth-measured line slices its GROWTH. The warehouse hands these
        # lines a movement as the actual, and a movement scored against a
        # balance can only come out at nought - see GROWTH_PRORATED, which
        # carries the workbook arithmetic this matches to the cent.
        full_year = mapping.kpi_code in FULL_YEAR_TARGETS
        to_slice = fy_target if growth_target is None else growth_target
        # WHICH DATE THE TARGET IS SLICED TO.
        #
        # A live card slices each line to the date that line's own actual is
        # as at. That is the desk's rule and it is what the eight real cards
        # were calibrated against - a figure that is three weeks old must not
        # be judged against a target that assumes today.
        #
        # A card for a NAMED MONTH slices every line to that month's end,
        # because a "YTD target for September" is a property of September and
        # not of whichever feed happened to answer. Per-line dates here
        # produced nonsense on Abed Lelgo's September card, and the arithmetic
        # says so to the shilling:
        #
        #   Loan Loss      -1,380,571 x 1 Jul 2025  =   -693,997   (6.0/12)
        #                  should be   x 30 Sep 2026 = -1,035,428   (9.0/12)
        #   VIC Premiums   12,223,177 x 15 Oct 2026 =  9,660,253
        #                  should be   x 30 Sep 2026 =  9,167,383
        #   Net Loan Disb  780,000,000 x 22 Oct 2026 = 631,129,032
        #                  should be   x 30 Sep 2026 = 585,000,000
        #
        # The loan-loss feed stops at July 2025, so its target was cut to half
        # a year on a card claiming three quarters of one - and the line then
        # scored 120%. The two October dates sliced a September target to
        # October. At a month end with current feeds the two rules give the
        # same answer, which is why the calibration never saw this.
        slice_to = as_at if as_at else line_as_at
        ytd_target = (to_slice if full_year
                      else prorate_to(to_slice, slice_to,
                                      counted=source.counted,
                                      since=person.started))

        # The missing TARGET is reported ahead of a failed read, because a line
        # with no target cannot be scored whatever the actual turns out to be,
        # and because the two are fixed by different people: a missing target
        # column is the DMC load, a failed read is the warehouse.
        # A target the card states as a rate on one of this person's own
        # figures, where that figure could not be read. Reported ahead of the
        # DMC column, because the column is not what is missing: naming the
        # DMC load here would send somebody to add a column that was never
        # going to carry this line.
        # rate_basis and base_name are settled above, before the ladder.
        base_missing = (fy_target is None and rate_basis
                        and mapping.kpi_target is not None
                        and line_bases.get(base_name) is None)

        pending = pending_label = ""
        if full_marks:
            # Nothing is pending: the line is settled, and by whom shows in
            # the as-at label.
            pass
        elif source.pending and actual is None:
            pending, pending_label = source.pending, "Not measured here"
        elif base_missing:
            spelt = base_name.replace("_", " ")
            pending = (
                f"Your card sets this line at "
                f"{float(mapping.kpi_target) * 100:.0f}% of your {spelt}, and "
                f"that figure could not be read"
                + (f": {base_problems[base_name]}." if base_name in base_problems
                   else ".")
                # The fix, named. The base falls back to the workbook's
                # Summary Allocation sheet whenever the warehouse has none,
                # and the reason a card still shows this is almost always
                # that the workbook has not been loaded on this server.
                + " Your figure is also on the scorecard workbook's Summary "
                  "Allocation sheet: Administration loads it under Scorecards "
                  "→ Figures to load → Load the scorecard workbook, and this "
                  "line then works from it.")
            pending_label = "No base to work from"
        elif field and target_problem:
            # The exception text is kept in ``diagnostic`` for whoever has to
            # fix it, and off the card. A Postgres error on somebody's
            # performance record tells them nothing and reads like a fault of
            # theirs.
            pending = ("Your targets could not be read just now. It is being "
                       "looked at - nothing here is a reflection on your "
                       "performance.")
            pending_label = "Targets unavailable"
        elif target_missing:
            # This used to name the warehouse table and ask for a column to be
            # added. True, and the wrong audience: it is on a document the
            # person signs, where a table name reads as a statement about them
            # and gives them nothing they can act on.
            pending = _no_target_reason(from_the_sheet, off_the_sheet)
            pending_label = "No target set"
        elif fy_target is None and former_role and field in targets:
            pending = (f"Your Sales Staff row's figure for this line is your "
                       f"former {former_role[0]} target, and the "
                       f"{' '.join(str(row_role or '').split())}s on the roster "
                       f"are not all given one figure for it: the desk sets it "
                       f"per person, on your row.")
            pending_label = "No target set"
        elif fy_target is None:
            pending = (source.no_target_reason
                       or _no_target_reason(from_the_sheet, off_the_sheet))
            pending_label = "No target set"
        elif unwired:
            pending = ("There is no live source wired for this line yet. The "
                       "figure exists in the business; it is not yet read "
                       "from here.")
            pending_label = "No source yet"
        elif problem and failed:
            # Same again: the reason a read broke belongs with whoever fixes
            # it, not on a scorecard.
            pending = ("This figure could not be read just now. It is being "
                       "looked at - nothing here is a reflection on your "
                       "performance.")
            pending_label = "Temporarily unavailable"
        elif problem:
            # Not a fault - the figure honestly is not there, and the reason
            # says which piece is missing.
            pending = f"No figure for this line: {str(problem).rstrip('.')}."
            # Any line takes the figure the desk's actuals template carries
            # for it, so name that route where the line has a sheet in it.
            sheet = (named[mapping.kpi_code].actuals_sheet
                     if mapping.kpi_code in named else "")
            if sheet:
                pending += (f" The desk's actuals template carries this line "
                            f"on its {sheet} sheet: loading it under "
                            f"Scorecards → Figures to load fills this line.")
            pending_label = "No figure yet"
        elif actual is None:
            pending = "The warehouse has no figure for this line yet."
            pending_label = "No figure yet"

        base_is_zero = ""
        # Both labels mean the same thing here: a rate line whose base is
        # missing says "No base to work from" (Asset Growth), a rule line "No
        # target set" (Income Contribution).
        if pending_label in ("No target set", "No base to work from"):
            rule = OFF_SHEET_RULES.get(source.actual_key)
            key_ = rule[0] if rule else (base_name if rate_basis else "")
            if key_ in zero_bases or str(base_problems.get(key_) or "").startswith(
                    ZERO_BASE_ANSWERS):
                base_is_zero = (zero_bases.get(key_)
                                or base_problems.get(key_) or "the base is zero")
        if pending_label == "No target set" and off_the_sheet:
            # Off the sheet, the base is measured on the allocated portfolio:
            # say why that could not be done, not only where the sheet is.
            rule = OFF_SHEET_RULES.get(source.actual_key)
            base_key = rule[0] if rule else (base_name if rate_basis else "")
            if base_key and base_problems.get(base_key):
                pending += (f" Measured on the customers allocated to you "
                            f"instead, it could not be set: "
                            f"{base_problems[base_key]}.")

        if full_marks:
            # Full marks, not 120%. The instruction is "give full marks",
            # which is the target met - not the target beaten.
            score = 1.0
        else:
            # This role's own cap wins where it has one. The cap is per role,
            # not per KPI: Faith Muthinja's Ultimate RM card scores VIC
            # Premiums at 200.0% where Abed Lelgo's Commercial RM card caps
            # the same measure at 120%.
            cap = getattr(mapping, "score_cap", None) or source.cap
            score = None if pending else score_for(
                actual, ytd_target, source.higher_is_better,
                threshold=source.threshold, cap=cap, band=source.band)
        weighted = None if score is None else weight * score
        if weighted is not None:
            total += weighted
            live_lines += 1
            scored_weight += weight
        elif base_is_zero:
            # The base was read on the person's own book and is zero: the
            # bank's rule sets no target, so the line is not applicable and
            # the card is scored on the rest of its weight - the workbook
            # cards' rule (Jackson Nyawa), now on every card.
            na_weight += weight
            na_names.append(mapping.kpi_code)
            pending = (f"Not applicable: {base_is_zero}, so the bank's rule sets "
                       f"no target on this line. The card is scored on the rest "
                       f"of its weight.")
            pending_label = "Not applicable"
        else:
            pending_lines += 1
            unscored_weight += weight

        name = mapping.mapping_category or "Other"
        if name not in seen:
            seen[name] = {"perspective": name, "weight": 0.0, "lines": []}
            perspectives.append(seen[name])
        seen[name]["weight"] += weight
        seen[name]["lines"].append({
            "kpi_order": mapping.kpi_order,
            "kpi_code": mapping.kpi_code,
            "kpi_name": (named[mapping.kpi_code].kpi_name
                         if mapping.kpi_code in named
                         else mapping.kpi_code.replace("_", " ").title()),
            # This role's own wording first. One feed is read by several
            # roles against different numbers - CASA is "open 4 funded
            # accounts" on one card and "30 a day" on another - and the KPI's
            # own description is whichever role happened to be seeded first.
            "measure_of_success": (
                getattr(mapping, "kpi_description", "")
                or (named[mapping.kpi_code].kpi_description
                    if mapping.kpi_code in named else "")),
            "weight": weight,
            "ytd_target": ytd_target,
            # The year's figure as the roster holds it, beside the pro-rated
            # one, and the column it came from. A target an order of magnitude
            # out then shows on the card instead of silently capping the score
            # at 120% and being presented as an achievement.
            "annual_target": fy_target,
            # The "2025 FY" and "GROWTH" columns on the bank's own card.
            # Known only where the card states the target as a rate on one of
            # the person's own prior-year figures - "grow by 21% of the Dec
            # book" - which is the only place this platform holds a prior
            # year. Blank elsewhere, exactly as it is blank on most lines of
            # the printed card, rather than filled with a guess.
            "prior_year": (line_bases.get(base_name)
                           if (rate_basis and base_name)
                           else allocation_bases.get(mapping.kpi_code)),
            # The sheet's "GROWTH" column, where the line is measured as a
            # growth and the target therefore IS the growth.
            "growth_target": growth_target,
            # A rate on a base: annual_target is then the GROWTH (rate x
            # base) and prior_year the base - what the workbook card needs
            # to put each figure in the right cell.
            "target_is_rate": bool(rate_basis and base_name),
            # Read and zero (the customers allocated had no December loan
            # book / no income last year): not applicable, not a failure.
            "base_is_zero": base_is_zero,
            "base_key": ((OFF_SHEET_RULES.get(source.actual_key) or ("",))[0]
                         or (base_name if rate_basis else "")),
            "target_rate": (float(mapping.kpi_target)
                            if rate_basis and mapping.kpi_target is not None else None),
            "target_field": field,
            "target_source": target_how,
            "full_year_target": full_year,
            "ytd_actual": actual,
            # What the warehouse read, where a loaded figure overrode it and
            # the two disagreed. Kept so a disagreement can be seen and
            # chased rather than silently resolved; blank whenever they
            # agree, or when only one of them had a figure at all.
            "warehouse_said": warehouse_said,
            "score": score,
            "weighted_score": weighted,
            "as_at": as_at_label,
            "as_at_date": line_as_at.isoformat() if line_as_at else None,
            "higher_is_better": source.higher_is_better,
            # So the card can say why a line is at exactly 100% with no
            # figure beside it, instead of looking like a bug.
            "full_marks_rule": full_marks,
            "score_cap": getattr(mapping, "score_cap", None) or source.cap,
            "pending": pending,
            "pending_label": pending_label,
            # What actually went wrong, for whoever has to fix it. Separate
            # from ``pending`` so the person's own card and the signed
            # download can stay free of table names and SQL while the
            # Administration screens keep the detail.
            "diagnostic": (problem if (failed and problem)
                           else (target_problem if (field and target_problem)
                                 else "")),
        })

    return {
        "has_card": True,
        "live": True,
        "staff": {
            "sales_code": sales_code,
            "name": person.name,
            "title": (role.role_name if role else role_code),
            "role_code": role_code,
            "branch": person.branch,
            "team_leader": person.team_leader,
            # Which of the three rosters answered, so a card can be traced to
            # the list it came off.
            "roster": person.roster,
            # When they started the role, for somebody who has not held it all
            # year. On the card so a target that looks small can be explained
            # rather than queried: it is smaller because they have been here
            # for part of the year.
            "started": (person.started.isoformat()
                        if person.started else None),
        },
        # The month the card is FOR, which for a past month is not today.
        # One fact, said once. See allocated_customers.
        "book": {
            "customers": book_size,
            "note": ("" if book_size != 0 else
                     f"No customers are allocated to {sales_code} in "
                     f"retail_allocated_portfolio. Every line below that "
                     f"measures a book - balances, active customers, "
                     f"drawdowns, turnaround, property - reads empty because "
                     f"there is no book to measure, not because a feed is "
                     f"broken. Allocation is maintained under Management "
                     f"→ Portfolio Allocations."),
        },
        # The month the card is FOR. ``as_at`` is the parameter, and nothing
        # above may reassign it - see ``line_as_at`` in the loop.
        "period": {"label": (as_at or datetime.date.today())
                   .strftime("%B %Y"),
                   "as_at": (as_at.isoformat() if as_at else None)},
        "target_source": target_table,
        # Lines not applicable by the bank's rule are out, and the rest of
        # the weight is brought back to 100%, as the workbook cards do.
        "performance_score": round(total / (1 - na_weight) if 0 < na_weight < 1
                                   else total, 4),
        "not_applicable_weight": round(na_weight, 4),
        "not_applicable": (f"Not applicable: {', '.join(na_names)} "
                           f"({na_weight:.1%} of the weight) - the base these "
                           f"lines grow is zero on your own book, so the bank's "
                           f"rule sets no target. The card is scored on the other "
                           f"{1 - na_weight:.1%} of its weight, brought back to "
                           f"100%." if na_names else ""),
        "scored_lines": live_lines,
        "pending_lines": pending_lines,
        # What the score is actually out of. ``performance_score`` is left
        # exactly as it was - a raw sum over the lines that scored, which is
        # what the workbook totals too - and these say what that sum could
        # have reached, so nobody reads a 65.66% as a 65.66% out of 100 when
        # an eighth of the weight was never on offer.
        "scored_weight": round(scored_weight, 4),
        "unscored_weight": round(unscored_weight, 4),
        "perspectives": perspectives,
    }
