"""HFDI (properties) cards for the month still open, from the properties
desk's own report sources.

The desk's figures come from datawarehouse-etls ``hfcb_properties_reports``
(group_synergies_report.py and its siblings). People are matched to their
sales code through ``hfdi_employee_data`` (sales_code, staff_name, active) -
the table those reports join every source on - by their name's words, only
where exactly one employee row carries them.

A sheet goes live the way IB deposit growth does: the person's figure is the
desk's own figure for its closed month plus the change in the report's source
since. For each sheet the candidate rules below (each read off the report) are
run for the month before the desk's and the desk's month; the first whose
change gives the desk's own change for every person the desk scored, within
TOLERANCE, is the one used. A sheet no rule reproduces keeps the desk's figure.

Sources (group_synergies_report.py):
* bancassurance_sale - insurance_policies, exact repeats dropped (R-number,
  start date, policy, product, amounts, seller, code), its two code fixes (Mary Mungai -> MM4251, Lucy Ngima Maina's
  policy -> AMM3550), paid premiums by starting month;
* bank_accounts / accounts_deposits - daily_sales_accounts_with_cto opened
  this year by sale_code, "Funded" when bal > 0 or account_cto > 0;
* mortgage_sale - iapply_loan_approvals_data_dump by seller_code: approved
  when the approved amount is above 0 with an approval date (offer letter,
  else drawdown initiation) and not cancelled.
"""
from __future__ import annotations

import datetime

TOLERANCE = 0.005
_DATE = "CASE WHEN {c}::text ~ '^[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}' THEN {c}::text::date END"


def _rows(sql, params):
    from django.db import connection, transaction

    with transaction.atomic(), connection.cursor() as cur:
        cur.execute("SET LOCAL statement_timeout = 120000")
        cur.execute(sql, params)
        return cur.fetchall()


def _merge(a, b):
    """Two {key: [12 months]} added."""
    out = {k: list(v) for k, v in a.items()}
    for k, v in b.items():
        out[k] = [x + y for x, y in zip(out.get(k, [0.0] * 12), v)]
    return out


def _monthly(rows):
    """[(code, date, value)] → {CODE: [ytd Jan..Dec]}."""
    out = {}
    for code, when, value in rows:
        if not code or not isinstance(when, datetime.date):
            continue
        months = out.setdefault(str(code).strip().upper(), [0.0] * 12)
        for m in range(when.month, 13):
            months[m - 1] += float(value or 0)
    return out


# ── the report's sources, as candidate rules ───────────────────────────────

def employee_codes():
    """The active hfdi_employee_data sales codes, upper case - the report's
    employee map (load_employee_map keeps active rows only)."""
    return {str(c).strip().upper() for c, active in _rows(
        "SELECT sales_code, active FROM hfdi_employee_data", [])
        if c and str(active).strip().lower() in ("1", "true", "yes", "y")}


def resolve_partial_codes(codes, employees, digits=4):
    """group_synergies_report.resolve_partial_codes: a code that is not an
    employee's (e.g. "3561") becomes the one employee sales code ending in the
    same four digits (EWK3561); digits shared by several codes are left alone.
    → {raw code: resolved code} for the codes it changes."""
    import re

    ends = {}
    for e in employees:
        m = re.search(r"(\d{%d})$" % digits, e)
        if m:
            ends.setdefault(m.group(1), []).append(e)
    partial = {k: v[0] for k, v in ends.items() if len(v) == 1}
    out = {}
    for raw in codes:
        code = re.sub(r"\.0+$", "", str(raw or "").strip().upper())
        if code and code not in employees and code in partial:
            out[raw] = partial[code]
    return out


def insurance_paid(year):
    code = ("CASE WHEN LOWER(c.sales_person) LIKE '%%mary mungai%%' THEN 'MM4251' "
            "WHEN LOWER(c.insured) LIKE '%%lucy ngima maina%%' THEN 'AMM3550' ELSE c.code END")
    sql = f"""
        WITH cte AS (
            SELECT *, ROW_NUMBER() OVER (PARTITION BY r_number, starting_date, policy_no, product, premiums, paid, sales_person, code
                                         ORDER BY id DESC) AS rn
            FROM insurance_policies)
        SELECT UPPER(TRIM(({code}))), {_DATE.format(c='c.starting_date')},
               COALESCE(NULLIF(TRIM(c.paid::text), ''), '0')::numeric
        FROM cte c WHERE c.rn = 1 AND c.year::text = %s"""
    rows = _rows(sql, [str(year)])
    fixed = resolve_partial_codes({r[0] for r in rows}, employee_codes())
    return _monthly([(fixed.get(c, c), when, v) for c, when, v in rows])


def _accounts(year, funded, value):
    sql = f"""
        SELECT UPPER(TRIM(sale_code::text)), {_DATE.format(c='acc_open_date')},
               {'COALESCE(bal, 0)' if value == 'bal' else '1'}
        FROM daily_sales_accounts_with_cto
        WHERE {_DATE.format(c='acc_open_date')} >= %s AND {_DATE.format(c='acc_open_date')} < %s
          {"AND (COALESCE(bal, 0) > 0 OR COALESCE(account_cto, 0) > 0)" if funded else ""}"""
    return _monthly(_rows(sql, [datetime.date(year, 1, 1), datetime.date(year + 1, 1, 1)]))


def _loans(year, value):
    approval = (f"COALESCE({_DATE.format(c='offer_letter_generation')}, "
                f"{_DATE.format(c='drawdown_initiation_credit')})")
    sql = f"""
        SELECT seller, approved_on, {'amount' if value == 'amount' else '1'} FROM (
            SELECT application_id, UPPER(TRIM(MAX(seller_code::text))) AS seller,
                   MIN({approval}) AS approved_on,
                   MAX(CASE WHEN TRIM(amount_approved::text) ~ '^-?[0-9]+([.][0-9]+)?$'
                            THEN TRIM(amount_approved::text)::numeric ELSE 0 END) AS amount,
                   BOOL_OR(LOWER(COALESCE(status_to::text, '')) LIKE '%%cancelled%%') AS cancelled
            FROM iapply_loan_approvals_data_dump
            WHERE {_DATE.format(c='creation_date')} >= %s
            GROUP BY application_id) a
        WHERE amount > 0 AND approved_on IS NOT NULL AND NOT cancelled"""
    return _monthly(_rows(sql, [datetime.date(year, 1, 1)]))


def project_sales(year, own, value=False):
    """seller_summary_report.py, Seller Summary - Sales: units in the year's
    pipeline (a sale month this year; or no sale month, booked this year and
    Booked/Sold), in the month of the sale (else the booking), for Property
    Advisors by staff_name - their PF through employee_table (exit = 0)
    joined to hfdi_employee_data on PF; own project = the unit's project is
    their primary_project, cross = any other. Keyed by PF (the Master's
    staff_id). ``value``: unit_value summed instead of units counted."""
    sql = f"""
        WITH staff AS (
            SELECT FLOOR(e.staff_id::numeric)::bigint AS pf, e.name AS staff_name,
                   h.primary_project, h.staff_role
            FROM employee_table e
            LEFT JOIN hfdi_employee_data h
                   ON FLOOR(h.staff_pf_number::numeric) = FLOOR(e.staff_id::numeric)
            WHERE e.exit = 0),
        units AS (
            SELECT s.project_name, s.staff_name, s.unit_status, s.unit_value,
                   {_DATE.format(c='s.sale_month')} AS sold, {_DATE.format(c='s.booking_date')} AS booked
            FROM hfdi_projects_inventory_sales_data s)
        SELECT st.pf::text, COALESCE(u.sold, u.booked),
               {'COALESCE(u.unit_value, 0)' if value else '1'}
        FROM units u JOIN staff st ON st.staff_name = u.staff_name
        WHERE st.staff_role = 'Property Advisor'
          AND (u.project_name = st.primary_project) = %s
          AND (EXTRACT(YEAR FROM u.sold) = %s
               OR (u.sold IS NULL AND EXTRACT(YEAR FROM u.booked) = %s
                   AND u.unit_status IN ('Booked', 'Sold')))"""
    return _monthly(_rows(sql, [own, year, year]))


project_sales.by_pf = True


def _by_pf(fn):
    fn.by_pf = True
    return fn


def _by_name(fn):
    """Keyed on the person's name words (the CRM reports carry staff_name)."""
    fn.by_name = True
    return fn


def _level(fn):
    """A rate, average or share: the month's figure is the source's own, not
    the desk's figure plus a change. Proven on the desk's month directly."""
    fn.level = True
    return fn


def _name_key(name):
    from .live_scorecard import name_tokens

    return frozenset(name_tokens(name))


def _month_ends(year):
    import calendar

    return [datetime.date(year, m, calendar.monthrange(year, m)[1]) for m in range(1, 13)]


# ── The Weighted Sales Dashboard: weighted_sales_report.py ───────────────────
# The desk's per-staff source for the Property Advisor card's sales, leads,
# follow-ups, accounts, loans and premiums (calculate_property_advisor_
# performance): each KPI a monthly pivot by staff_name, every source merged on
# to the staff map - hfdi_employee_data rows with staff_unit 'Property Sales'
# and a role the report has KPIs for (calculate_staff_mapping).

_WS_ROLES = ("property_advisor", "team_leader", "sales_manager")

#: ASSIGNMENT_HISTORY_JSON staff_assignments: the seller's primary project as
#: of the sale date, where it differed from today's (dates inclusive).
_WS_POSTINGS = [
    ("Jedidah Mwangi", "Ngong Town", datetime.date(2026, 1, 1), datetime.date(2026, 1, 31)),
    ("Purity Muthoni", "Ngong Town", datetime.date(2026, 1, 1), datetime.date(2026, 1, 31)),
    ("Jedidah Mwangi", "Ngong Town", datetime.date(2026, 2, 1), datetime.date(2026, 2, 28)),
    ("Purity Muthoni", "Ngong Town", datetime.date(2026, 2, 1), datetime.date(2026, 2, 28)),
]


def _ws_staff():
    """The report's staff map → [(staff_name, is property advisor, primary
    project, sales code)], one entry per hfdi_employee_data row - a merge on
    it repeats a row for a name or code the table carries twice, as pandas
    does in the report."""
    import re

    out = []
    for name, role, project, code, unit in _rows(
            "SELECT staff_name, staff_role, primary_project, sales_code, staff_unit "
            "FROM hfdi_employee_data", []):
        if str(unit or "") != "Property Sales":
            continue
        if str(role or "").lower().replace(" ", "_") not in _WS_ROLES:
            continue
        pa = bool(re.match(r"^\s*property\s+advisor\s*$", str(role or ""), re.I))
        out.append((name, pa, project, code))
    return out


def _ws_posting(name, project, when):
    for who, p, start, end in _WS_POSTINGS:
        if who == name and start <= when <= end:
            return p
    return project


def ws_sales(year, own=None, value=False):
    """Primary project sales (own=True), project cross sales (own=False) and
    sales value (value=True, every project): hfdi_weighted_dashboard_sales_data
    by sale_month, property advisors only, own = the unit's project is the
    seller's primary project as of the sale."""
    staff = {}
    for name, pa, project, _code in _ws_staff():
        staff.setdefault(name, []).append((pa, project))
    rows = []
    for name, project, unit, sold, worth in _rows(
            f"SELECT staff_name, project_name, unit_name, {_DATE.format(c='sale_month')}, "
            f"COALESCE(unit_value, 0) FROM hfdi_weighted_dashboard_sales_data", []):
        if not isinstance(sold, datetime.date) or sold.year != year:
            continue
        for pa, primary in staff.get(name, []):
            if not pa:
                continue
            match = project == _ws_posting(name, primary, sold)
            if own is not None and match != own:
                continue
            if value:
                rows.append((_name_key(name), sold, float(worth or 0)))
            elif unit is not None:
                rows.append((_name_key(name), sold, 1))
    return _monthly_keyed(rows)


def _monthly_keyed(rows):
    """[(key, date, value)] → {key: [ytd Jan..Dec]} (keys need not be text)."""
    out = {}
    for key, when, value in rows:
        if key and isinstance(when, datetime.date):
            months = out.setdefault(key, [0.0] * 12)
            for m in range(when.month, 13):
                months[m - 1] += float(value or 0)
    return out


def _ws_authored(table, id_col, year):
    """own_leads / leads_followup: id_col counted per staff_name by the
    month of date_authored (the row's own date)."""
    staff = {}
    for name, *_rest in _ws_staff():
        staff[name] = staff.get(name, 0) + 1
    rows = []
    for name, ident, when in _rows(
            f"SELECT staff_name, {id_col}, {_DATE.format(c='date_authored')} FROM {table}", []):
        if ident is None or not isinstance(when, datetime.date) or when.year != year:
            continue
        rows.extend([(_name_key(name), when, 1)] * max(1, staff.get(name, 0)))
    return _monthly_keyed(rows)


def ws_leads(year):
    return _ws_authored("hfdi_weighted_dashboard_leads_data", "in_id", year)


def ws_followups(year):
    return _ws_authored("hfdi_weighted_dashboard_leads_followup_data", "fp_id", year)


def _ws_by_code(rows):
    """[(sales code, date, value)] merged on the staff map's sale_code →
    property advisors' {name key: [ytd]}."""
    staff = {}
    for name, pa, _project, code in _ws_staff():
        if pa and code is not None:
            staff.setdefault(str(code), []).append(name)
    return _monthly_keyed([(_name_key(name), when, value)
                           for code, when, value in rows
                           for name in staff.get(str(code or ""), [])])


def ws_accounts(year):
    """Bank accounts: daily_sales_accounts_with_cto for the codes of active
    property advisors, team leaders and sales managers (the report's query),
    spaces taken out of sale_code, Funded (bal > 0 or account_cto > 0),
    counted by the month the account opened."""
    rows = _rows(
        f"SELECT REPLACE(sale_code::text, ' ', ''), {_DATE.format(c='acc_open_date')}, "
        f"COALESCE(bal, 0), COALESCE(account_cto, 0) FROM daily_sales_accounts_with_cto "
        f"WHERE sale_code IN (SELECT sales_code FROM hfdi_employee_data WHERE active = 1 "
        f"AND staff_role IN ('Property Advisor', 'Team Leader', 'Sales Manager'))", [])
    return _ws_by_code([(code, when, 1) for code, when, bal, cto in rows
                        if isinstance(when, datetime.date) and when.year == year
                        and (float(bal or 0) > 0 or float(cto or 0) > 0)])


def ws_loans(year):
    """Approved loans: iapply_loan_approvals_data_dump joined to
    hfdi_employee_data on seller_code; approved = an approved amount, an
    approval date (offer letter, else drawdown initiation) and no
    'cancelled' in status_to; counted by the approval month."""
    approval = (f"COALESCE({_DATE.format(c='l.offer_letter_generation')}, "
                f"{_DATE.format(c='l.drawdown_initiation_credit')})")
    rows = _rows(
        f"SELECT TRIM(l.seller_code::text), {approval}, l.amount_approved::text, "
        f"LOWER(COALESCE(l.status_to::text, '')) FROM iapply_loan_approvals_data_dump l "
        f"JOIN hfdi_employee_data hed ON hed.sales_code = l.seller_code", [])
    out = []
    for code, when, amount, status in rows:
        try:
            approved = float(str(amount).strip()) if amount not in (None, "") else 0.0
        except ValueError:
            approved = 0.0
        if "cancelled" in status or not approved or not isinstance(when, datetime.date):
            continue
        if when.year == year:
            out.append((code, when, 1))
    return _ws_by_code(out)


def ws_insurance(year):
    """Insurance: insurance_policies, exact repeats dropped, the report's two
    code fixes, this year's policies on HFCB-Properties branches or an
    hfdi_employee_data code, spaces out of the code, paid premiums summed by
    the month the policy started."""
    code = ("CASE WHEN LOWER(c.sales_person) LIKE '%%mary mungai%%' THEN 'MM4251' "
            "WHEN LOWER(c.insured) LIKE '%%lucy ngima maina%%' THEN 'AMM3550' ELSE c.code END")
    rows = _rows(f"""
        WITH cte AS (
            SELECT *, ROW_NUMBER() OVER (PARTITION BY r_number, starting_date, policy_no, product,
                                         premiums, paid, sales_person, code ORDER BY id DESC) AS rn
            FROM insurance_policies)
        SELECT REPLACE(({code})::text, ' ', ''), {_DATE.format(c='c.starting_date')},
               COALESCE(NULLIF(TRIM(c.paid::text), ''), '0')::numeric
        FROM cte c LEFT JOIN hfdi_employee_data hed ON hed.sales_code = ({code})
        WHERE c.rn = 1 AND c.year::text >= %s
          AND (LOWER(c.branch) LIKE '%%hfdi%%' OR LOWER(c.branch) LIKE '%%proper%%'
               OR hed.sales_code IS NOT NULL)""", [str(year)])
    return _ws_by_code([(c, when, v) for c, when, v in rows
                        if isinstance(when, datetime.date) and when.year == year])


# ── AHB (affordable housing) sales: afh_applications.py ──────────────────────

def afh_applications(year):
    """The AFH Applications report's count per seller, by month: one row per
    applicant (latest timestamp, then highest deposit), this year, cancelled
    and declined left out (live_scorecard._afh_counted_applications, ported
    from the report), credited on lower(afh_name) = lower(assisted_by) to the
    afh_seller_mapping row's staff_id - the PF, the Master's staff_id."""
    from apps.hfdi.models import AFHSellerMapping

    from .live_scorecard import _afh_counted_applications

    owners = {}
    for staff_id, afh_name in AFHSellerMapping.objects.values_list("staff_id", "afh_name"):
        sid = str(staff_id or "").strip()
        sid = sid[:-2] if sid.endswith(".0") else sid
        if sid and afh_name:
            owners.setdefault(str(afh_name).strip().lower(), set()).add(sid.upper())
    rows = []
    for by, _price, when in _afh_counted_applications(year, with_dates=True):
        for sid in owners.get(by.strip(), ()):
            rows.append((sid, when, 1))
    return _monthly(rows)


# ── CRM leads: crm_customers_daily_report.py / followups_tat_report.py ───────

def _leads_by_staff(year):
    """hfdi_crm_leads_data, as crm_customers_daily_report counts leads: one
    per row, dated date_authored → {name key: {in_id: date}} for this year."""
    out = {}
    for in_id, staff, when in _rows(
            f"SELECT in_id, staff_name, {_DATE.format(c='date_authored')} "
            f"FROM hfdi_crm_leads_data", []):
        if isinstance(when, datetime.date) and when.year == year and staff:
            out.setdefault(_name_key(staff), {})[in_id] = when
    return out


def own_leads(year):
    """Leads generated: CRM leads by staff_name, month of date_authored."""
    return {k: _monthly_one(v.values()) for k, v in _leads_by_staff(year).items()}


def _monthly_one(dates):
    months = [0.0] * 12
    for d in dates:
        for m in range(d.month, 13):
            months[m - 1] += 1
    return months


def leads_conversion(year):
    """The CRM daily report's conversion (clients ÷ leads, both year to date:
    clients by client_creation_date, leads by date_authored), per staff - a
    client credited to the staff_name of the lead it came from (lead_id ->
    in_id). The report states the rate for the bank only; per staff is the
    same ratio, so it is a candidate that must reproduce the desk's figure."""
    leads = _leads_by_staff(year)
    owner = {in_id: k for k, ids in leads.items() for in_id in ids}
    clients = {}
    for lead_id, when in _rows(
            f"SELECT lead_id, {_DATE.format(c='client_creation_date')} "
            f"FROM hfdi_crm_project_clients_data", []):
        k = owner.get(lead_id)
        if k is not None and isinstance(when, datetime.date) and when.year == year:
            clients.setdefault(k, []).append(when)
    out = {}
    for k, ids in leads.items():
        lead_ytd = _monthly_one(ids.values())
        won = _monthly_one(clients.get(k, []))
        out[k] = [(w / n) if n else None for w, n in zip(won, lead_ytd)]
    return out


_FOLLOWUPS_MEMO = {}


def _followups(year):
    """The follow-up figures, worked out once per five minutes: the follow-ups
    line and the four TAT readers all read them."""
    import time

    hit = _FOLLOWUPS_MEMO.get(year)
    if hit and time.monotonic() - hit[0] < 300:
        return hit[1]
    value = _followups_fresh(year)
    _FOLLOWUPS_MEMO[year] = (time.monotonic(), value)
    return value


def _followups_fresh(year):
    """followups_tat_report.py steps 2-6 over
    hfdi_weighted_dashboard_leads_followup_data → {name key: {month: {...}}}
    with the report's per-staff-month figures: followups (fp_id count),
    avg_tat_hrs (mean gap since the lead's previous follow-up, the first 0),
    avg_tat_first (mean over each lead's first two follow-ups of the time
    since the lead's first). The month is the LEAD's first follow-up month."""
    rows = _rows("SELECT lead_id, fp_id, staff_name, date_authored::text "
                 "FROM hfdi_weighted_dashboard_leads_followup_data", [])
    by_lead = {}
    for lead, fp, staff, when in rows:
        at = None
        if when:
            try:
                at = datetime.datetime.fromisoformat(str(when).strip()[:19])
            except ValueError:
                at = None
        by_lead.setdefault(lead, []).append((at, fp, staff))
    acc = {}
    for lead, items in by_lead.items():
        dated = sorted((x for x in items if x[0] is not None), key=lambda x: x[0])
        if not dated:
            continue
        first = dated[0][0]
        if first.year != year:
            continue
        m = first.month
        prev = None
        for rank, (at, fp, staff) in enumerate(dated, start=1):
            gap = ((at - prev).total_seconds() / 3600) if prev else 0.0
            prev = at
            s = acc.setdefault(_name_key(staff), {}).setdefault(
                m, {"followups": 0, "tat": [], "first": []})
            if fp is not None:
                s["followups"] += 1
            s["tat"].append(gap)
            if rank <= 2:
                s["first"].append((at - first).total_seconds() / 3600)
        for at, fp, staff in items:          # undated rows: counted, no gap
            if at is None:
                s = acc.setdefault(_name_key(staff), {}).setdefault(
                    m, {"followups": 0, "tat": [], "first": []})
                if fp is not None:
                    s["followups"] += 1
                s["tat"].append(0.0)
    return acc


def leads_followups(year):
    """Number of follow-ups, year to date (followups_tat_report summary)."""
    out = {}
    for k, months in _followups(year).items():
        series = [0.0] * 12
        for m, s in months.items():
            for i in range(m, 13):
                series[i - 1] += s["followups"]
        out[k] = series
    return out


def _tat_series(field, ytd):
    def fn(year):
        out = {}
        for k, months in _followups(year).items():
            series = []
            for m in range(1, 13):
                pool = [v for mm, s in months.items() if (mm <= m if ytd else mm == m)
                        for v in s[field]]
                series.append(sum(pool) / len(pool) if pool else None)
            out[k] = series
        return out
    return fn


# ── People and Culture: HR's training return and Aruti's leave report ────────

def training_hours(year):
    """Training hours by PF, from the training return (training.ytd_hours'
    rows), by the month they were earned."""
    from .models import ScTrainingReturn

    return _monthly([(str(pf).strip(), month, hours) for pf, month, hours in
                     ScTrainingReturn.objects.filter(month__year=year)
                     .exclude(staff_pf="").values_list("staff_pf", "month", "hours")])


def leave_share(year):
    """Leave cleared (taken ÷ available, hr_reports.leave_cleared) at each
    month end, by PF, for the people on hfdi_employee_data."""
    from .hr_reports import leave_cleared

    pfs = {str(p).strip().replace(".0", "") for (p,) in _rows(
        "SELECT staff_pf_number FROM hfdi_employee_data", []) if p is not None}
    ends = _month_ends(year)
    out = {}
    for pf in pfs:
        if pf.isdigit():
            out[pf] = [leave_cleared(pf, end)[0] for end in ends]
    return out


_WS = "weighted sales dashboard"

CANDIDATES = {
    "own_project_sales": [
        (f"primary project sales ({_WS})", _by_name(lambda y: ws_sales(y, own=True))),
        ("own project units in the year's pipeline (seller summary report)",
         _by_pf(lambda y: project_sales(y, True)))],
    "project_cross_sales": [
        (f"project cross sales ({_WS})", _by_name(lambda y: ws_sales(y, own=False))),
        ("other projects' units in the year's pipeline (seller summary report)",
         _by_pf(lambda y: project_sales(y, False)))],
    "sales_value": [
        (f"sales value, every project ({_WS})", _by_name(lambda y: ws_sales(y, value=True))),
        ("own project units' value in the year's pipeline (seller summary report)",
         _by_pf(lambda y: project_sales(y, True, value=True))),
        ("every project's units' value in the year's pipeline (seller summary report)",
         _by_pf(lambda y: _merge(project_sales(y, True, value=True),
                                 project_sales(y, False, value=True))))],
    "bancassurance_sale": [
        (f"paid premiums ({_WS})", _by_name(ws_insurance)),
        ("paid premiums (group synergies report)", insurance_paid)],
    "bank_accounts": [
        (f"funded accounts ({_WS})", _by_name(ws_accounts)),
        ("funded accounts opened (group synergies report)", lambda y: _accounts(y, True, "n")),
        ("accounts opened (group synergies report)", lambda y: _accounts(y, False, "n"))],
    "accounts_deposits": [
        ("balances of funded accounts opened (group synergies report)",
         lambda y: _accounts(y, True, "bal")),
        ("balances of accounts opened (group synergies report)",
         lambda y: _accounts(y, False, "bal"))],
    "mortgage_sale": [
        (f"approved loans ({_WS})", _by_name(ws_loans)),
        ("approved loans (group synergies report)", lambda y: _loans(y, "count")),
        ("approved amount (group synergies report)", lambda y: _loans(y, "amount"))],
    "afh_applications": [("affordable-housing applications (AFH Applications report)",
                          _by_pf(afh_applications))],
    "own_leads": [
        (f"own leads ({_WS})", _by_name(ws_leads)),
        ("CRM leads by staff (CRM customers daily report)", _by_name(own_leads))],
    "leads_followups": [
        (f"leads follow-ups ({_WS})", _by_name(ws_followups)),
        ("follow-ups by staff (follow-ups TAT report)", _by_name(leads_followups))],
    "tat": [
        ("average hours to first follow-up, the month (follow-ups TAT report)",
         _level(_by_name(_tat_series("first", ytd=False)))),
        ("average hours to first follow-up, year to date (follow-ups TAT report)",
         _level(_by_name(_tat_series("first", ytd=True)))),
        ("average hours between follow-ups, the month (follow-ups TAT report)",
         _level(_by_name(_tat_series("tat", ytd=False)))),
        ("average hours between follow-ups, year to date (follow-ups TAT report)",
         _level(_by_name(_tat_series("tat", ytd=True))))],
    "leads_conversion": [("clients ÷ leads, year to date (CRM customers daily report)",
                          _level(_by_name(leads_conversion)))],
    "training": [("training hours (HR training return)", _by_pf(training_hours))],
    "leave_mgt": [("leave cleared (Aruti leave report)", _level(_by_pf(leave_share)))],
}


# ── people ─────────────────────────────────────────────────────────────────

def code_map():
    """{frozenset(name words): SALES CODE} off hfdi_employee_data.

    Every row counts, active or not: the business says the table's "active"
    flag is wrong (Dec 2026), and the Master's own staff_list already decides
    who has a card. Only where one name carries several codes is the flag
    used, to pick the active one; a name still carrying several is left out
    rather than guessed."""
    from .live_scorecard import name_tokens

    seen = {}
    for code, name, active in _rows(
            "SELECT sales_code, staff_name, active FROM hfdi_employee_data", []):
        key = frozenset(name_tokens(name))
        if key and code:
            on = str(active).strip().lower() in ("1", "true", "yes", "y")
            seen.setdefault(key, set()).add((str(code).strip().upper(), on))
    out = {}
    for k, v in seen.items():
        codes = {c for c, _on in v}
        if len(codes) > 1:
            codes = {c for c, on in v if on}
        if len(codes) == 1:
            out[k] = next(iter(codes))
    return out


def hfdi_card_code(code):
    """The staff_id an HFDI card is stored under, for the sales code
    hfdi_employee_data gives the person (by their name's words, one stored
    HFDI card only) → str, or None when the code is not an HFDI one."""
    from django.db import transaction

    from .live_scorecard import name_tokens
    from .models import BoScorecard

    code = str(code or "").strip().upper()
    if not code or code.isdigit():
        return None
    try:
        with transaction.atomic():
            rows = _rows("SELECT staff_pf_number, staff_name FROM hfdi_employee_data "
                         "WHERE UPPER(TRIM(sales_code::text)) = %s", [code])
            if not rows:
                return None
            cards = {(c, n) for c, n in BoScorecard.objects.filter(book="hfdi")
                     .values_list("sales_code", "staff_name")}
    except Exception:  # noqa: BLE001 - no HFDI table here: not an HFDI code
        return None
    # The PF first: hfdi_employee_data carries it and the card is kept under
    # the same staff_id. The name only where the PF finds no card.
    pf = str(rows[0][0] or "").strip().replace(".0", "")
    if pf and any(c == pf for c, _n in cards):
        return pf
    want = frozenset(name_tokens(rows[0][1]))
    hits = {c for c, n in cards if frozenset(name_tokens(n)) == want}
    return next(iter(hits)) if len(hits) == 1 else None


def _person_rows(grid, holder, first):
    """The template row for this person: staff_id in A, else the name in B."""
    for i, row in enumerate(grid[1:], start=1):
        sid = str(row[0]).replace(".0", "").strip() if row and row[0] is not None else ""
        if sid and sid == holder.sales_code:
            return i
    for i, row in enumerate(grid[1:], start=1):
        if len(row) > 1 and str(row[1] or "").strip().lower() == holder.name.strip().lower():
            return i
    return None


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


# ── proof and the live card ────────────────────────────────────────────────

def reader_flags(fn):
    """How a reader is keyed and read, as plain data - the proof is cached,
    and a reader (a lambda or closure) cannot be pickled."""
    return {k: bool(getattr(fn, k, False)) for k in ("by_pf", "by_name", "level")}


def _flag(fn_or_flags, name):
    if isinstance(fn_or_flags, dict):
        return fn_or_flags.get(name, False)
    return getattr(fn_or_flags, name, False)


def source_key(fn, holder, codes):
    """The key a reader's figures are under for this person: the PF (the
    Master's staff_id), the name words, or the hfdi_employee_data sales code.
    ``fn``: the reader or its :func:`reader_flags`."""
    if _flag(fn, "by_pf"):
        return holder.sales_code
    if _flag(fn, "by_name"):
        return _name_key(holder.name) or None
    return codes.get(_name_key(holder.name))


def proof(book, actuals, year):
    """{sheet: (label, monthly-source) or None, "_detail": {sheet: why}} -
    the rule each sheet runs on, chosen on the desk's own change."""
    from . import workbook_cards as wc
    from .live_scorecard import name_tokens

    spec = wc.SPECS[wc.HFDI]
    run = wc.ib_run_month(book)
    first = spec.template_first_month
    people = [h for h in wc.holders(book) if h.sheet in book["cards"]]
    codes = code_map()
    chosen, detail = {}, {}
    for sheet, candidates in CANDIDATES.items():
        grid = actuals.get(sheet) or []
        pairs = []
        for h in people:
            r = _person_rows(grid, h, first)
            if r is None or not run or run < 2:
                continue
            row = grid[r]
            now = row[first + run - 1] if len(row) > first + run - 1 else None
            before = row[first + run - 2] if len(row) > first + run - 2 else None
            if _num(now):
                pairs.append((h, float(now), float(before) if _num(before) else 0.0))
        if not pairs:
            chosen[sheet], detail[sheet] = None, "nobody on it with a figure"
            continue
        chosen[sheet] = None
        tries = []
        for label, fn in candidates:
            level = getattr(fn, "level", False)
            try:
                src = fn(year)
            except Exception as exc:  # noqa: BLE001 - the next rule
                tries.append(f"{label}: not read ({type(exc).__name__}: {str(exc)[:120]})")
                continue
            moved = []
            for h, now, before in pairs:
                key = source_key(fn, h, codes)
                if not key:
                    continue
                series = src.get(key)
                shown = " ".join(sorted(key)) if isinstance(key, frozenset) else key
                if level:
                    # A rate or average: the desk's own month figure against
                    # the source's (a person the source lacks reads None).
                    got = series[run - 1] if series else None
                    moved.append((shown, now, got, now))
                else:
                    series = series or [0] * 12
                    moved.append((shown, now - before,
                                  series[run - 1] - series[run - 2], now))
            if not moved:
                tries.append(f"{label}: nobody on it has a key the source carries")
                continue
            if level:
                bad = [m for m in moved if m[2] is None
                       or abs(m[1] - m[2]) > max(abs(m[1]) * TOLERANCE, 0.0005)]
            else:
                bad = [m for m in moved if abs(m[1] - m[2]) > max(0.5, abs(m[3]) * TOLERANCE)]
            # Every person compared, for hfdi_live_check --detail: (key, the
            # desk's change - or, for a rate, its figure - the source's, the
            # desk's figure).
            detail.setdefault("_rows", {})[f"{sheet} / {label}"] = [
                (k, d, 0.0 if s is None else s, n) for k, d, s, n in moved]
            moving = sum(1 for m in moved if m[1] != 0)
            if not bad and moving:
                chosen[sheet] = (label, src, reader_flags(fn))
                tries.append(f"{label}: its change to {datetime.date(year, run, 1):%b} gives "
                             f"the desk's for all {len(moved)} people ({moving} moved)")
                break
            tries.append(f"{label}: {len(bad)} of {len(moved)} people's change differs"
                         if bad else f"{label}: nobody's figure moved - nothing to prove on")
        # Every rule tried, in order, so a failure behind a later rule shows.
        detail[sheet] = ("\n" + " " * 40).join(tries)
    chosen["_detail"] = detail
    return chosen


def proof_cache_key(year, run):
    # v4: rules carry their reader (name-keyed and rate readers, Dec 2026).
    return f"hfdi_live_proof:v4:{year}:{run}"


def live_hfdi_card(book, actuals, holder, as_at):
    """The open month's HFDI card: proven sheets live, every other line the
    desk's latest figure → a card payload, or None."""
    from django.core.cache import cache

    from . import workbook_cards as wc
    from .live_scorecard import name_tokens
    from .models import BoScorecard

    year, month = as_at.year, as_at.month
    run = wc.ib_run_month(book)
    if not run or month <= run:
        return None
    key = proof_cache_key(year, run)
    found = cache.get(key)
    if found is None:
        found = proof(book, actuals, year)
        cache.set(key, found, 3600)
    first = wc.SPECS[wc.HFDI].template_first_month
    try:
        codes = code_map()
    except Exception:  # noqa: BLE001 - PF- and name-keyed sheets still read
        codes = {}
    filled = {}
    for sheet, grid in actuals.items():
        rows = []
        for row in grid:
            row = list(row) + [None] * max(0, first + 12 - len(row))
            row[first + month - 1] = row[first + run - 1]
            rows.append(row)
        filled[sheet] = rows
    live, live_sheets = [], []
    for sheet, rule in found.items():
        if sheet.startswith("_") or not rule:
            continue
        label, src, fn = rule
        key = source_key(fn, holder, codes)
        if not key:
            continue
        grid = filled.get(sheet) or []
        r = _person_rows(grid, holder, first)
        if r is None or not _num(grid[r][first + run - 1]):
            continue
        if _flag(fn, "level"):
            # A rate or average is the source's own figure for the month.
            value = (src.get(key) or [None] * 12)[month - 1]
            if value is None:
                continue
            grid[r][first + month - 1] = value
        else:
            months = src.get(key) or [0.0] * 12
            grid[r][first + month - 1] = (grid[r][first + run - 1]
                                          + months[month - 1] - months[run - 1])
        live.append(f"{sheet} ({label})")
        live_sheets.append(sheet)
    card = wc.compute(book, filled, holder, month)
    record = BoScorecard(book=wc.HFDI, sales_code=holder.sales_code, staff_pf=holder.pf,
                         staff_name=holder.name, sheet=holder.sheet,
                         branch=str(holder.branch or ""), month=datetime.date(year, month, 1),
                         card=card, total=card.get("total") if wc._num(card.get("total")) else None)
    payload = wc.card_payload(record, asked=as_at)
    when = datetime.date(year, run, 1).strftime("%B")
    if live:
        note = (f"Live: {', '.join(live)} - the desk's {when} figure plus the change in "
                f"the properties report's own source since, each proven on the desk's "
                f"change to {when}. Every other line is the desk's {when} figure until the "
                f"desk's next template.")
    else:
        note = (f"Every line is the desk's {when} figure until the desk's next template: "
                f"no line on this card has a source proven on the desk's own figures yet.")
    payload["coverage_note"] = " ".join(x for x in (payload.get("coverage_note"), note) if x)
    payload["live"] = True
    from .ib_live import relabel

    relabel(payload, live_sheets, when)
    return payload
