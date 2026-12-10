"""Ingest the SAP Trial Balance (DWH MVP2, Branch Performance, ClickUp
"Ingest the SAP Trial Balance").

The source is the SAP-FI trial balance by cost centre: the export Finance
pastes into the Raw TB tab of the Branch Accounts workbook, headed
GL | GL NAME | NAME | Cost Centers | Cost Centers Name | Act. Costs.
(The lake's sap_ledger_tb carries no cost centre and gold trial_balance stops
at 31 Dec 2025, so neither can split the TB by branch.)

Acceptance criteria and how they are met:
1. The selected-date TB is loaded once: one SapTrialBalanceLoad per reporting
   date; loading that date again is refused unless ``replace`` is asked for.
   The same file (same sha256) is never loaded twice.
2. GL account, branch, period and amount are available on every line.
3. Source record count and total amount are captured on the load.
4. Duplicate and incomplete records are flagged, not dropped: the workbook's
   SUMIFS sums every line, so dropping one would change the P&L.
5. Traceable to SAP-FI: the file's name and sha256 on the load, and the
   file's own row number on each line.

Branch: Finance's branch codes are the branch cost centres (October 2026:
16 Kitengela ... 600 Kisumu, the codes across GL Mapping row 1). Cost
centres 100-199 are head office units and six-digit ones are support
functions; neither is a branch.
"""
from __future__ import annotations

import csv
import datetime
import hashlib
import io
from decimal import Decimal, InvalidOperation

#: The Raw TB tab's headings (case and spacing ignored) → field.
COLUMNS = {"gl": "gl_account", "gl name": "gl_name", "name": "name",
           "cost centers": "cost_centre", "cost centers name": "cost_centre_name",
           "act. costs": "amount"}


class TrialBalanceError(ValueError):
    pass


def is_branch(cost_centre):
    """Finance's branch cost centres: 10-99 and 200-999 (October 2026's TB:
    every such centre is named "<place> Branch", TRM or SAMEER; 100-199 are
    HO units, six digits are support functions)."""
    try:
        n = int(str(cost_centre).strip())
    except (TypeError, ValueError):
        return False
    return 10 <= n < 100 or 200 <= n < 1000


def _rows(data, file_name):
    """The file's rows (lists) - the "Raw TB" sheet of a workbook, else its
    first sheet; or a CSV."""
    if file_name.lower().endswith(".csv"):
        text = data.decode("utf-8-sig", errors="replace")
        return [row for row in csv.reader(io.StringIO(text))]
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    try:
        ws = wb["Raw TB"] if "Raw TB" in wb.sheetnames else wb.worksheets[0]
        return [list(r) for r in ws.iter_rows(values_only=True)]
    finally:
        wb.close()


def _text(v):
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def _amount(v):
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    try:
        return Decimal(str(v).replace(",", "").strip()).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


def read(data, file_name):
    """The file → {"lines": [...], "record_count", "total", "duplicates",
    "incomplete", "branches", "sha256"}. Raises TrialBalanceError when the
    headings are not the Raw TB's."""
    rows = _rows(data, file_name)
    head_i, cols = None, {}
    for i, row in enumerate(rows[:10]):
        names = [_text(v).lower() for v in row]
        found = {COLUMNS[n]: j for j, n in enumerate(names) if n in COLUMNS}
        if len(found) == len(COLUMNS):
            head_i, cols = i, found
            break
    if head_i is None:
        raise TrialBalanceError(
            "The headings were not found. The file must have the Raw TB columns: "
            "GL, GL NAME, NAME, Cost Centers, Cost Centers Name, Act. Costs.")
    lines, seen = [], set()
    total, duplicates, incomplete, unassigned, branches = Decimal("0"), 0, 0, 0, set()
    for i, row in enumerate(rows[head_i + 1:], start=head_i + 2):
        if not any(_text(v) for v in row):
            continue
        get = lambda f: row[cols[f]] if cols[f] < len(row) else None  # noqa: E731
        line = {"source_row": i,
                "gl_account": _text(get("gl_account")),
                "gl_name": _text(get("gl_name"))[:255],
                "name": _text(get("name"))[:255],
                "cost_centre": _text(get("cost_centre")),
                "cost_centre_name": _text(get("cost_centre_name"))[:255],
                "amount": _amount(get("amount"))}
        line["branch_code"] = line["cost_centre"] if is_branch(line["cost_centre"]) else ""
        key = tuple(line[k] for k in ("gl_account", "gl_name", "name", "cost_centre",
                                      "cost_centre_name", "amount"))
        if not line["gl_account"] or line["amount"] is None:
            line["flag"] = "incomplete"
            incomplete += 1
        elif not line["cost_centre"]:
            # SAP's "Not assigned": balance-sheet GLs carry no cost centre
            # (174 lines in October 2026) - normal, kept apart from errors.
            line["flag"] = "unassigned"
            unassigned += 1
        elif key in seen:
            line["flag"] = "duplicate"
            duplicates += 1
        else:
            line["flag"] = ""
        seen.add(key)
        if line["amount"] is not None:
            total += line["amount"]
        if line["branch_code"]:
            branches.add(line["branch_code"])
        lines.append(line)
    if not lines:
        raise TrialBalanceError("The file has the Raw TB headings but no lines.")
    return {"lines": lines, "record_count": len(lines), "total": total,
            "duplicates": duplicates, "incomplete": incomplete, "unassigned": unassigned,
            "branches": sorted(branches, key=int),
            "sha256": hashlib.sha256(data).hexdigest()}


def summary(found, reporting_date):
    """What a check says about the file, in words."""
    lines = [f"SAP trial balance for {reporting_date}: {found['record_count']:,} lines, "
             f"total KES {found['total']:,.2f}, {len(found['branches'])} branch cost centres."]
    if found["total"] != 0:
        lines.append("Note: the lines do not sum to zero - a full trial balance does.")
    if found["incomplete"]:
        lines.append(f"{found['incomplete']:,} lines flagged incomplete (no GL account or no "
                     f"amount) - kept and flagged for Finance to correct.")
    if found.get("unassigned"):
        lines.append(f"{found['unassigned']:,} lines have no cost centre (SAP 'Not assigned', "
                     f"balance-sheet GLs) - kept, as the workbook sums them too.")
    if found["duplicates"]:
        lines.append(f"{found['duplicates']:,} lines flagged duplicate (the whole line repeats "
                     f"an earlier one) - kept and flagged for Finance to confirm.")
    return "\n".join(lines)


def save(found, reporting_date, file_name, who, replace=False):
    """Store the read file for ``reporting_date`` → the load. Refuses a date
    already loaded (unless ``replace``) and a file already loaded for any
    date."""
    from django.db import transaction

    from .models import SapTrialBalanceLine, SapTrialBalanceLoad

    same = SapTrialBalanceLoad.objects.filter(sha256=found["sha256"]).first()
    if same is not None and same.reporting_date != reporting_date:
        raise TrialBalanceError(f"This exact file is already loaded for {same.reporting_date}.")
    existing = SapTrialBalanceLoad.objects.filter(reporting_date=reporting_date).first()
    if existing is not None and not replace:
        raise TrialBalanceError(
            f"The trial balance for {reporting_date} is already loaded "
            f"({existing.file_name}, {existing.record_count:,} lines, by {existing.loaded_by}). "
            f"Ask to replace it to load this file instead.")
    with transaction.atomic():
        if existing is not None:
            existing.delete()
        load = SapTrialBalanceLoad.objects.create(
            reporting_date=reporting_date, file_name=file_name[:255], sha256=found["sha256"],
            record_count=found["record_count"], total_amount=found["total"],
            duplicate_count=found["duplicates"], incomplete_count=found["incomplete"],
            unassigned_count=found["unassigned"],
            loaded_by=who or "")
        SapTrialBalanceLine.objects.bulk_create(
            (SapTrialBalanceLine(load=load, **line) for line in found["lines"]), batch_size=2000)
    return load


def parse_date(text):
    try:
        return datetime.date.fromisoformat(str(text).strip())
    except ValueError:
        raise TrialBalanceError("Give the reporting date as YYYY-MM-DD.") from None
