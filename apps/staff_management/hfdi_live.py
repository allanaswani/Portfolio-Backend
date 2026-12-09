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
# The desk's per-staff source for the sales, leads, follow-ups, accounts,
# loans and premiums lines. The report scores three roles, each its own way:
#
# * property advisors (calculate_property_advisor_performance) - their own
#   sales, leads, follow-ups, and the accounts/loans/premiums on their code;
# * team leaders (calculate_team_leader_performance) - every sale of the
#   projects they lead, their advisors' cross sales, the value of both, their
#   team's leads and follow-ups, and the accounts/loans/premiums of everyone
#   whose team leader they are (their own included);
# * sales managers (calculate_sales_manager_performance) - the same over the
#   sales manager columns, no leads or follow-ups.
#
# Every source is merged on to the staff map: hfdi_employee_data rows with
# staff_unit 'Property Sales' and a role the report has KPIs for, the sales
# manager being the active project target's for the person's primary project.

_WS_ROLES = ("property_advisor", "team_leader", "sales_manager")

#: ASSIGNMENT_HISTORY_JSON staff_assignments: (staff_name, primary_project,
#: team_leader, sales_manager, from, to) - the posting as of a date, where it
#: differed from today's (dates inclusive; a blank leader credits nobody).
_WS_POSTINGS = [
    ("Jedidah Mwangi", "Ngong Town", "", "Muthoni Kariuki", datetime.date(2026, 1, 1), datetime.date(2026, 1, 31)),
    ("Purity Muthoni", "Ngong Town", "", "Muthoni Kariuki", datetime.date(2026, 1, 1), datetime.date(2026, 1, 31)),
    ("Jedidah Mwangi", "Ngong Town", "Rachael Gatana", "Muthoni Kariuki", datetime.date(2026, 2, 1), datetime.date(2026, 2, 28)),
    ("Purity Muthoni", "Ngong Town", "Rachael Gatana", "Muthoni Kariuki", datetime.date(2026, 2, 1), datetime.date(2026, 2, 28)),
]

#: ASSIGNMENT_HISTORY_JSON project_leadership: (project_name, team_leader,
#: sales_manager, from, to; None = still current).
_WS_PROJECT_LEADS = [
    ("Ngong Town", "", "Muthoni Kariuki", datetime.date(2026, 1, 1), datetime.date(2026, 1, 31)),
    ("Ngong Town", "Rachael Gatana", "Muthoni Kariuki", datetime.date(2026, 2, 1), datetime.date(2026, 6, 30)),
    ("Elizaphan Plaza", "Victor Wanyonyi", "Muthoni Kariuki", datetime.date(2026, 1, 1), datetime.date(2026, 10, 31)),
    ("Elizaphan Plaza", "Rachael Gatana", "Muthoni Kariuki", datetime.date(2026, 11, 1), None),
    ("Villa Kazi - Madison", "Peter Ndeleva", "Ernest Oduor", datetime.date(2026, 1, 1), datetime.date(2026, 8, 31)),
    ("Fahari Residences", "Anthony Mutunga", "Muthoni Kariuki", datetime.date(2026, 9, 1), None),
    ("Mangu Gardens Limited", "Anthony Mutunga", "Muthoni Kariuki", datetime.date(2026, 9, 1), None),
    ("Fahari Residences", "Jane Gitiya", "Mary Mungai", datetime.date(2026, 1, 1), datetime.date(2026, 8, 31)),
    ("Sagana Residences", "Mwihaki Karumba", "Mary Mungai", datetime.date(2026, 1, 1), datetime.date(2026, 8, 31)),
    ("Mangu Gardens Limited", "Anthony Mutunga", "Mary Mungai", datetime.date(2026, 1, 1), datetime.date(2026, 8, 31)),
]


def _as_of(history, key, when):
    """lookup_as_of: the latest-starting history row for ``key`` whose window
    holds ``when`` → its values, or None (no history: keep today's)."""
    hit = None
    for row in history:
        start, end = row[-2], row[-1]
        if row[0] == key and start <= when and (end is None or when <= end):
            if hit is None or start >= hit[-2]:
                hit = row
    return hit[1:-2] if hit else None


def _ws_staff():
    """The report's staff map: one dict per hfdi_employee_data row (a merge
    on it repeats a sale for a name or code the table carries twice, as
    pandas does in the report)."""
    import re

    leads = {}
    for project, sm in _rows(
            "SELECT crm.project_name, t.sales_manager FROM hfdi_performance_target_feedback t "
            "LEFT JOIN hfdi_crm_projects crm ON crm.project_id = t.project_id "
            "WHERE t.is_active = TRUE", []):
        leads.setdefault(project, []).append(sm)
    out = []
    for name, role, project, code, unit, tl, start in _rows(
            "SELECT staff_name, staff_role, primary_project, sales_code, staff_unit, "
            "team_leader, start_date FROM hfdi_employee_data", []):
        if str(unit or "") != "Property Sales":
            continue
        role_key = str(role or "").lower().replace(" ", "_")
        if role_key not in _WS_ROLES:
            continue
        for sm in leads.get(project) or [None]:
            out.append({
                "name": name, "project": project, "code": code, "tl": tl or None, "sm": sm or None,
                "start": start if isinstance(start, datetime.date) else None,
                "pa": bool(re.match(r"^\s*property\s+advisor\s*$", str(role or ""), re.I)),
                "role": role_key})
    return out


def _ws_context():
    """(staff by name, staff by code, leader start dates, project leaders,
    team leaders' names, sales managers' names)."""
    staff = _ws_staff()
    by_name, by_code, starts = {}, {}, {}
    for s in staff:
        by_name.setdefault(s["name"], []).append(s)
        if s["code"] is not None:
            by_code.setdefault(str(s["code"]).replace(" ", ""), []).append(s)
        starts.setdefault(s["name"], s["start"])
    projects = {}
    for project, tl, sm in _rows(
            "SELECT crm.project_name, t.team_leader, t.sales_manager "
            "FROM hfdi_performance_target_feedback t "
            "LEFT JOIN hfdi_crm_projects crm ON crm.project_id = t.project_id "
            "WHERE t.is_active = TRUE", []):
        projects.setdefault(project, []).append((tl or None, sm or None))
    tls = {s["name"] for s in staff if s["role"] == "team_leader"}
    sms = {s["name"] for s in staff if s["role"] == "sales_manager"}
    return by_name, by_code, starts, projects, tls, sms


def _started(leader, when, starts):
    """apply_leadership_start_date_filter: a leader is credited only on or
    after their start_date (no start date on the map: always)."""
    if not leader:
        return None
    start = starts.get(leader)
    return leader if start is None or when >= start else None


def _posting(s, when):
    """The person's (primary project, team leader, sales manager) as of a date."""
    hist = _as_of(_WS_POSTINGS, s["name"], when)
    if hist:
        return hist[0], hist[1] or None, hist[2] or None
    return s["project"], s["tl"], s["sm"]


def _monthly_keyed(rows):
    """[(key, date, value)] → {key: [ytd Jan..Dec]} (keys need not be text)."""
    out = {}
    for key, when, value in rows:
        if key and isinstance(when, datetime.date):
            months = out.setdefault(key, [0.0] * 12)
            for m in range(when.month, 13):
                months[m - 1] += float(value or 0)
    return out


def _named(rows, names=None):
    """[(staff name, date, value)] → {name key: [ytd]}, only ``names`` if given."""
    return _monthly_keyed([(_name_key(n), when, v) for n, when, v in rows
                           if n and (names is None or n in names)])


def _ws_sales_rows(year):
    """clean_and_process_sales_data → one dict per sale row after the merges."""
    by_name, _by_code, starts, projects, _tls, _sms = _ws_context()
    out = []
    for name, project, unit, sold, worth in _rows(
            f"SELECT staff_name, project_name, unit_name, {_DATE.format(c='sale_month')}, "
            f"COALESCE(unit_value, 0) FROM hfdi_weighted_dashboard_sales_data", []):
        if not isinstance(sold, datetime.date) or sold.year != year:
            continue
        sellers = by_name.get(name) or [None]
        for s in sellers:
            primary, s_tl, s_sm = _posting(s, sold) if s else (None, None, None)
            hist = _as_of(_WS_PROJECT_LEADS, project, sold)
            for p_tl, p_sm in (projects.get(project) or [(None, None)]):
                if hist:
                    p_tl, p_sm = hist[0] or None, hist[1] or None
                out.append({
                    "name": name, "when": sold, "unit": unit, "value": float(worth or 0),
                    "pa": bool(s and s["pa"]), "own": project == primary,
                    "tl": _started(p_tl, sold, starts), "sm": _started(p_sm, sold, starts),
                    "s_tl": _started(s_tl, sold, starts), "s_sm": _started(s_sm, sold, starts)})
    return out


def ws_sales(year, own=None, value=False):
    """Property advisors: primary project sales (own=True), project cross
    sales (own=False), sales value of every project (value=True)."""
    rows = [r for r in _ws_sales_rows(year)
            if r["pa"] and (own is None or r["own"] == own)
            and (value or r["unit"] is not None)]
    return _named([(r["name"], r["when"], r["value"] if value else 1) for r in rows])


def ws_team_sales(year, level, kind):
    """Team leaders (level 'tl') / sales managers ('sm'): ``kind`` 'own' =
    every sale by the project's leader; 'cross' = advisors' cross sales by
    the seller's own leader; 'value' = unit value credited to both, once."""
    seller = "s_" + level
    out = []
    for r in _ws_sales_rows(year):
        if kind == "own" and r["unit"] is not None:
            out.append((r[level], r["when"], 1))
        elif kind == "cross" and r["pa"] and not r["own"] and r["unit"] is not None:
            out.append((r[seller], r["when"], 1))
        elif kind == "value":
            for who in {r[level], r[seller]}:
                out.append((who, r["when"], r["value"]))
    return _named(out)


def _ws_authored(table, id_col, year, by_team=False):
    """own_leads / leads_followup: id_col counted by the month of
    date_authored, per author - or per the author's team leader as of then."""
    by_name, _c, starts, _p, _tls, _sms = _ws_context()
    rows = []
    for name, ident, when in _rows(
            f"SELECT staff_name, {id_col}, {_DATE.format(c='date_authored')} FROM {table}", []):
        if ident is None or not isinstance(when, datetime.date) or when.year != year:
            continue
        for s in by_name.get(name) or [None]:
            if by_team:
                tl = _posting(s, when)[1] if s else None
                rows.append((_started(tl, when, starts), when, 1))
            else:
                rows.append((name, when, 1))
    return _named(rows)


def ws_leads(year):
    return _ws_authored("hfdi_weighted_dashboard_leads_data", "in_id", year)


def ws_followups(year):
    return _ws_authored("hfdi_weighted_dashboard_leads_followup_data", "fp_id", year)


def ws_team_leads(year):
    return _ws_authored("hfdi_weighted_dashboard_leads_data", "in_id", year, by_team=True)


def ws_team_followups(year):
    return _ws_authored("hfdi_weighted_dashboard_leads_followup_data", "fp_id", year,
                        by_team=True)


def _ws_coded(rows, level):
    """[(sales code, date, value)] merged on the staff map's sale_code →
    {name key: [ytd]}: level None = the seller (property advisors); 'tl' /
    'sm' = the seller's leader as of the date (the seller themself when they
    are one), team leaders / sales managers only."""
    _n, by_code, starts, _p, tls, sms = _ws_context()
    out = []
    for code, when, value in rows:
        for s in by_code.get(str(code or "").replace(" ", "")) or []:
            if level is None:
                if s["pa"]:
                    out.append((s["name"], when, value))
                continue
            _primary, tl, sm = _posting(s, when)
            tl, sm = _started(tl, when, starts), _started(sm, when, starts)
            if s["name"] in tls:
                tl = s["name"]
            if s["name"] in sms:
                sm = s["name"]
            who = tl if level == "tl" else sm
            if who in (tls if level == "tl" else sms):
                out.append((who, when, value))
    return _named(out)


def _ws_accounts_rows(year):
    rows = _rows(
        f"SELECT REPLACE(sale_code::text, ' ', ''), {_DATE.format(c='acc_open_date')}, "
        f"COALESCE(bal, 0), COALESCE(account_cto, 0) FROM daily_sales_accounts_with_cto "
        f"WHERE sale_code IN (SELECT sales_code FROM hfdi_employee_data WHERE active = 1 "
        f"AND staff_role IN ('Property Advisor', 'Team Leader', 'Sales Manager'))", [])
    return [(code, when, 1) for code, when, bal, cto in rows
            if isinstance(when, datetime.date) and when.year == year
            and (float(bal or 0) > 0 or float(cto or 0) > 0)]


def ws_accounts(year, level=None):
    """Bank accounts: daily_sales_accounts_with_cto for the codes of active
    property advisors, team leaders and sales managers (the report's query),
    Funded (bal > 0 or account_cto > 0), by the month the account opened."""
    return _ws_coded(_ws_accounts_rows(year), level)


def _ws_loan_rows(year):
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
    return out


def ws_loans(year, level=None):
    """Approved loans: iapply_loan_approvals_data_dump joined to
    hfdi_employee_data on seller_code; approved = an approved amount, an
    approval date (offer letter, else drawdown initiation) and no
    'cancelled' in status_to; by the approval month."""
    return _ws_coded(_ws_loan_rows(year), level)


def _ws_insurance_rows(year):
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
    return [(c, when, v) for c, when, v in rows
            if isinstance(when, datetime.date) and when.year == year]


def ws_insurance(year, level=None):
    """Insurance: insurance_policies, exact repeats dropped, the report's two
    code fixes, this year's policies on HFCB-Properties branches or an
    hfdi_employee_data code, paid premiums by the month the policy started."""
    return _ws_coded(_ws_insurance_rows(year), level)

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


# ── Collections by RM: projects_weekly_collections_report.py ────────────────
# The report gives each project an rm off the active targets
# (hfdi_performance_target_feedback.is_active, project name off
# hfdi_crm_projects) and merges it on to every unit and every payment by
# project name - so a project with two active target rows counts twice, as
# the report's merge does. It plots each RO's trend (June Muthoni, Lucy
# Gathoni, Doris Muriithi, Sophie Kibuchi) off the VERIFIED daily payments.

_PAID = [f"{m}_paid_amount" for m in
         ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")]


def _project_rms():
    return [(str(p).strip(), rm) for p, rm in _rows(
        "SELECT crm.project_name, targets.rm FROM hfdi_performance_target_feedback targets "
        "LEFT JOIN hfdi_crm_projects crm ON crm.project_id = targets.project_id "
        "WHERE targets.is_active = TRUE", []) if p and rm and str(rm).strip()]


def _running(series):
    out, total = [], 0.0
    for v in series:
        total += v
        out.append(total)
    return out


def collections_inventory(year, sold_only=False):
    """The year's collections to date per RM off the inventory table's
    jan..dec_paid_amount (this year's columns): every unit of the RM's
    projects (project_monthly_collections_value), or sold units only
    (perc_paid > 0, rm_collections_rate_summary)."""
    if year != datetime.date.today().year:
        return {}
    cols = ", ".join(f"COALESCE({c}, 0)" for c in _PAID)
    where = " WHERE perc_paid > 0" if sold_only else ""
    by_project = {}
    for row in _rows(f"SELECT project_name, {cols} FROM hfdi_projects_inventory_sales_data{where}", []):
        if row[0]:
            p = by_project.setdefault(str(row[0]).strip(), [0.0] * 12)
            for i in range(12):
                p[i] += float(row[1 + i] or 0)
    out = {}
    for project, rm in _project_rms():
        months = by_project.get(project)
        if months:
            mine = out.setdefault(_name_key(rm), [0.0] * 12)
            for i in range(12):
                mine[i] += months[i]
    return {k: _running(v) for k, v in out.items()}


def collections_verified(year):
    """The year's collections to date per RM off the daily payments,
    verified = 'YES' (plot_collections_trend), by paid_month."""
    rms = {}
    for project, rm in _project_rms():
        rms.setdefault(project, []).append(rm)
    out = {}
    for project, when, amount in _rows(
            f"SELECT project_name, {_DATE.format(c='paid_month')}, COALESCE(paid_amount, 0) "
            f"FROM hfdi_projects_daily_collections_data WHERE verified = 'YES'", []):
        if not isinstance(when, datetime.date) or when.year != year:
            continue
        for rm in rms.get(str(project or "").strip(), ()):
            out.setdefault(_name_key(rm), [0.0] * 12)[when.month - 1] += float(amount or 0)
    return {k: _running(v) for k, v in out.items()}


# ── Case TAT: case_manager_daily_report.py ───────────────────────────────────

def _when(text):
    if not text:
        return None
    try:
        return datetime.datetime.fromisoformat(str(text).strip()[:19])
    except ValueError:
        return None


def _cases():
    """The report's one row per case: rows sorted by case and date logged,
    each column's last value that is not blank (groupby.last); the agent is
    the last handler. Closed = RESOLVED/CLOSED; closed on last_action_date,
    else date_stamp, never before the date logged → [(agent, logged, closed)]."""
    by_case = {}
    for case, handler, authored, stamp, action, state in _rows(
            "SELECT case_id, case_handler, date_authored::text, date_stamp::text, "
            "last_action_date::text, case_state FROM properties_crm_case_manager_cases_data", []):
        by_case.setdefault(case, []).append(
            (_when(authored), handler, _when(stamp), _when(action), state))
    out = []
    for rows in by_case.values():
        rows.sort(key=lambda r: (r[0] is None, r[0] or datetime.datetime.min))

        def last(i):
            return next((r[i] for r in reversed(rows) if r[i] not in (None, "")), None)

        logged, handler, stamp, action, state = (last(i) for i in range(5))
        if not logged or not handler:
            continue
        closed = None
        if str(state or "").strip().upper() in ("RESOLVED", "CLOSED"):
            closed = action or stamp
            if closed and closed < logged:
                closed = logged
        out.append((handler, logged, closed))
    return out


def case_tat_hours(ytd):
    """Average hours to close (the report's Avg TAT in hours, for the
    card's 48-hour target) of the agent's cases CLOSED in the month - or in
    the year to the month - by the agent's name."""
    def fn(year):
        acc = {}
        for handler, logged, closed in _cases():
            if closed and closed.year == year:
                acc.setdefault(_name_key(handler), {}).setdefault(closed.month, []).append(
                    (closed - logged).total_seconds() / 3600)
        out = {}
        for k, months in acc.items():
            series = []
            for m in range(1, 13):
                pool = [h for mm, hs in months.items() if (mm <= m if ytd else mm == m) for h in hs]
                # Not the report's 1-dp days: the desk's Oct 425.30 h is
                # 17.72 days, which 1-dp days x 24 (424.8) cannot give.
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


def _for(group, fn):
    """A rule for one role group only: 'pa' property advisors, 'tl' team
    leaders, 'sm' sales managers (the report scores each its own way)."""
    fn.roles = (group,)
    return _by_name(fn)


def role_group(holder):
    """The report's role for a card holder, off the List's role."""
    role = str(getattr(holder, "role", "") or "").lower()
    # Relationship Officers (Collections) are not advisors: their TAT is the
    # case manager report's, not the leads follow-ups' (9 Dec 2026).
    if "relationship officer" in role:
        return "ro"
    if "team leader" in role:
        return "tl"
    if "sales manager" in role:
        return "sm"
    return "pa"


def _team(label, kind_fn):
    """The team leader's and the sales manager's version of one rule."""
    def reader(g):
        return lambda y: kind_fn(y, g)

    return [(f"{label} ({_WS}, {name})", _for(g, reader(g)))
            for g, name in (("tl", "team leader"), ("sm", "sales manager"))]


CANDIDATES = {
    "own_project_sales": [
        (f"primary project sales ({_WS})", _for("pa", lambda y: ws_sales(y, own=True))),
        *_team("projects' sales", lambda y, g: ws_team_sales(y, g, "own")),
        ("own project units in the year's pipeline (seller summary report)",
         _by_pf(lambda y: project_sales(y, True)))],
    "project_cross_sales": [
        (f"project cross sales ({_WS})", _for("pa", lambda y: ws_sales(y, own=False))),
        *_team("advisors' cross sales", lambda y, g: ws_team_sales(y, g, "cross")),
        ("other projects' units in the year's pipeline (seller summary report)",
         _by_pf(lambda y: project_sales(y, False)))],
    "sales_value": [
        (f"sales value, every project ({_WS})", _for("pa", lambda y: ws_sales(y, value=True))),
        *_team("sales value", lambda y, g: ws_team_sales(y, g, "value")),
        ("own project units' value in the year's pipeline (seller summary report)",
         _by_pf(lambda y: project_sales(y, True, value=True))),
        ("every project's units' value in the year's pipeline (seller summary report)",
         _by_pf(lambda y: _merge(project_sales(y, True, value=True),
                                 project_sales(y, False, value=True))))],
    "bancassurance_sale": [
        (f"paid premiums ({_WS})", _for("pa", lambda y: ws_insurance(y))),
        *_team("team's paid premiums", lambda y, g: ws_insurance(y, g)),
        ("paid premiums (group synergies report)", insurance_paid)],
    "bank_accounts": [
        (f"funded accounts ({_WS})", _for("pa", lambda y: ws_accounts(y))),
        *_team("team's funded accounts", lambda y, g: ws_accounts(y, g)),
        ("funded accounts opened (group synergies report)", lambda y: _accounts(y, True, "n")),
        ("accounts opened (group synergies report)", lambda y: _accounts(y, False, "n"))],
    "accounts_deposits": [
        ("balances of funded accounts opened (group synergies report)",
         lambda y: _accounts(y, True, "bal")),
        ("balances of accounts opened (group synergies report)",
         lambda y: _accounts(y, False, "bal"))],
    "mortgage_sale": [
        (f"approved loans ({_WS})", _for("pa", lambda y: ws_loans(y))),
        *_team("team's approved loans", lambda y, g: ws_loans(y, g)),
        ("approved loans (group synergies report)", lambda y: _loans(y, "count")),
        ("approved amount (group synergies report)", lambda y: _loans(y, "amount"))],
    "afh_applications": [("affordable-housing applications (AFH Applications report)",
                          _by_pf(afh_applications))],
    "own_leads": [
        (f"own leads ({_WS})", _for("pa", lambda y: ws_leads(y))),
        (f"team's leads ({_WS}, team leader)", _for("tl", lambda y: ws_team_leads(y))),
        ("CRM leads by staff (CRM customers daily report)", _by_name(own_leads))],
    "leads_followups": [
        (f"leads follow-ups ({_WS})", _for("pa", lambda y: ws_followups(y))),
        (f"team's follow-ups ({_WS}, team leader)", _for("tl", lambda y: ws_team_followups(y))),
        ("follow-ups by staff (follow-ups TAT report)", _by_name(leads_followups))],
    "collections_value": [
        ("verified payments on the RM's projects, year to date (weekly collections report)",
         _by_name(collections_verified)),
        ("paid amounts on the RM's projects' units, year to date (weekly collections report)",
         _by_name(collections_inventory)),
        ("paid amounts on the RM's projects' sold units, year to date (weekly collections report)",
         _by_name(lambda y: collections_inventory(y, sold_only=True)))],
    "tat": [
        ("average hours to close the agent's cases, the month (case manager report)",
         _level(_for("ro", case_tat_hours(ytd=False)))),
        ("average hours to close the agent's cases, year to date (case manager report)",
         _level(_for("ro", case_tat_hours(ytd=True)))),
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
            # The desk's latest figure for the person: its own month where the
            # desk left later months blank (June Muthoni's collections_value:
            # Feb, Mar, May only), compared at that month.
            at = desk_month(grid[r], first, run)
            if at:
                row = grid[r]
                now = row[first + at - 1]
                before = row[first + at - 2] if at > 1 and len(row) > first + at - 2 else None
                pairs.append((h, float(now), float(before) if _num(before) else 0.0, at))
        if not pairs:
            chosen[sheet], detail[sheet] = None, "nobody on it with a figure"
            continue
        # Each role is proven on its own people: the report credits a team
        # leader or sales manager with the team's figures, an advisor with
        # their own, so one rule cannot be proven on all three at once.
        groups = {}
        for p in pairs:
            groups.setdefault(role_group(p[0]), []).append(p)
        won, lines = {}, []
        for group, members in sorted(groups.items()):
            rule, tries = _prove(sheet, group, members, candidates, year, run, codes, detail)
            if rule:
                won[group] = rule
            lines.append(f"[{_GROUP_NAMES[group]}] " + ("\n" + " " * 40).join(tries))
        chosen[sheet] = won or None
        # Every rule tried, in order, so a failure behind a later rule shows.
        detail[sheet] = ("\n" + " " * 38).join(lines)
    chosen["_detail"] = detail
    return chosen


def desk_month(row, first, run):
    """The last month up to the desk's month with a figure in this template
    row → 1..12, or None."""
    for m in range(run, 0, -1):
        if len(row) > first + m - 1 and _num(row[first + m - 1]):
            return m
    return None


_GROUP_NAMES = {"pa": "advisors", "tl": "team leaders", "sm": "sales managers",
                "ro": "relationship officers"}


def _prove(sheet, group, pairs, candidates, year, run, codes, detail):
    """The rule for this role group that reproduces the most of its people's
    desk figures, and WHO it reproduces → ((label, source, flags, matched
    keys) or None, [why per rule]).

    Proven per person, not all-or-nothing: the desk's template is month-end
    snapshots with hand corrections (figures that fall, accounts counted when
    funded), so no rule reproduces every person, and one person off used to
    keep the whole role on the desk's figure. A person is reproduced when the
    source's change to the desk's month equals the desk's change, or the
    source's year to date equals the desk's figure. Reproduced people read
    live both ways.

    Everyone else runs on from the desk's figure with the same rule (the
    best one; where none reproduced anybody whose figure moved, the one that
    reproduced most): the desk's figure plus the source's movement since, or
    a rate's own month figure - never scoring below the desk's figure
    (live_hfdi_card). The same rule as every other card (11 Nov 2026): an
    unproven figure never scores worse than the desk's. Before 9 Dec 2026
    they kept the desk's October figure every month after."""
    best, most, tries = None, None, []
    for result in _each_rule(sheet, group, pairs, candidates, year, run, codes, detail, tries):
        label, src, fn, matched, movers = result
        if movers and (best is None or (len(matched), movers) > (len(best[3]), best[4])):
            best = result
        if most is None or len(matched) > len(most[3]):
            most = result
    if best is None and most is None:
        return None, tries
    if best is None:
        label, src, fn, _matched, _movers = most
        tries.append(f"=> {label}: proven on nobody whose figure moved; runs on from "
                     f"the desk's figure for everyone, never scoring below it")
        return (label, src, reader_flags(fn), frozenset(), False), tries
    label, src, fn, matched, movers = best
    tries.append(f"=> {label}: live for the {len(matched)} people it reproduces; the "
                 f"rest run on from the desk's figure, never scoring below it")
    return (label, src, reader_flags(fn), frozenset(matched), True), tries


def _each_rule(sheet, group, pairs, candidates, year, run, codes, detail, tries):
    """Every rule's comparison for one role group → yields (label, source,
    reader, reproduced keys, reproduced people whose desk figure moved)."""
    for label, fn in candidates:
        roles = getattr(fn, "roles", None)
        if roles and group not in roles:
            continue
        level = getattr(fn, "level", False)
        try:
            src = fn(year)
        except Exception as exc:  # noqa: BLE001 - the next rule
            tries.append(f"{label}: not read ({type(exc).__name__}: {str(exc)[:120]})")
            continue
        moved, ok = [], []
        for pair in pairs:
            h, now, before = pair[:3]
            at = pair[3] if len(pair) > 3 else run      # the person's latest desk month
            key = source_key(fn, h, codes)
            if not key:
                continue
            series = src.get(key)
            shown = " ".join(sorted(key)) if isinstance(key, frozenset) else key
            if level:
                # A rate or average: the desk's own month figure against
                # the source's (a person the source lacks reads None).
                got = series[at - 1] if series else None
                moved.append((shown, now, got, now))
                if got is not None and abs(now - got) <= max(abs(now) * TOLERANCE, 0.0005):
                    ok.append((shown, now))
            else:
                series = series or [0] * 12
                change = series[at - 1] - (series[at - 2] if at > 1 else 0)
                moved.append((shown, now - before, change, now))
                slack = max(0.5, abs(now) * TOLERANCE)
                # The desk's change, or - where the desk's previous month
                # was off - its year to date.
                if abs((now - before) - change) <= slack or abs(now - series[at - 1]) <= slack:
                    ok.append((shown, now - before))
        if not moved:
            tries.append(f"{label}: nobody on it has a key the source carries")
            continue
        # Every person compared, for hfdi_live_check --detail: (key, the
        # desk's change - or, for a rate, its figure - the source's, the
        # desk's figure).
        detail.setdefault("_rows", {})[f"{sheet} / {label} [{_GROUP_NAMES[group]}]"] = [
            (k, d, 0.0 if s is None else s, n) for k, d, s, n in moved]
        movers = sum(1 for _k, d in ok if d != 0)
        if len(ok) == len(moved) and movers:
            tries.append(f"{label}: its change to {datetime.date(year, run, 1):%b} gives "
                         f"the desk's for all {len(moved)} people ({movers} moved)")
        else:
            tries.append(f"{label}: reproduces {len(ok)} of {len(moved)} people "
                         f"({movers} whose figure moved)")
        yield label, src, fn, {k for k, _d in ok}, movers


def proof_cache_key(year, run):
    # v8: + collections/case TAT, relationship officers, each person's own desk month.
    return f"hfdi_live_proof:v8:{year}:{run}"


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
    import copy

    carried_card = None
    live, live_sheets, ran_on, held = [], [], {}, []
    group = role_group(holder)
    for sheet, rules in found.items():
        if sheet.startswith("_") or not rules:
            continue
        rule = rules.get(group)
        if not rule:
            continue
        label, src, fn, matched, proven = rule
        key = source_key(fn, holder, codes)
        if not key:
            continue
        # Reproduced on the desk's own month: live both ways. Anyone else
        # runs on from the desk's figure, held below by the check after.
        shown = " ".join(sorted(key)) if isinstance(key, frozenset) else key
        mine = proven and shown in matched
        grid = filled.get(sheet) or []
        r = _person_rows(grid, holder, first)
        # The person's latest desk figure - October, or the last month the
        # desk filled (June Muthoni's collections: May).
        at = desk_month(grid[r], first, run) if r is not None else None
        if not at:
            continue
        if _flag(fn, "level"):
            # A rate or average is the source's own figure for the month.
            value = (src.get(key) or [None] * 12)[month - 1]
            if value is None:
                continue
        else:
            months = src.get(key) or [0.0] * 12
            value = grid[r][first + at - 1] + months[month - 1] - months[at - 1]
        if not mine:
            if carried_card is None:
                carried_card = wc.compute(book, copy.deepcopy(filled), holder, month)
            ran_on[sheet] = (r, label, grid[r][first + month - 1])
        grid[r][first + month - 1] = value
        live.append(f"{sheet} ({label})" if mine
                    else f"{sheet} ({label}, run on from the desk's figure)")
        live_sheets.append(sheet)
    card = wc.compute(book, filled, holder, month)
    if ran_on:
        # A rule not matched to this person's own desk figure never makes a
        # line score lower than the desk's figure did - compared on the
        # card's own score, so lower-is-better lines (TAT) are right too.
        before = {wc._key(ln["feed"]): ln.get("score") for ln in carried_card["lines"]}
        for ln in card["lines"]:
            sheet = next((s for s in ran_on if wc._key(s) == wc._key(ln["feed"])), None)
            was = before.get(wc._key(ln["feed"]))
            if (sheet and _num(ln.get("score")) and _num(was)
                    and ln["score"] < was - 1e-9):
                r, label, carried = ran_on.pop(sheet)
                filled[sheet][r][first + month - 1] = carried
                live.remove(f"{sheet} ({label}, run on from the desk's figure)")
                live_sheets.remove(sheet)
                held.append(sheet)
        if held:
            card = wc.compute(book, filled, holder, month)
    record = BoScorecard(book=wc.HFDI, sales_code=holder.sales_code, staff_pf=holder.pf,
                         staff_name=holder.name, sheet=holder.sheet,
                         branch=str(holder.branch or ""), month=datetime.date(year, month, 1),
                         card=card, total=card.get("total") if wc._num(card.get("total")) else None)
    payload = wc.card_payload(record, asked=as_at)
    when = datetime.date(year, run, 1).strftime("%B")
    if live:
        note = (f"Live: {', '.join(live)} - the desk's {when} figure plus the change in "
                f"the properties report's own source since (a rate: the source's own "
                f"month figure). A line run on from the desk's figure is one whose rule "
                f"did not yet give this person's own {when} figure, so it never scores "
                f"below the desk's figure. Every other line is the desk's {when} figure.")
    else:
        note = f"Every line is the desk's {when} figure until the desk's next template."
    if held:
        note += (f" Kept at the desk's {when} figure because the live reading scores "
                 f"lower: {', '.join(held)}.")
    payload["coverage_note"] = " ".join(x for x in (payload.get("coverage_note"), note) if x)
    payload["live"] = True
    from .ib_live import relabel

    relabel(payload, live_sheets, when)
    say_what_each_line_is(payload, actuals, holder, run, when,
                          {s: v[1] for s, v in ran_on.items()})
    return payload


def say_what_each_line_is(payload, actuals, holder, run, when, ran_on):
    """No line claims more than it is (9 Dec 2026, June Muthoni's card,
    "still lying"): a line run on from the desk's figure says so, not plain
    "live"; a line the desk's template holds NO figure for this person on
    says that, not "the desk's October figure"."""
    first = wc_first()
    sheets = {str(s).lower(): s for s in actuals}
    for group in payload.get("perspectives") or []:
        for ln in group.get("lines") or []:
            code = str(ln.get("kpi_code") or "").lower()
            sheet = sheets.get(code)
            if sheet is None or not ln.get("weight"):
                continue
            run_on = next((label for s, label in ran_on.items() if s.lower() == code), None)
            if run_on:
                ln["as_at"] = (f"the desk's {when} figure plus the change since in {run_on} - "
                               f"not yet matched to this person's own {when} figure, so "
                               f"never shown scoring below the desk's")
                continue
            if str(ln.get("as_at", "")).startswith("live"):
                continue
            grid = actuals.get(sheet) or []
            r = _person_rows(grid, holder, first)
            if r is None:
                ln["as_at"] = (f"no row for this person on the desk's template sheet "
                               f"{sheet} - not a desk figure")
            elif not _num(grid[r][first + run - 1] if len(grid[r]) > first + run - 1 else None):
                ln["as_at"] = (f"the desk's template sheet {sheet} has no {when} figure "
                               f"for this person - not a desk figure")


def wc_first():
    from . import workbook_cards as wc

    return wc.SPECS[wc.HFDI].template_first_month
