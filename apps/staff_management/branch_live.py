"""The branch P&L read straight from the lake, any day of any month - no
workbook, no upload.

Finance's own rule is kept: ``assets/branch_gl_map.json`` is the October 2026
Branch Accounts' GL Mapping (each SAP GL's P&L line, each branch's cost
centres - Hurlingham 19 also takes 210, Mombasa 300 310, Eldoret 410 21,
Kisumu 600 18) with each line's sign from 'This Month-BS & PL'.

Where each line is read:

* income, interest expense and fees (GL series 4, 5, 6) - ``gold_db.revenue``,
  the core-banking postings by branch (``brn_code``) and SAP GL
  (``external_gl_account``), loaded daily. Applied to October 2026 year to
  date it gives Finance's figure on 362 of 418 branch-lines to the KES '000;
  the rest are SAP-only journals (IFRS 9 fee deferral moves fees into loan
  interest; institutional deposit accruals).
* management expenses (GL series 7) - ``gold_db.sap_cost_data`` (SAP BSEG by
  cost centre ``kostl`` and GL ``hkont``). Each file is the year to its date;
  the file nearest before a month's end is that month's. BSEG_04-11-26 gives
  Finance's October figure on 939 of 1,166 branch-lines; the rest are mostly
  IFRS 16 lease journals posted at the close.

Not in the lake, so not here (named in ``NOT_IN_LAKE``): FTP, HQ income and
cost allocation, loan loss provisions, the Stage 3 interest adjustment.

All amounts KES '000, as Finance reports them.
"""
from __future__ import annotations

import calendar
import datetime
import json
import os
import re

MAP_FILE = os.path.join(os.path.dirname(__file__), "assets", "branch_gl_map.json")
GROUPS = {
    "interest_income": (8, 9, 10, 11, 12),
    "interest_expense": (15, 16, 17),
    "nfi": tuple(range(24, 38)),
    "opex": tuple(range(44, 106)),
    "provisions": (109,),
}
#: 'This Month-BS & PL' rows read from Credit's IFRS movement book, not a GL.
STAGE3_ROW, LLP_ROW = 10, 109
#: A branch column of the IFRS book is used only when it gives Finance's own
#: closed figure (rows 10 and 109, to the KES '000) for this many branches.
PROVEN_AT = 20
NOT_IN_LAKE = [
    ("FTP income", "Finance's FTP model (Branch FTP file). The FTP ETL's flat 12%/4% rule does not "
                   "give Finance's figure: on October 2026 balances the rate Finance's FTP implies "
                   "runs from 1.2% to 9.7% by branch."),
    ("Share of HQ income and HQ cost allocation", "Finance's cost allocation model (COST_ORIGI)"),
]
#: 'BSEG_04-11-26', and the August 2026 files named 'BSEG_12-08-2026.xls'.
#: 'BSEG_2025', 'BSEG_2026' and 'BSEG_Apr_2026' carry no date, so no period
#: can be told for them and they are not used.
_BSEG = re.compile(r"BSEG_(\d{2})-(\d{2})-(\d{2}|\d{4})(?:\.xls)?$")


def gl_map():
    with open(MAP_FILE, encoding="utf-8") as f:
        return json.load(f)


def _rows(sql, params=()):
    from apps.agent import trino_tools

    conn = trino_tools._connect()
    try:
        cur = conn.cursor()
        cur.execute(sql, list(params))
        return cur.fetchall()
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001 - a failed close must not mask the result
            pass


def _code(v):
    try:
        return str(int(float(v)))
    except (TypeError, ValueError):
        return str(v or "").strip()


def bseg_date(name):
    """'BSEG_04-11-26' → 2026-11-04, else None."""
    m = _BSEG.match(str(name or "").strip())
    if not m:
        return None
    d, mo, y = (int(x) for x in m.groups())
    try:
        return datetime.date(y if y > 99 else 2000 + y, mo, d)
    except ValueError:
        return None


def pick_file(names, on_or_before):
    """The newest BSEG file dated on or before ``on_or_before`` in its year."""
    dated = [(bseg_date(n), n) for n in names]
    dated = [(d, n) for d, n in dated if d and d <= on_or_before and d.year == on_or_before.year]
    return max(dated)[1] if dated else None


def read_revenue(year, month):
    """{(cost centre, GL, month): KES} and the latest posting date."""
    out, latest = {}, None
    for cc, gl, m, amount, last in _rows(
            "SELECT CAST(brn_code AS varchar), external_gl_account, partition_month, "
            "CAST(sum(sum_dc) AS double), max(trx_date) FROM delta.gold_db.revenue "
            "WHERE partition_year = ? AND partition_month <= ? GROUP BY 1, 2, 3",
            [year, month]):
        out[(_code(cc), str(gl or "").strip(), int(m))] = float(amount or 0)
        if last is not None:
            day = last.date() if hasattr(last, "date") else last
            latest = max(latest, day) if latest else day
    return out, latest


def read_bseg(name):
    """{(cost centre, GL): KES, debit +} for one BSEG file."""
    return {(_code(cc), _code(gl)): float(v or 0) for cc, gl, v in _rows(
        "SELECT CAST(CAST(kostl AS bigint) AS varchar), CAST(CAST(hkont AS bigint) AS varchar), "
        "sum(CASE WHEN shkzg = 'H' THEN -CAST(dmbtr AS double) ELSE CAST(dmbtr AS double) END) "
        "FROM delta.gold_db.sap_cost_data WHERE source_file_name = ? "
        "AND try_cast(kostl AS bigint) IS NOT NULL GROUP BY 1, 2", [name])}


def read_deposits(on_or_before):
    """The deposit book (``gold_db.raw_bsm_deposit_book``, daily) on its
    latest day up to ``on_or_before`` → (day, {Finance code: {"balance" KES,
    "rate"}}). An account belongs to its ``monitoring_unit`` (the extra cost
    centres of the GL map join their branch); balance = positive book
    balance + accrued interest; rate = balance-weighted. 31 Oct 2026 against
    Finance's Deposit_Branch 2026: 12 of 22 branches within 0.1% (River Road
    KES 914 apart, Rongai 2,678); the other 10 differ by Finance's clean-book
    reallocations, which are not in the lake (Rehani +447M, Sameer -328M)."""
    day = _rows("SELECT max(eom_date) FROM delta.gold_db.raw_bsm_deposit_book "
                "WHERE eom_date <= ?", [on_or_before])[0][0]
    if day is None:
        return None, {}
    unit_of = {cc: code for code, ccs in gl_map()["branches"].items() for cc in ccs}
    out = {}
    for unit, bal, weighted in _rows(
            "SELECT CAST(CAST(monitoring_unit AS integer) AS varchar), "
            "sum(CASE WHEN euro_book_bal > 0 THEN euro_book_bal + coalesce(accr_cr_inter_lc, 0) ELSE 0 END), "
            "sum(CASE WHEN euro_book_bal > 0 THEN euro_book_bal * rate ELSE 0 END) / 100 "
            "FROM delta.gold_db.raw_bsm_deposit_book WHERE eom_date = ? GROUP BY 1", [day]):
        code = unit_of.get(_code(unit))
        if code is None:
            continue
        o = out.setdefault(code, {"balance": 0.0, "_w": 0.0, "_b": 0.0})
        o["balance"] += float(bal or 0)
        o["_w"] += float(weighted or 0)
    for unit, plain in _rows(
            "SELECT CAST(CAST(monitoring_unit AS integer) AS varchar), "
            "sum(CASE WHEN euro_book_bal > 0 THEN euro_book_bal ELSE 0 END) "
            "FROM delta.gold_db.raw_bsm_deposit_book WHERE eom_date = ? GROUP BY 1", [day]):
        code = unit_of.get(_code(unit))
        if code in out:
            out[code]["_b"] += float(plain or 0)
    for o in out.values():
        o["rate"] = o["_w"] / o["_b"] if o["_b"] else None
        del o["_w"], o["_b"]
    day = day.date() if hasattr(day, "date") else day
    return day, out


#: The Executive Summary's lines (Finance's 'Branch Ex. summary'), each the
#: 'This Month-BS & PL' rows it adds up. FTP, HQ allocation and the few lines
#: Finance types in by hand are not in the lake.
SUMMARY = [
    ("Loan interest income", (8, 9, 10)),
    ("Interest on overdrafts", (11,)),
    ("Investment income", (12,)),
    ("Total interest income", (8, 9, 10, 11, 12)),
    ("Interest expense", (15, 16, 17)),
    ("Net interest income", (8, 9, 10, 11, 12, 15, 16, 17)),
    ("Credit services fees", (24,)),
    ("Banking services income", (27,)),
    ("Dealers profit", (37,)),
    ("Other income", (25, 26, 28, 29, 30, 31, 32, 33, 34, 35)),
    ("Non-funded income", tuple(range(24, 38))),
    ("Gross profit (before FTP)", (8, 9, 10, 11, 12, 15, 16, 17) + tuple(range(24, 38))),
    ("Staff costs", tuple(range(44, 55))),
    ("Occupancy expenses", (56,)),
    ("Office expenses", tuple(range(58, 63))),
    ("Depreciation and amortisation", tuple(range(66, 80))),
    ("Business development", (81, 82)),
    ("Other operating expenses", tuple(range(85, 106))),
    ("Total direct costs", tuple(range(44, 106))),
    ("Profit before provisions", (8, 9, 10, 11, 12, 15, 16, 17) + tuple(range(24, 38))
     + tuple(range(44, 106))),
    ("Loan loss provision", (109,)),
    ("Profit after provisions", (8, 9, 10, 11, 12, 15, 16, 17) + tuple(range(24, 38))
     + tuple(range(44, 106)) + (109,)),
]
SUMMARY_TOTALS = {"Total interest income", "Net interest income", "Non-funded income",
                  "Gross profit (before FTP)", "Total direct costs", "Profit before provisions",
                  "Profit after provisions"}


def summary(month, revenue, costs_ytd, prov_by_month):
    """Each branch's Executive Summary (Finance's 'Branch Ex. summary'):
    every SUMMARY line month by month, January to ``month``, and year to date,
    KES '000. Income is known month by month (the revenue feed has the
    month). Costs are known only to date (``costs_ytd`` {(cc, gl): KES}, the
    month's BSEG file, or None): their months, and every total that holds
    them, are None. ``prov_by_month`` {"by_code": {code: {m: (int adj, loss)
    KES}}, "months_held": {m}} or None when provisions are not proven.
    A monthly cell is None unless every part of it is known; the year to
    date is the sum of what is known, ``ytd_complete`` False when not all."""
    y, last = (int(x) for x in month.split("-"))
    mp = gl_map()
    months = list(range(1, last + 1))
    by_gl_rev = {}
    for (cc, gl, mo), v in revenue.items():
        by_gl_rev.setdefault((cc, gl), {})[mo] = v
    out = {}
    for code, ccs in mp["branches"].items():
        row = {}                             # row → ({m: value or None}, ytd or None)
        for ln in mp["lines"]:
            gls, sign = ln["gls"], ln["sign"]
            if gls[0][0] in "456":
                vals = {m: -sign * sum(by_gl_rev.get((cc, gl), {}).get(m, 0.0)
                                       for cc in ccs for gl in gls) / 1000 for m in months}
                row[ln["row"]] = (vals, sum(vals.values()))
            else:
                ytd = None if costs_ytd is None else \
                    sign * sum(costs_ytd.get((cc, gl), 0.0) for cc in ccs for gl in gls) / 1000
                row[ln["row"]] = ({m: None for m in months}, ytd)
        mine = prov_by_month["by_code"].get(code, {}) if prov_by_month else {}
        held = prov_by_month["months_held"] if prov_by_month else set()
        for r, i in ((STAGE3_ROW, 0), (LLP_ROW, 1)):
            vals = {m: (-mine.get(m, (0.0, 0.0))[i] / 1000 if m in held else None) for m in months}
            row[r] = (vals, sum(vals.values()) if last in held else None)
        lines = []
        for label, rows in SUMMARY:
            parts = [row[r] for r in rows if r in row]
            monthly = []
            for m in months:
                vals = [p[0][m] for p in parts]
                monthly.append(None if any(v is None for v in vals) else sum(vals))
            ytds = [p[1] for p in parts if p[1] is not None]
            lines.append({"line": label, "total": label in SUMMARY_TOTALS, "monthly": monthly,
                          "ytd": sum(ytds) if ytds else None,
                          "ytd_complete": len(ytds) == len(parts)})
        out[code] = lines
    return {"months": [f"{y}-{m:02d}" for m in months], "branches": out}


def _finance_codes():
    """IFRS book branch names → Finance's branch code (22 branches)."""
    from . import banca_commission as bc
    from .bb_live_feeds import branch_key

    out = {}
    for code, name in bc.BRANCHES.items():
        out[branch_key(name)] = code
    return out


#: IFRS book branches Finance reports inside another (its GL Mapping's
#: merges, 300+310 and 19+210): Nyali's -62.58 October charge is exactly the
#: gap between Credit's Mombasa row and Finance's Provisions tab.
IFRS_MERGED = {"nyali": "300", "kenyatta": "19"}
#: Off-balance-sheet rows of Credit's book ("Existing Auction Shortfalls",
#: KES 1.9bn in November 2026). Credit's NPL Trend and Finance's published
#: loan book both leave them out: without them the book gives Finance's
#: published 31 Dec 2025 loans exactly for 21 of 22 branches.
OFF_BOOK_GRADE = "AUCTION SHORTFALLS"


def _ifrs_code(name, codes):
    from .bb_live_feeds import _place, branch_key

    key = branch_key(name)
    if key in IFRS_MERGED:
        return IFRS_MERGED[key]
    return codes.get(_place(name) or "")


def read_provisions(year, month, column):
    """Credit's IFRS movement book (Postgres ``loans_mom_ifrs_movement``, a
    month per ``eom_date``) by Finance branch code →
    ({code: {"ytd_adj", "mtd_adj", "ytd_loss", "mtd_loss"}} in KES, the latest
    month held up to ``month`` or None). Loss = P&L charge less interest
    adjustment (Finance's Provisions tab: YTD Loan Loss = YTD P&L Charge -
    YTD Int. Adj). ``mtd_*`` is None when the month itself is not loaded."""
    from django.db import connection

    assert column in ("branch", "branch2")
    codes = _finance_codes()
    start, this = datetime.date(year, 1, 1), datetime.date(year, month, 1)
    with connection.cursor() as cur:
        cur.execute(
            f"SELECT {column}, eom_date, SUM(COALESCE(pl_charge, 0)), SUM(COALESCE(int_adj, 0)) "
            f"FROM loans_mom_ifrs_movement WHERE eom_date >= %s AND eom_date <= %s GROUP BY 1, 2",
            [start, this])
        rows = cur.fetchall()
    held = max((r[1] for r in rows), default=None)
    out = {}
    for name, eom, charge, adj in rows:
        code = _ifrs_code(name, codes)
        if code is None:
            continue
        o = out.setdefault(code, {"ytd_adj": 0.0, "ytd_loss": 0.0, "mtd_adj": 0.0, "mtd_loss": 0.0,
                                  "by_month": {}})
        charge, adj = float(charge or 0), float(adj or 0)
        o["ytd_adj"] += adj
        o["ytd_loss"] += charge - adj
        mo = o["by_month"].setdefault(eom.month, [0.0, 0.0])
        mo[0] += adj
        mo[1] += charge - adj
        if eom == this:
            o["mtd_adj"] += adj
            o["mtd_loss"] += charge - adj
    if held != this:
        for o in out.values():
            o["mtd_adj"] = o["mtd_loss"] = None
    return out, held


#: CBK grades of a non-performing loan (the scorecard's AT_RISK_GRADES).
NPL_GRADES = ("SUBSTD", "DOUBTFUL", "LOSS")


def read_loans(year, month, column):
    """Credit's IFRS book month end up to ``month`` → (eom or None,
    {code: {"balance", "npl", "base"}} KES): gross carrying amount, the part
    graded Substandard, Doubtful or Loss, and the book at the end of the
    year before (January's opening gross) - Auction Shortfalls left out of
    all three, as Credit's NPL Trend and Finance's published loans do."""
    from django.db import connection

    assert column in ("branch", "branch2")
    codes = _finance_codes()
    on_book = "UPPER(TRIM(COALESCE({}, ''))) <> %s"
    with connection.cursor() as cur:
        cur.execute("SELECT MAX(eom_date) FROM loans_mom_ifrs_movement WHERE eom_date <= %s",
                    [datetime.date(year, month, 1)])
        eom = cur.fetchone()[0]
        if eom is None:
            return None, {}
        if isinstance(eom, str):                 # SQLite returns MAX() of a date as text
            eom = datetime.date.fromisoformat(eom)
        cur.execute(
            f"SELECT {column}, SUM(COALESCE(current_gross, 0)), "
            f"SUM(CASE WHEN UPPER(TRIM(COALESCE(current_grade, ''))) IN "
            f"({', '.join(['%s'] * len(NPL_GRADES))}) "
            f"THEN COALESCE(current_gross, 0) ELSE 0 END) "
            f"FROM loans_mom_ifrs_movement WHERE eom_date = %s "
            f"AND {on_book.format('current_grade')} GROUP BY 1",
            [*NPL_GRADES, eom, OFF_BOOK_GRADE])
        rows = cur.fetchall()
        # The year's opening book: January's previous-month gross.
        cur.execute(
            f"SELECT {column}, SUM(COALESCE(prev_gross, 0)) FROM loans_mom_ifrs_movement "
            f"WHERE eom_date = %s AND {on_book.format('prev_grade')} GROUP BY 1",
            [datetime.date(eom.year, 1, 1), OFF_BOOK_GRADE])
        base_rows = cur.fetchall()
    out = {}
    for name, gross, npl in rows:
        code = _ifrs_code(name, codes)
        if code is None:
            continue
        o = out.setdefault(code, {"balance": 0.0, "npl": 0.0, "base": None})
        o["balance"] += float(gross or 0)
        o["npl"] += float(npl or 0)
    for name, gross in base_rows:
        code = _ifrs_code(name, codes)
        if code in out:
            out[code]["base"] = (out[code]["base"] or 0.0) + float(gross or 0)
    return eom, out


def loan_ratios(loan, ytd_loss, months):
    """Finance's P&L Summary ratios off one branch's IFRS book →
    {"loan_growth", "npl_ratio", "cost_of_risk"} (None where not known).

    * YTD Loan Growth (P&L Summary X): (month-end book - book at 31 Dec) / book at 31 Dec.
    * NPL ratio: Substandard + Doubtful + Loss over the book - Credit's NPL
      Trend to the figure (25 of 25 rows, November 2026). Finance's P&L
      Summary divides its balance-sheet NPL line instead, which the lake
      does not hold.
    * Cost of Risk (Loan_Branch U): YTD loan loss / month-end book /
      months x 12. Finance's October cell divides by the August column; the
      month's own book is used here, as its Ratios sheet says ("Provisions /
      EOM loan book")."""
    loan = loan or {}
    bal, base = loan.get("balance"), loan.get("base")
    return {
        "loan_growth": (bal - base) / base if bal is not None and base else None,
        "npl_ratio": (loan.get("npl") or 0) / bal if bal else None,
        "cost_of_risk": ytd_loss / bal / months * 12 if ytd_loss is not None and bal and months else None,
    }


def finance_published():
    """Finance's month-end balances on the platform for its latest closed
    month → (month, {code: {"deposits", "loans"}} KES) or (None, {})."""
    from . import branch_pl as ba
    from . import workbook_cards as wc
    from .models import BoWorkbookFile

    kinds = sorted(k for k in BoWorkbookFile.objects.filter(
        kind__startswith=f"{ba.STORE}:").values_list("kind", flat=True)
        if re.fullmatch(rf"{ba.STORE}:\d{{4}}-\d{{2}}", k))
    for kind in reversed(kinds):
        published = (wc.saved(kind) or {}).get("published")
        if published:
            return kind.split(":", 1)[1], published
    return None, {}


def balance_check(column):
    """Each branch's deposits and loans by our rules at Finance's latest
    closed month end, beside Finance's published figure →
    {"month", "branches": {code: {"deposits": (ours, Finance), "loans": ...}},
     "deposits_agree", "loans_agree", "of"}. Agree = within 0.1%."""
    month, fin = finance_published()
    if not month:
        return {"month": None, "branches": {}, "deposits_agree": 0, "loans_agree": 0, "of": 0}
    y, m = (int(x) for x in month.split("-"))
    _, deps = read_deposits(datetime.date(y, m, calendar.monthrange(y, m)[1]))
    _, loans = read_loans(y, m, column)
    out, agree = {}, {"deposits": 0, "loans": 0}
    for code in gl_map()["branches"]:
        f = fin.get(code, {})
        row = {"deposits": ((deps.get(code) or {}).get("balance"), f.get("deposits")),
               "loans": ((loans.get(code) or {}).get("balance"), abs(f["loans"]) if f.get("loans") else None)}
        for k, (ours, theirs) in row.items():
            if ours is not None and theirs:
                agree[k] += abs(ours - theirs) <= 0.001 * abs(theirs)
        out[code] = row
    return {"month": month, "branches": out, "deposits_agree": agree["deposits"],
            "loans_agree": agree["loans"], "of": len(out)}


def provision_lines(found):
    """KES amounts → {code: {row: (ytd, mtd)}} in KES '000, signed as Finance's
    rows 10 (= -Int. Adj) and 109 (= -Loan Loss)."""
    def k(v):
        return None if v is None else -v / 1000
    return {code: {STAGE3_ROW: (k(o["ytd_adj"]), k(o["mtd_adj"])),
                   LLP_ROW: (k(o["ytd_loss"]), k(o["mtd_loss"]))} for code, o in found.items()}


def finance_closed_month():
    """Finance's latest closed month on the platform → (month, {code: {row: KES '000}})
    for rows 10 and 109, or (None, {})."""
    from . import branch_pl as ba
    from . import workbook_cards as wc
    from .models import BoWorkbookFile

    kinds = sorted(k for k in BoWorkbookFile.objects.filter(
        kind__startswith=f"{ba.STORE}:").values_list("kind", flat=True)
        if re.fullmatch(rf"{ba.STORE}:\d{{4}}-\d{{2}}", k))
    for kind in reversed(kinds):
        grid = ((wc.saved(kind) or {}).get("report") or {}).get("This Month-BS & PL")
        if not grid or len(grid) < LLP_ROW:
            continue
        out = {}
        branches = gl_map()["branches"]
        for j, code in enumerate(grid[0]):
            c = _code(code)
            if c not in branches:           # head office (100) and blanks are not branches
                continue
            vals = {}
            for row in (STAGE3_ROW, LLP_ROW):
                v = grid[row - 1][j] if j < len(grid[row - 1]) else None
                vals[row] = float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0.0
            out[c] = vals
        return kind.split(":", 1)[1], out
    return None, {}


def provision_check():
    """Which IFRS branch column gives Finance's closed rows 10 and 109 →
    {"month", "column", "agree", "of", "proven", "by_column"}."""
    month, fin = finance_closed_month()
    if not month:
        return {"month": None, "column": None, "agree": 0, "of": 0, "proven": False, "by_column": {}}
    y, m = (int(x) for x in month.split("-"))
    by_column = {}
    for column in ("branch", "branch2"):
        found, held = read_provisions(y, m, column)
        ours = provision_lines(found)
        agree = 0
        for code, rows in fin.items():
            mine = ours.get(code, {STAGE3_ROW: (0.0, None), LLP_ROW: (0.0, None)})
            agree += all(abs(mine[r][0] - rows[r]) < 1 for r in (STAGE3_ROW, LLP_ROW))
        by_column[column] = {"agree": agree, "held": held.isoformat() if held else None}
    column = max(by_column, key=lambda c: by_column[c]["agree"])
    agree = by_column[column]["agree"]
    return {"month": month, "column": column, "agree": agree, "of": len(fin),
            "proven": agree >= min(PROVEN_AT, len(fin)), "by_column": by_column}


def bseg_files(year):
    return [r[0] for r in _rows(
        "SELECT DISTINCT source_file_name FROM delta.gold_db.sap_cost_data WHERE gjahr = ?",
        [str(year)])]


def _group(pairs):
    """[(ytd, mtd)] → {"ytd", "mtd", "ytd_complete", "mtd_complete"}: the sum
    of what is known; *_complete False when a part is not (None when none is)."""
    out = {}
    for i, k in enumerate(("ytd", "mtd")):
        known = [p[i] for p in pairs if p[i] is not None]
        out[k] = sum(known) if known else None
        out[f"{k}_complete"] = len(known) == len(pairs)
    return out


def _add(*groups):
    out = {}
    for k in ("ytd", "mtd"):
        known = [g[k] for g in groups if g[k] is not None]
        out[k] = sum(known) if known else None
        out[f"{k}_complete"] = all(g[f"{k}_complete"] and g[k] is not None for g in groups)
    return out


def build(month, revenue, costs_ytd, costs_before, names=None, provisions=None):
    """The board from what was read. ``revenue`` {(cc, gl, m): KES};
    ``costs_ytd`` / ``costs_before`` {(cc, gl): KES} for the month's BSEG
    file and the previous month's (None in January or when there is none).
    ``provisions``: {"lines": provision_lines(...), "month_held": bool}, or
    None when the IFRS book is not proven against Finance."""
    y, m = (int(x) for x in month.split("-"))
    mp = gl_map()
    names = names or {}
    by_gl_rev = {}
    for (cc, gl, mo), v in revenue.items():
        by_gl_rev.setdefault((cc, gl), {})[mo] = v
    branches = []
    for code, ccs in mp["branches"].items():
        lines = {}
        for ln in mp["lines"]:
            gls, sign = ln["gls"], ln["sign"]
            if gls[0][0] in "456":
                ytd = sum(v for cc in ccs for gl in gls for v in by_gl_rev.get((cc, gl), {}).values())
                mtd = sum(by_gl_rev.get((cc, gl), {}).get(m, 0.0) for cc in ccs for gl in gls)
                # the feed's sum_dc is the TB's opposite: line = sign * TB
                lines[ln["row"]] = (-sign * ytd / 1000, -sign * mtd / 1000)
            else:
                # costs_before None: the month's own movement is not known
                # (no BSEG file in the month yet).
                ytd = sum(costs_ytd.get((cc, gl), 0.0) for cc in ccs for gl in gls) \
                    if costs_ytd is not None else None
                before = sum(costs_before.get((cc, gl), 0.0) for cc in ccs for gl in gls) \
                    if costs_before is not None else None
                lines[ln["row"]] = (
                    None if ytd is None else sign * ytd / 1000,
                    None if ytd is None or before is None else sign * (ytd - before) / 1000)
        if provisions is None:
            for row in (STAGE3_ROW, LLP_ROW):
                lines[row] = (None, None)
        else:
            none = (0.0, 0.0 if provisions["month_held"] else None)
            mine = provisions["lines"].get(code, {})
            for row in (STAGE3_ROW, LLP_ROW):
                lines[row] = mine.get(row, none)
        groups = {g: _group([lines[r] for r in rows if r in lines]) for g, rows in GROUPS.items()}
        groups["nii"] = _add(groups["interest_income"], groups["interest_expense"])
        groups["operating_profit"] = _add(groups["nii"], groups["nfi"], groups["opex"])
        groups["profit_after_provisions"] = _add(groups["operating_profit"], groups["provisions"])
        detail = [(ln["row"], ln["line"]) for ln in mp["lines"] if ln["row"] <= 105]
        detail.insert(2, (STAGE3_ROW, "Stage 3 Interest Adjustment"))
        detail.append((LLP_ROW, "Loan loss provision"))
        branches.append({
            "code": code, "name": names.get(code, code), "groups": groups,
            "lines": [{"row": r, "line": name, "ytd": lines[r][0], "mtd": lines[r][1]}
                      for r, name in detail]})
    total = {g: _add(*[b["groups"][g] for b in branches])
             for g in list(GROUPS) + ["nii", "operating_profit", "profit_after_provisions"]}
    branches.sort(key=lambda b: -(b["groups"]["operating_profit"]["ytd"] or 0))
    return {"month": month, "branches": branches, "total": total,
            "not_in_lake": [{"line": a, "source": b} for a, b in NOT_IN_LAKE]}


def compute(month):
    """Read the lake for ``month`` (YYYY-MM) and build the board."""
    from . import banca_commission as bc

    y, m = (int(x) for x in month.split("-"))
    end = datetime.date(y, m, calendar.monthrange(y, m)[1])
    revenue, latest = read_revenue(y, m)
    files = bseg_files(y)
    this = pick_file(files, end)
    costs = read_bseg(this) if this else None
    # A month's own costs are not known. BSEG carries no posting date or
    # period (those are on the BKPF header, not in the lake) and costs are
    # posted in batches after month end, so one file less the previous one is
    # not the month: Komarock Oct 2026 gave -3,262 against Finance's -2,250,
    # June ~0 and July -11,127. The file's year to date is Finance's.
    before = None
    names = {code: name.title() for code, name in bc.BRANCHES.items()}
    check = provision_check()
    provisions, held, found = None, None, {}
    if check["proven"]:
        found, held = read_provisions(y, m, check["column"])
        provisions = {"lines": provision_lines(found),
                      "month_held": held == datetime.date(y, m, 1)}
    board = build(month, revenue, costs, before, names, provisions)
    board["provision_check"] = check
    if not check["proven"]:
        board["not_in_lake"].append({
            "line": "Loan loss provision and Stage 3 interest adjustment",
            "source": (f"Credit's IFRS movement book is loaded, but read by branch it gives Finance's "
                       f"{check['month']} figure for {check['agree']} of {check['of']} branches - "
                       f"not shown until it agrees" if check["month"] else
                       "no closed Finance month on the platform to check the IFRS book against")})
    prov_by_month = None
    if check["proven"]:
        prov_by_month = {
            "by_code": {code: {mo: tuple(v) for mo, v in o["by_month"].items()} for code, o in found.items()},
            "months_held": set(range(1, held.month + 1)) if held and held.year == y else set()}
    board["summary"] = summary(month, revenue, costs, prov_by_month)
    deposit_day, deposits = read_deposits(end)
    # Finance's published loans are Credit's Global book, by its 'branch'
    # column (31 Dec 2025: 21 of 22 branches to the shilling).
    column = "branch"
    loan_eom, loans = read_loans(y, m, column)
    bal_check = balance_check(column)
    # Cost of risk needs the year's loan loss to the same month end as the book.
    same_month = bool(found) and held is not None and loan_eom == held and held.year == y
    rows = {}
    for code in gl_map()["branches"]:
        loan = loans.get(code) or {}
        ytd_loss = (found.get(code) or {}).get("ytd_loss", 0.0) if same_month else None
        rows[code] = {
            "name": names.get(code, code),
            "deposits": (deposits.get(code) or {}).get("balance"),
            "deposit_rate": (deposits.get(code) or {}).get("rate"),
            "loans": loan.get("balance"),
            "npl": loan.get("npl"),
            "loans_year_start": loan.get("base"),
            "loan_loss_ytd": ytd_loss,
            **loan_ratios(loan, ytd_loss, held.month if same_month else None),
        }
    known = [r for r in rows.values() if r["loans"] is not None]
    bank = {"balance": sum(r["loans"] for r in known) if known else None,
            "npl": sum(r["npl"] or 0 for r in known),
            "base": (sum(r["loans_year_start"] for r in known)
                     if known and all(r["loans_year_start"] for r in known) else None)}
    bank_loss = sum(r["loan_loss_ytd"] or 0 for r in known) if same_month else None
    board["balances"] = {
        "deposits_as_at": deposit_day.isoformat() if deposit_day else None,
        "loans_as_at": loan_eom.isoformat() if loan_eom else None,
        "branches": rows,
        "total": loan_ratios(bank, bank_loss, held.month if same_month else None),
        "check": bal_check,
        "rules": [
            "Deposits: the lake's deposit book (raw_bsm_deposit_book, daily) on its latest day - "
            "accounts by monitoring unit, positive balance plus accrued interest; rate weighted "
            "by balance.",
            "Loans: Credit's IFRS movement book (Global, by its 'Branch' column) at its latest "
            "month end - gross carrying amount, Auction Shortfalls (off balance sheet) left out, "
            "Nyali in Mombasa. This is Finance's published loan book: 31 Dec 2025 equals it for "
            "21 of 22 branches.",
            "Non-performing = graded Substandard, Doubtful or Loss; NPL ratio over the book - "
            "Credit's FS_Branch NPL Trend to the figure.",
            "YTD loan growth: against the book at 31 December (January's opening gross). Cost of "
            "risk: the year's loan loss over the month-end book, annualised (Finance's Loan_Branch "
            "formula).",
            "Loan interest rates, the Stage 3 adjusted rate and deposit growth: not shown - "
            "Credit's book carries no rates, the lake's loan book stopped in April 2026, and the "
            "lake's deposit book starts on 10 Sep 2026 (no 31 Dec base).",
        ],
    }
    board["as_at"] = {
        "income": latest.isoformat() if latest else None,
        "costs": bseg_date(this).isoformat() if this else None,
        "costs_file": this,
        "provisions": held.isoformat() if held else None,
        "deposits": deposit_day.isoformat() if deposit_day else None,
        "loans": loan_eom.isoformat() if loan_eom else None,
        "read_at": datetime.datetime.now().isoformat(timespec="seconds"),
    }
    return board


#: Live group → the deck's / Finance P&L Summary's field.
DECK_FIELDS = {"interest_income": "interest_income", "interest_expense": "interest_expense",
               "nii": "nii", "nfi": "nfi", "opex": "opex", "operating_profit": "op_profit",
               "provisions": "llp", "profit_after_provisions": "profit_after_provisions"}


#: Finance's own branch names (P&L Summary, October 2026 workbook), used in
#: the downloads so they read as Finance's report does.
FINANCE_NAMES = {"200": "Rehani", "20": "River Road", "19": "Hurlingham", "220": "Harambee",
                 "250": "Rongai", "280": "Westlands", "500": "Thika", "270": "Sameer",
                 "410": "Eldoret", "230": "Buruburu", "300": "Mombasa", "260": "TRM",
                 "400": "Nakuru", "17": "Naivasha", "510": "Nyeri", "24": "Machakos",
                 "22": "Nanyuki", "23": "Komarock", "16": "Kitengela", "25": "Embu",
                 "520": "Meru", "600": "Kisumu"}


def deck_board(live):
    """The live board in the shape :mod:`branch_deck` and :mod:`branch_excel`
    read (branch_pl.dashboard's): year-to-date KES '000 per field, ranked on
    profit after provisions. What the lake does not hold (FTP,
    bancassurance, Finance's PBT, most ratios) stays None - left blank."""
    bal = (live.get("balances") or {}).get("branches") or {}

    def fields(groups):
        out = dict.fromkeys(("ftp_income", "banca", "pbt_ex_banca", "pbt"))   # not in the lake
        out.update({deck: groups[g]["ytd"] for g, deck in DECK_FIELDS.items()})
        return out

    branches = []
    for b in live["branches"]:
        row = dict(fields(b["groups"]), code=b["code"], name=FINANCE_NAMES.get(b["code"], b["name"]))
        x = bal.get(b["code"]) or {}
        row["deposit_rate"] = x.get("deposit_rate")
        row["npl_ratio"] = (x.get("npl") or 0) / x["loans"] if x.get("loans") else None
        row["loan_growth"] = x.get("loan_growth")
        row["cost_of_risk"] = x.get("cost_of_risk")
        branches.append(row)
    branches.sort(key=lambda r: -(r["profit_after_provisions"] or 0))
    for i, row in enumerate(branches, start=1):
        row["rank"] = i
    total = fields(live["total"])
    dep = sum(x.get("deposits") or 0 for x in bal.values())
    total["deposit_rate"] = (sum((x.get("deposits") or 0) * (x.get("deposit_rate") or 0)
                                 for x in bal.values()) / dep) if dep else None
    loans = sum(x.get("loans") or 0 for x in bal.values())
    total["npl_ratio"] = sum(x.get("npl") or 0 for x in bal.values()) / loans if loans else None
    bank = (live.get("balances") or {}).get("total") or {}
    total["loan_growth"] = bank.get("loan_growth")
    total["cost_of_risk"] = bank.get("cost_of_risk")
    return {"branches": branches, "total": total}


def board(month):
    """Kept result (refreshed behind it hourly), or None while the first read runs."""
    from . import feed_cache

    return feed_cache.cached(f"branch_live:{month}", lambda: compute(month), ttl=3600)
