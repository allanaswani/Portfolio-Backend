"""The Asset Finance pipeline from iApply's trail (iapply_loan_tat in this
backend's database, a row per application per status change).

The rules are the etls asset_finance_report.py's, which are
asset_tracking_report.py's:
  * an application is closed when any of its rows has an ActionUser starting
    STORED / Cancel / Reject / Decline / Archive, or a STORED status;
    everything else is open;
  * its current stage is the first word of its latest StatusTo (the queue:
    RM, BBM, RCA, DCR, MRC, IV, CAOO, CAOI, LO, CAOD, AMCA, CPC, INS ...);
  * an open customer with more than one open application keeps the newest;
    the others are "superseded";
  * disbursed = a STORED ... disbursed status.
"""
from __future__ import annotations

import datetime as dt

import pandas as pd

from .lake import AF_IDS, AF_PRODUCTS

TIMEOUT_MS = 20000

CLOSING_USERS = {"STORED", "CANCEL", "REJECT", "DECLINE", "ARCHIVE"}
STORED_STATUSES = {s.upper() for s in (
    "STORED Archived - cancelled", "STORED Archived - declined", "STORED Archived - disbursed",
    "STORED Archived Cancelled", "STORED Archived Disbursed", "STORED Cancelled & Archive",
    "STORED Declined & Archived", "STORED Disbursed")}
DISBURSED_STATUSES = {s.upper() for s in (
    "STORED Archived - disbursed", "STORED Archived Disbursed", "STORED Disbursed")}

PIPELINE_SQL = r"""
SELECT "ApplicationId", "Branch", "Product", "Customerid", "FullName", "SellerCode",
       "RequestedAmount", "ApprovedAmount", "DisbursementAmount",
       "StatusTo", "ActionUser", "ActionDate", "CreationDate"
FROM iapply_loan_tat
WHERE TRIM("Product"::text) ~ '^[0-9]+(\.0+)?$'
  AND TRIM("Product"::text)::numeric::int IN ({af_ids})
""".format(af_ids=AF_IDS)

SELLERS_SQL = """
SELECT UPPER(REPLACE(TRIM(sales_code), ' ', '')) AS seller, MAX(TRIM(staff_name)) AS rm_name
FROM staff_employee_data
WHERE COALESCE(TRIM(sales_code), '') <> ''
GROUP BY 1
"""


def _read(sql):
    from django.db import connection, transaction

    with transaction.atomic(), connection.cursor() as cur:
        cur.execute(f"SET LOCAL statement_timeout = {TIMEOUT_MS}")
        cur.execute(sql)
        cols = [c[0] for c in cur.description]
        return pd.DataFrame(cur.fetchall(), columns=cols)


def read_trail():
    return _read(PIPELINE_SQL)


def read_rm_names():
    try:
        t = _read(SELLERS_SQL)
    except Exception:  # noqa: BLE001 - names are a nicety, never the pipeline
        return {}
    return dict(zip(t["seller"], t["rm_name"]))


def _dates(series):
    """As the report reads them; a zoned timestamp is put in Nairobi time first."""
    s = pd.to_datetime(series, errors="coerce")
    if getattr(s.dt, "tz", None) is not None:
        s = s.dt.tz_convert("Africa/Nairobi").dt.tz_localize(None)
    return s


def _first_word(series):
    return series.fillna("").astype(str).str.strip().str.split().str.get(0).fillna("").str.upper()


def applications(trail, branch_names=None, rm_names=None, today=None):
    """One row per application, open or closed, with its current stage."""
    today = pd.Timestamp(today or dt.date.today()).normalize()
    t = trail.copy()
    t["ApplicationId"] = t["ApplicationId"].astype(str).str.strip()
    t["ActionDate"] = _dates(t["ActionDate"])
    t["CreationDate"] = _dates(t["CreationDate"])
    for col in ("RequestedAmount", "ApprovedAmount", "DisbursementAmount"):
        t[col] = pd.to_numeric(t[col], errors="coerce")
    t["status_up"] = t["StatusTo"].fillna("").astype(str).str.strip().str.upper()
    t["closing"] = _first_word(t["ActionUser"]).isin(CLOSING_USERS) | t["status_up"].isin(STORED_STATUSES)
    t["disbursed"] = t["status_up"].isin(DISBURSED_STATUSES)

    g = t.groupby("ApplicationId")
    apps = pd.DataFrame({
        "closed": g["closing"].any(),
        "disbursed": g["disbursed"].any(),
        "created": g["CreationDate"].min(),
        "last_action": g["ActionDate"].max(),
        "requested": g["RequestedAmount"].max(),
        "approved": g["ApprovedAmount"].max(),
        "disbursed_amount": g["DisbursementAmount"].max(),
    })
    latest = (t.sort_values(["ApplicationId", "ActionDate"], na_position="first")
              .groupby("ApplicationId").tail(1).set_index("ApplicationId"))
    for col in ("Branch", "Product", "Customerid", "FullName", "SellerCode", "StatusTo"):
        apps[col] = latest[col]
    apps["stage"] = _first_word(apps["StatusTo"])
    apps = apps.reset_index()

    prod = pd.to_numeric(apps["Product"], errors="coerce")
    apps["product"] = prod.map(lambda p: AF_PRODUCTS.get(int(p), str(int(p))) if pd.notnull(p) else "Unknown")
    brn = pd.to_numeric(apps["Branch"], errors="coerce")
    names = branch_names or {}
    apps["branch"] = [names.get(int(b), str(int(b))) if pd.notnull(b) else str(raw or "Unknown")
                      for b, raw in zip(brn, apps["Branch"])]
    seller = apps["SellerCode"].fillna("").astype(str).str.strip().str.replace(" ", "").str.upper()
    apps["seller"] = seller
    apps["rm_name"] = seller.map(rm_names or {}).fillna("")
    apps["days_at_stage"] = (today - apps["last_action"]).dt.days
    apps["age_days"] = (today - apps["created"]).dt.days
    apps["amount"] = apps["approved"].where(apps["approved"] > 0, apps["requested"]).fillna(0.0)
    return apps


def split_open(apps):
    """(open pipeline, superseded): one open application per customer
    (customer id, else full name), the newest created, ties to the larger
    application number."""
    op = apps[~apps["closed"]].copy()
    op["_num"] = pd.to_numeric(op["ApplicationId"].str.extract(r"(\d+)$")[0], errors="coerce")
    cust = op["Customerid"].fillna("").astype(str).str.strip()
    cust = cust.where(~cust.isin(["", "nan", "None"]), "")
    op["_key"] = ["ID:" + c if c else "NAME:" + str(n or "").strip().upper()
                  for c, n in zip(cust, op["FullName"])]
    op = op.sort_values(["_key", "created", "_num"], ascending=[True, False, False])
    keep = op.groupby("_key").head(1)
    superseded = op.drop(keep.index)
    return keep.drop(columns=["_num", "_key"]), superseded.drop(columns=["_num", "_key"])


def by(open_apps, key):
    rows = []
    for name, grp in open_apps.groupby(key):
        rows.append({"name": name, "applications": int(len(grp)),
                     "requested": float(grp["requested"].fillna(0).sum()),
                     "approved": float(grp["approved"].fillna(0).sum()),
                     "value": float(grp["amount"].sum()),
                     "avg_days_at_stage": float(grp["days_at_stage"].mean()) if grp["days_at_stage"].notna().any()
                     else None,
                     "over_30_days": int((grp["days_at_stage"] > 30).sum())})
    return sorted(rows, key=lambda r: -r["value"])


def disbursed_by_month(apps, today=None):
    year = pd.Timestamp(today or dt.date.today()).year
    d = apps[apps["disbursed"] & (apps["last_action"].dt.year == year)].copy()
    rows = []
    for m, grp in d.groupby(d["last_action"].dt.month):
        rows.append({"month": f"{year}-{int(m):02d}", "applications": int(len(grp)),
                     "approved": float(grp["approved"].fillna(0).sum()),
                     "disbursed": float(grp["disbursed_amount"].fillna(0).sum())})
    return d, rows


APP_COLUMNS = ["ApplicationId", "branch", "seller", "rm_name", "Customerid", "FullName", "product",
               "requested", "approved", "disbursed_amount", "stage", "StatusTo", "created", "last_action",
               "days_at_stage", "age_days"]


def summary(apps, today=None):
    from .desk import records

    open_apps, superseded = split_open(apps)
    disb, disb_months = disbursed_by_month(apps, today)
    newest = apps["last_action"].max()
    return {
        "ok": True, "error": "",
        "newest_action": None if pd.isna(newest) else newest.isoformat(),
        "open_count": int(len(open_apps)), "open_value": float(open_apps["amount"].sum()),
        "superseded_count": int(len(superseded)),
        "by_stage": by(open_apps, "stage"), "by_branch": by(open_apps, "branch"),
        "by_product": by(open_apps, "product"),
        "ageing": [{"band": name, "applications": int(n)} for name, n in (
            ("0-7 days", ((open_apps["days_at_stage"] >= 0) & (open_apps["days_at_stage"] <= 7)).sum()),
            ("8-14 days", ((open_apps["days_at_stage"] > 7) & (open_apps["days_at_stage"] <= 14)).sum()),
            ("15-30 days", ((open_apps["days_at_stage"] > 14) & (open_apps["days_at_stage"] <= 30)).sum()),
            ("31-60 days", ((open_apps["days_at_stage"] > 30) & (open_apps["days_at_stage"] <= 60)).sum()),
            ("Over 60 days", (open_apps["days_at_stage"] > 60).sum()))],
        "disbursed_months": disb_months, "disbursed_count": int(len(disb)),
        "disbursed_value": float(disb["disbursed_amount"].fillna(0).sum()),
        "open": records(open_apps.sort_values("amount", ascending=False), APP_COLUMNS),
        "superseded": records(superseded.sort_values("created", ascending=False), APP_COLUMNS),
        "disbursed": records(disb.sort_values("last_action", ascending=False), APP_COLUMNS),
    }
