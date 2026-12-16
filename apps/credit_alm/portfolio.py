"""Portfolio vintage: the whole loan book by disbursement cohort (Charles
Mbitu, Dec 2026: "the portfolio vintage analysis, more so for the
restructured portfolio").

Source: delta.gold_db.eom_loans, the last balance date of every calendar month
from January 2016 (the table holds month-end snapshots from then; daily from
2019). One row per account:

* cohort = the month of the first drawdown (drawdown_fst_dt), or the opening
  date where the drawdown date is missing or a year-0000 placeholder (12,917
  accounts on 16 Dec 2026); cohorts from January 2016, where the history
  starts, so every loan is seen from its first month;
* default, two measures, because the bank's grade is not in the history
  before September 2021 (final_sub_class holds only 0 and 1 until the
  2021-09-30 month-end; grades 2-5 appear from then - checked 16 Dec 2026):
    - 90+ days overdue: the first month-end with overdue_days over 90 or
      written off (loan_status 4) - in the data for every year since 2016,
      so every cohort is measured the same way. The main curves.
    - bank grade: the first month-end graded NPL (final_sub_class 3-5,
      substandard / doubtful / loss) or written off - only for cohorts
      disbursed from October 2021, whose whole life is in the graded
      history; an earlier loan would show its first "NPL" the month grading
      began.
  MOB = calendar months from the cohort month;
* amount = first drawdown amount, else total drawdowns, else the balance at
  the first month-end - the weight of the value-weighted curves.

Groups, because they behave nothing alike:
* term loans - loan types 4 (even instalments) and 5, not mobile products;
* mobile loans - loan type 6 and every product named MOBILE LOAN (310,320
  accounts of tiny balances: counted with the term book they would drown it);
* overdrafts (loan type 2) are left out: revolving lines have no
  disbursement to date a cohort from - their first drawdown differs from the
  opening date on 14,097 of 14,945.
Accounts in Credit's restructured listing are marked, so the term book's
curves are also shown without them.

A cohort that has not reached month m is blank there, never zero. An account
repaid or closed before m counts as not defaulted.
"""
from __future__ import annotations

import pandas as pd

from .sheets import sheet

MAX_MOB = 60
SHOW_MOBS = [3, 6, 12, 18, 24, 36, 48, 60]
FIRST_COHORT = "2016-01-01"
#: The first month-end with the bank's 1-5 loan grades in eom_loans, and the
#: first cohort the grade-based curves cover.
GRADED_FROM = "2021-09-30"
FIRST_GRADED_COHORT = "2021-10-01"
DPD_DEFAULT = 90
#: Cohort / product rows with fewer accounts are listed but left out of the
#: highest / lowest statements in the observations.
MIN_ACCOUNTS_FOR_OBSERVATION = 100

COHORTS_SQL = """
WITH me AS (
    SELECT MAX(eom_date) AS d FROM delta.gold_db.eom_loans
    WHERE partition_year >= 2016
    GROUP BY year(eom_date), month(eom_date)
),
h AS (
    SELECT regexp_replace(TRIM(l.account_number), '^0+', '') AS acc, l.eom_date AS me,
           MAX(try_cast(l.final_sub_class AS INTEGER)) AS grade,
           MAX(try_cast(l.loan_status AS INTEGER)) AS st,
           MAX(l.overdue_days) AS dpd,
           MAX(TRIM(l.loan_type)) AS lt,
           max_by(TRIM(l.product_desc), l.lc_gross_total) AS product,
           MIN(CASE WHEN year(l.drawdown_fst_dt) > 1990 THEN l.drawdown_fst_dt END) AS fd,
           MIN(CASE WHEN year(l.acc_open_dt) > 1990 THEN l.acc_open_dt END) AS od,
           MAX(l.drawdown_fst_amn) AS fst_amt, MAX(l.tot_drawdown_amn) AS tot_amt,
           SUM(l.lc_gross_total) AS bal
    FROM delta.gold_db.eom_loans l
    JOIN me ON l.eom_date = me.d
    WHERE l.partition_year >= 2016
    GROUP BY 1, 2
),
a AS (
    SELECT acc, max_by(lt, me) AS lt, min_by(product, me) AS product,
           COALESCE(MIN(fd), MIN(od)) AS disb,
           MAX(fst_amt) AS fst_amt, MAX(tot_amt) AS tot_amt, min_by(bal, me) AS first_bal,
           MIN(CASE WHEN st = 4 OR dpd > {dpd} THEN me END) AS first_dpd,
           MIN(CASE WHEN me >= DATE '{graded_from}' AND (st = 4 OR grade BETWEEN 3 AND 5) THEN me END)
               AS first_graded
    FROM h GROUP BY acc
)
SELECT year(disb) AS y, month(disb) AS m, lt, product,
       CASE WHEN {restructured} THEN 1 ELSE 0 END AS restructured,
       CASE WHEN first_dpd IS NULL THEN NULL
            ELSE GREATEST(0, (year(first_dpd) * 12 + month(first_dpd)) - (year(disb) * 12 + month(disb))) END
           AS default_mob,
       CASE WHEN first_graded IS NULL OR disb < DATE '{first_graded}' THEN NULL
            ELSE GREATEST(0, (year(first_graded) * 12 + month(first_graded)) - (year(disb) * 12 + month(disb))) END
           AS graded_mob,
       COUNT(*) AS accounts,
       SUM(COALESCE(NULLIF(fst_amt, 0), NULLIF(tot_amt, 0), first_bal)) AS amount
FROM a
WHERE disb >= DATE '{first}' AND lt <> '2'
GROUP BY 1, 2, 3, 4, 5, 6, 7
"""

LATEST_SQL = "SELECT MAX(eom_date) AS latest FROM delta.gold_db.eom_loans WHERE partition_year >= {y}"


def load(fetch, restructured_accounts, today=None):
    import datetime as dt

    today = today or dt.date.today()
    restr = ("acc IN ({})".format(", ".join("'{}'".format(a) for a in restructured_accounts))
             if restructured_accounts else "FALSE")
    rows = fetch(COHORTS_SQL.format(restructured=restr, first=FIRST_COHORT, dpd=DPD_DEFAULT,
                                    graded_from=GRADED_FROM, first_graded=FIRST_GRADED_COHORT))
    rows.columns = [str(c).lower() for c in rows.columns]
    for c in ("y", "m", "restructured", "default_mob", "graded_mob", "accounts", "amount"):
        rows[c] = pd.to_numeric(rows[c], errors="coerce")
    latest = fetch(LATEST_SQL.format(y=today.year - 1)).iloc[0, 0]
    latest = pd.to_datetime(latest).date()
    rows["lt"] = rows["lt"].astype(str).str.strip()
    rows["product"] = rows["product"].fillna("").astype(str)
    rows["group"] = [("Mobile loans" if (lt == "6" or "MOBILE" in p.upper()) else "Term loans")
                     for lt, p in zip(rows["lt"], rows["product"])]
    rows["age"] = (latest.year * 12 + latest.month) - (rows["y"] * 12 + rows["m"])
    rows["cohort_year"] = rows["y"].astype(int)
    rows["cohort_quarter"] = ["{}-Q{}".format(int(y), (int(m) - 1) // 3 + 1) for y, m in zip(rows["y"], rows["m"])]
    rows["amount"] = rows["amount"].fillna(0.0)
    return rows, latest


def curve(frame, by, weight=None, max_mob=MAX_MOB, mob_col="default_mob"):
    """Cumulative default rate by MOB per cohort group: of the accounts in
    cohorts that have reached m, the share (or value share) defaulted by m."""
    out = []
    for v, g in frame.groupby(by):
        w = g["accounts"] if weight is None else g[weight]
        row = {by: v, "Accounts": int(g["accounts"].sum()), "Amount disbursed": float(g["amount"].sum())}
        bad_any = g[mob_col].notnull()
        tot_all = float(w.sum())
        row["Defaulted to date"] = float(w[bad_any].sum()) / tot_all if tot_all else None
        for m in range(1, max_mob + 1):
            seen = g["age"] >= m
            tot = float(w[seen].sum())
            if not tot:
                row["M{}".format(m)] = None
                continue
            hit = seen & bad_any & (g[mob_col] <= m)
            row["M{}".format(m)] = float(w[hit].sum()) / tot
        out.append(row)
    return pd.DataFrame(out)


def graded_cohorts(frame):
    """The cohorts whose whole life is in the graded history (Oct 2021 on)."""
    y, m = int(FIRST_GRADED_COHORT[:4]), int(FIRST_GRADED_COHORT[5:7])
    return frame[frame["y"] * 12 + frame["m"] >= y * 12 + m]


def at_mobs(frame, by, label, mobs=SHOW_MOBS, mob_col="default_mob"):
    c = curve(frame, by, mob_col=mob_col)
    if not len(c):
        return c
    cols = [by, "Accounts", "Amount disbursed", "Defaulted to date"] + ["M{}".format(m) for m in mobs]
    out = c[cols].rename(columns={by: label})
    return out.sort_values("Accounts", ascending=False) if label == "Product" else out


def restructured_split(term):
    rows = []
    for (y, r), g in term.groupby(["cohort_year", "restructured"]):
        c = curve(g.assign(_k=1), "_k")
        if not len(c):
            continue
        rec = {"Cohort year": int(y), "Accounts": "In the restructured listing" if r else "Not in the listing",
               "Count": int(g["accounts"].sum())}
        for m in (12, 24, 36):
            rec["M{}".format(m)] = c.iloc[0]["M{}".format(m)]
        rows.append(rec)
    return pd.DataFrame(rows).rename(columns={"Accounts": "Group"})


def headline(rows, latest, term, mobile):
    def one(frame, m, mob_col="default_mob"):
        c = curve(frame.assign(_k=1), "_k", mob_col=mob_col)
        return c.iloc[0]["M{}".format(m)] if len(c) else None

    def fmt(x):
        return "n/a" if x is None or pd.isnull(x) else "{:.1%}".format(x)

    out = [("Latest month-end in the warehouse", latest.strftime("%d %b %Y")),
           ("Cohorts", "disbursed {} to {}".format(FIRST_COHORT[:7], latest.strftime("%Y-%m"))),
           ("Term loans", "{:,} accounts, KES {:,.0f} disbursed".format(int(term["accounts"].sum()),
                                                                         float(term["amount"].sum()))),
           ("Mobile loans", "{:,} accounts, KES {:,.0f} disbursed".format(int(mobile["accounts"].sum()),
                                                                           float(mobile["amount"].sum())))]
    for m in (12, 24, 36):
        out.append(("Term loans 90+ days overdue or written off within {} months (cohorts that have reached it)"
                    .format(m), fmt(one(term, m))))
    graded = graded_cohorts(term)
    for m in (12, 24):
        out.append(("Term loans graded NPL or written off within {} months (cohorts from {})".format(
            m, FIRST_GRADED_COHORT[:7]), fmt(one(graded, m, "graded_mob"))))
    clean = term[term["restructured"] == 0]
    for m in (12, 24):
        out.append(("Term loans not in the restructured listing, 90+ days within {} months".format(m),
                    fmt(one(clean, m))))
    for m in (3, 6, 12):
        out.append(("Mobile loans 90+ days overdue or written off within {} months".format(m),
                    fmt(one(mobile, m))))
    out.append(("Term loans in the restructured listing", "{:,} accounts".format(
        int(term.loc[term["restructured"] == 1, "accounts"].sum()))))
    return [[a, b] for a, b in out]


def kpis(term, mobile):
    from .sheets import kpi

    def one(frame, m, mob_col="default_mob"):
        c = curve(frame.assign(_k=1), "_k", mob_col=mob_col)
        return c.iloc[0]["M{}".format(m)] if len(c) else None

    amount = float(term["amount"].sum())
    return [
        kpi("Term loans disbursed", amount, "kes", "{:,} accounts since {}".format(
            int(term["accounts"].sum()), FIRST_COHORT[:4])),
        kpi("90+ days within 12 months", one(term, 12), "pct", "term loans, cohorts that reached 12 months"),
        kpi("90+ days within 24 months", one(term, 24), "pct", "term loans"),
        kpi("90+ days within 36 months", one(term, 36), "pct", "term loans"),
        kpi("Graded NPL within 12 months", one(graded_cohorts(term), 12, "graded_mob"), "pct",
            "bank grade, cohorts from Oct 2021"),
        kpi("Mobile loans 90+ within 6 months", one(mobile, 6), "pct", "{:,} mobile loans".format(
            int(mobile["accounts"].sum()))),
    ]


def observations(by_year, by_product, split, mobile_year, graded_year):
    out = ["Default here is 90+ days overdue or written off unless it says bank grade: the warehouse carries the "
           "bank's 1-5 loan grade only from the 30 Sep 2021 month-end."]
    d = by_year[(by_year["Accounts"] >= MIN_ACCOUNTS_FOR_OBSERVATION) & by_year["M12"].notnull()]
    if len(d) >= 2:
        hi = d.loc[d["M12"].idxmax()]
        lo = d.loc[d["M12"].idxmin()]
        out.append("Term loans: the {} cohort has the highest share 90+ days overdue or written off within 12 months "
                   "({:.1%}) and the {} cohort the lowest ({:.1%}), cohorts of at least {} accounts.".format(
                       int(hi["Cohort year"]), hi["M12"], int(lo["Cohort year"]), lo["M12"],
                       MIN_ACCOUNTS_FOR_OBSERVATION))
        recent = d.sort_values("Cohort year").tail(3)
        out.append("Last three term-loan cohorts that have reached 12 months: {}.".format(
            ", ".join("{} {:.1%}".format(int(r["Cohort year"]), r["M12"]) for _, r in recent.iterrows())))
    g = graded_year[graded_year["M12"].notnull()] if len(graded_year) else graded_year
    if len(g):
        out.append("Bank grade, term loans disbursed from Oct 2021, graded NPL or written off within 12 months: {}."
                   .format(", ".join("{} {:.1%}".format(int(r["Cohort year"]), r["M12"]) for _, r in g.iterrows())))
    p = by_product[(by_product["Accounts"] >= MIN_ACCOUNTS_FOR_OBSERVATION) & by_product["M12"].notnull()]
    if len(p) >= 2:
        hi = p.loc[p["M12"].idxmax()]
        lo = p.loc[p["M12"].idxmin()]
        out.append("By product (at least {} accounts, 90+ days within 12 months): highest {} ({:.1%}), lowest {} "
                   "({:.1%}).".format(MIN_ACCOUNTS_FOR_OBSERVATION, hi["Product"], hi["M12"], lo["Product"],
                                      lo["M12"]))
    if len(split):
        for y, g in split.groupby("Cohort year"):
            r = g[g["Group"] == "In the restructured listing"]
            n = g[g["Group"] == "Not in the listing"]
            if len(r) and len(n) and pd.notnull(r.iloc[0]["M24"]) and pd.notnull(n.iloc[0]["M24"]) \
                    and r.iloc[0]["Count"] >= 20:
                out.append("{} cohort: loans later restructured {:.1%} 90+ days overdue or written off within 24 "
                           "months of disbursement, others {:.1%}.".format(int(y), r.iloc[0]["M24"],
                                                                         n.iloc[0]["M24"]))
    m = mobile_year[(mobile_year["Accounts"] >= MIN_ACCOUNTS_FOR_OBSERVATION) & mobile_year["M3"].notnull()]
    if len(m):
        last = m.sort_values("Cohort year").iloc[-1]
        out.append("Mobile loans, {} cohort: {:.1%} 90+ days overdue or written off within 3 months, {} within 6."
                   .format(
            int(last["Cohort year"]), last["M3"],
            "n/a" if pd.isnull(last["M6"]) else "{:.1%}".format(last["M6"])))
    return out


DEFINITIONS = [
    ("Source", "delta.gold_db.eom_loans, the last balance date of every calendar month from January 2016."),
    ("Cohort", "Month of the first drawdown (drawdown_fst_dt); the opening date where that is missing or a "
               "year-0000 placeholder. Cohorts from January 2016."),
    ("Default (main curves)", "First month-end more than 90 days overdue (overdue_days) or written off "
                              "(loan_status 4). In the data for every year, so every cohort is measured alike."),
    ("Default (bank grade)", "First month-end graded NPL (final_sub_class 3 substandard, 4 doubtful, 5 loss) or "
                             "written off. The warehouse carries the 1-5 grade only from the 30 Sep 2021 month-end "
                             "(before it final_sub_class holds 0 and 1 only), so these curves cover cohorts from "
                             "October 2021."),
    ("MOB", "Calendar months from the cohort month to the month-end of default."),
    ("Curve", "Of the accounts in cohorts that have reached month m, the share defaulted by m. Repaid or closed "
              "accounts stay in as not defaulted. Blank = no cohort in the row has reached m."),
    ("Value-weighted", "The same, weighted by the amount disbursed (first drawdown, else total drawdowns, else the "
                       "first month-end balance)."),
    ("Term loans", "Loan types 4 and 5, excluding products named MOBILE LOAN."),
    ("Mobile loans", "Loan type 6 and products named MOBILE LOAN."),
    ("Overdrafts", "Left out: revolving lines have no disbursement date to form a cohort."),
    ("Restructured", "Accounts in Credit's restructured listing (as uploaded on this page). A restructure booked "
                     "under a new account number that the listing does not name counts as a new loan."),
]


def build(rows, latest):
    from django.utils import timezone

    term = rows[rows["group"] == "Term loans"]
    mobile = rows[rows["group"] == "Mobile loans"]
    by_year = at_mobs(term, "cohort_year", "Cohort year")
    by_year_clean = at_mobs(term[term["restructured"] == 0], "cohort_year", "Cohort year")
    by_product = at_mobs(term, "product", "Product")
    mobile_year = at_mobs(mobile, "cohort_year", "Cohort year")
    split = restructured_split(term)
    graded = graded_cohorts(term)
    graded_year = at_mobs(graded, "cohort_year", "Cohort year", mobs=[3, 6, 12, 18, 24, 36, 48],
                          mob_col="graded_mob")
    graded_product = at_mobs(graded, "product", "Product", mobs=[3, 6, 12, 18, 24, 36], mob_col="graded_mob")
    full_year = curve(term, "cohort_year").rename(columns={"cohort_year": "Cohort year"})
    full_quarter = curve(term, "cohort_quarter").rename(columns={"cohort_quarter": "Cohort quarter"})
    value_year = curve(term, "cohort_year", weight="amount").rename(columns={"cohort_year": "Cohort year"})
    mobile_full = curve(mobile, "cohort_year", max_mob=24).rename(columns={"cohort_year": "Cohort year"})
    text = {"Cohort year": "text"}
    sheets = [
        sheet("term_year", "Term Loans by Year", "Term loans: share 90+ days overdue or written off by months after "
              "disbursement", by_year, kinds=text),
        sheet("term_year_graded", "Term by Year (bank grade)", "Term loans disbursed from Oct 2021: share graded NPL "
              "or written off by months after disbursement", graded_year, kinds=text),
        sheet("term_year_clean", "Term excl. Restructured", "Term loans not in the restructured listing (90+ days)",
              by_year_clean, kinds=text),
        sheet("term_product", "Term Loans by Product", "Term loans by product (first product on the book, 90+ days)",
              by_product),
        sheet("term_product_graded", "Product (bank grade)", "Term loans disbursed from Oct 2021 by product, graded "
              "NPL or written off", graded_product),
        sheet("restructured_split", "Restructured vs Not", "Term loans by cohort year: accounts later in the "
              "restructured listing against the rest", split, kinds={"Cohort year": "text", "Count": "int"}),
        sheet("mobile_year", "Mobile Loans by Year", "Mobile loans: cumulative default rate", mobile_year,
              kinds=text),
        sheet("term_curve_year", "Curve by Year (monthly)", "Term loans: cumulative default rate M1-M60",
              full_year, kinds=text),
        sheet("term_curve_quarter", "Curve by Quarter (monthly)", "Term loans by disbursement quarter, M1-M60",
              full_quarter),
        sheet("term_curve_value", "Curve by Value (monthly)", "Term loans, weighted by amount disbursed",
              value_year, kinds=text),
        sheet("mobile_curve", "Mobile Curve (monthly)", "Mobile loans, M1-M24", mobile_full, kinds=text),
        sheet("definitions", "Definitions", "How every figure is counted",
              pd.DataFrame(DEFINITIONS, columns=["Term", "Meaning"])),
    ]
    years = [int(y) for y in full_year["Cohort year"]] if len(full_year) else []
    by_cohort = full_year.set_index("Cohort year") if len(full_year) else None
    curve_chart = []
    for m in range(1, MAX_MOB + 1):
        point = {"mob": m}
        for y in years:
            v = by_cohort.loc[y, "M{}".format(m)]
            point[str(y)] = None if pd.isnull(v) else float(v)
        curve_chart.append(point)
    return {
        "meta": {"computed_at": timezone.now().isoformat(timespec="seconds"),
                 "source": "delta.gold_db.eom_loans month-end snapshots",
                 "period": "cohorts {} to {}; history to {}".format(FIRST_COHORT[:7], latest.strftime("%Y-%m"),
                                                                    latest.isoformat()),
                 "latest_month_end": latest.isoformat()},
        "summary": headline(rows, latest, term, mobile),
        "kpis": kpis(term, mobile),
        "observations": observations(by_year, by_product, split, mobile_year, graded_year),
        "charts": {"curve": curve_chart, "years": [str(y) for y in years]},
        "sheets": sheets,
    }


def run(fetch, restructured_accounts=()):
    rows, latest = load(fetch, list(restructured_accounts))
    return build(rows, latest)
