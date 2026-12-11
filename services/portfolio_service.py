"""
Portfolio service layer — encapsulates all raw SQL queries from old backend's core/core.py.
Views call these functions; no logic lives in views.
"""
from datetime import date, datetime, timedelta
from decimal import Decimal

from django.db import connection
from django.db.models.functions import Lower, Trim
from apps.portfolio.models import (
    HfCustomer, RetailAllocatedPortfolio, Prospects, Feedback, Loans,
    Accounts, AccountsHistory, PortfolioRmDepositTrends, PortfolioRmRevenue,
    LoansMomIFRSMovement,
)

# Grace-period year resolution mirrored from old backend
_now = datetime.now()
current_year = (_now.year - 1) if (_now.month == 1 and _now.day < 10) else _now.year
previous_year = current_year - 1


# ---------------------------------------------------------------------------
# retail_allocated_portfolio has NO unique key on cust_id: a customer who has
# been reallocated, or loaded twice, carries several rows. Joining hf_customer
# straight onto it counts that customer's deposits and loans once per row, so
# an RM's KPI tile reads high by exactly that multiple — which is why the tile
# and the trend chart disagreed by more than anyone could explain.
#
# Every money query over an RM's book goes through this rather than selecting
# cust_id from the raw table. Same rule and same tie-breaker as
# apps/portfolio/rm_rollup.py: the most recently updated allocation wins, with
# the physical row id breaking ties when updated_at is null or equal.
#
# It consumes the sales_code parameter ONCE, so a caller must supply the code
# in the position where this block's %s falls.
RM_BOOK = """
    SELECT DISTINCT ON (cust_id) cust_id
    FROM retail_allocated_portfolio
    WHERE TRIM(sales_code::text) = TRIM(%s) AND cust_id IS NOT NULL
    ORDER BY cust_id, updated_at DESC NULLS LAST, ctid DESC
"""


def customers(sales_code):
    return HfCustomer.objects.raw(
        """
        WITH retail_allocation AS (
            -- pn.latin_surname is selected EXPLICITLY (not left to Django deferred
            -- loading): the frontend customer tables read latin_surname, and under
            -- the multi-DB router a deferred load on this RawQuerySet comes back
            -- null, which the UI renders as "-". Selecting it keeps the name present.
            SELECT rap.cust_id, pn.latin_surname, customer_name, sales_code, total_revenue,
                   total_depost_balance, total_loans,
                   (cl.last_txn IS NOT NULL AND cl.last_txn::date >= CURRENT_DATE - 30) AS active, cl.last_txn AS last_transaction,
                   ROW_NUMBER() OVER (PARTITION BY rap.cust_id ORDER BY rap.cust_id ASC) AS rn
            FROM retail_allocated_portfolio AS rap
            INNER JOIN hf_customer AS pn ON pn.cust_id = rap.cust_id
                 LEFT JOIN customer_last_transaction cl ON cl.cust_id = pn.cust_id
            WHERE TRIM(rap.sales_code) = %s
        )
        SELECT cust_id AS id, * FROM retail_allocation WHERE rn = 1
        ORDER BY total_depost_balance DESC, total_loans DESC
        """,
        [sales_code],
    )


def customers_revenue_list_for_rm(sales_code):
    """Per-customer REVENUE breakdown for an RM's book — the actual payload the
    /portfolio/customers/revenue-list/ page expects:
    cust_id, customer_name, interest_income, interest_expenses, nfi, ftp,
    loan_loss, total_revenue, revenue_date.

    Verbatim port of old core.customers_revenue_list_for_rm(). Do NOT confuse with
    customers() above — that returns deposit/loan BALANCES (total_depost_balance,
    total_loans) and was wrongly wired to this endpoint, which made every revenue
    column render as zero on the frontend."""
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT
                rap.cust_id,
                rap.customer_name,
                COALESCE(SUM(CASE WHEN r.income_category = 'interest_income' THEN r.sum_dc END), 0) AS interest_income,
                COALESCE(SUM(CASE WHEN r.income_category = 'interest_expenses' THEN r.sum_dc END), 0) AS interest_expenses,
                COALESCE(SUM(CASE WHEN r.income_category = 'nfi' THEN r.sum_dc END), 0) AS nfi,
                COALESCE(f.total_ftp, 0) AS ftp,
                COALESCE(ll.loan_loss, 0) AS loan_loss,
                (
                    COALESCE(SUM(CASE WHEN r.income_category = 'interest_income' THEN r.sum_dc END), 0) +
                    COALESCE(SUM(CASE WHEN r.income_category = 'interest_expenses' THEN r.sum_dc END), 0) +
                    COALESCE(SUM(CASE WHEN r.income_category = 'nfi' THEN r.sum_dc END), 0) +
                    COALESCE(f.total_ftp, 0) +
                    COALESCE(ll.loan_loss, 0)
                ) AS total_revenue,
                CURRENT_DATE AS revenue_date
            FROM (
                SELECT DISTINCT ON (cust_id) cust_id, customer_name, sales_code
                FROM retail_allocated_portfolio
                WHERE cust_id IS NOT NULL
                ORDER BY cust_id, updated_at DESC NULLS LAST, ctid DESC
            ) rap
            LEFT JOIN revenue r
                ON rap.cust_id = r.cust_id
                AND date_trunc('year', r.tmstamp) = date_trunc('year', now())
            LEFT JOIN (
                SELECT cust_cif, SUM(total_ftp) AS total_ftp
                FROM cust_monthly_ftp
                WHERE current_year = EXTRACT(YEAR FROM CURRENT_DATE)
                GROUP BY cust_cif
            ) f ON rap.cust_id = f.cust_cif
            LEFT JOIN (
                SELECT cust_code_strategy::int AS cust_id, -SUM(COALESCE(pl_charge, 0) - COALESCE(int_adj, 0)) AS loan_loss
                FROM loans_mom_ifrs_movement
                WHERE EXTRACT(YEAR FROM eom_date) = EXTRACT(YEAR FROM CURRENT_DATE)
                AND cust_code_strategy ~ '^[0-9]+$'
                GROUP BY cust_code_strategy
            ) ll ON rap.cust_id = ll.cust_id
            WHERE rap.sales_code = %s
            GROUP BY rap.cust_id, rap.customer_name, f.total_ftp, ll.loan_loss
            ORDER BY total_revenue DESC
        """, [sales_code])
        columns = [col[0] for col in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]


def branch_customers(branch):
    return HfCustomer.objects.raw(
        """
        WITH retail_allocation AS (
            SELECT pn.cust_id, customer_name, sales_code, rm_name,
                   total_revenue, total_depost_balance, total_loans,
                   (cl.last_txn IS NOT NULL AND cl.last_txn::date >= CURRENT_DATE - 30) AS active, cl.last_txn AS last_transaction,
                   ROW_NUMBER() OVER (PARTITION BY pn.cust_id ORDER BY pn.cust_id ASC) AS rn
            FROM hf_customer AS pn
            LEFT OUTER JOIN (
                SELECT DISTINCT ON (cust_id) *
                FROM retail_allocated_portfolio
                WHERE cust_id IS NOT NULL
                ORDER BY cust_id, updated_at DESC NULLS LAST, ctid DESC
            ) rap ON pn.cust_id = rap.cust_id
                 LEFT JOIN customer_last_transaction cl ON cl.cust_id = pn.cust_id
            WHERE pn.branch = %s
        )
        SELECT cust_id AS id, * FROM retail_allocation WHERE rn = 1
        ORDER BY total_depost_balance DESC, total_loans DESC
        """,
        [branch],
    )


def rM_total_customers(sales_code):
    qs = RetailAllocatedPortfolio.objects.raw(
        """
        SELECT 1 id, sales_code,
               COUNT(DISTINCT hf_customer.cust_id) FILTER (WHERE EXISTS (SELECT 1 FROM customer_last_transaction clt WHERE clt.cust_id = hf_customer.cust_id AND clt.last_txn::date >= CURRENT_DATE - 30)) AS active_customers,
               COUNT(DISTINCT hf_customer.cust_id) AS total_customers
        FROM hf_customer
        LEFT JOIN (
            -- Each customer's LATEST allocation, as before - but only for the
            -- customers this RM was ever allocated: the same answer without
            -- sorting the whole allocation table on every call (42 s seen in
            -- pg_stat_activity, 16 Nov 2026).
            SELECT DISTINCT ON (cust_id) *
            FROM retail_allocated_portfolio
            WHERE cust_id IN (SELECT cust_id FROM retail_allocated_portfolio
                              WHERE sales_code = %s AND cust_id IS NOT NULL)
            ORDER BY cust_id, updated_at DESC NULLS LAST, ctid DESC
        ) rap ON hf_customer.cust_id = rap.cust_id
        WHERE sales_code = %s
        GROUP BY sales_code
        """,
        [sales_code, sales_code],
    )
    rows = list(qs)
    if not rows:
        return {"id": 1, "sales_code": sales_code, "active_customers": 0, "total_customers": 0}
    x = rows[0]
    return {
        "id": x.id,
        "sales_code": x.sales_code,
        "active_customers": x.active_customers,
        "total_customers": x.total_customers,
    }


def rm_customers_ytd(sales_code):
    """Total distinct customers ALLOCATED to an RM → {sales_code, current_customers}.
    Verbatim port of old core.rm_customers_ytd (feeds current_customers/). The old
    endpoint returned this single dict, NOT a list of customer objects."""
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT sales_code, COUNT(DISTINCT cust_id) AS current_customers
            FROM retail_allocated_portfolio
            WHERE sales_code = %s
            GROUP BY sales_code
            """,
            [sales_code],
        )
        row = cursor.fetchone()
    # Old backend indexed [0] and would 500 for an RM with no customers; return 0 instead.
    if not row:
        return {"sales_code": sales_code, "current_customers": 0}
    return {"sales_code": row[0], "current_customers": row[1]}


def rm_new_customers_ytd(sales_code):
    """Count of the RM's customers who OPENED an account this year →
    {sales_code, new_customers}. Verbatim port of old core.rm_new_customers_ytd
    (accounts.opened_by joined to customers.open_date). NOT hf_customer.date_time_created."""
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT a.opened_by, COUNT(DISTINCT a.cust_id) AS new_customers_ytd
            FROM accounts a
            LEFT JOIN customers c ON a.cust_id = c.cust_id
            WHERE a.opened_by = %s
              AND date_trunc('year', c.open_date) = date_trunc('year', now())
            GROUP BY a.opened_by
            """,
            [sales_code],
        )
        row = cursor.fetchone()
    if not row:
        return {"sales_code": sales_code, "new_customers": 0}
    return {"sales_code": row[0], "new_customers": row[1]}


def rm_new_customers_ytd_list(sales_code):
    """List of the RM's customers who opened an account this year →
    [{cust_id, account_name, current_balance, open_date, opening_branch}].
    Verbatim port of old core.rm_new_customers_ytd_list."""
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT a.cust_id,
                   a.account_name,
                   SUM(a.current_balance) AS current_balance,
                   MIN(a.open_date) AS open_date,
                   a.opening_branch
            FROM accounts a
            LEFT JOIN hf_customer hc ON a.cust_id = hc.cust_id
            LEFT JOIN customers c ON a.cust_id = c.cust_id
            WHERE a.opened_by = %s
              AND date_trunc('year', c.open_date) = date_trunc('year', now())
            GROUP BY a.cust_id, a.account_name, a.opening_branch
            """,
            [sales_code],
        )
        cols = [c[0] for c in cursor.description]
        return [_json_safe(dict(zip(cols, row))) for row in cursor.fetchall()]


def rm_deposit_trends(sales_code):
    return list(PortfolioRmDepositTrends.objects.filter(sales_code=sales_code).values())


def deposit_trends_data(sales_code):
    """RM deposit trends — per-account deposit balance rows for an RM's book, with
    the month-end balance columns the frontend aggregator expects (customer_segment +
    mon_YY_bal + yester_1/2_bal). Verbatim port of old core.deposit_trends_data();
    the old deposit_trends/ endpoint serves THIS, not portfolio_rm_deposit_trends."""
    ybl = str(current_year - 2)[-2:]
    py = str(previous_year)[-2:]
    cy = str(current_year)[-2:]
    sql = f"""
        SELECT id::text, cust_cif::text, acc_num::text, brn_code::text, prod_id::text,
               customer_segment::text, financial_sector::text, activity_sector::text, segment_code::text,
               dec_{ybl}_bal::text,
               mar_{py}_bal::text, jun_{py}_bal::text, sep_{py}_bal::text, dec_{py}_bal::text,
               jan_{cy}_bal::text, feb_{cy}_bal::text, mar_{cy}_bal::text, apr_{cy}_bal::text,
               may_{cy}_bal::text, jun_{cy}_bal::text, jul_{cy}_bal::text, aug_{cy}_bal::text,
               sep_{cy}_bal::text, oct_{cy}_bal::text, nov_{cy}_bal::text, dec_{cy}_bal::text,
               yester_2_bal::text, yester_1_bal::text, rm_code::text, diaspora_check::text,
               open_date::text, sale_code::text, full_name::text
        FROM daily_balance_movement
        WHERE trim(rm_code) = %s
    """
    with connection.cursor() as cur:
        cur.execute(sql, [sales_code])
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


def deposit_trends_per_customer(cust_id):
    """Per-customer deposit balance trend rows — verbatim intent of old
    core.depost_trends_per_customer: daily_balance_movement filtered by cust_cif,
    same month-balance shape as deposit_trends_data (the RM version). The old
    /customers/<pk>/deposits endpoint returned THIS trend series, not a
    product_type-filtered account list (product_type never held 'SA'/'CA'/'FD',
    so that filter returned nothing)."""
    ybl = str(current_year - 2)[-2:]
    py = str(previous_year)[-2:]
    cy = str(current_year)[-2:]
    sql = f"""
        SELECT id::text, cust_cif::text, acc_num::text, brn_code::text, prod_id::text,
               customer_segment::text, segment_code::text,
               dec_{ybl}_bal::text,
               mar_{py}_bal::text, jun_{py}_bal::text, sep_{py}_bal::text, dec_{py}_bal::text,
               jan_{cy}_bal::text, feb_{cy}_bal::text, mar_{cy}_bal::text, apr_{cy}_bal::text,
               may_{cy}_bal::text, jun_{cy}_bal::text, jul_{cy}_bal::text, aug_{cy}_bal::text,
               sep_{cy}_bal::text, oct_{cy}_bal::text, nov_{cy}_bal::text, dec_{cy}_bal::text,
               yester_2_bal::text, yester_1_bal::text, rm_code::text, diaspora_check::text,
               open_date::text, sale_code::text, full_name::text
        FROM daily_balance_movement
        WHERE cust_cif = %s
    """
    with connection.cursor() as cur:
        cur.execute(sql, [cust_id])
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


def loan_trends_per_customer(cust_id):
    """Per-customer loan balance trend rows (old core.loan_trends_per_customer):
    loan_daily_balance_movement filtered by cust_cif. The old /customers/<pk>/loans
    endpoint returned THIS trend series, not raw Loans records."""
    ybl = str(current_year - 2)[-2:]
    py = str(previous_year)[-2:]
    cy = str(current_year)[-2:]
    sql = f"""
        SELECT id::text, cust_cif::text, acc_num::text, brn_code::text, prod_id::text,
               customer_segment::text, segment_code::text,
               dec_{ybl}_bal::text,
               mar_{py}_bal::text, jun_{py}_bal::text, sep_{py}_bal::text, dec_{py}_bal::text,
               jan_{cy}_bal::text, feb_{cy}_bal::text, mar_{cy}_bal::text, apr_{cy}_bal::text,
               may_{cy}_bal::text, jun_{cy}_bal::text, jul_{cy}_bal::text, aug_{cy}_bal::text,
               sep_{cy}_bal::text, oct_{cy}_bal::text, nov_{cy}_bal::text, dec_{cy}_bal::text,
               yester_2_bal::text, yester_1_bal::text, rm_code::text, diaspora_check::text,
               open_date::text, sale_code::text, full_name::text
        FROM loan_daily_balance_movement
        WHERE cust_cif = %s
    """
    with connection.cursor() as cur:
        cur.execute(sql, [cust_id])
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


def cust_revenues(cust_id):
    """Customer income breakdown by category → [{id, income_category, value}]
    (old core.cust_revenues): revenue categories + computed ftp + loan_loss.
    Feeds /customers/<pk>/data (which previously returned {accounts, loans})."""
    with connection.cursor() as cur:
        cur.execute(
            """
            SELECT 1 id, income_category, SUM(sum_dc) AS value
            FROM revenue
            WHERE cust_id = %s
              AND date_trunc('year', tmstamp) = date_trunc('year', now())
            GROUP BY income_category
            UNION ALL
            SELECT 1 id, 'ftp' AS income_category, COALESCE(SUM(total_ftp), 0) AS value
            FROM cust_monthly_ftp
            WHERE cust_cif = %s
              AND current_year = EXTRACT(YEAR FROM CURRENT_DATE)
            UNION ALL
            SELECT 1 id, 'loan_loss' AS income_category,
                   -SUM(COALESCE(pl_charge, 0) - COALESCE(int_adj, 0)) AS value
            FROM loans_mom_ifrs_movement
            WHERE cust_code_strategy::int = %s
              AND EXTRACT(YEAR FROM eom_date) = EXTRACT(YEAR FROM CURRENT_DATE)
              AND cust_code_strategy ~ '^[0-9]+$'
            """,
            [cust_id, cust_id, cust_id],
        )
        cols = [c[0] for c in cur.description]
        return [_json_safe(dict(zip(cols, row))) for row in cur.fetchall()]


def ppc_per_customer(cust_id):
    """Products-per-customer number → {ppc} (old core.ppc_per_customer). Previously
    the view returned {cust_id, ppc: {product_type: count}} which the UI can't read."""
    with connection.cursor() as cur:
        cur.execute(
            """
            SELECT round(sum((case when fd >= 1 then 1 else 0 end) +
                             (case when ca >= 1 then 1 else 0 end) +
                             (case when sa::numeric >= 1 then 1 else 0 end) +
                             (case when mortagage >= 1 then 1 else 0 end)), 2) AS ppc
            FROM hf_customer AS hf
            LEFT JOIN (
                SELECT DISTINCT ON (cust_id) *
                FROM retail_allocated_portfolio
                WHERE cust_id IS NOT NULL
                ORDER BY cust_id, updated_at DESC NULLS LAST, ctid DESC
            ) rap ON hf.cust_id = rap.cust_id
            WHERE hf.cust_id = %s
            """,
            [cust_id],
        )
        row = cur.fetchone()
    return {"ppc": row[0] if row and row[0] is not None else 0}


def customer_focus_chart(cust_id):
    """Customer focus chart → [{product_type, dates_eom, current_balance}]
    (old core: portfolio_cust_deposit_trends). Previously returned {counts, totals}."""
    with connection.cursor() as cur:
        cur.execute(
            "SELECT product_type, dates_eom, value AS current_balance "
            "FROM portfolio_cust_deposit_trends WHERE cust_id = %s",
            [cust_id],
        )
        cols = [c[0] for c in cur.description]
        return [_json_safe(dict(zip(cols, row))) for row in cur.fetchall()]


def _json_safe(row):
    # portfolio_rm_revenue.value is DecimalField(65535, 65535); a NaN/inf in that
    # warehouse column makes DRF's strict JSON renderer raise ValueError. Null those
    # out so the response serialises; finite decimals pass through untouched.
    return {
        k: (None if isinstance(v, Decimal) and not v.is_finite() else v)
        for k, v in row.items()
    }


# ── Where an RM's balances actually come from ────────────────────────────────
#
# The "Total Deposits" tile used to be SUM(hf_customer.total_depost_balance)
# over the RM's allocated customers. The trend chart underneath it plots
# daily_balance_movement, filtered on the account's rm_code. For EM3579 on
# 16 Sep 2026 those two read 314,673,297 and 296,503,082 — and the RM knew the
# second one was theirs, because it is the figure the business quotes.
#
# hf_customer.total_depost_balance is a customer-master aggregate on its own
# refresh cycle; it is not the RM's live position and never was. So the tile now
# reads the same rows the chart plots, which also means the two can no longer
# disagree by construction.
#
# Freshness is a ladder, because the overnight load does not always land:
# yesterday, then the day before, then the last CLOSED month end. Whichever rung
# answers is returned with the date it is as at, so the number never claims to
# be fresher than it is — on that same day the loan file had not posted at all
# and yester_1_bal was empty across all 233 of this RM's loan accounts.
#
# INTERNAL ACCOUNTS and VIRTUAL are excluded here for the same reason the chart
# excludes them: they are not customer money.
_BAL_EXCLUDE = ("INTERNAL ACCOUNTS", "VIRTUAL")

_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun",
           "jul", "aug", "sep", "oct", "nov", "dec")
_MONTH_FULL = ("January", "February", "March", "April", "May", "June", "July",
               "August", "September", "October", "November", "December")
_MONTH_END = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)


def _closed_months():
    """(column, human label) for every closed month, most recent first.

    The warehouse pre-creates the whole year's columns, so sep_26_bal exists and
    holds a part-month total all through September. A month-end column for a
    month that has not ended is not a month-end balance, so the running month is
    never a rung on the ladder."""
    today = datetime.now()
    out = []
    y, m = today.year, today.month          # m is the RUNNING month; start below it
    for _ in range(14):
        m -= 1
        if m == 0:
            y, m = y - 1, 12
        day = _MONTH_END[m - 1]
        if m == 2 and y % 4 == 0 and (y % 100 != 0 or y % 400 == 0):
            day = 29
        out.append((f"{_MONTHS[m - 1]}_{str(y)[-2:]}_bal",
                    f"{day} {_MONTH_FULL[m - 1]} {y}"))
    return out


def _table_columns(table):
    """The columns a warehouse table actually has, lower-cased.

    Asked of the catalogue rather than assumed, because the month columns are
    NOT a uniform monthly series: 2026 is monthly (jan_26_bal … dec_26_bal) but
    older periods are QUARTERLY — dec_24, mar_25, jun_25, sep_25, dec_25 exist
    and jul_25, aug_25, oct_25, nov_25 do not. Naming a month that was never
    created makes the whole statement fail, which is how the first version of
    this returned 0.00 for an RM sitting on 296 million.

    pg_attribute via to_regclass, not information_schema.columns, which does
    not list materialized views — the same call data health uses, so the two
    cannot disagree about what is there."""
    with connection.cursor() as cur:
        cur.execute(
            "SELECT attname FROM pg_attribute "
            "WHERE attrelid = to_regclass(%s) "
            "AND attnum > 0 AND NOT attisdropped", [table],
        )
        return {r[0].lower() for r in cur.fetchall()}


def _rm_balance(table, sales_code):
    """Latest trustworthy balance for an RM in one balance-movement table →
    (value, as_at label). Returns (0.0, None) when the RM has no rows there.

    Nothing here catches a database error. A balance that silently reads zero
    is worse than one that fails loudly: the screen falls back to the last
    plotted month and shows a stale figure as if it were current, which is
    exactly the bug this function was written to fix."""
    columns = _table_columns(table)
    months = [(c, lbl) for c, lbl in _closed_months() if c in columns]

    parts = [
        f"SUM({c}) FILTER (WHERE {c} > 0) AS {c}" for c in ("yester_1_bal", "yester_2_bal")
        if c in columns
    ] + [f"SUM({c}) FILTER (WHERE {c} > 0) AS {c}" for c, _ in months]
    if not parts:
        return 0.0, None

    # customer_segment is excluded the way the chart excludes it, but only when
    # the table carries the column at all.
    seg = ("AND COALESCE(customer_segment, '') <> ALL(%s)"
           if "customer_segment" in columns else "")
    params = [sales_code] + ([list(_BAL_EXCLUDE)] if seg else [])

    sql = f"""
        SELECT {", ".join(parts)}
        FROM {table}
        WHERE TRIM(rm_code) = TRIM(%s)
        {seg}
    """
    with connection.cursor() as cur:
        cur.execute(sql, params)
        row = dict(zip([c[0] for c in cur.description], cur.fetchone()))

    ladder = [("yester_1_bal", "yesterday"), ("yester_2_bal", "2 days ago")] + [
        (c, f"as at {label}") for c, label in months
    ]
    for key, label in ladder:
        v = row.get(key)
        if v and float(v) > 0:
            return float(v), label
    return 0.0, None


def rm_balances(sales_code):
    """An RM's deposit and loan position, from the rows the trend chart plots.

    → {total_deposit_balance, deposits_as_at, total_loans, loans_as_at}"""
    dep, dep_at = _rm_balance("daily_balance_movement", sales_code)
    loan, loan_at = _rm_balance("loan_daily_balance_movement", sales_code)
    return {
        "total_deposit_balance": dep,
        "deposits_as_at": dep_at,
        "total_loans": loan,
        "loans_as_at": loan_at,
    }


#: Periods the RM's top movers can be asked for → (label, base column or None).
#: None: the day before (yester_2_bal against yester_1_bal).
MOVER_PERIODS = ("day", "month", "year")


def rm_top_movers(sales_code, period="month", limit=10):
    """The customers on this RM's deposit book whose balance rose most
    (inflows) and fell most (outflows) over a period.

    → ``{"period", "as_at", "base", "inflows", "outflows", "problem"}``;
    each row ``{cust_cif, name, segment, accounts, base_balance, balance,
    movement}``.

    The same book as the Total Deposits tile (:func:`rm_balances`):
    daily_balance_movement on ``TRIM(rm_code)``, INTERNAL ACCOUNTS and VIRTUAL
    left out, positive balances only. Movement is the change in balance per
    customer - an account opened in the period counts from 0, one closed in it
    goes to 0. It is the net of everything in and out, not the gross
    transactions.

    * ``day``   - yesterday against the day before;
    * ``month`` - yesterday against the last closed month end;
    * ``year``  - yesterday against last December's close.

    When yesterday's column has not loaded for the book, the day before is the
    position (said in ``as_at``); a period whose base column is missing says
    so in ``problem`` rather than measuring against nothing."""
    if period not in MOVER_PERIODS:
        period = "month"
    limit = max(1, min(int(limit or 10), 50))
    table = "daily_balance_movement"
    columns = _table_columns(table)
    empty = {"period": period, "as_at": None, "base": None,
             "inflows": [], "outflows": [], "problem": None}
    seg = ("AND COALESCE(customer_segment, '') <> ALL(%s)"
           if "customer_segment" in columns else "")
    seg_params = [list(_BAL_EXCLUDE)] if seg else []

    # Where the book is now: yesterday, else the day before.
    with connection.cursor() as cur:
        cur.execute(f"""
            SELECT SUM(yester_1_bal) FILTER (WHERE yester_1_bal > 0),
                   SUM(yester_2_bal) FILTER (WHERE yester_2_bal > 0)
            FROM {table} WHERE TRIM(rm_code) = TRIM(%s) {seg}""",
            [sales_code] + seg_params)
        y1, y2 = cur.fetchone()
    if y1 and float(y1) > 0:
        now_col, now_label = "yester_1_bal", "yesterday"
    elif y2 and float(y2) > 0:
        now_col, now_label = "yester_2_bal", "2 days ago (yesterday's balances have not loaded)"
    else:
        return {**empty, "problem": "no deposit balances under this sales code"}

    if period == "day":
        if now_col != "yester_1_bal":
            return {**empty, "as_at": now_label,
                    "problem": "yesterday's balances have not loaded, so there is "
                               "no day's movement to show yet"}
        base_col, base_label = "yester_2_bal", "the day before"
    elif period == "month":
        months = [(c, lbl) for c, lbl in _closed_months() if c in columns]
        if not months:
            return {**empty, "as_at": now_label,
                    "problem": f"{table} has no closed month-end column"}
        base_col, base_label = months[0][0], months[0][1]
    else:
        year = datetime.now().year
        base_col = f"dec_{str(year - 1)[-2:]}_bal"
        base_label = f"31 December {year - 1}"
        if base_col not in columns:
            return {**empty, "as_at": now_label,
                    "problem": f"{table} has no {base_col} column to measure "
                               f"the year from"}

    name = "MAX(full_name)" if "full_name" in columns else "NULL"
    segment = "MAX(customer_segment)" if "customer_segment" in columns else "NULL"
    sql = f"""
        WITH per_customer AS (
            SELECT TRIM(cust_cif::text) AS cust_cif,
                   {name} AS name,
                   {segment} AS segment,
                   COUNT(*) AS accounts,
                   COALESCE(SUM({base_col}) FILTER (WHERE {base_col} > 0), 0) AS base_balance,
                   COALESCE(SUM({now_col}) FILTER (WHERE {now_col} > 0), 0) AS balance
            FROM {table}
            WHERE TRIM(rm_code) = TRIM(%s) {seg}
            GROUP BY TRIM(cust_cif::text)
        ), moved AS (
            SELECT *, balance - base_balance AS movement FROM per_customer
        )
        (SELECT 'in' AS side, * FROM moved WHERE movement > 0
         ORDER BY movement DESC LIMIT %s)
        UNION ALL
        (SELECT 'out' AS side, * FROM moved WHERE movement < 0
         ORDER BY movement ASC LIMIT %s)
    """
    with connection.cursor() as cur:
        cur.execute(sql, [sales_code] + seg_params + [limit, limit])
        cols = [c[0] for c in cur.description]
        rows = [dict(zip(cols, r)) for r in cur.fetchall()]

    def shape(r):
        return {"cust_cif": r["cust_cif"], "name": r["name"], "segment": r["segment"],
                "accounts": int(r["accounts"] or 0),
                "base_balance": float(r["base_balance"] or 0),
                "balance": float(r["balance"] or 0),
                "movement": float(r["movement"] or 0)}

    return {"period": period, "as_at": now_label, "base": base_label,
            "inflows": [shape(r) for r in rows if r["side"] == "in"],
            "outflows": [shape(r) for r in rows if r["side"] == "out"],
            "problem": None}


def allocated_loan_book(sales_code, column):
    """The loan balance, in one of loan_daily_balance_movement's balance
    columns (dec_25_bal, sep_26_bal, yester_1_bal ...), of the customers
    allocated to this sales code now - matched by customer, not by the RM code
    the loans are booked under -> float, or None when none is above 0."""
    table = "loan_daily_balance_movement"
    columns = _table_columns(table)
    if not columns or "cust_cif" not in columns or column not in columns:
        raise ValueError(f"{table} has no cust_cif or {column} column")
    seg = ("AND COALESCE(l.customer_segment, '') <> ALL(%s)"
           if "customer_segment" in columns else "")
    params = [sales_code] + ([list(_BAL_EXCLUDE)] if seg else [])
    with connection.cursor() as cur:
        cur.execute(f"""
            SELECT SUM(l.{column}) FILTER (WHERE l.{column} > 0)
            FROM {table} l
            WHERE split_part(TRIM(l.cust_cif::text), '.', 1) ~ '^[0-9]+$'
              AND split_part(TRIM(l.cust_cif::text), '.', 1)::bigint IN ({_BOOK_IDS})
              {seg}""", params)
        value = cur.fetchone()[0]
    return None if value is None else float(value)


def allocated_book_bases(sales_code, year):
    """The bases the desk's Summary Allocation sheet holds, measured on the
    portfolio allocated to this RM NOW -> {"customers", "december_loan_book",
    "problems"}.

    The sheet is built from each RM's allocated portfolio: its Count is the
    number of customers allocated (Faith Muthinja's 117, grown 20% on her
    card), its loan base that book's December close. Somebody the desk has
    not put on the sheet - a joiner such as Jackson Nyawa (JN3696) - has no
    such row, and their sales code has no history of its own: last December
    their customers sat under another RM's code. So the same figures are
    taken from the customers allocated to them, matched by customer, not by
    the RM code the balances were booked under.
    """
    # "zero": bases that were READ and came out at nothing - a genuine zero,
    # not a failure to read.
    out = {"customers": None, "december_loan_book": None, "problems": {}, "zero": []}
    with connection.cursor() as cur:
        cur.execute(f"SELECT count(*) FROM ({RM_BOOK}) b", [sales_code])
        count = cur.fetchone()[0]
    out["customers"] = int(count) if count else None
    if not count:
        out["problems"]["customers"] = "no customers are allocated to this sales code"
        return out
    table = "loan_daily_balance_movement"
    columns = _table_columns(table)
    base_column = f"dec_{str(int(year))[-2:]}_bal"
    if not columns or "cust_cif" not in columns or base_column not in columns:
        out["problems"]["december_loan_book"] = (
            f"{table} has no cust_cif or {base_column} column to read the "
            f"allocated customers' December loan book from")
        return out
    value = allocated_loan_book(sales_code, base_column)
    if value is None:
        out["problems"]["december_loan_book"] = (
            f"the customers allocated to this sales code had no loan balance "
            f"at December {year}")
        out["zero"].append("december_loan_book")
    else:
        out["december_loan_book"] = float(value)
    return out


def rm_growth(table, sales_code, as_at=None):
    """An RM's YTD GROWTH in one balance-movement table.

    → ``{"position", "base", "growth", "as_at", "as_at_label", "problem"}``
    where ``as_at`` is a real date, not a phrase.

    The scorecard measures growth, not position: "Deposit Growth" against a
    ``target_deposits_value`` is this year's movement — the balance now minus
    last December's close. Scoring a position against a growth target would
    credit every RM with their entire opening book and read several hundred
    percent on day one.

    Position and base are read in ONE statement with ONE set of filters, which
    is the whole reason this is not two calls to :func:`_rm_balance`. The
    position excludes INTERNAL ACCOUNTS and VIRTUAL; an opening balance that
    did not exclude them would be measured over a different population, and the
    difference between the two would not be growth at all — it would be the
    internal accounts.

    ``as_at`` is returned because the target has to be pro-rated to the same
    date as the actual. A balance as at 30 September compared against a target
    pro-rated to 9 October is nine days of plan the RM has not been given
    credit for.
    """
    columns = _table_columns(table)
    if not columns:
        return {"position": None, "base": None, "growth": None, "as_at": None,
                "as_at_label": None, "problem": f"{table} is not in the database"}

    # ``as_at`` is the month end a NAMED-MONTH card is for. Without it this
    # always answered with the newest balance it could find - "yesterday" -
    # so a September scorecard was scored on October's deposit and asset
    # books. The live card still wants yesterday, which is why this is a
    # parameter rather than a change of default.
    today = as_at or datetime.now().date()
    base_column = f"dec_{str(today.year - 1)[-2:]}_bal"
    if base_column not in columns:
        return {"position": None, "base": None, "growth": None, "as_at": None,
                "as_at_label": None,
                "problem": f"{table} has no {base_column} column, so there is "
                           f"no opening balance for {today.year} to grow from"}

    # The ladder, but only rungs INSIDE this year: a position taken from last
    # October would be compared against last December's close and come back as
    # a negative "growth" for a book that has not shrunk.
    months = [(c, lbl) for c, lbl in _closed_months()
              if c in columns and c.endswith(f"_{str(today.year)[-2:]}_bal")]
    # The OPEN month (the card asked for today) reads yesterday's balance, as
    # the daily deposit movement report does; only a closed month is held to
    # its month-end column. Before this the November card read 31 October.
    if as_at is not None and as_at >= datetime.now().date() - timedelta(days=1):
        as_at = None
    if as_at is not None:
        # No "yesterday" rung, and no month AFTER the one asked for: either
        # would answer with a balance from outside the card's period.
        months = [(c, lbl) for c, lbl in months
                  if _month_end(c) is not None and _month_end(c) <= as_at]
        ladder = [(c, f"as at {lbl}") for c, lbl in months]
    else:
        ladder = [(c, "yesterday" if c == "yester_1_bal" else "2 days ago")
                  for c in ("yester_1_bal", "yester_2_bal") if c in columns]
        ladder += [(c, f"as at {lbl}") for c, lbl in months]
    if not ladder:
        return {"position": None, "base": None, "growth": None, "as_at": None,
                "as_at_label": None,
                "problem": (f"{table} has no balance column at or before "
                            f"{as_at:%b %Y}" if as_at else
                            f"{table} has no balance column for {today.year} yet")}

    wanted = [c for c, _ in ladder] + [base_column]
    if table == "daily_balance_movement" and {"cust_cif", "open_date",
                                              "sale_code"} <= set(columns):
        return _report_deposit_growth(sales_code, today, ladder, wanted,
                                      base_column)
    seg = ("AND COALESCE(customer_segment, '') <> ALL(%s)"
           if "customer_segment" in columns else "")
    params = [sales_code] + ([list(_BAL_EXCLUDE)] if seg else [])
    sql = f"""
        SELECT {", ".join(f"SUM({c}) FILTER (WHERE {c} > 0) AS {c}"
                          for c in wanted)}
        FROM {table}
        WHERE TRIM(rm_code) = TRIM(%s)
        {seg}
    """
    with connection.cursor() as cur:
        cur.execute(sql, params)
        row = dict(zip([c[0] for c in cur.description], cur.fetchone()))

    position = as_at_label = as_at = None
    for column, label in ladder:
        value = row.get(column)
        if value and float(value) > 0:
            position, as_at_label = float(value), label
            as_at = (today - timedelta(days=1 if column == "yester_1_bal" else 2)
                     if column.startswith("yester_") else _month_end(column))
            break

    if position is None:
        return {"position": None, "base": None, "growth": None, "as_at": None,
                "as_at_label": None,
                "problem": "this sales code has no balances in "
                           f"{table} for {today.year}"}

    base = row.get(base_column)
    # A missing opening balance is NOT zero. An RM who has been in the seat for
    # years and whose December column did not load would be credited with their
    # whole book as growth.
    if base is None:
        return {"position": position, "base": None, "growth": None,
                "as_at": as_at, "as_at_label": as_at_label,
                "problem": f"no {base_column} balance for this sales code, so "
                           f"this year's growth cannot be worked out"}

    base = float(base)
    return {"position": position, "base": base, "growth": position - base,
            "as_at": as_at, "as_at_label": as_at_label, "problem": None}


def _report_deposit_growth(sales_code, today, ladder, wanted, base_column):
    """An RM's deposit growth exactly as the bank's daily deposit movement
    report computes it (datawarehouse-etls daily_balance_movement.py,
    summarise_rm_portfoio_movement - the report sent every morning):

    * every balance below nought counts as nought (replace_negative_with_zero);
    * a customer is NEW when the earliest account of their cif opened after
      1 January of the year (current_yr_check);
    * existing customers are grouped by rm_code: balance now - December
      balance (Allocated_Portfolio_Change);
    * new customers are grouped by the seller's sale_code: their whole
      balance now (New_Portfolio);
    * growth = the two added (Portfolio_Change). No segment is left out.

    The base a rate target applies to is the existing customers' December
    balance - the report's Growth_% denominator.
    """
    code = (sales_code or "").strip().upper()
    year_start = date(today.year, 1, 1)
    picks = []
    for c in wanted:
        picks.append(f"SUM(GREATEST(COALESCE({c}, 0), 0)) FILTER "
                     f"(WHERE NOT is_new AND UPPER(TRIM(rm_code)) = %(code)s) AS old_{c}")
        picks.append(f"SUM(GREATEST(COALESCE({c}, 0), 0)) FILTER "
                     f"(WHERE is_new AND UPPER(TRIM(sale_code)) = %(code)s) AS new_{c}")
    sql = f"""
        WITH mine AS (
            SELECT * FROM daily_balance_movement
            WHERE UPPER(TRIM(rm_code)) = %(code)s OR UPPER(TRIM(sale_code)) = %(code)s
        ), firsts AS (
            SELECT cust_cif, MIN(open_date) AS first_open
            FROM daily_balance_movement
            WHERE cust_cif IN (SELECT cust_cif FROM mine)
            GROUP BY cust_cif
        ), d AS (
            SELECT m.*, COALESCE(f.first_open::date > %(year_start)s, FALSE) AS is_new
            FROM mine m LEFT JOIN firsts f ON f.cust_cif = m.cust_cif
        )
        SELECT {", ".join(picks)} FROM d
    """
    with connection.cursor() as cur:
        cur.execute(sql, {"code": code, "year_start": year_start})
        row = dict(zip([c[0] for c in cur.description], cur.fetchone()))

    def total(prefix, column):
        value = row.get(f"{prefix}_{column}")
        return float(value) if value is not None else 0.0

    position = as_at_label = as_at = chosen = None
    for column, label in ladder:
        held = total("old", column) + total("new", column)
        if held > 0:
            position, as_at_label, chosen = held, label, column
            as_at = (today - timedelta(days=1 if column == "yester_1_bal" else 2)
                     if column.startswith("yester_") else _month_end(column))
            break
    if position is None:
        return {"position": None, "base": None, "growth": None, "as_at": None,
                "as_at_label": None,
                "problem": "this sales code has no balances in "
                           f"daily_balance_movement for {today.year}"}
    if row.get(f"old_{base_column}") is None and row.get(f"new_{base_column}") is None:
        return {"position": position, "base": None, "growth": None,
                "as_at": as_at, "as_at_label": as_at_label,
                "problem": f"no {base_column} balance for this sales code, so "
                           f"this year's growth cannot be worked out"}
    base = total("old", base_column)
    growth = (total("old", chosen) - base) + total("new", chosen)
    return {"position": position, "base": base, "growth": growth,
            "as_at": as_at, "as_at_label": as_at_label, "problem": None}


def _month_end(column):
    """``sep_26_bal`` → ``date(2026, 9, 30)``."""
    month, yy, _ = column.split("_")
    year = 2000 + int(yy)
    index = _MONTHS.index(month)
    day = _MONTH_END[index]
    if index == 1 and year % 4 == 0 and (year % 100 != 0 or year % 400 == 0):
        day = 29
    return date(year, index + 1, day)


_FTP_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun",
               "jul", "aug", "sep", "oct", "nov", "dec")
#: The RM's book as whole-number customer ids, so the large tables' own
#: cust_id indexes can be used.
_BOOK_IDS = f"""
    SELECT TRIM(b.cust_id::text)::bigint FROM ({RM_BOOK}) b
    WHERE TRIM(b.cust_id::text) ~ '^[0-9]+$'
"""


def finance_rm_cifs(sales_code, year):
    """The customers Finance's IFRS workbook attributes to this RM for
    ``year`` -> [cif], or None when no map is loaded for that year (see
    staff_management.ifrs_movement.read_rm_map). Finance writes rm_code as the
    sales code (AKL3116) or the staff number alone (4310)."""
    import re

    from apps.staff_management import ifrs_movement, workbook_cards

    stored = workbook_cards.saved(ifrs_movement.RM_MAP_KIND.format(year=year))
    if not stored or not stored.get("map"):
        return None
    code = (sales_code or "").replace(" ", "").upper()
    digits = re.search(r"(\d+)$", code)
    pf = digits.group(1) if digits else None
    # One entry per listing: a cif Finance lists twice under the RM counts
    # twice, as its rm_summary pivot counts it.
    return [int(cif) for cif, rms in stored["map"].items()
            for rm in (rms if isinstance(rms, list) else [rms])
            if rm == code or (pf and rm == pf)]


def _ifrs_loss(sales_code, start, end):
    """-(P&L charge - interest adjustment) over [start, end), on the customers
    Finance attributes to the RM when its map for that year is loaded, else on
    the RM's allocated book -> (loss, rows seen)."""
    cifs = finance_rm_cifs(sales_code, start.year)
    with connection.cursor() as cursor:
        if cifs is not None:
            cursor.execute("""
                SELECT -COALESCE(SUM(COALESCE(l.pl_charge, 0) - COALESCE(l.int_adj, 0)), 0),
                       COUNT(*)
                FROM loans_mom_ifrs_movement l
                JOIN unnest(%s::bigint[]) AS listed(cif)
                  ON l.cust_code_strategy ~ '^[0-9]+$'
                 AND l.cust_code_strategy::bigint = listed.cif
                WHERE l.eom_date >= %s AND l.eom_date < %s""",
                           [cifs or [-1], start, end])
        else:
            cursor.execute(f"""
                SELECT -COALESCE(SUM(COALESCE(l.pl_charge, 0) - COALESCE(l.int_adj, 0)), 0),
                       COUNT(*)
                FROM loans_mom_ifrs_movement l
                WHERE l.eom_date >= %s AND l.eom_date < %s
                  AND l.cust_code_strategy ~ '^[0-9]+$'
                  AND l.cust_code_strategy::bigint IN ({_BOOK_IDS})""",
                           [start, end, sales_code])
        loss, rows = cursor.fetchone()
    return float(loss or 0), int(rows or 0)


def rm_income_ytd(sales_code, as_at):
    """The parts of an RM's Income Contribution, 1 January to the end of
    ``as_at``'s month → {interest_income, interest_expenses, nfi, ftp, loan_loss}.

    For the scorecard, which reads a named month. ``rm_revenue`` (the portfolio
    pages) reads a stored snapshot and the year to date as of today, so a
    September card read October too. Checked against the desk's September 2026
    figures for three RMs:

    * revenue is ``revenue`` - the table Finance's scorecard_finance_revenue.sql
      dumps - by income_category and trx_date. interest_expenses is stored
      NEGATIVE.
    * FTP is the month columns of ``cust_monthly_ftp``: its ``total_ftp`` does not
      equal its own months (50.6m against 65.4m for one RM).
    * loan loss is the IFRS movement's month ends, negated: a charge is negative.
    """
    start = date(as_at.year, 1, 1)
    end = (as_at.replace(day=28) + timedelta(days=4)).replace(day=1)
    ftp_sum = " + ".join(f"COALESCE(f.{m}_ftp, 0)" for m in _FTP_MONTHS[:as_at.month])
    with connection.cursor() as cursor:
        cursor.execute(f"""
            SELECT
              COALESCE(SUM(r.sum_dc) FILTER (WHERE r.income_category = 'interest_income'), 0),
              COALESCE(SUM(r.sum_dc) FILTER (WHERE r.income_category = 'interest_expenses'), 0),
              COALESCE(SUM(r.sum_dc) FILTER (WHERE r.income_category = 'nfi'), 0)
            FROM revenue r
            WHERE r.trx_date >= %s AND r.trx_date < %s
              AND r.cust_id IN ({_BOOK_IDS})""", [start, end, sales_code])
        interest_income, interest_expenses, nfi = cursor.fetchone()
        cursor.execute(f"""
            SELECT COALESCE(SUM({ftp_sum}), 0)
            FROM cust_monthly_ftp f
            WHERE f.current_year = %s AND f.cust_cif IN ({_BOOK_IDS})""",
                       [as_at.year, sales_code])
        ftp = cursor.fetchone()[0]
    loan_loss, _rows = _ifrs_loss(sales_code, start, end)
    return {"interest_income": float(interest_income or 0),
            "interest_expenses": float(interest_expenses or 0),
            "nfi": float(nfi or 0), "ftp": float(ftp or 0),
            "loan_loss": float(loan_loss or 0)}


def rm_revenue(sales_code):
    """RM revenue breakdown by income_category — verbatim port of old core.revenue().
    Rows are (sales_code, income_category, value): the STORED portfolio_rm_revenue
    categories (interest_income / interest_expenses / nfi) UNION the COMPUTED ftp
    (cust_monthly_ftp) and loan_loss (loans_mom_ifrs_movement) rows.

    The previous version returned only portfolio_rm_revenue.values(), so the ftp and
    loan_loss categories were absent and rendered as zeros on the frontend."""
    query = f"""
        WITH valid_portfolio AS ({RM_BOOK}),
        valid_loans AS (
            SELECT *
            FROM loans_mom_ifrs_movement l
            WHERE EXTRACT(YEAR FROM eom_date) = EXTRACT(YEAR FROM CURRENT_DATE)
            AND cust_code_strategy ~ '^[0-9]+$'
        )
        SELECT *
        FROM portfolio_rm_revenue
        WHERE sales_code = %s

        UNION ALL

        SELECT
            %s AS sales_code,
            'ftp' AS income_category,
            COALESCE(SUM(ftp.total_ftp), 0) AS value
        FROM cust_monthly_ftp ftp
        JOIN valid_portfolio vp ON ftp.cust_cif = vp.cust_id
        WHERE ftp.current_year = EXTRACT(YEAR FROM CURRENT_DATE)

        UNION ALL

        SELECT
            %s AS sales_code,
            'loan_loss' AS income_category,
            -SUM(COALESCE(l.pl_charge, 0) - COALESCE(l.int_adj, 0)) AS value
        FROM valid_loans l
        JOIN valid_portfolio vp ON l.cust_code_strategy::int = vp.cust_id
    """
    with connection.cursor() as cursor:
        cursor.execute(query, [sales_code, sales_code, sales_code, sales_code])
        columns = [col[0] for col in cursor.description]
        return [_json_safe(dict(zip(columns, row))) for row in cursor.fetchall()]


def loan_trends_data(sales_code):
    """RM loan trends — per-account loan balance rows for an RM's book, with the
    month-end balance columns the frontend aggregator expects (customer_segment +
    mon_YY_bal + yester_1/2_bal). Verbatim port of old core.loan_trends_data()."""
    ybl = str(current_year - 2)[-2:]
    py = str(previous_year)[-2:]
    cy = str(current_year)[-2:]
    sql = f"""
        SELECT id::text, cust_cif::text, acc_num::text, brn_code::text, prod_id::text,
               customer_segment::text, financial_sector::text, activity_sector::text, segment_code::text,
               dec_{ybl}_bal::text,
               mar_{py}_bal::text, jun_{py}_bal::text, sep_{py}_bal::text, dec_{py}_bal::text,
               jan_{cy}_bal::text, feb_{cy}_bal::text, mar_{cy}_bal::text, apr_{cy}_bal::text,
               may_{cy}_bal::text, jun_{cy}_bal::text, jul_{cy}_bal::text, aug_{cy}_bal::text,
               sep_{cy}_bal::text, oct_{cy}_bal::text, nov_{cy}_bal::text, dec_{cy}_bal::text,
               yester_2_bal::text, yester_1_bal::text, rm_code::text, diaspora_check::text,
               open_date::text, sale_code::text, full_name::text
        FROM loan_daily_balance_movement
        WHERE trim(rm_code) = %s
    """
    with connection.cursor() as cur:
        cur.execute(sql, [sales_code])
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


def customer_loans(cust_id):
    return Loans.objects.filter(cust_id=cust_id)


def customer_accounts(cust_id):
    return Accounts.objects.filter(cust_id=cust_id)


def customer_accounts_history(cust_id):
    return AccountsHistory.objects.filter(cust_id=cust_id)


def customer_feedback(cust_id):
    return Feedback.objects.filter(cust_id=cust_id)


def customer_fixed_deposits(sales_code):
    return Accounts.objects.filter(
        sales_code__iexact=sales_code,
        product_type__icontains="FD",
    ) if hasattr(Accounts, "sales_code") else Accounts.objects.filter(
        product_type__icontains="FD"
    )


def loans_mom_ifrs_movement_by_sales_code(sales_code):
    # Return all IFRS movement records — filtering by RM happens via cust_code_strategy
    return LoansMomIFRSMovement.objects.filter(cust_code_strategy=sales_code)


def loans_arrears_by_sales_code(sales_code):
    # Match the OLD backend exactly (core.core LoansArrears*ByRmCode):
    #   LEFT JOIN retail_allocated_portfolio rap ON rap.cust_id = lns.cust_id
    #   WHERE lns.days_in_arrears > 0
    #     AND LOWER(TRIM(rap.sales_code)) = LOWER(TRIM(%s))
    # A loan belongs to an RM when the loan's CUSTOMER is allocated to that RM in
    # retail_allocated_portfolio — NOT via loans.account_officer (that column is not
    # the RM allocation key; filtering on it returns zero rows, which is why every
    # arrears widget rendered empty). sales_code is CHAR-padded in the warehouse, so
    # trim + lower both sides.
    cust_ids = (
        RetailAllocatedPortfolio.objects
        .annotate(_sc=Lower(Trim("sales_code")))
        .filter(_sc=(sales_code or "").strip().lower())
        .values("cust_id")
    )
    return (
        Loans.objects
        .filter(cust_id__in=cust_ids, days_in_arrears__gt=0)
        .order_by("days_in_arrears")  # deterministic order for pagination (old backend: days_in_arrears ASC)
    )


def ppc(sales_code):
    """RM products-per-customer → {ppc} (old core.ppc)."""
    qs = RetailAllocatedPortfolio.objects.raw('''
        WITH ppc_calc AS (
            SELECT DISTINCT ON (hf.cust_id) hf.cust_id AS cust, fd, ca, internal, mobile, mortagage, sa
            FROM hf_customer hf
            LEFT JOIN phone_number pn ON hf.cust_id = pn.cust_id
            LEFT JOIN (
                SELECT DISTINCT ON (cust_id) *
                FROM retail_allocated_portfolio
                WHERE cust_id IS NOT NULL
                ORDER BY cust_id, updated_at DESC NULLS LAST, ctid DESC
            ) rap ON hf.cust_id = rap.cust_id
            WHERE 1 = 1 AND rap.sales_code = %s
        )
        SELECT 1 AS id,
               Count(DISTINCT cust) AS number_of_customers,
               SUM((CASE WHEN fd >= 1 THEN 1 ELSE 0 END)
                 + (CASE WHEN ca >= 1 THEN 1 ELSE 0 END)
                 + (CASE WHEN sa::NUMERIC >= 1 THEN 1 ELSE 0 END)
                 + (CASE WHEN (mortagage >= 1) THEN 1 ELSE 0 END))::NUMERIC
               / NULLIF(Count(cust)::NUMERIC, 0) AS ppc
        FROM ppc_calc
    ''', [sales_code])
    rows = list(qs)
    return {"ppc": rows[0].ppc} if rows else {"ppc": 0}


def top_ftp_customers_for_rm(sales_code):
    """Top-10 customers by FTP revenue for an RM → [{cust_cif, customer_name, revenue_value}]."""
    with connection.cursor() as cur:
        cur.execute("""
            SELECT ftp.cust_cif, rap.customer_name, ftp.total_ftp AS revenue_value
            FROM cust_monthly_ftp ftp
            JOIN (
                SELECT DISTINCT ON (cust_id) *
                FROM retail_allocated_portfolio
                WHERE cust_id IS NOT NULL
                ORDER BY cust_id, updated_at DESC NULLS LAST, ctid DESC
            ) rap ON ftp.cust_cif = rap.cust_id
            WHERE rap.sales_code = %s
              AND ftp.current_year = EXTRACT(YEAR FROM CURRENT_DATE)
            ORDER BY ftp.total_ftp DESC
            LIMIT 10
        """, [sales_code])
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


def top_loan_loss_customers_for_rm(sales_code):
    """Top-10 customers by loan loss for an RM → [{cust_code_strategy, customer_name, revenue_value}]."""
    with connection.cursor() as cur:
        cur.execute("""
            SELECT l.cust_code_strategy, l.customer_name,
                   -SUM(COALESCE(l.pl_charge, 0) - COALESCE(l.int_adj, 0)) AS revenue_value
            FROM loans_mom_ifrs_movement l
            JOIN (
                SELECT DISTINCT ON (cust_id) *
                FROM retail_allocated_portfolio
                WHERE cust_id IS NOT NULL
                ORDER BY cust_id, updated_at DESC NULLS LAST, ctid DESC
            ) rap ON l.cust_code_strategy = CAST(rap.cust_id AS VARCHAR)
            WHERE rap.sales_code = %s
              AND EXTRACT(YEAR FROM eom_date) = EXTRACT(YEAR FROM CURRENT_DATE)
              AND cust_code_strategy ~ '^[0-9]+$'
            GROUP BY l.cust_code_strategy, l.customer_name
            ORDER BY revenue_value ASC
            LIMIT 10
        """, [sales_code])
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


def top_10_customers_per_income_category_for_rm(sales_code):
    """Top-10 customers per income_category for an RM → {category: [{cust_id, customer_name, revenue_value}]}."""
    with connection.cursor() as cur:
        cur.execute("SELECT DISTINCT income_category FROM revenue")
        categories = [row[0] for row in cur.fetchall()]
        result = {}
        for category in categories:
            order = "ASC" if category == "interest_expenses" else "DESC"
            cur.execute(f"""
                SELECT r.cust_id, rap.customer_name, SUM(r.sum_dc) AS revenue_value
                FROM revenue r
                JOIN (
                    SELECT DISTINCT ON (cust_id) *
                    FROM retail_allocated_portfolio
                    WHERE cust_id IS NOT NULL
                    ORDER BY cust_id, updated_at DESC NULLS LAST, ctid DESC
                ) rap ON r.cust_id = rap.cust_id
                WHERE rap.sales_code = %s AND r.income_category = %s
                GROUP BY r.cust_id, rap.customer_name
                ORDER BY revenue_value {order}
                LIMIT 10
            """, [sales_code, category])
            cols = [c[0] for c in cur.description]
            result[category] = [dict(zip(cols, row)) for row in cur.fetchall()]
        return result


def rm_loan_loss(sales_code, year=None):
    """One RM's loan loss for a whole year, signed as the card shows it.

    The same measure :func:`rm_revenue` returns, cut to one year and returned
    as a POSITIVE provision charged — which is the convention the scorecard's
    actual uses, and the opposite of the income category in ``rm_revenue``
    (where a charge is a negative contribution to income).

    It exists for the PREVIOUS year, because that is what the Loan Loss
    target is built on. Every card that carries the line states the target as
    a reduction on the person's own prior-year provision — Commercial and
    Commercial-Trade at 20%, Ultimate at two thirds — so the prior year is
    not history here, it is the plan.

    Returns ``(value, problem)``. ``None`` with a reason rather than a zero:
    an RM whose prior year cannot be read has no target, and scoring them
    against a target of nought would divide by zero or hand them full marks
    for a book nobody measured.
    """
    if year is None:
        year = date.today().year - 1
    # Finance's attribution when its map for that year is loaded, else the book.
    loss, rows_seen = _ifrs_loss(sales_code, date(year, 1, 1), date(year + 1, 1, 1))
    if not rows_seen:
        # No rows at all is NOT a nil provision. Either this RM's book had no
        # movement that year or the IFRS movement table does not go back that
        # far, and the two look identical from here - so neither is reported
        # as a figure.
        return None, (f"the IFRS movement table has no {year} rows for your "
                      f"book, so last year's provision cannot be read")
    # rm_revenue negates it; negate back to the charge the card shows.
    return float(-(loss or 0)), ""
