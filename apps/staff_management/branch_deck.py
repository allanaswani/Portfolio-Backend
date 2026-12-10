"""The Branch Financials deck Finance shares each month, built from a stored
month ("Branch Accounts October 2026.pptx" is the model):

1. Title - "Branch Financials".
2. Branch PBT before HQ costs - YTD <Month Year>: P&L Summary columns D-N
   for every branch by rank, and the Total; KES '000.
3. Branch key ratios - YTD <Month Year>: P&L Summary columns W-AE, coloured
   with the P&L Summary's own conditional-format colour scales (RATIO_SCALES).
4. Drivers: last month's branch YTD PBT to this month's, line by line -
   needs the previous month stored too.

The template (report_templates/branch_financials.pptx) is Finance's October
deck with every figure, the drivers picture and the think-cell data removed.
"""
from __future__ import annotations

import copy
import io
import math
import os

TEMPLATE = os.path.join(os.path.dirname(__file__), "report_templates", "branch_financials.pptx")
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December")

#: Slide 2 columns after Branch Code and Branch.
PBT_COLUMNS = ("interest_income", "interest_expense", "ftp_income", "nii", "nfi", "opex",
               "op_profit", "llp", "banca", "pbt_ex_banca", "pbt")
#: The two PBT columns (P&L Summary M:N): green above zero, red below - the
#: sheet's "M4>0" / "M4<0" rules.
PBT_SIGN = {"pbt_ex_banca", "pbt"}
#: Slide 3 columns and the P&L Summary's colour scale on each (October 2026
#: workbook, W4:AE25): (low colour, (mid kind, mid value), mid colour, high colour).
RATIO_SCALES = (
    ("deposit_growth", ("FF0000", ("percentile", 50), "FFEB84", "63BE7B")),      # W
    ("loan_growth", ("FF0000", ("percentile", 50), "FFEB84", "63BE7B")),         # X
    ("deposit_rate", ("92D050", ("percentile", 50), "FFEB84", "FF0000")),        # Y
    ("loan_rate", ("FF0000", ("percentile", 75), "FFEB84", "92D050")),           # Z
    ("spread", ("FF0000", ("percentile", 50), "FFEB84", "92D050")),              # AA
    ("stage3_adjustment", ("92D050", ("percentile", 50), "FFEB84", "FE2424")),   # AB
    ("stage3_loan_rate", ("FF0000", ("percentile", 50), "FFEB84", "63BE7B")),    # AC
    # AD has three scales; Excel applies the first by priority (52).
    ("npl_ratio", ("00B050", ("num", 0.1), "FFEB84", "FE2424")),                 # AD
    ("cost_of_risk", ("00B050", ("percentile", 50), "FFEB84", "FF0000")),        # AE
)
#: Drivers, in the order the deck shows them.
DRIVERS = (("interest_income", "Branch Interest Income on Loans"),
           ("interest_expense", "Interest Expense on Deposits"),
           ("ftp_income", "FTP Income"),
           ("nfi", "Branch Non Funded Income"),
           ("opex", "Branch Operating Expenses"),
           ("llp", "Loan Loss Provision"))
GREEN, RED, BODY, TOTAL = "00B050", "FF0000", "F2F2F2", "084B65"
UP, DOWN = "1996A9", "E31937"


def _percentile_inc(values, p):
    """Excel PERCENTILE.INC."""
    xs = sorted(values)
    if len(xs) == 1:
        return xs[0]
    k = (len(xs) - 1) * p / 100.0
    lo = int(k)
    hi = min(lo + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def _mix(a, b, t):
    """Excel's step from colour ``a`` toward ``b``: each channel moves by the
    distance times ``t``, truncated toward ``a`` - the rule that gives every
    one of the 198 ratio colours on Finance's October 2026 deck."""
    a = [int(a[i:i + 2], 16) for i in (0, 2, 4)]
    b = [int(b[i:i + 2], 16) for i in (0, 2, 4)]
    return "".join(f"{x + math.trunc((y - x) * t):02X}" for x, y in zip(a, b))


def scale_colour(v, values, scale):
    """Excel's three-colour scale: the colour of ``v`` among ``values``."""
    low_c, (kind, arg), mid_c, high_c = scale
    lo, hi = min(values), max(values)
    mid = _percentile_inc(values, arg) if kind == "percentile" else float(arg)
    mid = min(max(mid, lo), hi)
    if v <= mid:
        return low_c if mid == lo else _mix(low_c, mid_c, (v - lo) / (mid - lo))
    return high_c if hi == mid else _mix(mid_c, high_c, (v - mid) / (hi - mid))


def _amount(v):
    if v is None:
        return ""
    n = round(v)
    return f"({abs(n):,})" if n < 0 else f"{n:,} "


def _pct(v):
    return "" if v is None else f"{v * 100:.2f}%"


def _set_text(cell_or_shape, text, align=None):
    tf = cell_or_shape.text_frame
    par = tf.paragraphs[0]
    for extra in tf.paragraphs[1:]:
        extra._p.getparent().remove(extra._p)
    runs = par.runs
    if runs:
        runs[0].text = text
        for r in runs[1:]:
            r._r.getparent().remove(r._r)
    else:
        par.add_run().text = text
    # An empty cell is sized by its end-of-paragraph mark, which defaults to
    # 18pt - the row would grow and push the table off the slide. Keep the
    # run's own size there.
    size = par.runs[0]._r.find("{http://schemas.openxmlformats.org/drawingml/2006/main}rPr")
    if size is not None and size.get("sz"):
        par._p.get_or_add_endParaRPr().set("sz", size.get("sz"))
    if align is not None:
        par.alignment = align
        if hasattr(cell_or_shape, "margin_right"):
            from pptx.util import Pt

            cell_or_shape.margin_right = Pt(5)   # Finance's padded accounting look


def _fill(cell, hex_colour):
    from pptx.dml.color import RGBColor

    cell.fill.solid()
    cell.fill.fore_color.rgb = RGBColor.from_string(hex_colour)


def _font_colour(cell, hex_colour):
    from pptx.dml.color import RGBColor

    for par in cell.text_frame.paragraphs:
        for r in par.runs:
            r.font.color.rgb = RGBColor.from_string(hex_colour)


def _replace_in(shape, old, new):
    """Replace ``old`` in each paragraph of a shape or cell (runs joined)."""
    for par in shape.text_frame.paragraphs:
        text = "".join(r.text for r in par.runs)
        if old in text:
            par.runs[0].text = text.replace(old, new)
            for r in par.runs[1:]:
                r.text = ""


def _fit_rows(table, n):
    """Header, ``n`` branch rows, Total."""
    tbl = table._tbl
    rows = tbl.tr_lst
    body = rows[1:-1]
    while len(body) > n:
        tbl.remove(body.pop())
    while len(body) < n:
        new = copy.deepcopy(body[-1])
        body[-1].addnext(new)
        body.append(new)


def _table(slide):
    return next(sh for sh in slide.shapes if sh.has_table).table


def _month_words(month):
    y, m = (int(x) for x in month.split("-"))
    return MONTHS[m - 1], y


def _previous(month):
    y, m = (int(x) for x in month.split("-"))
    y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    return f"{y:04d}-{m:02d}"


def headers(month):
    """The deck's own column headings (slides 2 and 3), for ``month``."""
    from pptx import Presentation

    name, _year = _month_words(month)
    p = Presentation(TEMPLATE)
    out = []
    for i in (1, 2):
        cells = _table(p.slides[i]).rows[0].cells
        out.append([" ".join(c.text.replace("–", "-").replace("�", "-").split())
                    .replace("October", name) for c in cells])
    return out[0], out[1]


def drivers(total, previous_total, profit_key="pbt_ex_banca"):
    """(start, [(label, change)], end) in KES '000 for the drivers slide, or
    None when either month's profit is not known."""
    start = (previous_total or {}).get(profit_key)
    end = (total or {}).get(profit_key)
    if start is None or end is None:
        return None
    return start, [(label, (total.get(k) or 0) - ((previous_total or {}).get(k) or 0))
                   for k, label in DRIVERS], end


def build(board, month, previous_total=None, only=None, profit_key="pbt_ex_banca",
          profit_label="Branches YTD PBT", note=None, missing=None, unknown=()):
    """The deck (bytes) for ``month`` ("YYYY-MM") from :func:`branch_pl.dashboard`'s
    ``board``. ``previous_total``: the previous month's board["total"], for the
    drivers slide; None leaves that slide saying it needs that month.
    ``only``: a branch code - that branch's rows alone (a branch manager's
    deck); the colours are still scaled over every branch.
    ``profit_key`` / ``profit_label``: the profit the drivers run between;
    ``note``: a source line put under the title of slides 2-4; ``missing``:
    the drivers slide's text when the previous month is not known;
    ``unknown``: driver keys the source does not hold - labelled so, not 0."""
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION
    from pptx.enum.text import PP_ALIGN
    from pptx.util import Emu, Pt

    name, year = _month_words(month)
    every = sorted(board["branches"], key=lambda b: (b.get("rank") is None, b.get("rank") or 0))
    branches = [b for b in every if only is None or b["code"] == str(only)]
    total = board.get("total") or {}
    p = Presentation(TEMPLATE)
    for slide in p.slides:
        for sh in slide.shapes:
            if sh.has_text_frame:
                _replace_in(sh, "October 2026", f"{name} {year}")
            if sh.has_table:
                for cell in sh.table.rows[0].cells:
                    _replace_in(cell, "October", name)

    # Slide 2 - PBT before HQ costs.
    t = _table(p.slides[1])
    _fit_rows(t, len(branches))
    for i, b in enumerate(branches, start=1):
        row = t.rows[i].cells
        _set_text(row[0], b["code"])
        _set_text(row[1], b["name"])
        for j, key in enumerate(PBT_COLUMNS, start=2):
            v = b.get(key)
            _set_text(row[j], _amount(v), PP_ALIGN.RIGHT)
            if key in PBT_SIGN:
                # Blank or nil: the body colour, never the template's green.
                _fill(row[j], BODY if not v else GREEN if v > 0 else RED)
    last = t.rows[len(branches) + 1].cells
    _set_text(last[0], "")
    _set_text(last[1], "Total")
    for j, key in enumerate(PBT_COLUMNS, start=2):
        _set_text(last[j], _amount(total.get(key)), PP_ALIGN.RIGHT)

    # Slide 3 - key ratios, coloured as the P&L Summary colours them.
    t = _table(p.slides[2])
    _fit_rows(t, len(branches))
    for j, (key, scale) in enumerate(RATIO_SCALES, start=2):
        values = [b[key] for b in every if b.get(key) is not None]
        for i, b in enumerate(branches, start=1):
            cell = t.rows[i].cells[j]
            v = b.get(key)
            _set_text(cell, _pct(v))
            # No figure: plain, never the template's leftover colour.
            _fill(cell, scale_colour(v, values, scale) if v is not None and values else "FFFFFF")
    for i, b in enumerate(branches, start=1):
        _set_text(t.rows[i].cells[0], b["code"])
        _set_text(t.rows[i].cells[1], b["name"])
    last = t.rows[len(branches) + 1].cells
    _set_text(last[0], "")
    _set_text(last[1], "Total")
    for j, (key, _scale) in enumerate(RATIO_SCALES, start=2):
        _set_text(last[j], _pct(total.get(key)))

    # Slide 4 - drivers (where the October picture was).
    slide = p.slides[3]
    left, top, width, height = Emu(570401), Emu(1076204), Emu(10695007), Emu(4748524)
    found = drivers(total, previous_total, profit_key)
    if note:
        for s in list(p.slides)[1:4]:
            box = s.shapes.add_textbox(Emu(300000), Emu(6480000), Emu(9300000), Emu(300000))
            box.text_frame.word_wrap = True
            box.text_frame.text = note
            box.text_frame.paragraphs[0].runs[0].font.size = Pt(10)
            box.text_frame.paragraphs[0].runs[0].font.italic = True
    if found is None:
        box = slide.shapes.add_textbox(left, top, width, Emu(600000))
        prev_name, prev_year = _month_words(_previous(month))
        box.text_frame.word_wrap = True
        box.text_frame.text = missing or (
            f"The drivers compare {prev_name} {prev_year} with {name} {year}: "
            f"load {prev_name} {prev_year} on the Branch P&L page to show them.")
        box.text_frame.paragraphs[0].runs[0].font.size = Pt(16)
    else:
        start, changes, end = found
        steps = [v / 1000.0 for _label, v in changes]
        prev_name, prev_year = _month_words(_previous(month))
        cats = [f"{prev_name} {prev_year} {profit_label}"] + [lbl for _k, lbl in DRIVERS] \
            + [f"{name} {year} {profit_label}"]
        base, up, down, tot = [], [], [], []
        run = start / 1000.0
        tot.append(run)
        base.append(0)
        up.append(0)
        down.append(0)
        for s in steps:
            after = run + s
            base.append(min(run, after))
            up.append(s if s > 0 else 0)
            down.append(-s if s < 0 else 0)
            tot.append(0)
            run = after
        base.append(0)
        up.append(0)
        down.append(0)
        tot.append(end / 1000.0)
        # An unseen "cap" on every column holds its label, just above the bar.
        tops = [b + u + d + t for b, u, d, t in zip(base, up, down, tot)]
        cap = [max(tops) * 0.07] * len(cats)
        data = CategoryChartData()
        data.categories = cats
        for label, values in (("base", base), ("up", up), ("down", down), ("total", tot),
                              ("cap", cap)):
            data.add_series(label, values)
        chart = slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_STACKED, left, top + Emu(500000),
                                       width, height - Emu(500000), data).chart
        chart.has_legend = False
        chart.plots[0].gap_width = 60
        chart.value_axis.visible = False
        chart.value_axis.has_major_gridlines = False
        chart.category_axis.tick_labels.font.size = Pt(11)
        from pptx.dml.color import RGBColor

        for series, colour in zip(chart.series, (None, UP, DOWN, TOTAL, None)):
            if colour is None:
                series.format.fill.background()
                series.format.line.fill.background()
                continue
            series.format.fill.solid()
            series.format.fill.fore_color.rgb = RGBColor.from_string(colour)
        signed = [start / 1000.0] + steps + [end / 1000.0]
        for idx in range(len(cats)):
            label = chart.series[4].points[idx].data_label
            label.has_text_frame = True
            step = DRIVERS[idx - 1][0] if 0 < idx < len(cats) - 1 else None
            label.text_frame.text = "not in lake" if step in (unknown or ()) else f"{signed[idx]:,.0f} M"
            label.position = XL_LABEL_POSITION.INSIDE_BASE
            run = label.text_frame.paragraphs[0].runs[0]
            run.font.size = Pt(13)
            run.font.bold = idx in (0, len(cats) - 1)
            run.font.color.rgb = RGBColor.from_string(
                "000000" if idx in (0, len(cats) - 1) else (UP if signed[idx] > 0 else DOWN))
        change = (end - start) / 1000.0
        rate = f" ({change / (start / 1000.0) * 100:+.1f}%)" if start else ""
        box = slide.shapes.add_textbox(left + width // 2 - Emu(900000), top, Emu(1800000), Emu(450000))
        box.text_frame.text = f"{change:+,.0f} M{rate}"
        box.text_frame.paragraphs[0].alignment = PP_ALIGN.CENTER
        box.text_frame.paragraphs[0].runs[0].font.size = Pt(16)
        box.text_frame.paragraphs[0].runs[0].font.bold = True
    out = io.BytesIO()
    p.save(out)
    return out.getvalue()
