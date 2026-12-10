"""Branch Performance Dashboard: Finance's own Branch Accounts workbook,
recomputed.

DWH MVP2 spec (Finance, 13 Aug 2026): the daily branch P&L and balance sheet
- P&L Summary, Branch PBT Movement, ratios - built by hand from the SAP trial
balance by cost centre, the deposit and loan books, loan-loss provisions,
bancassurance commission, FTP and the cost-allocation model. Its workings are
Finance's workbook (Branch Accounts <month> 2026 - share.xlsx): GL Mapping
(SUMIFS of the Raw TB by GL and cost centre into P&L lines per branch),
Average Balance Sheet, Provisions, Bancassurance, Loan_/Deposit_Branch 2026,
'This Month-BS & PL' and the P&L Summary that INDEX/MATCHes into it.

As with the scorecard workbooks, the workbook's own formulas are run - not a
rewrite of them - over the inputs; a new month replaces the inputs and the
same formulas give its figures. :func:`proof` recomputes the workbook from
its own inputs and sets every P&L Summary / Branch_PBT_Movement figure beside
the one Finance's file holds.
"""
from __future__ import annotations

import datetime
import io
import sys

from . import workbook_cards as wc

#: The sheets whose formulas are run (the workings and the report); every
#: other sheet (past months, Raw TB, budgets) is read as values.
COMPUTE = ("P&L Summary", "Branch_PBT_Movement", "This Month-BS & PL", "GL Mapping",
           "Average Balance Sheet", "Ratios - All Branches", "Provisions",
           "Bancassurance ", "Loan_Branch 2026", "Deposit_Branch 2026",
           "Branch Ex. summary", "Loan Loss Provisions YTD", "Branch TBs", "Graph")
#: The report: what the proof compares and the screen shows.
REPORT = ("P&L Summary", "Branch_PBT_Movement")
#: Sheets formatted to Excel's last row/column hold their data near the top.
MAX_COLS = 200
EMPTY_ROWS = 300


def _serial(v):
    """A date or datetime → Excel's serial number (with the time of day)."""
    d = v.date() if isinstance(v, datetime.datetime) else v
    serial = float(wc._to_serial(d.year, d.month, d.day))
    if isinstance(v, datetime.datetime):
        serial += (v.hour * 3600 + v.minute * 60 + v.second) / 86400.0
    return serial


def _read(ws_f, ws_v, formulas):
    """One sheet → {"grid": values, "f": {"r,c": tokens}}, bounded."""
    grid, f, empty = [], {}, 0
    rows_f = ws_f.iter_rows(max_col=MAX_COLS) if formulas else None
    for i, row in enumerate(ws_v.iter_rows(max_col=MAX_COLS, values_only=True)):
        # A date is Excel's serial number, as the formulas read it
        # (Loan_Branch 2026's Cost of Risk divides by MONTH($R$1)).
        values = [_serial(v) if isinstance(v, (datetime.date, datetime.datetime))
                  else wc._xl_value(v) for v in row]
        while values and values[-1] in (None, ""):
            values.pop()
        grid.append(values)
        if formulas:
            for cell in next(rows_f):
                v = cell.value
                text = getattr(v, "text", None) or (v if isinstance(v, str) and v.startswith("=") else None)
                if text:
                    try:
                        f[f"{i},{cell.column - 1}"] = wc.formula_tokens(text)
                    except Exception:  # noqa: BLE001 - the cell keeps its value
                        pass
        empty = 0 if values else empty + 1
        if empty >= EMPTY_ROWS:
            break
    while grid and not grid[-1]:
        grid.pop()
    return {"grid": grid, "f": f}


def read_workbook(data):
    """Finance's Branch Accounts .xlsx → book (formulas for COMPUTE, values
    for the rest)."""
    from openpyxl import load_workbook

    wf = load_workbook(io.BytesIO(data), read_only=True)
    wv = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    try:
        book = {"book": wc.BACK_OFFICE, "cards": {}, "tables": {},
                "evaluate_sheets": [], "problems": []}
        missing = [s for s in REPORT if s not in wf.sheetnames]
        if missing:
            raise wc.WorkbookError("not a Branch Accounts workbook: no " + ", ".join(missing))
        for name in wf.sheetnames:
            sheet = _read(wf[name], wv[name], name in COMPUTE)
            book["tables"][name] = sheet["grid"]
            if name in COMPUTE:
                book["cards"][name] = sheet
                book["evaluate_sheets"].append(name)
        return book
    finally:
        wf.close()
        wv.close()


class BranchEvaluator(wc.Evaluator):
    """The workbook engine over the whole Branch Accounts workbook: a formula
    on any COMPUTE sheet is worked out wherever it is read, and SUMIFS with
    plain equal-to criteria over a values sheet use an index."""

    def __init__(self, book, sheet, shared=None):
        self.spec = wc.SPECS[wc.BACK_OFFICE]
        self.book, self.actuals, self.sheet = book, {}, sheet
        self.card = book["cards"][sheet]
        self.month, self.inputs, self.memo, self.busy = 1, {}, {}, set()
        self.array, self.list_name, self.list_override = False, "", {}
        self.holder = None
        self.shared = shared if shared is not None else {"evals": {}, "index": {}}
        self.others = self.shared["evals"]
        self.others.setdefault(sheet, self)

    def _other(self, sheet):
        if sheet not in self.others:
            BranchEvaluator(self.book, sheet, self.shared)
        return self.others[sheet]

    def _grid_value(self, sheet, r, c):
        if sheet in self.book["cards"] and not str(sheet).startswith("@"):
            return self.value(sheet, r, c)
        return super()._grid_value(sheet, r, c)

    def sumifs(self, total, pairs, r, c):
        crits, plain = [], True
        for rng, criterion in pairs:
            if not isinstance(rng, wc.Rng):
                return wc.VALUE
            crit = self.get(criterion, r, c)
            if isinstance(crit, wc.Err):
                return crit
            if isinstance(crit, str) and (crit[:1] in "<>=" or any(ch in crit for ch in "*?~")):
                plain = False
            crits.append((rng, crit))
        sheets = {total.sheet} | {rng.sheet for rng, _ in crits}
        if not plain or any(s in self.book["cards"] for s in sheets) or not isinstance(total, wc.Rng):
            return super().sumifs(total, pairs, r, c)
        key = (total.sheet, total.r1, total.r2, total.c1,
               tuple((rng.sheet, rng.r1, rng.c1) for rng, _ in crits))
        index = self.shared["index"].get(key)
        if index is None:
            index = {}
            grid = self._grid_of(total.sheet)
            last = min(total.r2, len(grid) - 1)
            for off in range(0, last - total.r1 + 1):
                v = super()._grid_value(total.sheet, total.r1 + off, total.c1)
                if not (isinstance(v, (int, float)) and not isinstance(v, bool)):
                    continue
                k = tuple(_norm(super(BranchEvaluator, self)._grid_value(
                    rng.sheet, rng.r1 + off, rng.c1)) for rng, _ in crits)
                index[k] = index.get(k, 0.0) + float(v)
            self.shared["index"][key] = index
        return index.get(tuple(_norm(crit) for _, crit in crits), 0.0)


def _norm(v):
    """A criterion or a cell, as SUMIFS compares them: numbers by value, text
    without case or surrounding spaces; a number held as text is a number."""
    if isinstance(v, bool):
        return ("b", v)
    if isinstance(v, (int, float)):
        return ("n", float(v))
    s = str(v if v is not None else "").strip()
    try:
        return ("n", float(s))
    except ValueError:
        return ("s", s.lower())


def evaluate(book, sheet, r, c, shared):
    ev = shared["evals"].get(sheet) or BranchEvaluator(book, sheet, shared)
    return ev.cell(r, c)


#: Months are stored as "branch_pl:YYYY-MM". NOT "branch_accounts:" - that prefix is
#: the branch managers' Operating Profit feed (branch_accounts.KIND, one row a year).
STORE = "branch_pl"
#: "This Month-BS & PL" is the branch balance sheet and P&L the spec lists as an
#: output; months loaded before 10 Dec 2026 were stored without it.
SHOWN = ("P&L Summary", "Branch_PBT_Movement", "Graph", "This Month-BS & PL")
#: Sheet name in the download for each stored sheet, in this order.
DOWNLOAD_SHEETS = (("P&L Summary", "P&L Summary"),
                   ("This Month-BS & PL", "Balance Sheet & P&L"),
                   ("Branch_PBT_Movement", "Branch PBT Movement"),
                   ("Graph", "Graph"))


def _branch_only(grid, code):
    """A sheet keeping only its heading rows (down to the "Branch Code" row),
    the rows of branch ``code`` and the bank's Total row - or None when the
    sheet has no "Branch Code" heading to tell branches apart."""
    head = next((i for i, r in enumerate(grid[:10])
                 if any(str(v or "").strip().lower() == "branch code" for v in r)), None)
    if head is None:
        return None
    col = [str(v or "").strip().lower() for v in grid[head]].index("branch code")
    keep = [list(r) for r in grid[:head + 1]]
    for row in grid[head + 1:]:
        v = row[col] if len(row) > col else None
        if wc._num(v) and str(int(v)) == str(code):
            keep.append(list(row))
        elif any(str(x or "").strip().lower() == "total" for x in row):
            keep.append(list(row))
            break
    return keep


def download(report, month, branch=None):
    """The month's report as an .xlsx (bytes): the stored sheets as Finance's
    workbook lays them out, values with every formula worked out.

    ``branch`` (a branch code) is a branch manager's file: each sheet keeps
    its headings, that branch's rows and the bank Total only, and a sheet
    that cannot be split by branch is left out - no other branch's figure
    is in the file."""
    import io

    from openpyxl import Workbook

    wb = Workbook()
    wb.remove(wb.active)
    for key, title in DOWNLOAD_SHEETS:
        grid = report.get(key)
        if not grid:
            continue
        if branch is not None:
            grid = _branch_only(grid, branch)
            if grid is None:
                continue
        ws = wb.create_sheet(title)
        for row in grid:
            ws.append([v if isinstance(v, (int, float, str)) or v is None else str(v)
                       for v in row])
    if not wb.sheetnames:
        wb.create_sheet("Empty").append(["Nothing is stored for this month."])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def workbook_month(book):
    """The month the workbook reports (Loan_Branch 2026!R1, a date) → "YYYY-MM"."""
    v = wc._at(book["tables"].get("Loan_Branch 2026") or [], 0, 17)
    if wc._num(v):
        d = wc._from_serial(v)
        return f"{d.year:04d}-{d.month:02d}"
    return None


def report(book):
    """The shown sheets as tables of values - every formula cell worked out."""
    old = sys.getrecursionlimit()
    sys.setrecursionlimit(max(old, 20000))
    shared = {"evals": {}, "index": {}}
    out = {}
    try:
        for sheet in SHOWN:
            card = book["cards"].get(sheet)
            if not card:
                continue
            grid = [list(r) for r in card["grid"]]
            for key in card["f"]:
                r, c = (int(x) for x in key.split(","))
                while len(grid) <= r:
                    grid.append([])
                while len(grid[r]) <= c:
                    grid[r].append(None)
                v = evaluate(book, sheet, r, c, shared)
                grid[r][c] = (v.code if isinstance(v, wc.Err)
                              else v if isinstance(v, (int, float, str)) or v is None else str(v))
            out[sheet] = [[x if not isinstance(x, dict) else x.get("e") for x in row]
                          for row in grid]
    finally:
        sys.setrecursionlimit(old)
    return out


def branch_balances(month=None):
    """Branch deposit and loan balances from Postgres at a month end (or the
    latest day when ``month`` is the running one) → {brn_code: {"deposits",
    "loans"}}. The rules that came closest to Finance's published October
    figures (probe, 30 Nov 2026): deposits = daily_balance_movement by
    brn_code, positive balances, internal/virtual accounts out (12 of 22
    branches within 0.05%); loans = loan_daily_balance_movement by brn_code,
    every row (exact at 3, within 0.5% at 8 more)."""
    from django.db import connection, transaction

    today = datetime.date.today()
    if month is None or month == f"{today.year:04d}-{today.month:02d}":
        col = "yester_1_bal"
    else:
        y, m = (int(x) for x in month.split("-"))
        col = f"{('jan','feb','mar','apr','may','jun','jul','aug','sep','oct','nov','dec')[m - 1]}_{y % 100:02d}_bal"
    out = {}
    with transaction.atomic(), connection.cursor() as cur:
        cur.execute("SET LOCAL statement_timeout = 120000")
        cur.execute(f"SELECT brn_code::text, SUM({col}) FROM daily_balance_movement "
                    f"WHERE COALESCE(customer_segment,'') NOT IN ('INTERNAL ACCOUNTS','VIRTUAL') "
                    f"AND {col} > 0 GROUP BY 1")
        for code, v in cur.fetchall():
            out.setdefault(str(code).strip(), {})["deposits"] = float(v or 0)
        cur.execute(f"SELECT brn_code::text, SUM(ABS({col})) FROM loan_daily_balance_movement "
                    f"GROUP BY 1")
        for code, v in cur.fetchall():
            out.setdefault(str(code).strip(), {})["loans"] = float(v or 0)
    return out


def published_balances(book, month):
    """Finance's published EOM balances per branch for ``month`` ("YYYY-MM")
    off Deposit_/Loan_Branch 2026 (rows 3-25, months in row 2 from D)."""
    out = {}
    for sheet, key in (("Deposit_Branch 2026", "deposits"), ("Loan_Branch 2026", "loans")):
        grid = book["tables"].get(sheet) or []
        head = grid[1] if len(grid) > 1 else []
        col = None
        for i, v in enumerate(head):
            if wc._num(v):
                d = wc._from_serial(v)
                if f"{d.year:04d}-{d.month:02d}" == month:
                    col = i
        if col is None:
            continue
        for row in grid[2:25]:
            if len(row) > col and row[1] is not None and wc._num(row[col]) and abs(row[col]) > 1000:
                code = str(row[1]).replace(".0", "").strip()
                out.setdefault(code, {"name": str(row[2] or "").strip()})[key] = float(row[col])
    return out


#: P&L Summary heading (start of the text, lower case) → field. Found by the
#: heading, not the column, so a column Finance moves still reads right.
PL_FIELDS = (
    ("branch interest income", "interest_income"),
    ("interest expense on deposits", "interest_expense"),
    ("ftp income", "ftp_income"),
    ("net interest income", "nii"),
    ("branch non funded income", "nfi"),
    ("branch operating expenses", "opex"),
    ("op profit before provisions", "op_profit"),
    ("loan loss provision", "llp"),
    ("bancassurance commissions", "banca"),
    ("pbt after provisions (ex-hq cost, income & banca", "pbt_ex_banca"),
    ("pbt after provisions (ex-hq cost & income), incl", "pbt"),
    ("staff costs", "staff_costs"),
    ("nfi less staff costs", "nfi_less_staff"),
    ("head office income distribution", "hq_income"),
    ("head office cost allocation", "hq_cost"),
    ("credit service fee", "credit_fee"),
    ("banking service fee", "banking_fee"),
    ("cir (without provisions)", "cir"),
    ("cir (with provisions)", "cir_with_provisions"),
    ("ytd deposits growth", "deposit_growth"),
    ("ytd loan growth", "loan_growth"),
    ("eom weighted deposit rate", "deposit_rate"),
    ("eom weighted loan rate", "loan_rate"),
    ("interest rate spread", "spread"),
    ("stage 3 int adjustment", "stage3_adjustment"),
    ("stage 3 adjusted weighted rate", "stage3_loan_rate"),
    ("npl ratio", "npl_ratio"),
    ("cost of risk", "cost_of_risk"),
)


def _f(v):
    return float(v) if wc._num(v) else None


#: The P&L Summary's sources on 'This Month-BS & PL' (1-based rows; October
#: 2026: D=row 13, E=14, F=22, H=23, I=107, K=109). Each past month's sheet
#: ("September 2026") has the same rows.
DRIVER_ROWS = {"interest_income": 13, "interest_expense": 14, "ftp_income": 22, "nfi": 23,
               "opex": 107, "llp": 109}
_FULL = ("January", "February", "March", "April", "May", "June", "July", "August",
         "September", "October", "November", "December")


def previous_totals(book, month, codes):
    """The previous month's bank totals of the drivers (KES '000, YTD) from
    the workbook's own sheet for that month ("September 2026", "Sept 2024",
    "Dec 2025") over branch ``codes`` → dict with "pbt_ex_banca", or None.
    October 2026: 1,760,585 → 1,969,688, the deck's 1,761 M → 1,970 M."""
    y, m = (int(x) for x in month.split("-"))
    y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    full = _FULL[m - 1]
    names = {f"{full} {y}", f"{full[:3]} {y}", f"{full[:4]} {y}"}
    sheet = next((s for s in book["tables"] if s.strip().lower() in {n.lower() for n in names}), None)
    grid = book["tables"].get(sheet) if sheet else None
    if not grid:
        return None
    wanted = {str(c) for c in codes}
    cols = [j for j, v in enumerate(grid[0]) if wc._num(v) and str(int(v)) in wanted]
    if not cols:
        return None
    out = {}
    for key, row in DRIVER_ROWS.items():
        r = grid[row - 1] if len(grid) >= row else []
        out[key] = sum(float(r[j]) for j in cols if j < len(r) and wc._num(r[j]))
    out["pbt_ex_banca"] = sum(out[k] for k in DRIVER_ROWS)
    out["sheet"] = sheet
    return out


def dashboard(report, published=None, today=None):
    """The stored month as the dashboard reads it → {"branches", "total",
    "movement": {"months", "rows"}, "reconciliation"}. Amounts are KES '000,
    year to date, as Finance's workbook holds them."""
    pl = report.get("P&L Summary") or []
    head_i = next((i for i, r in enumerate(pl[:10])
                   if any(str(v or "").strip().lower() == "branch code" for v in r)), None)
    out = {"branches": [], "total": {}, "movement": {"months": [], "rows": []},
           "reconciliation": []}
    if head_i is None:
        return out
    head = [str(v or "").strip().lower() for v in pl[head_i]]
    cols = {}
    for prefix, key in PL_FIELDS:
        for j, h in enumerate(head):
            if h.startswith(prefix) and key not in cols:
                cols[key] = j
                break
    code_i = head.index("branch code")
    name_i = head.index("branch") if "branch" in head else code_i
    total_i = None
    for i, row in enumerate(pl[head_i + 1:], start=head_i + 1):
        name = str(row[name_i] if len(row) > name_i else "").strip()
        code = row[code_i] if len(row) > code_i else None
        figures = {k: _f(row[j]) if j < len(row) else None for k, j in cols.items()}
        if name.lower() == "total":
            out["total"] = figures
            total_i = i
            break
        if wc._num(code):
            out["branches"].append(dict(figures, code=str(int(code)), name=name,
                                        rank=_f(row[0]) if row else None))
    # The checker below the total: Branch Profit, Add HQ Income, HQ Cost, Less FTP.
    if total_i is not None:
        for row in pl[total_i + 1:total_i + 12]:
            labels = [v for v in row if isinstance(v, str) and v.strip()]
            nums = [v for v in row if wc._num(v)]
            if labels and nums and labels[0].strip().lower() != "checker":
                out["reconciliation"].append({"label": labels[0].strip(), "value": float(nums[-1])})
    # PBT month by month (Branch_PBT_Movement).
    mv = report.get("Branch_PBT_Movement") or []
    mh = next((i for i, r in enumerate(mv[:6])
               if any(str(v or "").strip().lower() == "branch code" for v in r)), None)
    if mh is not None:
        hrow = [str(v or "").strip() for v in mv[mh]]
        code_j = [h.lower() for h in hrow].index("branch code")
        month_j = [j for j, h in enumerate(hrow) if h.upper().endswith("MTD")]
        move_j = next((j for j, h in enumerate(hrow) if h.lower().startswith("pbt movement")), None)
        out["movement"]["months"] = [hrow[j].replace(" MTD", "") for j in month_j]
        for row in mv[mh + 1:]:
            code = row[code_j] if len(row) > code_j else None
            if not wc._num(code):
                continue
            out["movement"]["rows"].append({
                "code": str(int(code)),
                "monthly": [_f(row[j]) if j < len(row) else None for j in month_j],
                "change": _f(row[move_j]) if move_j is not None and move_j < len(row) else None})
    balances = {}
    for code, pub in (published or {}).items():
        now = (today or {}).get(code, {})
        balances[code] = {"deposits": pub.get("deposits"), "loans": pub.get("loans"),
                          "deposits_today": now.get("deposits"), "loans_today": now.get("loans")}
    for b in out["branches"]:
        b["balances"] = balances.get(b["code"], {})
        b["pbt_monthly"] = next((r["monthly"] for r in out["movement"]["rows"]
                                 if r["code"] == b["code"]), [])
        b["pbt_change"] = next((r["change"] for r in out["movement"]["rows"]
                                if r["code"] == b["code"]), None)
    return out


def proof(book, sheets=REPORT, tolerance=0.5):
    """Every formula cell on the report sheets, recomputed from the workbook's
    own inputs, beside the value Finance's file holds → {sheet: (same, total,
    [(cell, file, computed)])}."""
    old = sys.getrecursionlimit()
    sys.setrecursionlimit(max(old, 20000))
    shared = {"evals": {}, "index": {}}
    out = {}
    try:
        for sheet in sheets:
            card = book["cards"][sheet]
            same, diffs = 0, []
            for key in card["f"]:
                r, c = (int(x) for x in key.split(","))
                want = wc._at(card["grid"], r, c)
                got = evaluate(book, sheet, r, c, shared)
                if isinstance(want, dict) or want in (None, ""):
                    continue
                ok = (abs(float(got) - float(want)) <= tolerance
                      if wc._num(got) and wc._num(want) else got == want)
                if ok:
                    same += 1
                else:
                    diffs.append((wc._a1(r, c), want, got))
            out[sheet] = (same, same + len(diffs), diffs)
    finally:
        sys.setrecursionlimit(old)
    return out
