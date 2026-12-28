"""Bank revenue, live from the ledger - the Business Performance "Bank revenue" page.

Reads the tables the ETL script ``bank_revenue_tracking.py`` (datawarehouse-etls repo) writes to
the warehouse every morning:

* ``bank_rev_line_daily_v`` - each revenue line by day: core-banking ledger (Profits
  GLI_TRX_EXTRACT, mapped through Finance's GL mapping files) plus Finance's SAP stage-3 and rent
  journals;
* ``bank_rev_gl_daily`` / ``bank_rev_gl`` - the GL detail behind each line (the "why");
* ``bank_rev_budget`` - Finance's monthly budget per line (the revenue tracker's TARGET column);
* ``bank_rev_check`` / ``bank_rev_run`` - the Profits vs lake trial-balance check and run log.

Read-only. Nothing here computes a figure the ETL did not write; the same rules as the director's
mail (month to date vs the same days last month, budget pro rata by days) so the page and the mail
always agree. Until the ETL has run once the tables do not exist, and the endpoint says so.
"""
import calendar
import datetime as dt
import logging
from collections import defaultdict

from django.db import connections, transaction
from rest_framework.permissions import BasePermission
from rest_framework.response import Response
from rest_framework.views import APIView

logger = logging.getLogger(__name__)

DW = "datawarehouse"
#: Bank P&L is not for every signed-in user: the strategy team, EXCO, the CEO's office, Finance.
READ_GROUPS = {"business_performance", "ceo", "exco", "finance"}
TIMEOUT_MS = 20000


class CanReadBankRevenue(BasePermission):
    def has_permission(self, request, view):
        u = request.user
        if not (u and u.is_authenticated):
            return False
        if u.is_superuser:
            return True
        return bool(set(u.groups.values_list("name", flat=True)) & READ_GROUPS)


def _rows(cur, sql, params=()):
    cur.execute(sql, params)
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def _f(v):
    return float(v) if v is not None else None


def _d(v):
    return v.isoformat() if v is not None else None


def _parse_date(raw):
    try:
        return dt.datetime.strptime(raw, "%Y-%m-%d").date() if raw else None
    except ValueError:
        return None


class BankRevenueView(APIView):
    """GET ?as_of=YYYY-MM-DD (default: the latest ledger day)."""
    permission_classes = [CanReadBankRevenue]

    def get(self, request):
        cap = _parse_date(request.query_params.get("as_of")) or dt.date.today()
        try:
            with transaction.atomic(using=DW), connections[DW].cursor() as cur:
                cur.execute("SET LOCAL statement_timeout = %s" % TIMEOUT_MS)
                cur.execute("SELECT to_regclass('bank_rev_run'), to_regclass('bank_rev_line_daily_v')")
                if None in cur.fetchone():
                    return Response({"loaded": False,
                                     "message": "The bank revenue tables are not in the warehouse yet - "
                                                "bank_revenue_tracking.py has not run."})
                return Response(build(cur, cap))
        except Exception as exc:  # noqa: BLE001 - say what failed rather than a bare 500
            logger.exception("bank revenue read failed")
            return Response({"loaded": False, "message": "Could not read the bank revenue tables: %s" % exc},
                            status=503)


def build(cur, cap):
    run = _rows(cur, "SELECT * FROM bank_rev_run ORDER BY run_at DESC LIMIT 1")
    run = run[0] if run else {}
    cur.execute("SELECT MAX(trn_date) FROM bank_rev_gl_daily WHERE trn_date <= %s", (cap,))
    as_of = cur.fetchone()[0]
    if as_of is None:
        return {"loaded": False, "message": "No ledger days loaded up to %s." % cap.isoformat()}

    y, m, day = as_of.year, as_of.month, as_of.day
    dim = calendar.monthrange(y, m)[1]
    m_start = dt.date(y, m, 1)
    pm_end = m_start - dt.timedelta(days=1)
    pm_start = pm_end.replace(day=1)
    pm_same = pm_end.replace(day=min(day, pm_end.day))
    y_start = dt.date(y, 1, 1)
    months_done = (m - 1) + float(day) / dim

    lines = _rows(cur, "SELECT line_code, label, line_group, sort_order, proof FROM bank_rev_line ORDER BY sort_order")
    budget = {r["line_code"]: _f(r["monthly_budget"]) for r in
              _rows(cur, "SELECT line_code, monthly_budget FROM bank_rev_budget WHERE year = %s", (y,))}
    budget_source = _rows(cur, "SELECT MAX(source) AS s FROM bank_rev_budget WHERE year = %s", (y,))[0]["s"]

    def window(a, b):
        return {r["line_code"]: _f(r["amt"]) for r in _rows(
            cur, "SELECT line_code, SUM(amount_kes) AS amt FROM bank_rev_line_daily_v "
                 "WHERE trn_date BETWEEN %s AND %s GROUP BY line_code", (a, b))}

    day_amt, mtd, pmtd, ytd = window(as_of, as_of), window(m_start, as_of), window(pm_start, pm_same), \
        window(y_start, as_of)
    out_lines = []
    for ln in lines:
        c = ln["line_code"]
        b = budget.get(c)
        out_lines.append({
            "code": c, "label": ln["label"], "group": ln["line_group"], "proof": ln["proof"],
            "is_expense": c == "interest_expense",
            "day": day_amt.get(c, 0.0), "mtd": mtd.get(c, 0.0), "prev_mtd": pmtd.get(c, 0.0),
            "ytd": ytd.get(c, 0.0),
            "budget_month": b, "budget_mtd": b * day / dim if b is not None else None,
            "budget_ytd": b * months_done if b is not None else None,
        })

    monthly = [{"month": r["ym"], "line": r["line_code"], "amount": _f(r["amt"])} for r in _rows(
        cur, "SELECT to_char(trn_date, 'YYYY-MM') AS ym, line_code, SUM(amount_kes) AS amt "
             "FROM bank_rev_line_daily_v WHERE trn_date >= %s AND trn_date <= %s GROUP BY 1, 2 ORDER BY 1",
        (dt.date(y - 1, 1, 1), as_of))]

    # Day by day, last 92 days: income, interest expense, net - ledger only (SAP journals are
    # month-level adjustments dated to one day and would read as spikes).
    daily_rows = _rows(
        cur, "SELECT v.trn_date, SUM(CASE WHEN v.line_code <> 'interest_expense' THEN v.amount_kes ELSE 0 END) AS inc, "
             "SUM(CASE WHEN v.line_code = 'interest_expense' THEN v.amount_kes ELSE 0 END) AS exp "
             "FROM bank_rev_line_daily_v v WHERE v.source = 'ledger' AND v.trn_date > %s AND v.trn_date <= %s "
             "GROUP BY 1 ORDER BY 1", (as_of - dt.timedelta(days=92), as_of))
    daily = [{"date": _d(r["trn_date"]), "income": _f(r["inc"]), "interest_expense": _f(r["exp"]),
              "net": _f(r["inc"]) + _f(r["exp"])} for r in daily_rows]

    # GL drivers: MTD vs the same days last month.
    drv = _rows(
        cur, "SELECT d.gl_code, g.gl_name, g.line_code, "
             "SUM(CASE WHEN d.trn_date BETWEEN %s AND %s THEN COALESCE(d.amount_kes, d.amount) ELSE 0 END) AS mtd, "
             "SUM(CASE WHEN d.trn_date BETWEEN %s AND %s THEN COALESCE(d.amount_kes, d.amount) ELSE 0 END) AS prev "
             "FROM bank_rev_gl_daily d JOIN bank_rev_gl g ON g.gl_code = d.gl_code "
             "WHERE d.trn_date BETWEEN %s AND %s AND g.line_code IS NOT NULL GROUP BY 1, 2, 3",
        (m_start, as_of, pm_start, pm_same, pm_start, as_of))
    label = {ln["line_code"]: ln["label"] for ln in lines}
    drivers = sorted(({"gl": r["gl_code"], "gl_name": r["gl_name"], "line": label.get(r["line_code"], r["line_code"]),
                       "mtd": _f(r["mtd"]), "prev": _f(r["prev"]), "change": _f(r["mtd"]) - _f(r["prev"])}
                      for r in drv), key=lambda x: -abs(x["change"]))
    drivers = [x for x in drivers if abs(x["change"]) >= 1][:20]

    # The trial-balance check from the newest run that wrote one.
    chk = _rows(cur, "SELECT period, gl_code, currency_id, profits, lake, diff, note FROM bank_rev_check "
                     "WHERE run_at = (SELECT MAX(run_at) FROM bank_rev_check) ORDER BY period")
    line_gls = {r["gl_code"] for r in _rows(cur, "SELECT gl_code FROM bank_rev_gl WHERE line_code IS NOT NULL")}
    periods = [r for r in chk if r["gl_code"] == "ALL"]
    differing = [{"period": r["period"], "gl": r["gl_code"], "currency_id": r["currency_id"],
                  "profits": _f(r["profits"]), "lake": _f(r["lake"]), "diff": _f(r["diff"])}
                 for r in chk if r["gl_code"] != "ALL" and r["gl_code"] in line_gls and r["note"] == "differs"]
    # Consecutive TB dates that differ day by day but agree GL by GL combined (the ETL's offset rule).
    offsets = sorted({r["note"][len("agrees over "):-len(" combined")] for r in periods
                      if (r["note"] or "").startswith("agrees over ")})

    unmapped = _rows(
        cur, "SELECT d.gl_code, MAX(g.gl_name) AS gl_name, SUM(COALESCE(d.amount_kes, d.amount)) AS mtd "
             "FROM bank_rev_gl_daily d LEFT JOIN bank_rev_gl g ON g.gl_code = d.gl_code "
             "WHERE d.trn_date BETWEEN %s AND %s AND g.line_code IS NULL GROUP BY 1 "
             "HAVING ABS(SUM(COALESCE(d.amount_kes, d.amount))) >= 1 ORDER BY ABS(SUM(COALESCE(d.amount_kes, d.amount))) DESC",
        (m_start, as_of))

    return {
        "loaded": True,
        "as_of": _d(as_of), "month_start": _d(m_start), "prev_from": _d(pm_start), "prev_to": _d(pm_same),
        "days": day, "days_in_month": dim,
        "run": {"run_at": run.get("run_at").isoformat() if run.get("run_at") else None,
                "loaded_from": _d(run.get("loaded_from")), "loaded_to": _d(run.get("loaded_to")),
                "sap_extract": _d(run.get("sap_extract")), "tb_latest": _d(run.get("tb_latest")),
                "has_currency": run.get("has_currency"), "status": run.get("status")},
        "budget_source": budget_source,
        "lines": out_lines,
        "monthly": monthly,
        "daily": daily,
        "drivers": drivers,
        "checks": {"periods": len(periods), "agree": sum(1 for r in periods if r["note"] == "agree"),
                   "differing": differing, "offsets": offsets},
        "unmapped": [{"gl": r["gl_code"], "gl_name": r["gl_name"], "mtd": _f(r["mtd"])} for r in unmapped],
    }
