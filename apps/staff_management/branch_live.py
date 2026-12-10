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
_BSEG = re.compile(r"BSEG_(\d{2})-(\d{2})-(\d{2})$")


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
        return datetime.date(2000 + y, mo, d)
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


def _finance_codes():
    """IFRS book branch names → Finance's branch code (22 branches)."""
    from . import banca_commission as bc
    from .bb_live_feeds import branch_key

    out = {}
    for code, name in bc.BRANCHES.items():
        out[branch_key(name)] = code
    return out


def read_provisions(year, month, column):
    """Credit's IFRS movement book (Postgres ``loans_mom_ifrs_movement``, a
    month per ``eom_date``) by Finance branch code →
    ({code: {"ytd_adj", "mtd_adj", "ytd_loss", "mtd_loss"}} in KES, the latest
    month held up to ``month`` or None). Loss = P&L charge less interest
    adjustment (Finance's Provisions tab: YTD Loan Loss = YTD P&L Charge -
    YTD Int. Adj). ``mtd_*`` is None when the month itself is not loaded."""
    from django.db import connection

    from .bb_live_feeds import _place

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
        code = codes.get(_place(name) or "")
        if code is None:
            continue
        o = out.setdefault(code, {"ytd_adj": 0.0, "ytd_loss": 0.0, "mtd_adj": 0.0, "mtd_loss": 0.0})
        charge, adj = float(charge or 0), float(adj or 0)
        o["ytd_adj"] += adj
        o["ytd_loss"] += charge - adj
        if eom == this:
            o["mtd_adj"] += adj
            o["mtd_loss"] += charge - adj
    if held != this:
        for o in out.values():
            o["mtd_adj"] = o["mtd_loss"] = None
    return out, held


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
    prev = None
    if this is None or bseg_date(this).month != m:
        before = None                       # no file in the month: its own movement unknown
    elif m == 1:
        before = {}
    else:
        prev = pick_file(files, datetime.date(y, m, 1) - datetime.timedelta(days=1))
        before = read_bseg(prev) if prev else None
    names = {code: name.title() for code, name in bc.BRANCHES.items()}
    check = provision_check()
    provisions, held = None, None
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
    board["as_at"] = {
        "income": latest.isoformat() if latest else None,
        "costs": bseg_date(this).isoformat() if this else None,
        "costs_file": this, "costs_previous_file": prev,
        "provisions": held.isoformat() if held else None,
        "read_at": datetime.datetime.now().isoformat(timespec="seconds"),
    }
    return board


def board(month):
    """Kept result (refreshed behind it hourly), or None while the first read runs."""
    from . import feed_cache

    return feed_cache.cached(f"branch_live:{month}", lambda: compute(month), ttl=3600)
