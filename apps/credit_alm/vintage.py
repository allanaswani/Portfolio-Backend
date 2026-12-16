"""Restructured loans: does restructuring cure non-performance or only delay
default? (Charles Mbitu, Dec 2026.)

Carried over from the etls report restructured_vintage_report.py (baa3b2e9 /
66f6e3b7 / de92852b), with what that report left out:

* a BASELINE: performing book loans of the same months that were not
  restructured, followed the same way, so each restructure vintage is read
  against ordinary loans of the same calendar months (book_baseline);
* default and cure by restructure type (capitalisation, extension,
  moratorium), read off the listing's "what changed" column;
* the listing uploaded on the page instead of copied to the host.

Input: Credit's restructured-loans listing (.ods - the sheet named Sheet1 -
.xlsx or .csv). Every row with a numeric ACCT NO. and a readable Period is a
restructure event; an account restructured twice is two events. The sheet
stacks monthly blocks with their own header rows; those, pivot leftovers and
rows with no Period are skipped and listed on "Not used".

History: delta.gold_db.eom_loans, the last balance date of every calendar
month. Account numbers matched with leading zeros ignored. Per event and
month after restructure (MOB, month 0 = the restructure month's month-end):
    Normal (grade 1), Watch (2), NPL (3-5), Written off (loan_status 4),
    Unclassified (grade 0 / none), Off book (no row: repaid, closed, moved).
Grade = final_sub_class, the bank's own classification (1 NORMAL ... 5 LOSS).
A listed account that leaves the book for good is followed onto the same
customer's loan account that starts within one month-end of it
(restructures booked as a new account).

Going in = the state at the month-end before the restructure month (Credit's
listed classification agrees with that month-end more than any other).
Default = the first month-end after the restructure month that is NPL or
Written off. Cure (for accounts NPL going in) = Normal or Watch at that
month-end. Months not yet reached are blank (censored), never zero.

Baseline: for each restructure month, the book's term loans (not mobile
loans, not overdrafts, not in the listing) Normal/Watch at the month-end
before it, followed to the first month-end after it graded NPL or written
off - on the account itself or the same customer's account that replaces it
within one month-end. Each restructure vintage is compared with the
baseline of its own months, weighted by how many restructures each month had.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass

import pandas as pd

from .sheets import sheet

MAX_MOB = 36
#: eom_loans carries the bank's 1-5 grade from this month-end (before it
#: final_sub_class holds only 0 and 1 - checked 16 Dec 2026). A restructure
#: needs a graded month-end before it, so the first usable restructure month
#: is October 2021.
GRADED_FROM = dt.date(2021, 9, 30)
FIRST_USABLE_MONTH = dt.date(2021, 10, 31)
OUTCOME_MOBS = [3, 6, 12, 18, 24, 36]
COMPARE_MOBS = [3, 6, 12, 18, 24, 36]
STATES = ["Normal", "Watch", "NPL", "Written off", "Unclassified", "Off book"]
GRADE_WORDS = {"NORMAL": 1, "WATCH": 2, "SUBSTD": 3, "SUBSTANDARD": 3, "DOUBTFUL": 4, "LOSS": 5}

# ---------- the listing ----------
_T = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
_X = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
_O = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}"


def _ods_rows(src, sheet_name="Sheet1"):
    def text(c):
        v = c.get(_O + "value") or c.get(_O + "date-value")
        if v is not None:
            return v
        return " ".join("".join(p.itertext()) for p in c.iter(_X + "p"))

    rows = []
    with zipfile.ZipFile(src) as z:
        fh = z.open("content.xml")
        inside = False
        for ev, el in ET.iterparse(fh, events=("start", "end")):
            if ev == "start" and el.tag == _T + "table":
                inside = el.get(_T + "name") == sheet_name
            elif ev == "end" and el.tag == _T + "table-row" and inside:
                vals = []
                for c in el:
                    if c.tag in (_T + "table-cell", _T + "covered-table-cell"):
                        vals.extend([text(c)] * min(int(c.get(_T + "number-columns-repeated", "1")), 40))
                if any(v not in ("", None) for v in vals):
                    rows.append(vals + [""] * (30 - len(vals)))
                el.clear()
            elif ev == "end" and el.tag == _T + "table":
                if inside:
                    break
                el.clear()
        fh.close()
    return rows


def _csv_rows(text):
    return [r + [""] * (30 - len(r)) for r in csv.reader(io.StringIO(text))]


def _xlsx_rows(src):
    book = pd.read_excel(src, sheet_name=None, header=None, dtype=object)
    frame = book.get("Sheet1", next(iter(book.values())))
    rows = []
    for rec in frame.itertuples(index=False, name=None):
        vals = ["" if (v is None or (not isinstance(v, str) and pd.isnull(v))) else
                (v.strftime("%Y-%m-%d") if hasattr(v, "strftime") else
                 (str(int(v)) if isinstance(v, float) and v.is_integer() else str(v))) for v in rec]
        if any(vals):
            rows.append(vals + [""] * (30 - len(vals)))
    return rows


def parse_period(text):
    """'2026-08-31T00:00:00', 'Jul 2023', '3 Mar 2022', '1 Jan 2022' -> month-end date."""
    s = str(text or "").strip()
    if not s:
        return None
    d = None
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%b %Y", "%d %b %Y", "%B %Y", "%d %B %Y",
                "%d/%m/%Y"):
        try:
            d = dt.datetime.strptime(s, fmt).date()
            break
        except ValueError:
            d = None
    if d is None:
        return None
    nxt = dt.date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    return nxt - dt.timedelta(days=1)


def grade_from_text(text):
    s = re.sub(r"^[0-9]+\.", "", str(text or "").strip().upper())
    return GRADE_WORDS.get(s)


def restructure_type(text):
    """The listing's 'what changed' (typed freely: 'EXTENSION & CAPITALIZATION',
    'CAPITALIZTION OF ARREARS', 'ARREARS CAPITALISATION' ...) -> one of
    Capitalisation / Extension / Moratorium, joined with ' & ', 'Other' when
    none of the three is named, 'Not stated' when blank."""
    s = str(text or "").strip().upper()
    if not s:
        return "Not stated"
    parts = []
    if "CAPITAL" in s:
        parts.append("Capitalisation")
    if "EXTEN" in s:
        parts.append("Extension")
    if "MORATOR" in s:
        parts.append("Moratorium")
    return " & ".join(parts) if parts else "Other"


def _events_from_rows(rows):
    """Columns by position, as in every header block of Credit's sheet:
    0 ACCT NO., 1 Period, 2 ACCOUNT NAME, 3 months extended, 4 Amount,
    7 Product, 10 Classification, 22 reason, 23 what changed."""
    events, skipped = [], []
    for i, r in enumerate(rows, start=1):
        acct = str(r[0] or "").strip()
        if not re.match(r"^\d+(\.0+)?$", acct):
            if acct and not acct.upper().startswith("ACCT"):
                skipped.append({"Row": i, "ACCT NO.": acct, "Period": r[1], "Reason": "account is not a number"})
            continue
        period = parse_period(r[1])
        if period is None:
            skipped.append({"Row": i, "ACCT NO.": acct, "Period": r[1], "Reason": "no readable Period"})
            continue
        events.append({
            "row": i, "account": str(int(float(acct))), "restructure_month": period,
            "account_name": str(r[2] or "").strip(), "months_extended": pd.to_numeric(r[3], errors="coerce"),
            "amount_listed": pd.to_numeric(r[4], errors="coerce"), "product_listed": str(r[7] or "").strip(),
            "grade_listed": grade_from_text(r[10]), "classification_listed": str(r[10] or "").strip(),
            "reason": str(r[22] or "").strip(), "what_changed": str(r[23] or "").strip(),
        })
    ev = pd.DataFrame(events)
    if ev.empty:
        raise ValueError("No restructure events found: no row has a numeric ACCT NO. in the first column and a "
                         "readable Period in the second.")
    dup = ev.duplicated(["account", "restructure_month"], keep="first")
    for _, r in ev[dup].iterrows():
        skipped.append({"Row": int(r["row"]), "ACCT NO.": r["account"], "Period": r["restructure_month"].isoformat(),
                        "Reason": "same account and month listed again"})
    ev = ev[~dup].sort_values(["account", "restructure_month"]).reset_index(drop=True)
    ev["event_no"] = ev.groupby("account").cumcount() + 1
    ev["times_listed"] = ev.groupby("account")["account"].transform("count")
    ev["restructure_type"] = ev["what_changed"].map(restructure_type)
    return ev, pd.DataFrame(skipped, columns=["Row", "ACCT NO.", "Period", "Reason"])


def read_listing_bytes(file_name, data):
    """An uploaded listing -> (events, not used)."""
    low = file_name.lower()
    if low.endswith(".csv"):
        rows = _csv_rows(data.decode("utf-8-sig", errors="replace"))
    elif low.endswith((".xlsx", ".xlsm")):
        rows = _xlsx_rows(io.BytesIO(data))
    elif low.endswith(".ods"):
        rows = _ods_rows(io.BytesIO(data))
    else:
        raise ValueError("The listing must be .ods, .xlsx or .csv.")
    return _events_from_rows(rows)


def read_listing_file(path):
    with open(path, "rb") as fh:
        return read_listing_bytes(path, fh.read())


@dataclass
class ListingData:
    events: pd.DataFrame
    skipped: pd.DataFrame
    file_name: str = ""
    uploaded_at: str = ""
    #: "listing" (Credit's sheet) or "profits" (postings in the core banking system)
    source: str = "listing"
    codes: tuple = ()


# ---------- restructures from Profits ----------
#: Profits justification codes on loan transactions (gold_db.justific). The
#: first four are named as restructure postings in Profits itself; 44122 is
#: arrears capitalisation, which Credit's listing records as a restructure type
#: ("CAPITALIZATION OF ARREARS"). Credit/ALM choose the set on the page.
PROFITS_CODES = {
    99100: "Loan restructure - arrears credit",
    99101: "Loan restructure - principal debit",
    99907: "Loan drawdown - restructure",
    99910: "Expired loan closed - restructure",
    44122: "Arrears capitalisation",
}
DEFAULT_PROFITS_CODES = (99100, 99101, 99907, 99910, 44122)

# One event per loan account per calendar month with a chosen posting that was
# not reversed - Credit's own convention: its listing holds one row per account
# per month and lists the same account again a month later as a new event.
PROFITS_EVENTS_SQL = """
WITH p AS (
    SELECT cast(acc_unit AS integer) AS u, cast(acc_type AS integer) AS t, cast(acc_sn AS bigint) AS s,
           last_day_of_month(trx_date) AS restructure_month,
           array_join(array_sort(array_agg(DISTINCT cast(cast(justification_code AS integer) AS varchar))), ',')
               AS codes,
           COUNT(*) AS postings,
           SUM(trx_amn) AS amount
    FROM delta.gold_db.loan_account_extra
    WHERE partition_year >= {y0}
      AND justification_code IN ({codes})
      AND reversed_flg = '0'
      AND trx_date >= DATE '{since}'
    GROUP BY 1, 2, 3, 4
),
k AS (
    SELECT cast(fk_unitcode AS integer) AS u, cast(acc_type AS integer) AS t, cast(acc_sn AS bigint) AS s,
           max_by(regexp_replace(TRIM(account_number), '^0+', ''), eom_date) AS account,
           max_by(TRIM(product_desc), eom_date) AS product
    FROM delta.gold_db.eom_loans
    WHERE partition_year >= {y0}
    GROUP BY 1, 2, 3
)
SELECT k.account, p.restructure_month, p.codes, p.postings, p.amount, k.product, p.u, p.t, p.s
FROM p LEFT JOIN k ON k.u = p.u AND k.t = p.t AND k.s = p.s
"""


def clean_codes(codes):
    """-> sorted tuple of known Profits codes; ValueError when none."""
    out = sorted({int(c) for c in (codes or ()) if str(c).strip().lstrip("-").isdigit() and int(c) in PROFITS_CODES})
    if not out:
        raise ValueError("Choose at least one of the Profits codes: {}.".format(
            ", ".join(str(c) for c in PROFITS_CODES)))
    return tuple(out)


def profits_type(codes_text):
    """'44122,99100' -> 'Arrears capitalisation & Loan restructure'."""
    have = {int(c) for c in str(codes_text or "").split(",") if c.strip().isdigit()}
    parts = []
    if have & {99100, 99101}:
        parts.append("Loan restructure")
    if have & {99907, 99910}:
        parts.append("Rebooked as a new loan")
    if 44122 in have:
        parts.append("Arrears capitalisation")
    return " & ".join(parts) if parts else "Other"


def profits_events(fetch, codes=DEFAULT_PROFITS_CODES):
    """Restructure events read from Profits postings -> ListingData."""
    codes = clean_codes(codes)
    raw = _lower(fetch(PROFITS_EVENTS_SQL.format(
        y0=FIRST_USABLE_MONTH.year, codes=", ".join(str(c) for c in codes),
        since=FIRST_USABLE_MONTH.replace(day=1).isoformat())))
    skipped = []
    events = []
    for i, r in enumerate(raw.to_dict("records"), start=1):
        month = pd.to_datetime(r["restructure_month"]).date()
        if r.get("account") in (None, "") or (not isinstance(r["account"], str) and pd.isnull(r["account"])):
            skipped.append({"Row": i, "ACCT NO.": "{}-{}-{}".format(r["u"], r["t"], r["s"]),
                            "Period": month.isoformat(),
                            "Reason": "Profits key (unit-type-serial) not on the loan book at any month-end"})
            continue
        names = [PROFITS_CODES.get(int(c), c) for c in str(r["codes"]).split(",") if c.strip().isdigit()]
        events.append({
            "row": i, "account": str(r["account"]), "restructure_month": month, "account_name": "",
            "months_extended": float("nan"), "amount_listed": pd.to_numeric(r["amount"], errors="coerce"),
            "product_listed": str(r.get("product") or "").strip(), "grade_listed": float("nan"),
            "classification_listed": "", "reason": "",
            "what_changed": "{} ({})".format(" + ".join(names), r["codes"]),
            "restructure_type": profits_type(r["codes"]), "profits_codes": str(r["codes"]),
            "postings": int(r["postings"] or 0),
        })
    ev = pd.DataFrame(events)
    sk = pd.DataFrame(skipped, columns=["Row", "ACCT NO.", "Period", "Reason"])
    if ev.empty:
        raise ValueError("Profits has no postings with codes {} since {}.".format(
            ", ".join(str(c) for c in codes), FIRST_USABLE_MONTH.strftime("%b %Y")))
    ev = ev.drop_duplicates(["account", "restructure_month"]).sort_values(
        ["account", "restructure_month"]).reset_index(drop=True)
    ev["event_no"] = ev.groupby("account").cumcount() + 1
    ev["times_listed"] = ev.groupby("account")["account"].transform("count")
    return ListingData(events=ev, skipped=sk, file_name="Profits postings, codes " + ", ".join(
        str(c) for c in codes), source="profits", codes=codes)


def months_apart(a, b):
    return abs((a.year - b.year) * 12 + a.month - b.month)


def against_listing(ev, listing_ev, window=1):
    """Profits events vs Credit's listing, by year: how many of each the other
    holds - same account, restructure months at most ``window`` apart."""
    by_acc = {}
    for a, m in zip(listing_ev["account"].astype(str), listing_ev["restructure_month"]):
        by_acc.setdefault(a, []).append(m)
    p_acc = {}
    for a, m in zip(ev["account"].astype(str), ev["restructure_month"]):
        p_acc.setdefault(a, []).append(m)
    in_listing = [any(months_apart(m, x) <= window for x in by_acc.get(a, ()))
                  for a, m in zip(ev["account"].astype(str), ev["restructure_month"])]
    in_profits = [any(months_apart(m, x) <= window for x in p_acc.get(a, ()))
                  for a, m in zip(listing_ev["account"].astype(str), listing_ev["restructure_month"])]
    years = sorted({m.year for m in ev["restructure_month"]} | {m.year for m in listing_ev["restructure_month"]})
    rows = []
    for y in years + ["All"]:
        pe = [f for f, m in zip(in_listing, ev["restructure_month"]) if y == "All" or m.year == y]
        le = [f for f, m in zip(in_profits, listing_ev["restructure_month"]) if y == "All" or m.year == y]
        rows.append({"Year": str(y), "Profits events": len(pe), "Also in Credit's listing": int(sum(pe)),
                     "Not in the listing": len(pe) - int(sum(pe)), "Listing events": len(le),
                     "Also in Profits": int(sum(le)), "Not in Profits": len(le) - int(sum(le)),
                     "Share of listing found in Profits": (sum(le) / len(le)) if le else None})
    return in_listing, pd.DataFrame(rows)


def events_to_json(ev):
    out = []
    for rec in ev.to_dict("records"):
        r = {}
        for k, v in rec.items():
            if isinstance(v, (dt.date, pd.Timestamp)):
                v = v.isoformat()[:10]
            elif v is not None and not isinstance(v, str) and pd.isnull(v):
                v = None
            elif hasattr(v, "item"):
                v = v.item()
            r[k] = v
        out.append(r)
    return out


def skipped_to_json(sk):
    return [{k: (None if v is not None and not isinstance(v, str) and pd.isnull(v) else
                 (v.isoformat() if isinstance(v, dt.date) else (v.item() if hasattr(v, "item") else v)))
             for k, v in rec.items()} for rec in sk.to_dict("records")]


def listing_data(listing):
    """A RestructureListing row (or ListingData) -> ListingData."""
    if isinstance(listing, ListingData):
        return listing
    ev = pd.DataFrame(listing.events)
    ev["restructure_month"] = pd.to_datetime(ev["restructure_month"]).dt.date
    for c in ("months_extended", "amount_listed", "grade_listed"):
        ev[c] = pd.to_numeric(ev[c], errors="coerce")
    if "restructure_type" not in ev.columns:
        ev["restructure_type"] = ev["what_changed"].map(restructure_type)
    sk = pd.DataFrame(listing.skipped, columns=["Row", "ACCT NO.", "Period", "Reason"])
    return ListingData(events=ev, skipped=sk, file_name=listing.file_name,
                       uploaded_at=listing.uploaded_at.isoformat(timespec="seconds"))


def listing_accounts(listing):
    ld = listing_data(listing)
    return sorted(set(ld.events["account"].astype(str)))


# ---------- warehouse ----------
MONTH_ENDS_SQL = """
SELECT MAX(eom_date) AS month_end
FROM delta.gold_db.eom_loans
WHERE partition_year >= {y0}
GROUP BY year(eom_date), month(eom_date)
ORDER BY 1
"""

CUSTOMERS_SQL = """
SELECT regexp_replace(TRIM(account_number), '^0+', '') AS account,
       max_by(try_cast(cust_id AS BIGINT), eom_date) AS cust_id
FROM delta.gold_db.eom_loans
WHERE partition_year >= {y0}
  AND regexp_replace(TRIM(account_number), '^0+', '') IN ({accounts})
GROUP BY 1
"""

# every loan account of the listed customers, so that a restructure booked as a
# new account can be followed onto it
HISTORY_SQL = """
SELECT regexp_replace(TRIM(account_number), '^0+', '') AS account,
       eom_date AS month_end,
       MAX(try_cast(cust_id AS BIGINT)) AS cust_id,
       MAX(try_cast(final_sub_class AS INTEGER)) AS grade,
       MAX(try_cast(loan_status AS INTEGER)) AS loan_status,
       MAX(overdue_days) AS overdue_days,
       SUM(lc_gross_total) AS balance,
       max_by(TRIM(product_desc), lc_gross_total) AS product_desc,
       max_by(TRIM(unit_name), lc_gross_total) AS branch
FROM delta.gold_db.eom_loans
WHERE partition_year >= {y0}
  AND eom_date IN ({dates})
  AND (regexp_replace(TRIM(account_number), '^0+', '') IN ({accounts})
       OR try_cast(cust_id AS BIGINT) IN ({customers}))
GROUP BY 1, 2
"""

# The book's performing term loans at the month-end before each restructure
# month, and the month index of their first NPL / written-off month-end after
# it - on the account or the same customer's account replacing it.
BASELINE_SQL = """
WITH d(i, me) AS (VALUES {dates}),
c(k, before_i) AS (VALUES {cohorts}),
h AS (
    SELECT regexp_replace(TRIM(l.account_number), '^0+', '') AS acc, d.i,
           MAX(try_cast(l.cust_id AS BIGINT)) AS cust,
           MAX(try_cast(l.final_sub_class AS INTEGER)) AS grade,
           MAX(try_cast(l.loan_status AS INTEGER)) AS st,
           MAX(TRIM(l.loan_type)) AS lt,
           max_by(TRIM(l.product_desc), l.lc_gross_total) AS product,
           SUM(l.lc_gross_total) AS bal
    FROM delta.gold_db.eom_loans l
    JOIN d ON l.eom_date = d.me
    WHERE l.partition_year >= {y0}
    GROUP BY 1, 2
),
book AS (
    SELECT * FROM h
    WHERE lt IN ('4', '5') AND COALESCE(product, '') NOT LIKE '%MOBILE%'
      AND acc NOT IN ({accounts})
),
acct AS (SELECT acc, MAX(cust) AS cust, MIN(i) AS first_i, MAX(i) AS last_i FROM book GROUP BY acc),
succ AS (
    SELECT a.acc, s.acc AS member
    FROM acct a JOIN acct s ON s.cust = a.cust AND s.acc <> a.acc
     AND s.first_i BETWEEN a.last_i - 1 AND a.last_i + 1
    WHERE a.last_i < {last_i}
),
chain AS (SELECT acc, acc AS member FROM acct UNION ALL SELECT acc, member FROM succ),
bad AS (SELECT acc, i FROM book WHERE st = 4 OR grade BETWEEN 3 AND 5),
perf AS (
    SELECT c.k, b.acc, b.bal
    FROM c JOIN book b ON b.i = c.before_i
    WHERE b.grade IN (1, 2) AND COALESCE(b.st, 0) <> 4
),
firsts AS (
    SELECT p.k, p.acc, p.bal, MIN(bd.i) AS first_bad
    FROM perf p
    JOIN chain ch ON ch.acc = p.acc
    LEFT JOIN bad bd ON bd.acc = ch.member AND bd.i > p.k
    GROUP BY 1, 2, 3
)
SELECT k, first_bad - k AS default_mob, COUNT(*) AS loans, SUM(bal) AS balance
FROM firsts
GROUP BY 1, 2
"""


def _lower(df):
    df = df.copy()
    df.columns = [str(c).lower() for c in df.columns]
    return df


def load_history(events, fetch):
    y0 = min(events["restructure_month"]).year - 1
    ends = fetch(MONTH_ENDS_SQL.format(y0=y0))
    ends = sorted(pd.to_datetime(ends.iloc[:, 0]).dt.date)
    dates = ", ".join("DATE '{}'".format(d.isoformat()) for d in ends)
    accounts = ", ".join("'{}'".format(a) for a in sorted(events["account"].unique()))
    cust = _lower(fetch(CUSTOMERS_SQL.format(y0=y0, accounts=accounts)))
    ids = sorted({int(c) for c in pd.to_numeric(cust["cust_id"], errors="coerce").dropna()})
    customers = ", ".join(str(c) for c in ids) or "NULL"
    hist = _lower(fetch(HISTORY_SQL.format(y0=y0, dates=dates, accounts=accounts, customers=customers)))
    hist["month_end"] = pd.to_datetime(hist["month_end"]).dt.date
    for c in ("cust_id", "grade", "loan_status", "overdue_days", "balance"):
        hist[c] = pd.to_numeric(hist[c], errors="coerce")
    hist["account"] = hist["account"].astype(str)
    return ends, hist, y0


def load_baseline(events, ends, y0, fetch):
    """-> DataFrame k (month index of the restructure month), default_mob
    (None = no default seen), loans, balance."""
    idx_of = dict(((d.year, d.month), i) for i, d in enumerate(ends))
    ks = sorted({idx_of[(m.year, m.month)] for m in events["restructure_month"]
                 if (m.year, m.month) in idx_of and idx_of[(m.year, m.month)] > 0})
    if not ks:
        return pd.DataFrame(columns=["k", "default_mob", "loans", "balance"])
    dates = ", ".join("({}, DATE '{}')".format(i, d.isoformat()) for i, d in enumerate(ends))
    cohorts = ", ".join("({}, {})".format(k, k - 1) for k in ks)
    accounts = ", ".join("'{}'".format(a) for a in sorted(events["account"].unique())) or "''"
    base = _lower(fetch(BASELINE_SQL.format(dates=dates, cohorts=cohorts, y0=y0, accounts=accounts,
                                            last_i=len(ends) - 1)))
    for c in ("k", "default_mob", "loans", "balance"):
        base[c] = pd.to_numeric(base[c], errors="coerce")
    return base


# ---------- shaping ----------
def state_of(grade, loan_status):
    if pd.notnull(loan_status) and int(loan_status) == 4:
        return "Written off"
    if pd.isnull(grade) or int(grade) == 0:
        return "Unclassified"
    g = int(grade)
    return "Normal" if g == 1 else "Watch" if g == 2 else "NPL"


def _successor(current, idx, on_idx, cust_accounts, used, rows_at):
    """The same customer's loan account that takes over when ``current`` leaves
    the book: first on the book within one month-end of ``current``'s last one,
    and on the book at ``idx``. Closest start wins, then the larger balance."""
    seen = [i for i in on_idx.get(current, ()) if i < idx]
    if not seen:
        return None
    last = max(seen)
    best = None
    for acc in cust_accounts:
        if acc == current or acc in used or idx not in on_idx.get(acc, ()):
            continue
        first = min(on_idx[acc])
        if not (last - 1 <= first <= last + 1):
            continue
        rank = (abs(first - (last + 1)), -float(rows_at(acc, idx)["balance"] or 0))
        if best is None or rank < best[0]:
            best = (rank, acc)
    return best[1] if best else None


def panel(events, ends, hist):
    """One row per event per month-end from 3 months before to MAX_MOB after,
    following the listed account onto its successor when it leaves the book."""
    idx_of = dict((d, i) for i, d in enumerate(ends))
    by_month = dict(((d.year, d.month), i) for i, d in enumerate(ends))
    hist = hist[hist["month_end"].isin(idx_of)].copy()
    hist["i"] = hist["month_end"].map(idx_of)
    h = hist.set_index(["account", "i"])
    on_idx = hist.groupby("account")["i"].apply(set).to_dict()
    cust_of = hist.groupby("account")["cust_id"].max().to_dict()
    accounts_of = {}
    for acc, c in cust_of.items():
        if pd.notnull(c):
            accounts_of.setdefault(int(c), []).append(acc)

    def rows_at(acc, i):
        return h.loc[(acc, i)]

    out = []
    for _, e in events.iterrows():
        rm = e["restructure_month"]
        k = by_month.get((rm.year, rm.month))
        if k is None:
            continue
        current = e["account"]
        used = {current}
        c = cust_of.get(current)
        family = accounts_of.get(int(c), []) if pd.notnull(c) else []
        for mob in range(-3, MAX_MOB + 1):
            j = k + mob
            if j < 0 or j >= len(ends):
                continue
            d = ends[j]
            here = on_idx.get(current, set())
            if j not in here and mob >= 0 and not any(i > j for i in here):
                nxt = _successor(current, j, on_idx, family, used, rows_at)
                if nxt is not None:
                    current = nxt
                    used.add(nxt)
            if j in on_idx.get(current, set()):
                r = rows_at(current, j)
                st = state_of(r["grade"], r["loan_status"])
                out.append((e["account"], e["event_no"], mob, d, current, st, r["grade"], r["loan_status"],
                            r["overdue_days"], r["balance"], r["product_desc"], r["branch"]))
            else:
                out.append((e["account"], e["event_no"], mob, d, None, "Off book", None, None, None, 0.0,
                            None, None))
    return pd.DataFrame(out, columns=["account", "event_no", "mob", "month_end", "account_followed", "state",
                                      "grade", "loan_status", "overdue_days", "balance", "product_desc",
                                      "branch"])


def summarise_events(events, p, ends):
    rows = []
    g = dict(list(p.groupby(["account", "event_no"])))
    by_month = dict(((d.year, d.month), i) for i, d in enumerate(ends))
    for _, e in events.iterrows():
        key = (e["account"], e["event_no"])
        ep = g.get(key)
        rec = e.to_dict()
        rm = e["restructure_month"]
        rec["k"] = by_month.get((rm.year, rm.month))
        rec["matched"] = ep is not None and (ep["state"] != "Off book").any()
        if ep is None:
            rec["months_observed"] = None
            rows.append(rec)
            continue
        ep = ep.set_index("mob")
        m0 = ep.loc[0] if 0 in ep.index else None
        rec["state_at_restructure"] = m0["state"] if m0 is not None else None
        rec["grade_at_restructure"] = m0["grade"] if m0 is not None else None
        rec["balance_at_restructure"] = float(m0["balance"]) if m0 is not None else 0.0
        wh_product = m0["product_desc"] if m0 is not None else None
        rec["product"] = wh_product if (pd.notnull(wh_product) and str(wh_product).strip()) else e["product_listed"]
        rec["branch"] = m0["branch"] if m0 is not None else None
        rec["state_month_before"] = ep.loc[-1]["state"] if -1 in ep.index else None
        others = [a for a in ep["account_followed"].dropna().unique() if a != e["account"]]
        rec["followed_accounts"] = ", ".join(others)
        rec["months_observed"] = int(ep.index.max())
        after = ep[ep.index >= 1]
        bad = after[after["state"].isin(["NPL", "Written off"])]
        rec["default_mob"] = int(bad.index.min()) if len(bad) else None
        for m in OUTCOME_MOBS:
            rec["state_mob_{}".format(m)] = ep.loc[m]["state"] if m in ep.index else None
        rec["state_latest"] = ep.loc[ep.index.max()]["state"]
        rows.append(rec)
    s = pd.DataFrame(rows)
    for c in ["state_at_restructure", "grade_at_restructure", "balance_at_restructure", "product", "branch",
              "state_month_before", "followed_accounts", "default_mob", "state_latest"] + \
            ["state_mob_{}".format(m) for m in OUTCOME_MOBS]:
        if c not in s.columns:
            s[c] = None
    s["balance_at_restructure"] = pd.to_numeric(s["balance_at_restructure"], errors="coerce").fillna(0.0)
    s["vintage"] = s["restructure_month"].map(lambda d: "{}-Q{}".format(d.year, (d.month - 1) // 3 + 1))
    s["vintage_year"] = s["restructure_month"].map(lambda d: d.year)
    listed = s["grade_listed"].map(lambda g: None if pd.isnull(g) else
                                   "Normal" if int(g) == 1 else "Watch" if int(g) == 2 else "NPL")
    wh = s["state_month_before"].where(s["state_month_before"].isin(["Normal", "Watch", "NPL", "Written off"]))
    s["state_going_in"] = wh.where(wh.notnull(), listed)
    s["going_in_source"] = ["warehouse" if pd.notnull(w) else ("listing" if pd.notnull(lst) else "")
                            for w, lst in zip(wh, listed)]
    s["performing_at_restructure"] = s["state_going_in"].isin(["Normal", "Watch"])
    s["npl_at_restructure"] = s["state_going_in"].isin(["NPL", "Written off"])
    return s


def cumulative_default(s, weight=None, max_mob=MAX_MOB, by="vintage"):
    """Vintage curve: of the events performing going in that have been
    observed to month m, the share defaulted by m; blank where none has."""
    base = s[s["performing_at_restructure"]]
    out = []
    for v, grp in base.groupby(by):
        row = {by: v, "Events": int(len(grp)),
               "Balance at restructure": float(grp["balance_at_restructure"].sum())}
        for m in range(1, max_mob + 1):
            seen = grp[grp["months_observed"] >= m]
            if not len(seen):
                row["M{}".format(m)] = None
                continue
            hit = seen["default_mob"].notnull() & (seen["default_mob"] <= m)
            if weight is None:
                row["M{}".format(m)] = float(hit.sum()) / len(seen)
            else:
                tot = float(seen[weight].sum())
                row["M{}".format(m)] = float(seen.loc[hit, weight].sum()) / tot if tot else None
        out.append(row)
    return pd.DataFrame(out)


def outcome_mix(s, mob, subset=None, by="vintage_year", label="Restructured in"):
    base = s if subset is None else s[subset]
    col = "state_mob_{}".format(mob)
    seen = base[base[col].notnull()]
    rows = []
    for v, grp in seen.groupby(by):
        r = {label: v, "Events reached month {}".format(mob): int(len(grp))}
        for st in STATES:
            r[st] = float((grp[col] == st).sum()) / len(grp)
        rows.append(r)
    if len(seen):
        r = {label: "All", "Events reached month {}".format(mob): int(len(seen))}
        for st in STATES:
            r[st] = float((seen[col] == st).sum()) / len(seen)
        rows.append(r)
    return pd.DataFrame(rows)


def default_rate_by(s, key, label, mob=12):
    base = s[s["performing_at_restructure"] & (s["months_observed"] >= mob)]
    rows = []
    for v, grp in base.groupby(key):
        hit = grp["default_mob"].notnull() & (grp["default_mob"] <= mob)
        rows.append({label: v, "Events reached month {}".format(mob): int(len(grp)),
                     "Defaulted by month {}".format(mob): int(hit.sum()),
                     "Default rate": float(hit.sum()) / len(grp),
                     "Balance at restructure": float(grp["balance_at_restructure"].sum())})
    t = pd.DataFrame(rows)
    return t.sort_values("Events reached month {}".format(mob), ascending=False) if len(t) else t


def cure_by(s, key, label, mob=12):
    base = s[s["npl_at_restructure"]]
    col = "state_mob_{}".format(mob)
    seen = base[base[col].notnull()]
    rows = []
    for v, grp in seen.groupby(key):
        rows.append({label: v, "NPL going in, reached month {}".format(mob): int(len(grp)),
                     "Normal/Watch at month {}".format(mob): int(grp[col].isin(["Normal", "Watch"]).sum()),
                     "Cure rate": float(grp[col].isin(["Normal", "Watch"]).sum()) / len(grp)})
    t = pd.DataFrame(rows)
    return t.sort_values("NPL going in, reached month {}".format(mob), ascending=False) if len(t) else t


# ---------- baseline ----------
def baseline_rates(base, last_i):
    """-> {k: {m: share of book loans performing going in defaulted by m}}
    for every m the month k has reached."""
    out = {}
    for k, g in base.groupby("k"):
        k = int(k)
        total = float(g["loans"].sum())
        if not total:
            continue
        dm = g.dropna(subset=["default_mob"])
        rates = {}
        for m in range(1, min(MAX_MOB, last_i - k) + 1):
            rates[m] = float(dm.loc[dm["default_mob"] <= m, "loans"].sum()) / total
        out[k] = {"loans": int(total), "rates": rates}
    return out


def compare_with_book(s, rates, by="vintage_year", label="Restructured in", mobs=COMPARE_MOBS):
    """Each vintage's default rate against the book's, month for month: the
    book's rate at m is the average of the restructure months' own book
    rates, weighted by that month's restructures observed to m."""
    perf = s[s["performing_at_restructure"] & s["k"].notnull()]
    groups = list(perf.groupby(by)) + [("All", perf)]
    rows = []
    for v, grp in groups:
        row = {label: v, "Events": int(len(grp))}
        for m in mobs:
            seen = grp[grp["months_observed"] >= m]
            if not len(seen):
                row["Restructured M{}".format(m)] = None
                row["Book M{}".format(m)] = None
                row["Ratio M{}".format(m)] = None
                continue
            hit = seen["default_mob"].notnull() & (seen["default_mob"] <= m)
            r_restr = float(hit.sum()) / len(seen)
            w = seen.groupby("k").size()
            num = den = 0.0
            for k, n in w.items():
                rk = rates.get(int(k), {}).get("rates", {}).get(m)
                if rk is not None:
                    num += n * rk
                    den += n
            r_book = num / den if den else None
            row["Restructured M{}".format(m)] = r_restr
            row["Book M{}".format(m)] = r_book
            row["Ratio M{}".format(m)] = (r_restr / r_book) if r_book else None
        rows.append(row)
    return pd.DataFrame(rows)


def book_curve(s, rates, max_mob=MAX_MOB):
    """Pooled monthly curves for the chart: all restructures performing going
    in vs the book of the same months."""
    perf = s[s["performing_at_restructure"] & s["k"].notnull()]
    out = []
    for m in range(1, max_mob + 1):
        seen = perf[perf["months_observed"] >= m]
        if not len(seen):
            break
        hit = seen["default_mob"].notnull() & (seen["default_mob"] <= m)
        num = den = 0.0
        for k, n in seen.groupby("k").size().items():
            rk = rates.get(int(k), {}).get("rates", {}).get(m)
            if rk is not None:
                num += n * rk
                den += n
        out.append({"mob": m, "restructured": float(hit.sum()) / len(seen), "book": num / den if den else None,
                    "events": int(len(seen))})
    return out


def headline(s, skipped, ends, cmp_all, listing):
    perf = s[s["performing_at_restructure"]]
    npl = s[s["npl_at_restructure"]]

    def rate(frame, mob):
        seen = frame[frame["months_observed"] >= mob]
        if not len(seen):
            return None, 0
        hit = seen["default_mob"].notnull() & (seen["default_mob"] <= mob)
        return float(hit.sum()) / len(seen), int(len(seen))

    def cured(frame, mob):
        col = "state_mob_{}".format(mob)
        seen = frame[frame[col].notnull()]
        if not len(seen):
            return None, 0
        return float(seen[col].isin(["Normal", "Watch"]).sum()) / len(seen), int(len(seen))

    if listing.source == "profits":
        rows = [
            ("Restructures from", "Profits postings (gold_db.loan_account_extra), not reversed: " + "; ".join(
                "{} {}".format(c, PROFITS_CODES.get(c, "")) for c in listing.codes)),
            ("Restructure events (loan account x month with a posting)", len(s) + len(skipped)),
            ("Events used (account on the loan book)", len(s)),
        ]
    else:
        rows = [
            ("Listing", "{} (uploaded {})".format(listing.file_name, listing.uploaded_at or "-")),
            ("Restructure events in the listing",
             len(s) + len(skipped[skipped["Reason"] != "account is not a number"])),
            ("Events used (numeric account, readable period, not a repeat line)", len(s)),
        ]
    rows += [
        ("Events found in the warehouse", int(s["matched"].sum())),
        ("Accounts", int(s["account"].nunique())),
        ("Accounts restructured more than once", int((s.groupby("account").size() > 1).sum())),
        ("Latest month-end in the warehouse", ends[-1].strftime("%d %b %Y")),
        ("Events followed onto another account of the same customer",
         int((s["followed_accounts"].fillna("") != "").sum())),
        ("Events Normal/Watch going in (month before restructure)", int(len(perf))),
        ("Events NPL/written off going in", int(len(npl))),
        ("Events with no grade going in", int((~s["performing_at_restructure"] & ~s["npl_at_restructure"]).sum())),
    ]
    for m in (6, 12, 24):
        r, n = rate(perf, m)
        rows.append(("Normal/Watch going in: defaulted within {} months".format(m),
                     "n/a" if r is None else "{:.1%} of {}".format(r, n)))
        if len(cmp_all) and cmp_all.get("Book M{}".format(m)) is not None:
            rows.append(("Book loans of the same months: defaulted within {} months".format(m),
                         "{:.1%}".format(cmp_all["Book M{}".format(m)])))
    for m in (6, 12, 24):
        r, n = cured(npl, m)
        rows.append(("NPL going in: Normal/Watch at month {}".format(m),
                     "n/a" if r is None else "{:.1%} of {}".format(r, n)))
    word = {1: "Normal", 2: "Watch", 3: "NPL", 4: "NPL", 5: "NPL"}
    for col, lbl in (("state_month_before", "the month-end before"),
                     ("state_at_restructure", "the restructure month-end")):
        both = s[s["grade_listed"].notnull() & s[col].isin(["Normal", "Watch", "NPL"])]
        if len(both):
            same = (both["grade_listed"].astype(int).map(word) == both[col]).sum()
            rows.append(("Check: listed classification = warehouse state at {}".format(lbl),
                         "{} of {} ({:.1%})".format(int(same), len(both), float(same) / len(both))))
    return [[a, b] for a, b in rows]


def kpis(s, cmp_all):
    from .sheets import kpi

    perf = s[s["performing_at_restructure"]]
    npl = s[s["npl_at_restructure"]]

    def rate(frame, mob):
        seen = frame[frame["months_observed"] >= mob]
        if not len(seen):
            return None, 0
        return float((seen["default_mob"].notnull() & (seen["default_mob"] <= mob)).sum()) / len(seen), len(seen)

    out = [kpi("Restructures followed", int(len(s)), "int", "{:,} accounts, {:,} restructured more than once".format(
        int(s["account"].nunique()), int((s.groupby("account").size() > 1).sum())))]
    for m in (12, 24):
        r, n = rate(perf, m)
        book = cmp_all.get("Book M{}".format(m)) if cmp_all else None
        out.append(kpi("Defaulted within {} months".format(m), r, "pct",
                       "of {:,} Normal/Watch going in".format(n), compare=book, compare_label="book",
                       tone="bad" if r is not None and book is not None and r > book else None))
    seen = npl[npl["state_mob_12"].notnull()]
    out.append(kpi("NPL going in, cured by month 12",
                   float(seen["state_mob_12"].isin(["Normal", "Watch"]).sum()) / len(seen) if len(seen) else None,
                   "pct", "Normal or Watch 12 months later, of {:,}".format(len(seen))))
    return out


def observations(s, cmp_year, cmp_all, by_type, cure_type, cure12, source="listing", check=None):
    out = []
    if source == "profits" and check is not None and len(check):
        a = check[check["Year"] == "All"].iloc[0]
        out.append("Restructures are read from Profits postings: {:,} events. {:,} of Credit's {:,} listed "
                   "restructures have a posting on the same account within a month ({}); {:,} Profits events are "
                   "not in the listing.".format(
                       int(a["Profits events"]), int(a["Also in Profits"]), int(a["Listing events"]),
                       "n/a" if a["Share of listing found in Profits"] is None
                       else "{:.1%}".format(a["Share of listing found in Profits"]), int(a["Not in the listing"])))
    perf = s[s["performing_at_restructure"]]
    out.append("{} restructure events: {} were Normal/Watch going in and {} were NPL or written off going in."
               .format(len(s), len(perf), int(s["npl_at_restructure"].sum())))
    for m in (12, 24):
        r = cmp_all.get("Restructured M{}".format(m)) if len(cmp_all) else None
        b = cmp_all.get("Book M{}".format(m)) if len(cmp_all) else None
        if r is not None and b:
            out.append("Of restructured loans performing going in, {:.1%} defaulted within {} months, against "
                       "{:.1%} of performing book loans of the same months - {:.1f} times the book's rate."
                       .format(r, m, b, r / b))
    if len(cmp_year):
        yr = cmp_year[cmp_year["Restructured in"] != "All"]
        for _, row in yr.iterrows():
            r, b = row.get("Restructured M12"), row.get("Book M12")
            if r is not None and b is not None and not pd.isnull(r) and not pd.isnull(b):
                out.append("{} restructures: {:.1%} defaulted within 12 months (book {:.1%}).".format(
                    row["Restructured in"], r, b))
    if len(cure12):
        out.append("Of restructures NPL going in that have reached month 12, {:.1%} were Normal or Watch at "
                   "month 12 ({} of {}).".format(cure12[0], cure12[1], cure12[2]))
    if len(by_type):
        d = by_type[by_type["Events reached month 12"] >= 20]
        if len(d) >= 2:
            hi = d.loc[d["Default rate"].idxmax()]
            lo = d.loc[d["Default rate"].idxmin()]
            out.append("By restructure type (at least 20 events reaching month 12): highest 12-month default "
                       "{} ({:.1%}), lowest {} ({:.1%}).".format(hi["Restructure type"], hi["Default rate"],
                                                                 lo["Restructure type"], lo["Default rate"]))
    rep = s[s["event_no"] > 1]
    if len(rep):
        out.append("{} events are a second or later restructure of the same account {}.".format(
            len(rep), "in Profits" if source == "profits" else "in the listing"))
    return out


DEFINITIONS = [
    ("Source of history", "delta.gold_db.eom_loans, the last balance date of each calendar month."),
    ("Matching", "ACCT NO. against account_number with leading zeros ignored."),
    ("Grade", "final_sub_class, the bank's classification: 1 Normal, 2 Watch, 3 Substandard, 4 Doubtful, 5 Loss. "
              "In the warehouse from the 30 Sep 2021 month-end; restructures before October 2021 are listed under "
              "Not used."),
    ("States", "Normal (1), Watch (2), NPL (3-5), Written off (loan_status 4), Unclassified (grade 0 or none), "
               "Off book (no row at that month-end and no successor account: repaid or closed)."),
    ("Successor account", "When the listed account leaves the book for good and the same customer (cust_id) has a "
                          "loan account first on the book within one month-end of it, the history continues on that "
                          "account (restructure booked as a new account, refinancing)."),
    ("MOB", "Months after restructure; month 0 = the month-end of the restructure month in the listing."),
    ("Going in", "The state at the month-end before the restructure month; the listing's Classification where the "
                 "warehouse has no row."),
    ("Default", "First month-end after the restructure month that is NPL or Written off."),
    ("Vintage curve", "Of the events Normal/Watch going in observed to month m, the share defaulted by month m. "
                      "Repaid/closed accounts stay in the count as not defaulted. Blank = not reached yet."),
    ("Cure", "An event NPL/written off going in that is Normal or Watch at the month shown."),
    ("Book baseline", "For each restructure month: the book's term loans (loan types 4 and 5, not mobile loans, "
                      "not overdrafts, not in the listing) Normal/Watch at the month-end before it, followed to the "
                      "first NPL/written-off month-end after it, on the account or the same customer's account first "
                      "on the book within one month-end of its exit. A vintage's book rate at month m = the average "
                      "of its months' book rates, weighted by each month's restructures observed to m."),
    ("Ratio", "Restructured default rate / book default rate at the same month: 2.0 = twice the book's rate."),
    ("Restructure type", "The listing's 'what changed', read for CAPITAL (capitalisation), EXTEN (extension) and "
                         "MORATOR (moratorium); 'Other' when it names none, 'Not stated' when blank."),
    ("Limits", "Loans restructured before the listing starts are not marked and sit in the book baseline; a "
               "restructure booked as a new account that the listing does not name counts as a book loan."),
]

PROFITS_DEFINITIONS = [
    ("Restructure (Profits)", "A loan account and calendar month with at least one posting, not reversed, under the "
                              "chosen justification codes in gold_db.loan_account_extra (the loan transaction history "
                              "from Profits). One event per account per month, as in Credit's listing."),
    ("Codes", "; ".join("{} {}".format(c, n) for c, n in PROFITS_CODES.items())),
    ("Account", "The Profits key (unit, type, serial) matched to eom_loans fk_unitcode / acc_type / acc_sn; the "
                "account number of its latest month-end row."),
    ("Restructure type", "From the codes posted that month: 99100/99101 Loan restructure, 99907/99910 Rebooked as a "
                         "new loan, 44122 Arrears capitalisation."),
    ("Against Credit's listing", "A listed restructure counts as found in Profits when the same account has an event "
                                 "at most one month from the listed month."),
]

EVENT_COLUMNS = [
    ("account", "Account"), ("account_name", "Account Name"), ("restructure_month", "Restructure Month"),
    ("profits_codes", "Profits codes"), ("in_listing", "In Credit's listing"),
    ("event_no", "Restructure No."), ("times_listed", "Times Listed"), ("product", "Product"),
    ("branch", "Branch"), ("restructure_type", "Restructure Type"), ("classification_listed", "Classification (listing)"),
    ("state_month_before", "State month before"), ("state_going_in", "State going in"),
    ("going_in_source", "Going in from"), ("state_at_restructure", "State at restructure"),
    ("followed_accounts", "Followed accounts"),
    ("balance_at_restructure", "Balance at restructure"), ("amount_listed", "Amount (listing)"),
    ("months_extended", "Months extended"), ("reason", "Reason"), ("what_changed", "What changed"),
] + [("state_mob_{}".format(m), "State month {}".format(m)) for m in OUTCOME_MOBS] + [
    ("default_mob", "Default month"), ("months_observed", "Months observed"), ("state_latest", "State latest"),
    ("matched", "Found in warehouse"),
]


def build(listing, ends, hist, base, credit_listing=None):
    """``listing`` holds the events followed (Credit's sheet or Profits);
    ``credit_listing`` (Profits runs only) is Credit's sheet to check them against."""
    from django.utils import timezone

    events, skipped = listing.events, listing.skipped
    check = None
    if listing.source == "profits" and credit_listing is not None and len(credit_listing.events):
        flags, check = against_listing(events, credit_listing.events)
        events = events.assign(in_listing=["Yes" if f else "No" for f in flags])
    p = panel(events, ends, hist)
    s = summarise_events(events, p, ends)
    rates = baseline_rates(base, len(ends) - 1)
    cmp_year = compare_with_book(s, rates)
    cmp_all = cmp_year[cmp_year["Restructured in"] == "All"].iloc[0].to_dict() if len(cmp_year) else {}
    cmp_type = compare_with_book(s, rates, by="restructure_type", label="Restructure type")
    curve_n = cumulative_default(s)
    curve_b = cumulative_default(s, weight="balance_at_restructure")
    curve_y = cumulative_default(s, by="vintage_year")
    by_type = default_rate_by(s, "restructure_type", "Restructure type")
    cure_type = cure_by(s, "restructure_type", "Restructure type")
    npl = s[s["npl_at_restructure"] & s["state_mob_12"].notnull()]
    cure12 = ((float(npl["state_mob_12"].isin(["Normal", "Watch"]).sum()) / len(npl),
               int(npl["state_mob_12"].isin(["Normal", "Watch"]).sum()), int(len(npl))) if len(npl) else ())
    hist_out = p.merge(events[["account", "event_no", "restructure_month"]], on=["account", "event_no"])
    hist_out = hist_out[["account", "event_no", "restructure_month", "mob", "month_end", "account_followed",
                         "state", "grade", "loan_status", "overdue_days", "balance", "product_desc", "branch"]]
    book_rows = []
    for k in sorted(rates):
        row = {"Restructure month": ends[k], "Book loans performing the month-end before": rates[k]["loans"]}
        for m in range(1, MAX_MOB + 1):
            row["M{}".format(m)] = rates[k]["rates"].get(m)
        book_rows.append(row)
    state_pct = {st: "pct" for st in STATES}
    cure = []
    for m in (6, 12, 24):
        t = outcome_mix(s, m, s["npl_at_restructure"])
        if len(t):
            t = t.rename(columns={"Events reached month {}".format(m): "Events reached"})
            t.insert(0, "Month after restructure", m)
            cure.append(t)
    ev_cols = [c for c, _ in EVENT_COLUMNS if c in s.columns]
    sheets = [
        sheet("vs_book", "Restructured vs Book", "Default rate after restructure against performing book loans of "
              "the same months (events Normal/Watch going in)", cmp_year,
              kinds=dict({c: ("dec" if c.startswith("Ratio") else "pct") for c in cmp_year.columns
                          if c.startswith(("Restructured M", "Book M", "Ratio M"))}, **{"Restructured in": "text"})),
        sheet("vs_book_type", "Restructured vs Book by Type", "By restructure type", cmp_type,
              kinds={c: ("dec" if c.startswith("Ratio") else "pct") for c in cmp_type.columns
                     if c.startswith(("Restructured M", "Book M", "Ratio M"))}),
        sheet("vintage_year", "Vintage by Year", "Cumulative default rate by months after restructure "
              "(events Normal/Watch going in)", curve_y.rename(columns={"vintage_year": "Restructured in"}),
              kinds={"Restructured in": "text"}),
        sheet("vintage_quarter", "Vintage by Quarter", "Cumulative default rate, count of events",
              curve_n.rename(columns={"vintage": "Vintage"})),
        sheet("vintage_balance", "Vintage by Balance", "Cumulative default rate, weighted by balance at restructure",
              curve_b.rename(columns={"vintage": "Vintage"})),
        sheet("book_baseline", "Book Baseline", "Book loans performing the month-end before each restructure month: "
              "cumulative default rate", pd.DataFrame(book_rows)),
    ]
    for m in (6, 12, 24):
        sheets.append(sheet("outcome_{}".format(m), "Outcome Month {}".format(m),
                            "Where every restructured account was {} months later".format(m),
                            outcome_mix(s, m), kinds=dict(state_pct, **{"Restructured in": "text"})))
    sheets += [
        sheet("cure", "Cure of NPL", "Accounts NPL or written off going in: state 6, 12 and 24 months later",
              pd.concat(cure, ignore_index=True) if cure else pd.DataFrame(),
              kinds=dict(state_pct, **{"Restructured in": "text"})),
        sheet("cure_type", "Cure by Type", "NPL going in: Normal/Watch at month 12, by restructure type", cure_type),
        sheet("default_type", "Default by Type", "12-month default rate by restructure type (Normal/Watch going in)",
              by_type),
        sheet("default_product", "Default by Product", "12-month default rate by product (Normal/Watch going in)",
              default_rate_by(s, "product", "Product")),
        sheet("default_repeat", "Default by Repeat", "12-month default rate: an account's first restructure in the "
              "listing vs its later ones", default_rate_by(
                  s.assign(repeat=s["event_no"].map(lambda n: "First in the listing" if n == 1 else "Listed again")),
                  "repeat", "Restructure")),
        sheet("events", "Events", "Every restructure event and what happened after",
              s[ev_cols].rename(columns=dict(EVENT_COLUMNS)),
              kinds={"Account": "text", "Restructure No.": "int", "Times Listed": "int", "Default month": "int",
                     "Months observed": "int", "Found in warehouse": "text", "Months extended": "int"}),
        sheet("history", "Monthly History", "Month-end history from 3 months before to 36 after each restructure",
              hist_out.rename(columns={
                  "account": "Account", "event_no": "Restructure No.", "restructure_month": "Restructure Month",
                  "mob": "Month after restructure", "month_end": "Month End", "account_followed": "Account Followed",
                  "state": "State", "grade": "Grade", "loan_status": "Loan Status", "overdue_days": "Overdue Days",
                  "balance": "Balance", "product_desc": "Product", "branch": "Branch"}),
              kinds={"Account": "text", "Account Followed": "text"}),
        sheet("not_used", "Not used", ("Profits postings" if listing.source == "profits" else "Listing rows") +
              " not used, and why", skipped, kinds={"ACCT NO.": "text"}),
        sheet("definitions", "Definitions", "How every figure is counted",
              pd.DataFrame((PROFITS_DEFINITIONS if listing.source == "profits" else []) + DEFINITIONS,
                           columns=["Term", "Meaning"])),
    ]
    if check is not None:
        sheets.insert(0, sheet("vs_listing", "Profits vs Listing", "Restructures in Profits against Credit's "
                               "listing, by year (same account, at most one month apart)", check,
                               kinds={"Year": "text", "Share of listing found in Profits": "pct"}))
    return {
        "meta": {"computed_at": timezone.now().isoformat(timespec="seconds"),
                 "source": ("Profits postings (codes {})".format(", ".join(str(c) for c in listing.codes))
                            if listing.source == "profits" else "Credit's listing {}".format(listing.file_name))
                 + " + delta.gold_db.eom_loans month-end snapshots",
                 "restructure_source": listing.source, "codes": list(listing.codes),
                 "period": "restructures {} to {}; history to {}".format(
                     min(events["restructure_month"]).isoformat(), max(events["restructure_month"]).isoformat(),
                     ends[-1].isoformat()),
                 "latest_month_end": ends[-1].isoformat()},
        "summary": headline(s, skipped, ends, cmp_all, listing),
        "kpis": kpis(s, cmp_all),
        "observations": observations(s, cmp_year, cmp_all, by_type, cure_type, cure12, source=listing.source,
                                     check=check),
        "charts": {"curve": book_curve(s, rates),
                   "by_year": [{"year": str(r["Restructured in"]), "events": r["Events"],
                                "restructured_12": r.get("Restructured M12"), "book_12": r.get("Book M12"),
                                "restructured_24": r.get("Restructured M24"), "book_24": r.get("Book M24")}
                               for _, r in cmp_year.iterrows()]},
        "sheets": sheets,
    }


def usable(ld):
    """Events before the graded history go to Not used, with the reason."""
    early = ld.events[ld.events["restructure_month"] < FIRST_USABLE_MONTH]
    if not len(early):
        return ld
    extra = pd.DataFrame([{"Row": int(r["row"]), "ACCT NO.": r["account"],
                           "Period": r["restructure_month"].isoformat(),
                           "Reason": "before Oct 2021: the warehouse has no loan grades before the 30 Sep 2021 "
                                     "month-end"} for _, r in early.iterrows()])
    ev = ld.events[ld.events["restructure_month"] >= FIRST_USABLE_MONTH].reset_index(drop=True)
    if ev.empty:
        raise ValueError("Every event in the listing is before October 2021, and the warehouse has no loan "
                         "grades before the 30 Sep 2021 month-end.")
    return ListingData(events=ev, skipped=pd.concat([ld.skipped, extra], ignore_index=True),
                       file_name=ld.file_name, uploaded_at=ld.uploaded_at, source=ld.source, codes=ld.codes)


def run(fetch, listing=None, codes=None):
    """Follow restructures: from Profits postings when ``codes`` is given (with
    Credit's listing, if there is one, as the check), else from the listing."""
    if codes:
        ld = usable(profits_events(fetch, codes))
        credit = listing_data(listing) if listing is not None else None
    else:
        if listing is None:
            raise RuntimeError("No restructured listing has been uploaded, and restructures are set to come from it.")
        ld = usable(listing_data(listing))
        credit = None
    ends, hist, y0 = load_history(ld.events, fetch)
    base = load_baseline(ld.events, ends, y0, fetch)
    return build(ld, ends, hist, base, credit_listing=credit)
