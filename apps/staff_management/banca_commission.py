"""Bancassurance commission by branch and month, from the Analytics
bancassurance report (DWH MVP2, ClickUp "Ingest bancassurance commissions").

Finance's Branch Accounts workbook has a "Bancassurance " tab: each branch's
commission (KES) by month, pasted from that report; the P&L Summary's
"Bancassurance Commissions YTD" is the year's sum / 1000 (INDEX/MATCH on the
branch code). The report is datawarehouse-etls bancassurance_report.py's
"Bancassurance report - DD-Mon-YYYY.xlsx" - written to the ETL's
attachments/bancassurance folder, which each run empties first, so the latest
report is the only one there (mounted read-only into the backend at
/app/etl_attachments on the OLD host).

On its Branch_Performance sheet the ETL writes two "COMMISSIONS" tables (zone,
then branch): months "Jan-YYYY" .. the report month and "ytd_cumulative". The
branch table is written WITHOUT its branch column (the ETL drops it,
bancassurance_report.py line ~2703); its rows sit beside the branch premiums
table, so each row's branch is the branch name found to its left on the same
row. Commission is by the policy's starting-date month (month_name).
"""
from __future__ import annotations

import datetime
import glob
import os
import re

FOLDERS = ("/app/etl_attachments/bancassurance", "/app/etl_attachments")
PATTERN = "Bancassurance report - *.xlsx"
KIND = "banca_commission:{}"            # a year's months, kept as they are read

#: Finance's Bancassurance tab, October 2026: branch code -> its name there
#: (the report's branch names without " BRANCH").
BRANCHES = {
    "270": "SAMEER BUSINESS PARK", "22": "NANYUKI", "16": "KITENGELA", "200": "REHANI",
    "25": "EMBU", "17": "NAIVASHA", "24": "MACHAKOS", "250": "RONGAI", "23": "KOMAROCK",
    "19": "HURLINGHAM", "230": "BURUBURU", "500": "THIKA", "410": "ELDORET",
    "280": "WESTLANDS", "400": "NAKURU", "20": "RIVERROAD", "260": "THIKA ROAD MALL-TRM",
    "220": "HARAMBEE AVE", "300": "MOMBASA", "520": "MERU", "510": "NYERI", "600": "KISUMU",
}
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


class BancaReportError(ValueError):
    pass


def _norm(name):
    s = re.sub(r"\s+", " ", str(name or "")).strip().upper()
    return s[:-len(" BRANCH")].strip() if s.endswith(" BRANCH") else s


CODE_OF = {_norm(n): c for c, n in BRANCHES.items()}


def latest_report(folders=FOLDERS):
    """The newest report file (by the date in its name) or None."""
    found = []
    for folder in folders:
        for path in glob.glob(os.path.join(folder, PATTERN)):
            m = re.search(r"- (\d{2}-[A-Za-z]{3}-\d{4})\.xlsx$", path)
            if m:
                found.append((datetime.datetime.strptime(m.group(1), "%d-%b-%Y").date(), path))
    return max(found)[1] if found else None


def read(path):
    """The report → {"report_date", "year", "months": [1..n],
    "branches": {code: {month_number: KES}}, "unmatched": [names]}."""
    from openpyxl import load_workbook

    m = re.search(r"- (\d{2}-[A-Za-z]{3}-\d{4})\.xlsx$", path)
    report_date = (datetime.datetime.strptime(m.group(1), "%d-%b-%Y").date() if m else None)
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        if "Branch_Performance" not in wb.sheetnames:
            raise BancaReportError("The report has no Branch_Performance sheet.")
        rows = [list(r) for r in wb["Branch_Performance"].iter_rows(values_only=True)]
    finally:
        wb.close()
    blocks = [(i, j) for i, row in enumerate(rows) for j, v in enumerate(row)
              if isinstance(v, str) and v.strip().upper() == "COMMISSIONS"]
    if not blocks:
        raise BancaReportError("No COMMISSIONS table on Branch_Performance.")
    top, left = max(blocks)                     # the branch table: the lower one
    head = rows[top + 1]
    cols, year = {}, None
    for j in range(left, len(head)):
        v = head[j]
        hit = re.fullmatch(r"([A-Za-z]{3})-(\d{4})", str(v or "").strip())
        if hit and hit.group(1).title() in MONTHS:
            cols[j] = MONTHS.index(hit.group(1).title()) + 1
            year = int(hit.group(2))
    if not cols:
        raise BancaReportError("The branch COMMISSIONS table has no month columns.")
    out, unmatched = {}, []
    for row in rows[top + 2:]:
        if not any(v not in (None, "") for v in row[left:left + len(cols) + 1]):
            break
        names = [_norm(v) for v in row[:left] if isinstance(v, str) and v.strip()]
        code = next((CODE_OF[n] for n in names if n in CODE_OF), None)
        if code is None:
            if names:
                unmatched.append(names[-1])
            continue
        out[code] = {mo: float(row[j] or 0) for j, mo in cols.items() if j < len(row)}
    return {"report_date": report_date, "year": year, "months": sorted(cols.values()),
            "branches": out, "unmatched": unmatched, "file": os.path.basename(path)}


def ytd(found, month):
    """{code: KES year to date to ``month`` (1-12)}."""
    return {c: sum(v for mo, v in months.items() if mo <= month)
            for c, months in found["branches"].items()}


def save(found, who=""):
    """Keep the year's months as read (the folder only ever holds the latest
    report)."""
    from . import workbook_cards as wc

    wc.save_file(KIND.format(found["year"]), {
        "report_date": found["report_date"].isoformat() if found["report_date"] else None,
        "file": found["file"], "months": found["months"],
        "branches": {c: {str(k): v for k, v in m.items()} for c, m in found["branches"].items()}},
        found["file"], who)


def saved(year):
    from . import workbook_cards as wc

    return wc.saved(KIND.format(year))
