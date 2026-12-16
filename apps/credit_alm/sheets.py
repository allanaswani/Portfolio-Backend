"""Tables as a run keeps them (JSON) and as the Excel download writes them.

A sheet is {"key", "name", "heading", "columns", "kinds", "rows"}; kinds are
"pct" (a fraction shown as a percentage), "dec" (two decimals), "int"
(#,##0), "date" or "text". Rows hold plain JSON values only."""
from __future__ import annotations

import datetime as dt
import io
import math
import re

import pandas as pd

NAVY = "#084B65"


def _plain(v):
    if v is None:
        return None
    if hasattr(v, "item") and not isinstance(v, (str, bytes)):
        try:
            v = v.item()
        except (ValueError, AttributeError):
            pass
    if isinstance(v, float):
        return None if (math.isnan(v) or math.isinf(v)) else v
    if isinstance(v, pd.Timestamp):
        return v.date().isoformat()
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()[:10]
    if isinstance(v, (int, str, bool)):
        return v
    try:
        if pd.isnull(v):
            return None
    except (TypeError, ValueError):
        pass
    return str(v)


def clean(obj):
    """A result -> plain JSON: NaN and infinities to None (Postgres jsonb
    refuses them), numpy and pandas scalars to Python, dates to ISO text."""
    if isinstance(obj, dict):
        return {str(k): clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [clean(v) for v in obj]
    return _plain(obj)


def infer_kind(col, sample):
    c = str(col)
    if re.match(r"^M\d+$", c) or c.endswith("%") or c.endswith("rate") or c.endswith("share"):
        return "pct"
    if isinstance(sample, (dt.date, pd.Timestamp)):
        return "date"
    # pandas hands back numpy scalars (int64, float64): plain Python first
    sample = _plain(sample)
    if isinstance(sample, str):
        return "text"
    if isinstance(sample, float) and c.endswith(("(months)", "(years)", "(days)", "(pts)")):
        return "dec"
    if c in ("Correlation",):
        return "dec"
    if isinstance(sample, (int, float)) and not isinstance(sample, bool):
        return "int"
    return "text"


def sheet(key, name, heading, frame, kinds=None):
    """DataFrame -> stored sheet. ``kinds`` overrides the inferred kind of a
    column by name."""
    kinds = kinds or {}
    frame = frame if frame is not None else pd.DataFrame()
    cols = [str(c) for c in frame.columns]
    rows = [[_plain(v) for v in rec] for rec in frame.itertuples(index=False, name=None)]
    out_kinds = []
    for j, c in enumerate(cols):
        if c in kinds:
            out_kinds.append(kinds[c])
            continue
        sample = next((frame.iloc[i, j] for i in range(len(frame))
                       if _plain(frame.iloc[i, j]) is not None), None)
        out_kinds.append(infer_kind(c, sample))
    return {"key": key, "name": name[:31], "heading": heading, "columns": cols,
            "kinds": out_kinds, "rows": rows}


def kpi(label, value, kind, note=None, compare=None, compare_label=None, tone=None):
    """One headline figure for the page's KPI strip. kind: kes | pct | years |
    int. compare: the same measure for a reference (e.g. the book), shown
    beside it. tone: 'bad' / 'good' when the figure is plainly one or the
    other against its reference, else None."""
    return {"label": label, "value": _plain(value), "kind": kind, "note": note,
            "compare": _plain(compare), "compare_label": compare_label, "tone": tone}


def table(key, name, heading, columns, rows, kinds):
    return {"key": key, "name": name[:31], "heading": heading, "columns": list(columns),
            "kinds": list(kinds), "rows": [[_plain(v) for v in r] for r in rows]}


def workbook(title, result):
    """A run's result -> xlsx bytes: Summary (with the observations), then
    every sheet in the order the run kept them."""
    import xlsxwriter

    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True})
    base = {"font_name": "Calibri"}
    hdr = wb.add_format(dict(base, bold=True, font_color="#FFFFFF", bg_color=NAVY, border=1,
                             text_wrap=True, valign="vcenter"))
    head = wb.add_format(dict(base, bold=True, font_size=13, font_color=NAVY))
    wrap = wb.add_format(dict(base, text_wrap=True, valign="top"))
    fmt = {"pct": wb.add_format(dict(base, num_format="0.0%")),
           "dec": wb.add_format(dict(base, num_format="0.00")),
           "int": wb.add_format(dict(base, num_format="#,##0")),
           "date": wb.add_format(dict(base, num_format="dd-mmm-yyyy")),
           "text": wb.add_format(base)}

    ws = wb.add_worksheet("Summary")
    ws.write(0, 0, title, head)
    meta = result.get("meta") or {}
    r = 1
    for k in ("computed_at", "source", "period"):
        if meta.get(k):
            ws.write(r, 0, {"computed_at": "Computed", "source": "Source",
                            "period": "Period"}[k], hdr)
            ws.write(r, 1, str(meta[k]), wrap)
            r += 1
    r += 1
    for measure, value in result.get("summary") or []:
        ws.write(r, 0, str(measure), wrap)
        ws.write(r, 1, "" if value is None else str(value), wrap)
        r += 1
    if result.get("observations"):
        r += 1
        ws.write(r, 0, "Observations", head)
        r += 1
        for line in result["observations"]:
            ws.write(r, 0, "-", wrap)
            ws.write(r, 1, str(line), wrap)
            r += 1
    ws.set_column(0, 0, 58)
    ws.set_column(1, 1, 110)

    used = {"Summary"}
    for sh in result.get("sheets") or []:
        name = sh["name"][:31]
        n = 2
        while name in used:
            name = "{} {}".format(sh["name"][:28], n)
            n += 1
        used.add(name)
        ws = wb.add_worksheet(name)
        ws.write(0, 0, sh.get("heading") or sh["name"], head)
        for j, c in enumerate(sh["columns"]):
            ws.write(1, j, c, hdr)
        kinds = sh.get("kinds") or ["text"] * len(sh["columns"])
        for i, row in enumerate(sh["rows"]):
            for j, v in enumerate(row):
                kind = kinds[j] if j < len(kinds) else "text"
                if v is None:
                    ws.write_blank(i + 2, j, None, fmt[kind])
                elif kind == "date" and isinstance(v, str) and re.match(r"^\d{4}-\d\d-\d\d$", v):
                    y, m, d = (int(x) for x in v.split("-"))
                    ws.write_datetime(i + 2, j, dt.datetime(y, m, d), fmt["date"])
                elif isinstance(v, str):
                    ws.write_string(i + 2, j, v, fmt["text"])
                else:
                    ws.write(i + 2, j, v, fmt[kind] if kind in fmt else fmt["text"])
        ws.freeze_panes(2, 1)
        if sh["columns"]:
            ws.autofilter(1, 0, 1 + len(sh["rows"]), len(sh["columns"]) - 1)
        for j, c in enumerate(sh["columns"]):
            longest = max([len(str(row[j])) for row in sh["rows"][:500] if j < len(row)
                           and row[j] is not None] or [0])
            width = 8 if re.match(r"^M\d+$", c) else min(max(len(c) // 2 + 4, longest, 10) + 2, 60)
            ws.set_column(j, j, width)
    wb.close()
    return buf.getvalue()
