"""The Asset Finance desk's figures, from the frames lake.py and pipeline.py
read. Pure functions: tested without the lake.

Definitions (the same as the Credit/ALM portfolio vintage):
* book = LC gross total of the products in lake.AF_PRODUCTS, positive
  balances only, as the emailed Asset Finance report;
* in arrears = 1+ days overdue on the latest day; 90+ = over 90 days overdue
  or written off (loan status 4); NPL = bank grade 3-5 (substandard,
  doubtful, loss);
* new loans = accounts by the month of their first drawdown in Profits.
"""
from __future__ import annotations

import datetime as dt
import math

import pandas as pd

from .lake import AF_PRODUCTS

#: Days-overdue buckets on the latest day, in order.
BUCKETS = [("Current", 0, 0), ("1-30 days", 1, 30), ("31-60 days", 31, 60),
           ("61-90 days", 61, 90), ("91-180 days", 91, 180), ("Over 180 days", 181, None)]
WRITTEN_OFF = 4


# ---------- JSON ----------
def _v(x):
    if x is None:
        return None
    if isinstance(x, (pd.Timestamp, dt.datetime)):
        return None if pd.isna(x) else x.date().isoformat() if isinstance(x, pd.Timestamp) else x.isoformat()
    if isinstance(x, dt.date):
        return x.isoformat()
    if hasattr(x, "item"):
        x = x.item()
    if isinstance(x, float) and (math.isnan(x) or math.isinf(x)):
        return None
    try:
        if pd.isna(x):
            return None
    except (TypeError, ValueError):
        pass
    if hasattr(x, "as_integer_ratio") and not isinstance(x, (int, float)):   # Decimal
        return float(x)
    return x


def records(frame, columns=None):
    cols = columns or list(frame.columns)
    return [{c: _v(r[c]) for c in cols} for _, r in frame.iterrows()]


def _num(frame, cols):
    for c in cols:
        if c in frame:
            frame[c] = pd.to_numeric(frame[c], errors="coerce")
    return frame


def _share(part, whole):
    return float(part) / float(whole) if whole else None


# ---------- book ----------
def prepare_book(book):
    b = book.copy()
    b.columns = [str(c).lower() for c in b.columns]
    _num(b, ["bal_ye", "bal_mon", "bal_now", "dpd", "grade", "loan_status", "first_drawdown_amount",
             "prod_id", "brn_code", "cust_id"])
    for c in ("bal_ye", "bal_mon", "bal_now"):
        b[c] = b[c].fillna(0.0)
    for c in ("segment", "product_desc", "branch", "customer_name"):
        b[c] = b[c].fillna("Unknown").astype(str).str.strip().replace("", "Unknown")
    b["live"] = b["bal_now"] > 0
    b["dpd"] = b["dpd"].fillna(0)
    b["written_off"] = b["loan_status"] == WRITTEN_OFF
    b["npl"] = b["grade"].between(3, 5)
    b["dpd90"] = (b["dpd"] > 90) | b["written_off"]
    return b


def book_dates(book):
    out = {}
    for k, c in (("year_end", "d_ye"), ("month_end", "d_mon"), ("latest", "d_now")):
        s = pd.to_datetime(book[c], errors="coerce").dropna() if c in book else pd.Series(dtype="datetime64[ns]")
        out[k] = s.max().date().isoformat() if len(s) else None
    return out


def book_view(book, key):
    """Balances at year-end / month-end / latest, changes and live accounts by ``key``."""
    rows = []
    for name, g in book.groupby(key):
        live = g[g["live"]]
        rows.append({"name": name, "bal_ye": float(g["bal_ye"].sum()), "bal_mon": float(g["bal_mon"].sum()),
                     "bal_now": float(g["bal_now"].sum()), "accounts": int(len(live)),
                     "in_arrears": float(live.loc[live["dpd"] > 0, "bal_now"].sum()),
                     "dpd90": float(live.loc[live["dpd90"], "bal_now"].sum()),
                     "npl": float(live.loc[live["npl"], "bal_now"].sum())})
    rows.sort(key=lambda r: -r["bal_now"])
    for r in rows:
        r["mom"] = r["bal_now"] - r["bal_mon"]
        r["mom_pct"] = _share(r["mom"], r["bal_mon"]) if r["bal_mon"] > 0 else None
        r["ytd"] = r["bal_now"] - r["bal_ye"]
        r["ytd_pct"] = _share(r["ytd"], r["bal_ye"]) if r["bal_ye"] > 0 else None
        r["share"] = None
        r["npl_ratio"] = _share(r["npl"], r["bal_now"])
    total = sum(r["bal_now"] for r in rows)
    for r in rows:
        r["share"] = _share(r["bal_now"], total)
    return rows


ACCOUNT_COLUMNS = ["account", "cust_id", "customer_name", "prod_id", "product_desc", "segment", "branch",
                   "bal_now", "bal_mon", "bal_ye", "dpd", "bucket", "grade", "grade_name", "written_off",
                   "next_due", "first_drawdown", "first_drawdown_amount", "collector"]


def bucket_of(dpd, written_off):
    if written_off:
        return "Written off"
    for name, lo, hi in BUCKETS:
        if dpd >= lo and (hi is None or dpd <= hi):
            return name
    return "Current"


def accounts(book):
    live = book[book["live"]].copy()
    live["bucket"] = [bucket_of(d, w) for d, w in zip(live["dpd"], live["written_off"])]
    return live.sort_values("bal_now", ascending=False)


def arrears(acc):
    """Balance and accounts per days-overdue bucket, plus by product / branch / collector."""
    total = float(acc["bal_now"].sum())
    order = [b[0] for b in BUCKETS] + ["Written off"]
    buckets = []
    for name in order:
        g = acc[acc["bucket"] == name]
        if name == "Written off" and g.empty:
            continue
        buckets.append({"bucket": name, "accounts": int(len(g)), "balance": float(g["bal_now"].sum()),
                        "share": _share(g["bal_now"].sum(), total)})

    def by(key):
        rows = []
        for name, g in acc.groupby(key):
            bal = float(g["bal_now"].sum())
            arr = g[g["dpd"] > 0]
            rows.append({"name": name, "accounts": int(len(g)), "balance": bal,
                         "in_arrears_accounts": int(len(arr)), "in_arrears": float(arr["bal_now"].sum()),
                         "dpd30": float(g.loc[g["dpd"] > 30, "bal_now"].sum()),
                         "dpd90": float(g.loc[g["dpd90"], "bal_now"].sum()),
                         "npl": float(g.loc[g["npl"], "bal_now"].sum())})
        for r in rows:
            r["arrears_ratio"] = _share(r["in_arrears"], r["balance"])
            r["dpd90_ratio"] = _share(r["dpd90"], r["balance"])
            r["npl_ratio"] = _share(r["npl"], r["balance"])
        return sorted(rows, key=lambda r: -r["in_arrears"])

    return {"buckets": buckets, "by_product": by("product_desc"), "by_branch": by("branch"),
            "by_collector": by(acc["collector"].fillna("No collector"))}


# ---------- trend and new loans ----------
def trend(frame):
    """One row per month (its last snapshot day): totals, ratios, balance by product."""
    if frame is None or frame.empty:
        return []
    t = frame.copy()
    t.columns = [str(c).lower() for c in t.columns]
    _num(t, ["prod_id", "accounts", "balance", "in_arrears", "dpd30", "dpd90", "npl"])
    t["day"] = pd.to_datetime(t["day"])
    out = []
    for day, g in t.groupby("day"):
        bal = float(g["balance"].sum())
        row = {"day": day.date().isoformat(), "balance": bal, "accounts": int(g["accounts"].sum()),
               "in_arrears": float(g["in_arrears"].sum()), "dpd30": float(g["dpd30"].sum()),
               "dpd90": float(g["dpd90"].sum()), "npl": float(g["npl"].sum())}
        for k in ("in_arrears", "dpd30", "dpd90", "npl"):
            row[k + "_ratio"] = _share(row[k], bal)
        row["by_product"] = {AF_PRODUCTS.get(int(p), str(int(p))): float(b)
                             for p, b in zip(g["prod_id"], g["balance"]) if pd.notna(p)}
        out.append(row)
    return out


def new_loans(frame, today=None):
    """Accounts and first-drawdown value by month, by product, and this year."""
    today = pd.Timestamp(today or dt.date.today())
    if frame is None or frame.empty:
        return {"months": [], "ytd_accounts": 0, "ytd_amount": 0.0, "accounts": []}
    d = frame.copy()
    d.columns = [str(c).lower() for c in d.columns]
    _num(d, ["prod_id", "amount"])
    d["first_drawdown"] = pd.to_datetime(d["first_drawdown"], errors="coerce")
    d = d.dropna(subset=["first_drawdown"])
    d["product"] = d["prod_id"].map(lambda p: AF_PRODUCTS.get(int(p), str(int(p))) if pd.notna(p) else "Unknown")
    d["month"] = d["first_drawdown"].dt.strftime("%Y-%m")
    months = []
    for m, g in d.groupby("month"):
        months.append({"month": m, "accounts": int(len(g)), "amount": float(g["amount"].fillna(0).sum()),
                       "by_product": {p: float(x["amount"].fillna(0).sum()) for p, x in g.groupby("product")}})
    ytd = d[d["first_drawdown"].dt.year == today.year]
    d = d.sort_values("first_drawdown", ascending=False)
    return {"months": months, "ytd_accounts": int(len(ytd)), "ytd_amount": float(ytd["amount"].fillna(0).sum()),
            "accounts": records(d, ["account", "product", "branch", "first_drawdown", "amount"])}


# ---------- assets ----------
def assets(frame, apps=None, branch_names=None, today=None):
    """iApply's asset-finance applications with the asset they were captured
    with, the price, the financed share and - from the trail - where each one
    stands."""
    today = pd.Timestamp(today or dt.date.today())
    if frame is None or frame.empty:
        return {"rows": [], "coverage": {}, "years": []}
    a = frame.copy()
    a.columns = [str(c).lower() for c in a.columns]
    _num(a, ["prod_id", "brn_code", "asset_price", "requested", "approved", "disbursed"])
    a["applied_on"] = pd.to_datetime(a["applied_on"], errors="coerce")
    a["product"] = a["prod_id"].map(lambda p: AF_PRODUCTS.get(int(p), str(int(p))) if pd.notna(p) else "Unknown")
    names = branch_names or {}
    a["branch"] = a["brn_code"].map(lambda b: names.get(int(b), str(int(b))) if pd.notna(b) else "")
    amount = a["approved"].where(a["approved"] > 0, a["requested"])
    a["financed_share"] = (amount / a["asset_price"]).where(a["asset_price"] > 0)
    status = {}
    if apps is not None and len(apps):
        for _, r in apps.iterrows():
            status[str(r["ApplicationId"]).strip()] = (
                "Disbursed" if r["disbursed"] else "Closed" if r["closed"] else f"Open - {r['stage']}")
    a["status"] = a["application"].map(lambda x: status.get(str(x).strip(), ""))
    a = a.sort_values("applied_on", ascending=False)
    years = []
    for y, g in a.groupby(a["applied_on"].dt.year):
        if pd.isna(y):
            continue
        years.append({"year": int(y), "applications": int(len(g)), "with_asset": int(g["asset"].notna().sum()),
                      "with_price": int((g["asset_price"] > 0).sum()),
                      "asset_value": float(g["asset_price"].fillna(0).sum())})
    this = a[a["applied_on"].dt.year == today.year]
    share = this["financed_share"].dropna()
    coverage = {"applications": int(len(a)), "with_asset": int(a["asset"].notna().sum()),
                "with_price": int((a["asset_price"] > 0).sum()),
                "this_year": int(len(this)), "this_year_with_asset": int(this["asset"].notna().sum()),
                "this_year_asset_value": float(this["asset_price"].fillna(0).sum()),
                "this_year_median_financed": float(share.median()) if len(share) else None,
                "loaded_at": None}
    if "loaded_at" in a:
        newest = pd.to_datetime(a["loaded_at"], errors="coerce", utc=True).max()
        coverage["loaded_at"] = None if pd.isna(newest) else newest.isoformat()
    cols = ["application", "applied_on", "product", "branch", "asset", "asset_price", "requested", "approved",
            "financed_share", "agent", "loan_account", "status"]
    return {"rows": records(a, cols), "coverage": coverage, "years": sorted(years, key=lambda r: -r["year"])}


# ---------- headline ----------
def kpis(book_rows, acc, trend_rows, loans, pipe):
    bal = float(acc["bal_now"].sum())
    bal_mon = sum(r["bal_mon"] for r in book_rows)
    bal_ye = sum(r["bal_ye"] for r in book_rows)
    arr = acc[acc["dpd"] > 0]
    out = [
        {"key": "book", "label": "Asset Finance book", "value": bal, "kind": "kes",
         "delta": bal - bal_mon if bal_mon else None, "delta_label": "vs month-end", "delta_kind": "kes",
         "note": f"{len(acc):,} accounts · {('+' if bal - bal_ye >= 0 else '')}{(bal - bal_ye) / 1e6:,.1f}m this year"
         if bal_ye else f"{len(acc):,} accounts"},
        {"key": "arrears", "label": "In arrears (1+ days)", "value": _share(arr["bal_now"].sum(), bal), "kind": "pct",
         "note": f"{len(arr):,} accounts · KES {arr['bal_now'].sum() / 1e6:,.1f}m", "tone": "warn"},
        {"key": "dpd90", "label": "90+ days or written off", "value": _share(acc.loc[acc["dpd90"], "bal_now"].sum(), bal),
         "kind": "pct", "note": f"{int(acc['dpd90'].sum()):,} accounts", "tone": "bad"},
        {"key": "npl", "label": "NPL (bank grade 3-5)", "value": _share(acc.loc[acc["npl"], "bal_now"].sum(), bal),
         "kind": "pct", "note": f"{int(acc['npl'].sum()):,} accounts · KES {acc.loc[acc['npl'], 'bal_now'].sum() / 1e6:,.1f}m",
         "tone": "bad"},
        {"key": "new", "label": "New loans this year", "value": loans.get("ytd_amount"), "kind": "kes",
         "note": f"{loans.get('ytd_accounts', 0):,} accounts, first drawdowns in Profits"},
    ]
    if pipe and pipe.get("ok"):
        out.append({"key": "pipeline", "label": "Open pipeline", "value": pipe["open_value"], "kind": "kes",
                    "note": f"{pipe['open_count']:,} applications in iApply"})
    if trend_rows and len(trend_rows) >= 2:
        prev = trend_rows[-2]
        out[2]["delta"] = (out[2]["value"] or 0) - (prev.get("dpd90_ratio") or 0)
        out[2]["delta_label"] = "vs " + dt.date.fromisoformat(prev["day"]).strftime("%b")
        out[2]["delta_kind"] = "pts"
        out[3]["delta"] = (out[3]["value"] or 0) - (prev.get("npl_ratio") or 0)
        out[3]["delta_label"] = out[2]["delta_label"]
        out[3]["delta_kind"] = "pts"
    return out
