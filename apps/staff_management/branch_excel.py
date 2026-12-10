"""The Branch Financials report as a formatted Excel workbook - the deck's
tables laid out for Excel, coloured the way the deck colours them, with real
Excel charts:

1. PBT before HQ costs - the deck's slide 2 columns and headings, PBT cells
   green/red by sign, a bar chart of profit by branch beside it.
2. Key ratios - slide 3, with the P&L Summary's colour scales.
3. Drivers - previous month's profit to this month's, a table and a waterfall.

From the live board (:mod:`branch_live`), three more sheets: the P&L line by
line for every branch, the Executive Summary month by month, and deposits &
loans. A closed month also keeps Finance's own sheets, as stored, at the end.
Amounts are KES '000 unless a heading says otherwise.
"""
from __future__ import annotations

import io

from . import branch_deck as deck

NAVY, TEAL, LIGHT, BAND, GREY = "084B65", "1996A9", "E6F7F9", "F7FBFC", "64748B"
AMOUNT = '#,##0;(#,##0);"-"'
AMOUNT_1 = '#,##0.0;(#,##0.0);"-"'
PCT = "0.00%"


def _styles():
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    thin = Side(style="thin", color="D5DEE3")
    return {
        "title": Font(name="Calibri", size=15, bold=True, color=NAVY),
        "sub": Font(name="Calibri", size=10, italic=True, color=GREY),
        "head_font": Font(name="Calibri", size=10, bold=True, color="FFFFFF"),
        "head_fill": PatternFill("solid", fgColor=NAVY),
        "head_align": Alignment(horizontal="center", vertical="center", wrap_text=True),
        "body": Font(name="Calibri", size=10),
        "bold": Font(name="Calibri", size=10, bold=True, color=NAVY),
        "total_fill": PatternFill("solid", fgColor=LIGHT),
        "band_fill": PatternFill("solid", fgColor=BAND),
        "border": Border(top=thin, bottom=thin, left=thin, right=thin),
        "total_border": Border(top=Side(style="medium", color=TEAL), bottom=thin, left=thin, right=thin),
        "right": Alignment(horizontal="right", vertical="center"),
        "left": Alignment(horizontal="left", vertical="center"),
    }


def _fill(hex_colour):
    from openpyxl.styles import PatternFill

    return PatternFill("solid", fgColor=hex_colour)


def _title(ws, s, title, sub_lines):
    ws["A1"] = title
    ws["A1"].font = s["title"]
    for i, line in enumerate(sub_lines, start=2):
        ws.cell(row=i, column=1, value=line).font = s["sub"]
    ws.sheet_view.showGridLines = False
    return len(sub_lines) + 3                      # the header row


def _header(ws, s, row, labels, height=42):
    for j, label in enumerate(labels, start=1):
        c = ws.cell(row=row, column=j, value=label)
        c.font, c.fill, c.alignment, c.border = s["head_font"], s["head_fill"], s["head_align"], s["border"]
    ws.row_dimensions[row].height = height


def _cell(ws, s, row, col, value, fmt=None, bold=False, total=False, band=False):
    c = ws.cell(row=row, column=col, value=value)
    c.font = s["bold"] if (bold or total) else s["body"]
    c.border = s["total_border"] if total else s["border"]
    if total:
        c.fill = s["total_fill"]
    elif band:
        c.fill = s["band_fill"]
    if fmt:
        c.number_format = fmt
        c.alignment = s["right"]
    else:
        c.alignment = s["left"]
    return c


def _widths(ws, widths):
    from openpyxl.utils import get_column_letter

    for j, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(j)].width = w


def _finance_name(code, fallback):
    from .branch_live import FINANCE_NAMES

    return FINANCE_NAMES.get(str(code), fallback)


def _axes(chart):
    """openpyxl hides both axes unless told; show the category names and values."""
    chart.x_axis.delete = False
    chart.y_axis.delete = False


def _labels(series, fmt):
    from openpyxl.chart.label import DataLabelList

    series.dLbls = DataLabelList()
    series.dLbls.showVal = True
    series.dLbls.numFmt = fmt
    for flag in ("showSerName", "showCatName", "showLegendKey", "showPercent"):
        setattr(series.dLbls, flag, False)


def _pbt_sheet(wb, s, board, month, branches, total, note, live):
    from openpyxl.chart import BarChart, Reference

    name, year = deck._month_words(month)
    pbt_heads, _ = deck.headers(month)
    ws = wb.create_sheet("PBT before HQ costs")
    keys = list(deck.PBT_COLUMNS)
    heads = list(pbt_heads)
    if live:
        keys.append("profit_after_provisions")
        heads.append(f"Profit after Provisions (before FTP, HQ cost & Bancassurance) - {name} YTD")
    row = _title(ws, s, f"Branch PBT before HQ costs - YTD {name} {year}",
                 ["KES '000" + (f". {note}" if note else "")])
    _header(ws, s, row, ["Rank"] + heads, height=96)
    for i, b in enumerate(branches):
        r = row + 1 + i
        band = i % 2 == 1
        _cell(ws, s, r, 1, b.get("rank"), "0", band=band)
        _cell(ws, s, r, 2, int(b["code"]) if str(b["code"]).isdigit() else b["code"], "0", band=band)
        _cell(ws, s, r, 3, b["name"], bold=True, band=band)
        for j, k in enumerate(keys, start=4):
            v = b.get(k)
            c = _cell(ws, s, r, j, v, AMOUNT, band=band)
            if (k in deck.PBT_SIGN or k == "profit_after_provisions") and v:
                c.fill = _fill(deck.GREEN if v > 0 else deck.RED)
                from openpyxl.styles import Font
                c.font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    t = row + 1 + len(branches)
    _cell(ws, s, t, 1, None, total=True)
    _cell(ws, s, t, 2, None, total=True)
    _cell(ws, s, t, 3, "Total", total=True)
    for j, k in enumerate(keys, start=4):
        _cell(ws, s, t, j, total.get(k), AMOUNT, total=True)
    _widths(ws, [6, 8, 22] + [14] * len(keys))
    ws.freeze_panes = ws.cell(row=row + 1, column=4)

    # Profit by branch, beside the table.
    profit_key = "profit_after_provisions" if live else "pbt"
    col = 4 + keys.index(profit_key)
    if any(b.get(profit_key) is not None for b in branches) and len(branches) > 1:
        chart = BarChart()
        chart.type = "bar"
        chart.style = 10
        chart.title = ("Profit after provisions by branch (KES '000)" if live
                       else "PBT incl. bancassurance by branch (KES '000)")
        chart.y_axis.numFmt = "#,##0"
        chart.y_axis.majorGridlines = None
        chart.x_axis.scaling.orientation = "maxMin"           # rank 1 at the top
        chart.legend = None
        data = Reference(ws, min_col=col, min_row=row + 1, max_row=row + len(branches))
        cats = Reference(ws, min_col=3, min_row=row + 1, max_row=row + len(branches))
        chart.add_data(data, titles_from_data=False)
        chart.set_categories(cats)
        series = chart.series[0]
        series.graphicalProperties.solidFill = TEAL
        series.graphicalProperties.line.solidFill = TEAL
        series.invertIfNegative = False
        _labels(series, "#,##0")
        _axes(chart)
        chart.y_axis.delete = True                            # the bars carry their values
        chart.x_axis.tickLblPos = "low"                       # names clear of a negative bar
        chart.height, chart.width = 13, 17
        from openpyxl.utils import get_column_letter
        ws.add_chart(chart, f"{get_column_letter(4 + len(keys) + 1)}{row}")
    return ws


def _ratio_sheet(wb, s, month, every, branches, total, note):
    _, ratio_heads = deck.headers(month)
    name, year = deck._month_words(month)
    ws = wb.create_sheet("Key ratios")
    row = _title(ws, s, f"Branch key ratios - YTD {name} {year}",
                 ["Coloured with the P&L Summary's own colour scales" + (f". {note}" if note else "")])
    _header(ws, s, row, ratio_heads, height=48)
    for i, b in enumerate(branches):
        r = row + 1 + i
        _cell(ws, s, r, 1, int(b["code"]) if str(b["code"]).isdigit() else b["code"], "0")
        _cell(ws, s, r, 2, b["name"], bold=True)
        for j, (key, scale) in enumerate(deck.RATIO_SCALES, start=3):
            v = b.get(key)
            c = _cell(ws, s, r, j, v, PCT)
            values = [x[key] for x in every if x.get(key) is not None]
            if v is not None and values:
                c.fill = _fill(deck.scale_colour(v, values, scale))
    t = row + 1 + len(branches)
    _cell(ws, s, t, 1, None, total=True)
    _cell(ws, s, t, 2, "Total", total=True)
    for j, (key, _scale) in enumerate(deck.RATIO_SCALES, start=3):
        _cell(ws, s, t, j, total.get(key), PCT, total=True)
    _widths(ws, [8, 22] + [13] * len(deck.RATIO_SCALES))
    ws.freeze_panes = ws.cell(row=row + 1, column=3)


def _drivers_sheet(wb, s, month, total, previous_total, profit_key, profit_label, missing, unknown=()):
    from openpyxl.chart import BarChart, Reference

    name, year = deck._month_words(month)
    prev_name, prev_year = deck._month_words(deck._previous(month))
    ws = wb.create_sheet("Drivers")
    row = _title(ws, s, f"Drivers - {prev_name} {prev_year} to {name} {year}", ["KES millions, year to date"])
    found = deck.drivers(total, previous_total, profit_key)
    if found is None:
        ws.cell(row=row, column=1, value=missing or (
            f"The drivers need {prev_name} {prev_year}: load it on the Branch P&L page.")).font = s["sub"]
        return
    start, changes, end = found
    _header(ws, s, row, ["Step", "KES M", "base", "Increase", "Decrease", "Total"], height=24)
    steps = [(f"{prev_name} {prev_year} {profit_label}", start / 1000.0, True)] + \
        [(label, None if key in unknown else v / 1000.0, False)
         for (key, _l), (label, v) in zip(deck.DRIVERS, changes)] + \
        [(f"{name} {year} {profit_label}", end / 1000.0, True)]
    run = 0.0
    for i, (label, v, is_total) in enumerate(steps):
        r = row + 1 + i
        _cell(ws, s, r, 1, label, bold=is_total)
        c = _cell(ws, s, r, 2, "not in the lake" if v is None else v, AMOUNT_1, bold=is_total)
        if v is None:
            c.font = s["sub"]
            v = 0.0
        elif not is_total:
            from openpyxl.styles import Font
            c.font = Font(name="Calibri", size=10, color=TEAL if v > 0 else "E31937")
        if is_total:
            base, up, down, tot = 0, 0, 0, v
            run = v
        else:
            after = run + v
            base, up, down, tot = min(run, after), max(v, 0), max(-v, 0), 0
            run = after
        for j, x in enumerate((base, up, down, tot), start=3):
            # blank, not 0: a 0 would carry a "-" label onto the chart
            _cell(ws, s, r, j, x if (x or j == 3) else None, AMOUNT_1).font = s["sub"]
    _widths(ws, [52, 14, 10, 10, 10, 10])
    n = len(steps)
    chart = BarChart()
    chart.type = "col"
    chart.grouping = "stacked"
    chart.overlap = 100
    chart.gapWidth = 60
    chart.title = f"{profit_label}: {prev_name} to {name} (KES M)"
    chart.legend = None
    chart.y_axis.numFmt = "#,##0"
    chart.y_axis.majorGridlines = None
    data = Reference(ws, min_col=3, max_col=6, min_row=row, max_row=row + n)
    cats = Reference(ws, min_col=1, min_row=row + 1, max_row=row + n)
    chart.add_data(data, titles_from_data=True)
    chart.set_categories(cats)
    for series, colour in zip(chart.series, (None, deck.UP, deck.DOWN, deck.TOTAL)):
        if colour is None:
            series.graphicalProperties.noFill = True
            series.graphicalProperties.line.noFill = True
        else:
            series.graphicalProperties.solidFill = colour
            series.graphicalProperties.line.solidFill = colour
    for series in chart.series[1:]:
        _labels(series, "#,##0;-#,##0;;")
    _axes(chart)
    chart.height, chart.width = 11, 26
    ws.add_chart(chart, f"A{row + n + 3}")


def _lines_sheet(wb, s, live, codes):
    """Every GL Mapping line (rows) by branch (columns), year to date."""
    ws = wb.create_sheet("P&L by line")
    month = live["month"]
    name, year = deck._month_words(month)
    branches = [b for b in live["branches"] if b["code"] in codes]
    branches.sort(key=lambda b: -(b["groups"]["profit_after_provisions"]["ytd"] or 0))
    row = _title(ws, s, f"Branch P&L line by line - YTD {name} {year}",
                 ["KES '000, from the data lake by Finance's GL Mapping. Blank = not in the lake yet."])
    show_total = len(branches) > 1
    _header(ws, s, row, ["Line"] + [_finance_name(b["code"], b["name"]) for b in branches] + (["Total"] if show_total else []), height=36)
    groups = (("interest_income", "Interest income", (8, 12)), ("interest_expense", "Interest expense", (15, 17)),
              ("nii", "Net interest income", None), ("nfi", "Non-funded income", (24, 37)),
              ("opex", "Branch operating expenses", (44, 105)),
              ("operating_profit", "Operating profit before provisions", None),
              ("provisions", "Loan loss provision", (109, 109)),
              ("profit_after_provisions", "Profit after provisions (before FTP & HQ)", None))
    r = row + 1
    first = branches[0]["lines"] if branches else []
    for key, label, rng in groups:
        if rng:
            for ln in first:
                if not rng[0] <= ln["row"] <= rng[1] or ln["row"] == 109:
                    continue
                vals = [next((x["ytd"] for x in b["lines"] if x["row"] == ln["row"]), None) for b in branches]
                if all(not v for v in vals):
                    continue
                _cell(ws, s, r, 1, "   " + ln["line"])
                for j, v in enumerate(vals, start=2):
                    _cell(ws, s, r, j, v, AMOUNT)
                if show_total:
                    known = [v for v in vals if v is not None]
                    _cell(ws, s, r, len(vals) + 2, sum(known) if known else None, AMOUNT)
                r += 1
        _cell(ws, s, r, 1, label, total=True)
        for j, b in enumerate(branches, start=2):
            _cell(ws, s, r, j, b["groups"][key]["ytd"], AMOUNT, total=True)
        if show_total:
            _cell(ws, s, r, len(branches) + 2, live["total"][key]["ytd"], AMOUNT, total=True)
        r += 1
    _widths(ws, [44] + [13] * (len(branches) + 1))
    ws.freeze_panes = ws.cell(row=row + 1, column=2)


def _summary_sheet(wb, s, live, codes):
    summ = live.get("summary") or {}
    if not summ:
        return
    ws = wb.create_sheet("Executive summary")
    month = live["month"]
    name, year = deck._month_words(month)
    months = [deck._month_words(m)[0][:3] for m in summ["months"]]
    row = _title(ws, s, f"Executive summary - January to {name} {year}",
                 ["KES '000. Blank month = not in the lake for that month (SAP cost lines carry no "
                  "posting period); the year to date is exact. Filter on Branch."])
    _header(ws, s, row, ["Branch", "Line"] + months + ["YTD"], height=24)
    names = {b["code"]: _finance_name(b["code"], b["name"]) for b in live["branches"]}
    r = row + 1
    for code in sorted(summ["branches"], key=lambda c: names.get(c, c)):
        if code not in codes:
            continue
        for ln in summ["branches"][code]:
            tot = ln["total"]
            _cell(ws, s, r, 1, names.get(code, code), total=tot)
            _cell(ws, s, r, 2, ln["line"], total=tot)
            for j, v in enumerate(ln["monthly"], start=3):
                _cell(ws, s, r, j, v, AMOUNT, total=tot)
            _cell(ws, s, r, len(months) + 3, ln["ytd"], AMOUNT, total=True)
            r += 1
    ws.auto_filter.ref = f"A{row}:{ws.cell(row=r - 1, column=len(months) + 3).coordinate}"
    _widths(ws, [20, 34] + [10] * len(months) + [12])
    ws.freeze_panes = ws.cell(row=row + 1, column=3)


def _balances_sheet(wb, s, live, codes):
    bal = live.get("balances") or {}
    if not bal.get("branches"):
        return
    ws = wb.create_sheet("Deposits & loans")
    check = bal.get("check") or {}
    cmonth = check.get("month")
    row = _title(ws, s, "Deposits and loans by branch",
                 [f"KES millions. Deposits at {bal.get('deposits_as_at') or '-'}; loans at the IFRS "
                  f"book's month end {bal.get('loans_as_at') or '-'}."
                  + (f" Finance columns: its {cmonth} close." if cmonth else "")])
    heads = ["Branch", "Deposits", "Deposit rate", "Loans", "Non-performing", "NPL ratio",
             "Loans at 31 Dec", "YTD loan growth", "Cost of risk"]
    if cmonth:
        heads += [f"Finance deposits {cmonth}", "Ours on that day", f"Finance loans {cmonth}", "Ours at that month end"]
    _header(ws, s, row, heads, height=36)
    rows = [(c, x) for c, x in bal["branches"].items() if c in codes]
    rows.sort(key=lambda cx: -(cx[1].get("deposits") or 0))
    m = 1e6
    for i, (code, x) in enumerate(rows):
        r = row + 1 + i
        _cell(ws, s, r, 1, _finance_name(code, x.get("name") or code), bold=True)
        _cell(ws, s, r, 2, None if x.get("deposits") is None else x["deposits"] / m, AMOUNT_1)
        _cell(ws, s, r, 3, x.get("deposit_rate"), PCT)
        _cell(ws, s, r, 4, None if x.get("loans") is None else x["loans"] / m, AMOUNT_1)
        _cell(ws, s, r, 5, None if x.get("npl") is None else x["npl"] / m, AMOUNT_1)
        _cell(ws, s, r, 6, (x.get("npl") or 0) / x["loans"] if x.get("loans") else None, PCT)
        base = x.get("loans_year_start")
        _cell(ws, s, r, 7, None if base is None else base / m, AMOUNT_1)
        _cell(ws, s, r, 8, x.get("loan_growth"), PCT)
        _cell(ws, s, r, 9, x.get("cost_of_risk"), PCT)
        if cmonth:
            c = (check.get("branches") or {}).get(code) or {}
            dep, loan = c.get("deposits") or (None, None), c.get("loans") or (None, None)
            for j, v in enumerate((dep[1], dep[0], loan[1], loan[0]), start=10):
                _cell(ws, s, r, j, None if v is None else abs(v) / m, AMOUNT_1)
            for ours_j, fin, ours in ((11, dep[1], dep[0]), (13, loan[1], loan[0])):
                if ours is not None and fin:
                    ok = abs(ours - abs(fin)) <= 0.001 * abs(fin)
                    ws.cell(row=r, column=ours_j).fill = _fill("D9F2E6" if ok else "FFF1C2")
    _widths(ws, [22, 13, 12, 13, 14, 11, 14, 12, 11, 16, 15, 16, 16])
    ws.freeze_panes = ws.cell(row=row + 1, column=2)


def _notes_sheet(wb, s, lines):
    ws = wb.create_sheet("Notes")
    ws["A1"] = "About these figures"
    ws["A1"].font = s["title"]
    ws.sheet_view.showGridLines = False
    for i, line in enumerate(lines, start=3):
        c = ws.cell(row=i, column=1, value=line)
        c.font = s["body"]
        from openpyxl.styles import Alignment
        c.alignment = Alignment(wrap_text=True, vertical="top")
    ws.column_dimensions["A"].width = 140


def build(board, month, previous_total=None, only=None, profit_key="pbt_ex_banca",
          profit_label="Branches YTD PBT", note=None, missing=None, live=None,
          finance_sheets=None, notes=None, unknown=()):
    """The workbook (bytes). ``board``: branch_pl.dashboard's shape (or
    branch_live.deck_board's); ``live``: the live board itself, for the line,
    summary and balance sheets; ``finance_sheets``: [(title, grid)] kept at the
    end as stored; ``only``: a branch code - that branch alone (colours still
    scaled over every branch)."""
    from openpyxl import Workbook

    s = _styles()
    every = sorted(board["branches"], key=lambda b: (b.get("rank") is None, b.get("rank") or 0))
    branches = [b for b in every if only is None or b["code"] == str(only)]
    total = board.get("total") or {}
    wb = Workbook()
    wb.remove(wb.active)
    _pbt_sheet(wb, s, board, month, branches, total, note, live is not None)
    _ratio_sheet(wb, s, month, every, branches, total, note)
    _drivers_sheet(wb, s, month, total, previous_total, profit_key, profit_label, missing, unknown)
    if live is not None:
        codes = {b["code"] for b in branches}
        _lines_sheet(wb, s, live, codes)
        _summary_sheet(wb, s, live, codes)
        _balances_sheet(wb, s, live, codes)
    if notes:
        _notes_sheet(wb, s, notes)
    for title, grid in finance_sheets or []:
        ws = wb.create_sheet(title[:31])
        for r in grid:
            ws.append([v if isinstance(v, (int, float, str)) or v is None else str(v) for v in r])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
