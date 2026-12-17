"""Deposits: CASA behavioural analysis and term-deposit rollover / run-off.

Request: Credit / ALM (Charles Mbitu, 15 Dec 2026) - for ALM, liquidity risk,
liquidity stress testing and IRRBB. Carried over from the etls report
deposit_behaviour_report.py (04f03ff0), with what that report left out:

* a term deposit that matures and is re-placed under a NEW account number is
  a rollover, not a withdrawal (Jan 2025 - Nov 2026: 128 of the 1,159 TDs
  that matured and left the book, KES 4.18bn of 24.85bn, had the same
  customer's new TD starting within 3 days before to 7 days after the old
  expiry);
* rollover by tenor AND segment together, not only one at a time;
* sensitivity to the Central Bank Rate and the 91-day T-bill, which the
  warehouse does not hold - entered on the page by month (MarketRate);
* written observations and recommended parameters, stated from the figures.

Source: delta.gold_db.eom_deposits, the last balance date of every complete
calendar month (60 months by default; the table holds month-ends from Jan
2016). The bank's deposit rules, as in the CEO deposit query
(trino_sql_queries/daily_balance_monthly_query.sql):
  * balance = EURO_BOOK_BAL + ACCR_CR_INTER_LC; positive balances only (an
    overdrawn current account is not a deposit);
  * CA and SA = that query's CA and SA product lists; its FD list split into
    CALL (31204, 31230, 31231, 31232: no maturity) and TD (fixed term);
  * the same excluded internal products and accounts;
  * segment = customer_category BUSISEG - the customer's segment TODAY. The
    deposit snapshots carry no segment of their own (their
    fk_generic_detaser is a CCODE, checked 16 Dec 2026), so a customer who
    moved segment is counted in the one they are in now.
Retail = MASS, STANDARD, VIRTUAL, ULTIMATE, STAFF, DIASPORA, NON RESIDENT
KENYANS, DIASPORA PERSONAL / ULTIMATE BANKING; every other segment, and no
segment, is wholesale (the conservative side).

CASA / call (non-maturity deposits):
  * trend, accounts, balance-weighted rate per month;
  * retention: each month, the accounts with a balance the month before that
    no longer have one (closed or emptied), the new ones, and the balance
    change of the accounts that stayed;
  * core / non-core, two measures, the lower one used:
      volatility: non-core = the worst 12-month fall at the 1st percentile of
      all rolling 12-month changes (0 if the balance never fell);
      minimum balance: core = the lowest month-end balance of the last 12
      months over today's balance;
    then the BCBS IRRBB (2016) caps: retail transactional (CA) 90% core / 5
    years, retail non-transactional (SA, call) 70% / 4.5 years, wholesale
    50% / 4 years;
  * behavioural maturity: static pools - the accounts holding a balance at
    each December followed forward; the monthly decay rate is the worst of
    1 - (B(k)/B(0))^(1/k) over the pools and k = 12, 24, 36; average life of
    the core = 1 / decay, capped as above; the core slotted into time bands
    by that decay, the non-core into overnight - 1 month;
  * rate sensitivity: monthly CASA growth against the change in the
    balance-weighted TD rate, and against CBR / 91-day T-bill once entered.

Term deposits:
  * a maturity = a TD with a balance at one month-end whose expiry falls
    before the next month-end; at that next month-end it is rolled over (same
    account, later expiry), moved to a new account (gone, and the same
    customer has a new TD starting within -3 / +7 days of the old expiry),
    held (still there, not renewed) or withdrawn;
  * value rolled = the smaller of the new and the old balance on the same
    account; value moved = the old balance, scaled down when the customer's
    new TDs are smaller than what matured and left (shared pro rata when one
    customer has several);
  * run-off = 1 - (value rolled + value moved) / matured balance.
"""
from __future__ import annotations

import datetime as dt
import math

import pandas as pd

from .sheets import sheet

CA = (31102, 31809, 31807, 31805, 31806, 31704, 31732, 31731, 31730, 31771, 31781, 31710, 31720, 31600, 31551,
      31721, 31104, 31541, 31501, 31761, 31808, 31531, 31103, 31810, 31511, 31112, 31113, 31703, 31718, 31561,
      31750, 31719, 31581, 31591, 31521)
SA = (31105, 31106, 31108, 31109, 31110, 31114, 31118, 31120, 31122, 31123, 31130, 31131, 31132, 31205, 31206,
      31715, 31310, 31300, 31115, 31815, 31400)
CALL = (31204, 31230, 31231, 31232)
TD = (31201, 31202, 31203, 31220, 31221, 31222)
EXCLUDED_ACCOUNTS = (
    '9783784451', '9783761001', '9783777022', '4339973207', '9783706638', '9783731907', '9783758899',
    '9783745998', '9783784456', '9783777414', '9783787763', '9783787923', '4339973202', '4339973208',
    '9783707521', '9783726213', '4339973204', '9783707517', '9783728534', '9783777017', '9783784831',
    '9783784838', '9783784836', '9783777410', '9783707518', '9783724858', '9783725183', '9783726194',
    '9783784833', '9783787924', '4339973201')
# BUSISEG codes: 7 ULTIMATE, 8 STANDARD, 9 MASS, 10 VIRTUAL, 13 STAFF, 14 DIASPORA,
# 17 NON RESIDENT KENYANS, 18 DIASPORA PERSONAL BANKING, 19 DIASPORA ULTIMATE BANKING
RETAIL_SEGMENTS = (7, 8, 9, 10, 13, 14, 17, 18, 19)
SEGMENT_NAMES = {1: "INSTITUTIONAL BANKING", 2: "PROJECT FINANCE", 3: "SCHEME", 4: "LARGE ENTERPRISES",
                 5: "MEDIUM ENTERPRISES", 6: "SMALL ENTERPRISES", 7: "ULTIMATE", 8: "STANDARD", 9: "MASS",
                 10: "VIRTUAL", 11: "INTERNAL ACCOUNTS", 12: "FINANCIAL INSTITUTIONS", 13: "STAFF", 14: "DIASPORA",
                 15: "IB NON PUBLIC SECTOR", 16: "GLOBAL MARKETS", 17: "NON RESIDENT KENYANS",
                 18: "DIASPORA PERSONAL BANKING", 19: "DIASPORA ULTIMATE BANKING", 20: "DIASPORA BUSINESS BANKING"}
# BCBS IRRBB standards (April 2016), caps on core deposits and their average maturity (months)
CAPS = {("CA", "Retail"): (0.90, 60.0), ("SA", "Retail"): (0.70, 54.0), ("CALL", "Retail"): (0.70, 54.0)}
WHOLESALE_CAP = (0.50, 48.0)
BANDS = [("Overnight - 1M", 0, 1), ("1 - 3M", 1, 3), ("3 - 6M", 3, 6), ("6 - 12M", 6, 12), ("1 - 2Y", 12, 24),
         ("2 - 3Y", 24, 36), ("3 - 5Y", 36, 60), ("Over 5Y", 60, None)]
#: A matured TD gone at the next month-end counts as moved to a new account
#: when the same customer's new TD starts this many days before / after the
#: old expiry.
NEW_ACCOUNT_DAYS_BEFORE, NEW_ACCOUNT_DAYS_AFTER = 3, 7
#: A breakdown row with fewer maturities is listed but left out of the
#: highest / lowest statements in the observations.
MIN_MATURITIES_FOR_OBSERVATION = 30


def _ids(t):
    return ", ".join(str(x) for x in t)


MONTH_ENDS_SQL = """
SELECT MAX(eom_date) AS month_end
FROM delta.gold_db.eom_deposits
WHERE partition_year >= {y0}
  AND eom_date < date_trunc('month', (SELECT previous_date FROM delta.gold_db.bank_parameters))
GROUP BY year(eom_date), month(eom_date)
ORDER BY 1
"""

BASE_CTES = """
WITH d(idx, me) AS (VALUES {dates}),
seg AS (
    SELECT fk_customercust_id AS cif, MAX(fk_generic_detaser) AS segment_code
    FROM delta.gold_db.customer_category
    WHERE TRIM(fk_categorycategor) = 'BUSISEG'
    GROUP BY fk_customercust_id
),
s AS (
    SELECT d.idx, d.me, TRIM(dp.account_number) AS acc,
           CASE WHEN dp.id_product IN ({ca}) THEN 'CA' WHEN dp.id_product IN ({sa}) THEN 'SA'
                WHEN dp.id_product IN ({call}) THEN 'CALL' ELSE 'TD' END AS cat,
           MAX(dp.cust_id) AS cust,
           SUM(dp.euro_book_bal + COALESCE(dp.accr_cr_inter_lc, 0)) AS bal,
           MAX(CASE WHEN dp.rate BETWEEN 0 AND 50 THEN dp.rate END) AS rate,
           MAX(dp.start_date) AS start_date, MAX(dp.expiry_date) AS expiry_date,
           MAX(TRIM(dp.currency)) AS ccy, MAX(dp.renewal_ser_num) AS renewals
    FROM delta.gold_db.eom_deposits dp
    JOIN d ON dp.eom_date = d.me
    WHERE dp.partition_year >= {y0}
      AND dp.id_product IN ({ca}, {sa}, {call}, {td})
      AND TRIM(dp.account_number) NOT IN ({excluded})
    GROUP BY 1, 2, 3, 4
    HAVING SUM(dp.euro_book_bal + COALESCE(dp.accr_cr_inter_lc, 0)) > 0
),
sx AS (
    SELECT s.*, seg.segment_code,
           CASE WHEN seg.segment_code IN ({retail}) THEN 'Retail' ELSE 'Wholesale' END AS grp
    FROM s LEFT JOIN seg ON seg.cif = s.cust
)
"""

TOTALS_SQL = """
SELECT idx, me, cat, grp, segment_code, COUNT(*) AS accounts, SUM(bal) AS bal,
       SUM(CASE WHEN rate IS NOT NULL THEN bal * rate END) AS bal_x_rate,
       SUM(CASE WHEN rate IS NOT NULL THEN bal END) AS bal_rated
FROM sx GROUP BY 1, 2, 3, 4, 5
"""

FLOWS_SQL = """
SELECT a.idx + 1 AS idx, a.cat, a.grp,
       COUNT(*) AS prev_accounts, SUM(a.bal) AS prev_bal,
       COUNT_IF(b.acc IS NULL) AS left_accounts,
       SUM(CASE WHEN b.acc IS NULL THEN a.bal ELSE 0 END) AS left_bal,
       SUM(CASE WHEN b.acc IS NOT NULL THEN b.bal ELSE 0 END) AS stayed_bal_now,
       SUM(CASE WHEN b.acc IS NOT NULL THEN a.bal ELSE 0 END) AS stayed_bal_before
FROM sx a
LEFT JOIN sx b ON b.acc = a.acc AND b.cat = a.cat AND b.idx = a.idx + 1
WHERE a.cat <> 'TD' AND a.idx < {last}
GROUP BY 1, 2, 3
"""

NEW_SQL = """
SELECT b.idx, b.cat, b.grp, COUNT(*) AS new_accounts, SUM(b.bal) AS new_bal
FROM sx b
LEFT JOIN sx a ON a.acc = b.acc AND a.cat = b.cat AND a.idx = b.idx - 1
WHERE b.cat <> 'TD' AND b.idx > 0 AND a.acc IS NULL
GROUP BY 1, 2, 3
"""

POOLS_SQL = """
SELECT c.idx AS pool, f.idx, c.cat, c.grp, COUNT(*) AS accounts, SUM(f.bal) AS bal
FROM sx c
JOIN sx f ON f.acc = c.acc AND f.cat = c.cat AND f.idx >= c.idx
WHERE c.cat <> 'TD' AND c.idx IN ({pools})
GROUP BY 1, 2, 3, 4
"""

TD_SQL = """
, mat AS (
    SELECT a.*, b.acc AS next_acc, b.bal AS next_bal, b.expiry_date AS next_expiry, b.rate AS next_rate
    FROM sx a
    LEFT JOIN sx b ON b.acc = a.acc AND b.idx = a.idx + 1
    JOIN d n ON n.idx = a.idx + 1
    WHERE a.cat = 'TD' AND a.expiry_date > a.me AND a.expiry_date <= n.me
),
newtd AS (
    SELECT b.idx, b.acc, b.cust, b.bal, b.start_date
    FROM sx b
    LEFT JOIN sx p ON p.acc = b.acc AND p.idx = b.idx - 1
    WHERE b.cat = 'TD' AND b.idx > 0 AND p.acc IS NULL
),
gone AS (
    SELECT idx, cust, acc, bal, expiry_date FROM mat WHERE next_acc IS NULL AND cust IS NOT NULL
),
newmatch AS (
    SELECT DISTINCT g.idx, g.cust, nt.acc, nt.bal
    FROM gone g
    JOIN newtd nt ON nt.cust = g.cust AND nt.idx = g.idx + 1
     AND nt.start_date BETWEEN g.expiry_date - INTERVAL '{before}' DAY AND g.expiry_date + INTERVAL '{after}' DAY
),
newpool AS (SELECT idx, cust, SUM(bal) AS new_bal FROM newmatch GROUP BY 1, 2),
gonepool AS (SELECT idx, cust, SUM(bal) AS gone_bal FROM gone GROUP BY 1, 2),
mv AS (
    SELECT m.*,
           CASE WHEN m.next_acc IS NULL AND np.new_bal > 0 AND gp.gone_bal > 0
                THEN LEAST(1e0, CAST(np.new_bal AS DOUBLE) / CAST(gp.gone_bal AS DOUBLE)) ELSE 0e0 END
               AS moved_share
    FROM mat m
    LEFT JOIN newpool np ON np.idx = m.idx AND np.cust = m.cust
    LEFT JOIN gonepool gp ON gp.idx = m.idx AND gp.cust = m.cust
)
SELECT a.idx + 1 AS idx, a.grp, a.segment_code, a.ccy,
       CASE WHEN a.start_date IS NULL OR a.expiry_date <= a.start_date THEN 'Unknown'
            WHEN date_diff('day', a.start_date, a.expiry_date) <= 31 THEN '1 month or less'
            WHEN date_diff('day', a.start_date, a.expiry_date) <= 92 THEN '1 - 3 months'
            WHEN date_diff('day', a.start_date, a.expiry_date) <= 183 THEN '3 - 6 months'
            WHEN date_diff('day', a.start_date, a.expiry_date) <= 366 THEN '6 - 12 months'
            ELSE 'Over 12 months' END AS tenor,
       CASE WHEN a.bal < 1000000 THEN '< 1M' WHEN a.bal < 5000000 THEN '1M - 5M'
            WHEN a.bal < 20000000 THEN '5M - 20M' WHEN a.bal < 100000000 THEN '20M - 100M'
            ELSE '100M and over' END AS size_band,
       CASE WHEN a.rate IS NULL THEN 'Unknown' WHEN a.rate < 6 THEN 'Below 6%' WHEN a.rate < 8 THEN '6% - 8%'
            WHEN a.rate < 10 THEN '8% - 10%' WHEN a.rate < 12 THEN '10% - 12%' ELSE '12% and over' END AS rate_band,
       COUNT(*) AS matured, SUM(a.bal) AS matured_bal,
       SUM(CASE WHEN a.rate IS NOT NULL THEN a.bal * a.rate END) AS old_bal_x_rate,
       SUM(CASE WHEN a.rate IS NOT NULL THEN a.bal END) AS old_bal_rated,
       COUNT_IF(a.next_acc IS NOT NULL AND a.next_expiry > a.expiry_date) AS rolled,
       SUM(CASE WHEN a.next_acc IS NOT NULL AND a.next_expiry > a.expiry_date
                THEN LEAST(a.bal, a.next_bal) ELSE 0 END) AS rolled_bal,
       SUM(CASE WHEN a.next_acc IS NOT NULL AND a.next_expiry > a.expiry_date
                THEN GREATEST(a.next_bal - a.bal, 0) ELSE 0 END) AS topup_bal,
       SUM(CASE WHEN a.next_acc IS NOT NULL AND a.next_expiry > a.expiry_date AND a.next_rate IS NOT NULL
                THEN a.next_bal * a.next_rate END) AS new_bal_x_rate,
       SUM(CASE WHEN a.next_acc IS NOT NULL AND a.next_expiry > a.expiry_date AND a.next_rate IS NOT NULL
                THEN a.next_bal END) AS new_bal_rated,
       SUM(CASE WHEN a.next_acc IS NOT NULL AND a.next_expiry > a.expiry_date
                THEN date_diff('day', a.expiry_date, a.next_expiry) ELSE 0 END) AS new_term_days,
       COUNT_IF(a.next_acc IS NOT NULL AND NOT (a.next_expiry > a.expiry_date)) AS held,
       SUM(CASE WHEN a.next_acc IS NOT NULL AND NOT (a.next_expiry > a.expiry_date)
                THEN a.next_bal ELSE 0 END) AS held_bal,
       COUNT_IF(a.moved_share > 0) AS moved,
       SUM(CAST(a.bal AS DOUBLE) * a.moved_share) AS moved_bal
FROM mv a
GROUP BY 1, 2, 3, 4, 5, 6, 7
"""

RENEWALS_SQL = """
SELECT CASE WHEN renewals IS NULL OR renewals <= 0 THEN 'Never renewed'
            WHEN renewals = 1 THEN '1' WHEN renewals <= 3 THEN '2 - 3' WHEN renewals <= 6 THEN '4 - 6'
            WHEN renewals <= 12 THEN '7 - 12' ELSE 'Over 12' END AS renewals,
       grp, COUNT(*) AS accounts, SUM(bal) AS bal
FROM sx WHERE cat = 'TD' AND idx = {last}
GROUP BY 1, 2
"""

TEXT_COLS = ("cat", "grp", "ccy", "tenor", "size_band", "rate_band", "renewals", "me")


def _frame(df):
    df = df.copy()
    df.columns = [str(c).lower() for c in df.columns]
    for c in df.columns:
        if c not in TEXT_COLS:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    return df


def load(fetch, months, today=None):
    today = today or dt.date.today()
    ends = fetch(MONTH_ENDS_SQL.format(y0=today.year - months // 12 - 2))
    ends = sorted(pd.to_datetime(ends.iloc[:, 0]).dt.date)[-(months + 1):]
    if len(ends) < 13:
        raise RuntimeError("only {} month-ends in eom_deposits".format(len(ends)))
    dates = ", ".join("({}, DATE '{}')".format(i, d.isoformat()) for i, d in enumerate(ends))
    base = BASE_CTES.format(dates=dates, y0=ends[0].year, ca=_ids(CA), sa=_ids(SA), call=_ids(CALL), td=_ids(TD),
                            excluded=", ".join("'{}'".format(a) for a in EXCLUDED_ACCOUNTS),
                            retail=_ids(RETAIL_SEGMENTS))
    last = len(ends) - 1
    pools = [i for i, d in enumerate(ends) if d.month == 12 and i < last] or [0]
    out = {"ends": ends, "pools": pools}
    for name, sql in (("totals", TOTALS_SQL), ("flows", FLOWS_SQL.format(last=last)), ("new", NEW_SQL),
                      ("pools", POOLS_SQL.format(pools=_ids(pools))),
                      ("td", TD_SQL.format(before=NEW_ACCOUNT_DAYS_BEFORE, after=NEW_ACCOUNT_DAYS_AFTER)),
                      ("renewals", RENEWALS_SQL.format(last=last))):
        out[name] = _frame(fetch(base + sql))
    return out


# ---------- analysis ----------
def label(ends, idx):
    return ends[int(idx)].strftime("%b-%y")


def casa_trend(data):
    t = data["totals"]
    ends = data["ends"]
    nm = t[t["cat"] != "TD"]
    rows = []
    for idx, grp in nm.groupby("idx"):
        r = {"Month": label(ends, idx), "Month End": ends[int(idx)]}
        for cat in ("CA", "SA", "CALL"):
            r[cat] = float(grp.loc[grp["cat"] == cat, "bal"].sum())
        r["CASA (CA + SA)"] = r["CA"] + r["SA"]
        r["CASA + Call"] = r["CASA (CA + SA)"] + r["CALL"]
        r["CASA accounts"] = int(grp.loc[grp["cat"].isin(["CA", "SA"]), "accounts"].sum())
        rated = grp[grp["cat"].isin(["CA", "SA"])]
        br = rated["bal_rated"].sum()
        r["CASA rate %"] = float(rated["bal_x_rate"].sum() / br) if br else None
        td = t[(t["idx"] == idx) & (t["cat"] == "TD")]
        tb = td["bal_rated"].sum()
        r["TD balance"] = float(td["bal"].sum())
        r["TD rate %"] = float(td["bal_x_rate"].sum() / tb) if tb else None
        rows.append(r)
    df = pd.DataFrame(rows)
    df["CASA MoM %"] = df["CASA (CA + SA)"].pct_change()
    return df


def series(data, cat, grp=None):
    t = data["totals"]
    t = t[t["cat"].isin(cat if isinstance(cat, (list, tuple)) else [cat])]
    if grp:
        t = t[t["grp"] == grp]
    s = t.groupby("idx")["bal"].sum()
    return s.reindex(range(len(data["ends"])), fill_value=0.0)


def quantile(values, q):
    v = sorted(x for x in values if x is not None and not math.isnan(x))
    if not v:
        return None
    pos = (len(v) - 1) * q
    lo, hi = int(math.floor(pos)), int(math.ceil(pos))
    return v[lo] + (v[hi] - v[lo]) * (pos - lo)


def decay_rate(data, cat, grp):
    """Worst monthly decay over the static pools and k = 12, 24, 36 -> (rate, detail rows)."""
    p = data["pools"]
    p = p[(p["cat"] == cat) & (p["grp"] == grp)]
    ends = data["ends"]
    worst, rows = None, []
    for pool, g in p.groupby("pool"):
        b = g.set_index("idx")["bal"]
        b0 = float(b.get(pool, 0.0))
        if b0 <= 0:
            continue
        for k in (12, 24, 36):
            if pool + k not in b.index and pool + k > len(ends) - 1:
                continue
            ratio = float(b.get(pool + k, 0.0)) / b0
            lam = 1 - min(ratio, 1.0) ** (1.0 / k) if ratio > 0 else 1.0
            rows.append({"Category": cat, "Group": grp, "Pool (accounts holding a balance at)": label(ends, pool),
                         "Months later": k, "Pool balance then": b0,
                         "Same accounts' balance later": float(b.get(pool + k, 0.0)),
                         "Retained %": ratio, "Monthly decay %": lam})
            worst = lam if worst is None else max(worst, lam)
    return worst, rows


def core_analysis(data):
    ends = data["ends"]
    last = len(ends) - 1
    rows, profile, pool_rows = [], [], []
    for cat in ("CA", "SA", "CALL"):
        for grp in ("Retail", "Wholesale"):
            s = series(data, cat, grp)
            now = float(s.iloc[last])
            if now <= 0:
                continue
            chg12 = [(s.iloc[i] / s.iloc[i - 12] - 1) for i in range(12, last + 1) if s.iloc[i - 12] > 0]
            q01 = quantile(chg12, 0.01)
            noncore_vol = max(0.0, -q01) if q01 is not None else None
            core_vol = 1 - noncore_vol if noncore_vol is not None else None
            core_min = float(s.iloc[max(0, last - 11):last + 1].min()) / now
            measures = [x for x in (core_vol, core_min) if x is not None]
            core = min(measures) if measures else None
            cap_core, cap_life = CAPS.get((cat, grp), WHOLESALE_CAP)
            core_final = min(core, cap_core) if core is not None else None
            lam, prow = decay_rate(data, cat, grp)
            pool_rows.extend(prow)
            life = (1.0 / lam) if lam and lam > 0 else None
            life_final = min(life, cap_life) if life is not None else cap_life
            lam_used = 1.0 / life_final
            rows.append({"Category": cat, "Group": grp, "Balance now": now,
                         "Worst 12-month fall (1st percentile)": q01,
                         "Core by volatility %": core_vol, "Core by 12-month minimum %": core_min,
                         "Core measured %": core, "BCBS core cap %": cap_core, "Core recommended %": core_final,
                         "Core set by": ("BCBS cap" if core is not None and core > cap_core else "measured"),
                         "Core balance": now * core_final if core_final is not None else None,
                         "Non-core balance": now * (1 - core_final) if core_final is not None else None,
                         "Monthly decay (worst pool) %": lam, "Average life measured (months)": life,
                         "BCBS cap (months)": cap_life, "Behavioural maturity used (months)": life_final,
                         "Behavioural maturity used (years)": life_final / 12.0,
                         "Maturity set by": ("BCBS cap" if life is None or life > cap_life else "measured")})
            if core_final is None:
                continue
            core_bal, noncore_bal = now * core_final, now * (1 - core_final)
            prof = {"Category": cat, "Group": grp}
            for name, lo, hi in BANDS:
                surv_lo = (1 - lam_used) ** lo
                surv_hi = (1 - lam_used) ** hi if hi is not None else 0.0
                amt = core_bal * (surv_lo - surv_hi)
                if lo == 0:
                    amt += noncore_bal
                prof[name] = amt
            prof["Total"] = now
            profile.append(prof)
    core = pd.DataFrame(rows)
    prof = pd.DataFrame(profile)
    if len(prof):
        total = {"Category": "Total", "Group": ""}
        for c in [b[0] for b in BANDS] + ["Total"]:
            total[c] = float(prof[c].sum())
        prof = pd.concat([prof, pd.DataFrame([total])], ignore_index=True)
    return core, prof, pd.DataFrame(pool_rows)


def retention(data):
    f, n = data["flows"], data["new"]
    ends = data["ends"]
    m = f.merge(n, on=["idx", "cat", "grp"], how="outer").fillna(0)
    m = m[m["idx"] > 0]
    rows = []
    for (idx, cat, grp), g in m.groupby(["idx", "cat", "grp"]):
        r = g.iloc[0]
        rows.append({"Month": label(ends, idx), "Category": cat, "Group": grp,
                     "Accounts before": int(r["prev_accounts"]), "Balance before": float(r["prev_bal"]),
                     "Accounts closed or emptied": int(r["left_accounts"]),
                     "Balance of those": float(r["left_bal"]),
                     "Attrition (accounts) %": r["left_accounts"] / r["prev_accounts"] if r["prev_accounts"] else None,
                     "Attrition (balance) %": r["left_bal"] / r["prev_bal"] if r["prev_bal"] else None,
                     "Balance change of staying accounts %": (r["stayed_bal_now"] / r["stayed_bal_before"] - 1)
                     if r["stayed_bal_before"] else None,
                     "New accounts": int(r["new_accounts"]), "Balance of new accounts": float(r["new_bal"]),
                     "_o": int(idx)})
    df = pd.DataFrame(rows)
    if not len(df):
        return df, pd.DataFrame()
    df = df.sort_values(["Category", "Group", "_o"]).drop(columns=["_o"])
    summary = []
    for (cat, grp), g in df.groupby(["Category", "Group"]):
        tail = g.tail(36)
        summary.append({"Category": cat, "Group": grp, "Months": int(len(tail)),
                        "Average monthly attrition (accounts) %": tail["Attrition (accounts) %"].mean(),
                        "Average monthly attrition (balance) %": tail["Attrition (balance) %"].mean(),
                        "Worst month attrition (balance) %": tail["Attrition (balance) %"].max(),
                        "Average monthly change of staying accounts %":
                            tail["Balance change of staying accounts %"].mean()})
    return df, pd.DataFrame(summary)


def corr(x, y):
    pairs = [(a, b) for a, b in zip(x, y) if pd.notnull(a) and pd.notnull(b)]
    n = len(pairs)
    if n < 6:
        return None, None, n
    mx = sum(a for a, _ in pairs) / n
    my = sum(b for _, b in pairs) / n
    sxx = sum((a - mx) ** 2 for a, _ in pairs)
    syy = sum((b - my) ** 2 for _, b in pairs)
    sxy = sum((a - mx) * (b - my) for a, b in pairs)
    if not sxx or not syy:
        return None, None, n
    return sxy / math.sqrt(sxx * syy), sxy / sxx, n


def saved_rates():
    """{"YYYY-MM": {"cbr": float|None, "tbill_91": float|None}} as entered on the page."""
    from .models import MarketRate

    out = {}
    for r in MarketRate.objects.all():
        out[r.month.strftime("%Y-%m")] = {"cbr": float(r.cbr) if r.cbr is not None else None,
                                         "tbill_91": float(r.tbill_91) if r.tbill_91 is not None else None}
    return out


def with_market_rates(trend, rates):
    t = trend.copy()
    keys = [d.strftime("%Y-%m") for d in t["Month End"]]
    t["CBR %"] = [(rates.get(k) or {}).get("cbr") for k in keys]
    t["91-day T-bill %"] = [(rates.get(k) or {}).get("tbill_91") for k in keys]
    return t


def rate_sensitivity(trend):
    t = trend.copy()
    t["TD rate change (pts)"] = t["TD rate %"].diff()
    t["CASA rate change (pts)"] = t["CASA rate %"].diff()
    t["CBR change (pts)"] = pd.to_numeric(t["CBR %"], errors="coerce").diff()
    t["T-bill change (pts)"] = pd.to_numeric(t["91-day T-bill %"], errors="coerce").diff()
    rows = []
    for driver, name in (("TD rate change (pts)", "change in TD book rate"),
                         ("CBR change (pts)", "change in CBR"),
                         ("T-bill change (pts)", "change in 91-day T-bill")):
        for lag in (0, 1, 3):
            x = t[driver].shift(lag)
            r, slope, n = corr(list(x), list(t["CASA MoM %"]))
            rows.append({"Measure": "CASA monthly growth vs {}{}".format(
                name, "" if lag == 0 else " {} month(s) earlier".format(lag)),
                "Months": n, "Correlation": r,
                "CASA growth per 1 pt rise %": slope / 100.0 if slope is not None else None,
                "Note": "" if n >= 6 else "fewer than 6 months with this rate - enter rates on the page"})
    r, slope, n = corr(list(t["CASA rate change (pts)"]), list(t["CASA MoM %"]))
    rows.append({"Measure": "CASA monthly growth vs change in CASA rate", "Months": n, "Correlation": r,
                 "CASA growth per 1 pt rise %": slope / 100.0 if slope is not None else None, "Note": ""})
    return pd.DataFrame(rows), t[["Month", "CASA (CA + SA)", "CASA MoM %", "CASA rate %", "TD rate %", "CBR %",
                                  "91-day T-bill %", "CASA rate change (pts)", "TD rate change (pts)",
                                  "CBR change (pts)", "T-bill change (pts)"]]


def _td_row(g, label_, k):
    m, mb = g["matured"].sum(), g["matured_bal"].sum()
    rolled, rb = g["rolled"].sum(), g["rolled_bal"].sum()
    moved, mvb = g["moved"].sum(), g["moved_bal"].sum()
    ob, nb = g["old_bal_rated"].sum(), g["new_bal_rated"].sum()
    return {label_: k, "Matured": int(m), "Matured balance": float(mb),
            "Rolled over (same account)": int(rolled), "Rolled balance": float(rb),
            "Moved to a new account": int(moved), "Moved balance": float(mvb),
            "Rollover rate (count) %": (rolled + moved) / m if m else None,
            "Rollover rate (value) %": (rb + mvb) / mb if mb else None,
            "Rollover rate, same account only (value) %": rb / mb if mb else None,
            "Run-off rate (value) %": 1 - (rb + mvb) / mb if mb else None,
            "Top-ups on rollover": float(g["topup_bal"].sum()),
            "Held, not renewed": int(g["held"].sum()), "Held balance": float(g["held_bal"].sum()),
            "Rate before %": g["old_bal_x_rate"].sum() / ob if ob else None,
            "Rate on rollover %": g["new_bal_x_rate"].sum() / nb if nb else None,
            "Average new term (days)": g["new_term_days"].sum() / rolled if rolled else None}


def _segment_name(c):
    return SEGMENT_NAMES.get(int(c), "Unsegmented") if pd.notnull(c) else "Unsegmented"


def td_view(data, key, label_):
    t = data["td"]
    ends = data["ends"]
    sort = None
    if key == "idx":
        t = t.assign(Month=t["idx"].map(lambda i: label(ends, i)), _o=t["idx"])
        key, sort = "Month", "_o"
    elif key == "segment_code":
        t = t.assign(Segment=t["segment_code"].map(_segment_name))
        key = "Segment"
    rows = []
    for k, g in t.groupby(key):
        r = _td_row(g, label_, k)
        if sort:
            r["_o"] = g[sort].iloc[0]
        rows.append(r)
    df = pd.DataFrame(rows)
    if sort and len(df):
        df = df.sort_values("_o").drop(columns=["_o"])
    elif len(df):
        df = df.sort_values("Matured balance", ascending=False)
    if len(df):
        df = pd.concat([df, pd.DataFrame([_td_row(t, label_, "Total")])], ignore_index=True)
    return df


TENOR_ORDER = ["1 month or less", "1 - 3 months", "3 - 6 months", "6 - 12 months", "Over 12 months", "Unknown"]


def td_cross(data, by):
    """Rollover by tenor AND a second dimension ("grp" or "segment")."""
    t = data["td"]
    if by == "segment":
        t = t.assign(Segment=t["segment_code"].map(_segment_name))
        col, name = "Segment", "Segment"
    else:
        t = t.assign(Group=t["grp"])
        col, name = "Group", "Group"
    rows = []
    for (tenor, k), g in t.groupby(["tenor", col]):
        r = _td_row(g, "Tenor", tenor)
        r = dict([("Tenor", tenor), (name, k)] + [(c, v) for c, v in r.items() if c != "Tenor"])
        rows.append(r)
    df = pd.DataFrame(rows)
    if len(df):
        df["_o"] = df["Tenor"].map(lambda x: TENOR_ORDER.index(x) if x in TENOR_ORDER else 99)
        df = df.sort_values(["_o", "Matured balance"], ascending=[True, False]).drop(columns=["_o"])
    return df


def td_rate_environment(by_month, trend):
    m = by_month[by_month["Month"] != "Total"].merge(
        trend[["Month", "TD rate %", "CBR %", "91-day T-bill %"]], on="Month", how="left")
    y = list(m["Rollover rate (value) %"])
    rows = []
    for col, name in (("TD rate %", "TD book rate"), ("CBR %", "CBR"), ("91-day T-bill %", "91-day T-bill")):
        x = pd.to_numeric(m[col], errors="coerce")
        r2, slope2, n2 = corr(list(x), y)
        r, slope, n = corr(list(x.diff()), y)
        note = "" if n2 >= 6 else "fewer than 6 months with this rate - enter rates on the page"
        rows.append({"Measure": "Rollover rate (value) vs {} level".format(name), "Months": n2, "Correlation": r2,
                     "Change in rollover rate per 1 pt %": slope2 / 100.0 if slope2 is not None else None,
                     "Note": note})
        rows.append({"Measure": "Rollover rate (value) vs monthly change in {}".format(name), "Months": n,
                     "Correlation": r,
                     "Change in rollover rate per 1 pt %": slope / 100.0 if slope is not None else None,
                     "Note": note})
    return pd.DataFrame(rows)


def segment_mix(data):
    t = data["totals"]
    last = len(data["ends"]) - 1
    t = t[t["idx"] == last].copy()
    t["Segment"] = t["segment_code"].map(_segment_name)
    p = t.pivot_table(index=["Segment", "grp"], columns="cat", values="bal", aggfunc="sum", fill_value=0)
    p = p.reset_index().rename(columns={"grp": "Group"})
    for c in ("CA", "SA", "CALL", "TD"):
        if c not in p.columns:
            p[c] = 0.0
    p["Total"] = p[["CA", "SA", "CALL", "TD"]].sum(axis=1)
    return p[["Segment", "Group", "CA", "SA", "CALL", "TD", "Total"]].sort_values("Total", ascending=False)


# ---------- words ----------
def _pct(x, digits=1):
    return "n/a" if x is None or (isinstance(x, float) and math.isnan(x)) else "{:.{}%}".format(x, digits)


def _kes(x):
    if x is None:
        return "n/a"
    a = abs(x)
    if a >= 1e9:
        return "KES {:,.2f}bn".format(x / 1e9)
    if a >= 1e6:
        return "KES {:,.1f}m".format(x / 1e6)
    return "KES {:,.0f}".format(x)


def _strength(r):
    a = abs(r)
    return "weak" if a < 0.3 else ("moderate" if a < 0.5 else "strong")


def headline(data, trend, core, td_total):
    ends = data["ends"]
    rows = [("History", "{} month-ends, {} to {}".format(len(ends), ends[0].strftime("%b %Y"),
                                                       ends[-1].strftime("%b %Y"))),
            ("CASA (CA + SA) at {}".format(ends[-1].strftime("%d %b %Y")), _kes(trend["CASA (CA + SA)"].iloc[-1])),
            ("Call deposits", _kes(trend["CALL"].iloc[-1])),
            ("Term deposits", _kes(trend["TD balance"].iloc[-1]))]
    if len(core):
        cb = core["Core balance"].sum()
        tot = core["Balance now"].sum()
        rows.append(("Core share of CASA + call (recommended)", _pct(cb / tot) if tot else "n/a"))
        wam = (core["Core balance"] * core["Behavioural maturity used (years)"]).sum() / cb if cb else None
        rows.append(("Weighted average behavioural maturity of the core",
                     "{:.1f} years".format(wam) if wam else "n/a"))
        avg = core["Behavioural maturity used (years)"].mean()
        rows.append(("Average behavioural maturity (simple, across buckets)", "{:.1f} years".format(avg)))
        for _, r in core.iterrows():
            rows.append(("{} {}: core / maturity".format(r["Category"], r["Group"]),
                         "{:.0%} core, {:.1f} years".format(r["Core recommended %"] or 0,
                                                             r["Behavioural maturity used (years)"])))
    if len(td_total):
        t = td_total[td_total.iloc[:, 0] == "Total"].iloc[0]
        rows.append(("TD maturities in the period", "{:,} ({})".format(int(t["Matured"]), _kes(t["Matured balance"]))))
        rows.append(("TD rollover rate: count / value", "{} / {}".format(
            _pct(t["Rollover rate (count) %"]), _pct(t["Rollover rate (value) %"]))))
        rows.append(("of which moved to a new account number (value)",
                     _pct(t["Moved balance"] / t["Matured balance"]) if t["Matured balance"] else "n/a"))
        rows.append(("TD run-off rate (value)", _pct(t["Run-off rate (value) %"])))
    return [[a, b] for a, b in rows]


def kpis(data, trend, core, td_total):
    from .sheets import kpi

    ends = data["ends"]
    last, first = trend.iloc[-1], trend.iloc[0]
    casa, call, td = last["CASA (CA + SA)"], last["CALL"], last["TD balance"]
    growth = casa / first["CASA (CA + SA)"] - 1 if first["CASA (CA + SA)"] else None
    out = [kpi("Total deposits", casa + call + td, "kes",
               "CASA {}, call {}, term {}".format(_kes(casa), _kes(call), _kes(td))),
           kpi("CASA", casa, "kes", "{} since {}".format(_pct(growth), ends[0].strftime("%b %Y"))
               if growth is not None else None)]
    if len(core):
        cb, tot = core["Core balance"].sum(), core["Balance now"].sum()
        wam = (core["Core balance"] * core["Behavioural maturity used (years)"]).sum() / cb if cb else None
        out.append(kpi("Core share of CASA + call", cb / tot if tot else None, "pct",
                       "{} core, BCBS-capped".format(_kes(cb))))
        out.append(kpi("Behavioural maturity of the core", wam, "years", "balance-weighted"))
    if len(td_total):
        t = td_total[td_total.iloc[:, 0] == "Total"].iloc[0]
        out.append(kpi("TD rollover (value)", t["Rollover rate (value) %"], "pct",
                       "{:,} maturities, {} by count".format(int(t["Matured"]), _pct(t["Rollover rate (count) %"]))))
        out.append(kpi("TD run-off (value)", t["Run-off rate (value) %"], "pct",
                       "{} re-placed on a new account".format(
                           _pct(t["Moved balance"] / t["Matured balance"]) if t["Matured balance"] else "n/a")))
    return out


def core_chart(core):
    return [{"name": "{} {}".format(r["Category"], r["Group"]), "core": r["Core recommended %"],
             "measured": r["Core measured %"], "years": r["Behavioural maturity used (years)"],
             "balance": r["Balance now"], "set_by": r["Core set by"]} for _, r in core.iterrows()]


def observations(data, trend, core, ret_sum, td_total, td_group, td_tenor, td_size, sens, rate_env):
    """Statements of what the figures show - each one read off a table on
    this page, none added from outside it."""
    out = []
    ends = data["ends"]
    first, last = trend.iloc[0], trend.iloc[-1]
    if first["CASA (CA + SA)"]:
        months = len(trend) - 1
        growth = last["CASA (CA + SA)"] / first["CASA (CA + SA)"] - 1
        out.append("CASA moved from {} at {} to {} at {} ({} over {} months).".format(
            _kes(first["CASA (CA + SA)"]), ends[0].strftime("%b %Y"), _kes(last["CASA (CA + SA)"]),
            ends[-1].strftime("%b %Y"), _pct(growth), months))
    falls = trend["CASA MoM %"].dropna()
    if len(falls):
        worst = trend.loc[falls.idxmin()]
        out.append("The largest one-month fall in CASA was {} in {}.".format(_pct(worst["CASA MoM %"]),
                                                                           worst["Month"]))
    if len(core):
        cb, tot = core["Core balance"].sum(), core["Balance now"].sum()
        wam = (core["Core balance"] * core["Behavioural maturity used (years)"]).sum() / cb if cb else None
        out.append("{} of CASA and call deposits ({}) is assessed as core, with a balance-weighted behavioural "
                   "maturity of {:.1f} years; the remaining {} is non-core and placed overnight - 1 month."
                   .format(_pct(cb / tot) if tot else "n/a", _kes(cb), wam or 0, _kes(tot - cb)))
        capped = core[core["Core set by"] == "BCBS cap"]
        if len(capped):
            out.append("The BCBS cap, not the bank's own history, sets the core share for: {} - the measured "
                       "core is higher than the cap allows.".format(
                           ", ".join("{} {} (measured {})".format(r["Category"], r["Group"],
                                                                  _pct(r["Core measured %"]))
                                     for _, r in capped.iterrows())))
        measured = core[core["Core set by"] == "measured"]
        if len(measured):
            out.append("The bank's own history sets the core share below the cap for: {}.".format(
                ", ".join("{} {} ({})".format(r["Category"], r["Group"], _pct(r["Core recommended %"]))
                          for _, r in measured.iterrows())))
        mcap = core[core["Maturity set by"] == "BCBS cap"]
        if len(mcap):
            out.append("Behavioural maturity is at the BCBS cap (measured decay would allow longer) for: {}."
                       .format(", ".join("{} {}".format(r["Category"], r["Group"]) for _, r in mcap.iterrows())))
    if len(ret_sum):
        top = ret_sum.sort_values("Average monthly attrition (balance) %", ascending=False).iloc[0]
        out.append("Highest balance attrition (accounts closed or emptied): {} {} at {} a month on average over "
                   "the last {} months, worst month {}.".format(
                       top["Category"], top["Group"], _pct(top["Average monthly attrition (balance) %"], 2),
                       int(top["Months"]), _pct(top["Worst month attrition (balance) %"], 2)))
    if len(td_total):
        t = td_total[td_total.iloc[:, 0] == "Total"].iloc[0]
        out.append("Of {} in term deposits that matured, {} was rolled over (value) and {} ran off. {} of the "
                   "matured value was re-placed under a new account number - counted as rolled over here, and as "
                   "a withdrawal if accounts are only matched by number.".format(
                       _kes(t["Matured balance"]), _pct(t["Rollover rate (value) %"]),
                       _pct(t["Run-off rate (value) %"]),
                       _pct(t["Moved balance"] / t["Matured balance"]) if t["Matured balance"] else "n/a"))
        if t["Rate before %"] is not None and t["Rate on rollover %"] is not None:
            out.append("Deposits rolled over on the same account moved from {:.2f}% before maturity to {:.2f}% "
                       "after.".format(t["Rate before %"], t["Rate on rollover %"]))

    def extremes(df, col, what):
        d = df[(df.iloc[:, 0] != "Total") & (df["Matured"] >= MIN_MATURITIES_FOR_OBSERVATION)]
        if len(d) < 2:
            return
        lo = d.loc[d["Rollover rate (value) %"].idxmin()]
        hi = d.loc[d["Rollover rate (value) %"].idxmax()]
        out.append("By {}: highest rollover {} ({}), lowest {} ({}) - rows with at least {} maturities.".format(
            what, hi[col], _pct(hi["Rollover rate (value) %"]), lo[col], _pct(lo["Rollover rate (value) %"]),
            MIN_MATURITIES_FOR_OBSERVATION))

    extremes(td_tenor, "Tenor", "tenor")
    extremes(td_group, "Group", "customer group")
    extremes(td_size, "Size", "deposit size")
    for df in (sens, rate_env):
        for _, r in df.iterrows():
            if r["Correlation"] is None or (isinstance(r["Correlation"], float) and math.isnan(r["Correlation"])):
                continue
            if "earlier" in str(r["Measure"]) or "CASA rate" in str(r["Measure"]):
                continue
            out.append("{}: correlation {:.2f} over {} months ({}).".format(
                r["Measure"], r["Correlation"], int(r["Months"]), _strength(r["Correlation"])))
    if not any("CBR" in str(m) for m in sens.loc[sens["Months"] >= 6, "Measure"]):
        out.append("Fewer than 6 months of CBR are available, so sensitivity to the CBR is not measured. The CBR is "
                   "not in the warehouse; the 91-day T-bill comes from Treasury's monthly rates file from Sep 2026. "
                   "Earlier months are entered under Market rates and the next run measures against them.")
    return out


def recommendations(core, td_tenor):
    """-> DataFrame: Parameter, Share %, Years, Basis (a row fills one of the
    two value columns)."""
    rows = []
    for _, r in core.iterrows():
        rows.append({"Parameter": "Core share - {} {}".format(r["Category"], r["Group"]),
                     "Share %": r["Core recommended %"], "Years": None,
                     "Basis": "lower of volatility and 12-month minimum measures, capped by BCBS ({})".format(
                         r["Core set by"])})
        rows.append({"Parameter": "Behavioural maturity of the core - {} {}".format(r["Category"], r["Group"]),
                     "Share %": None, "Years": r["Behavioural maturity used (years)"],
                     "Basis": "1 / worst static-pool decay, capped by BCBS ({})".format(r["Maturity set by"])})
    for _, r in td_tenor[td_tenor["Tenor"] != "Total"].iterrows():
        rows.append({"Parameter": "TD rollover rate (value) - {}".format(r["Tenor"]),
                     "Share %": r["Rollover rate (value) %"], "Years": None,
                     "Basis": "{:,} maturities over the period, same account plus new account".format(
                         int(r["Matured"]))})
    tot = td_tenor[td_tenor["Tenor"] == "Total"]
    if len(tot):
        rows.append({"Parameter": "TD run-off rate (value) - all tenors",
                     "Share %": tot.iloc[0]["Run-off rate (value) %"], "Years": None,
                     "Basis": "1 - rolled over / matured, whole period"})
    return pd.DataFrame(rows, columns=["Parameter", "Share %", "Years", "Basis"])


METHOD = [
    ("Data", "delta.gold_db.eom_deposits (Profits deposit snapshots), last balance date of each complete month."),
    ("Balance", "EURO_BOOK_BAL + ACCR_CR_INTER_LC (KES), positive balances only, as the CEO deposit query less its "
                "trade cash-margin adjustments."),
    ("Categories", "CA and SA = the CEO query's product lists; its FD list split into CALL (no maturity) and TD."),
    ("Exclusions", "The CEO query's internal products and accounts."),
    ("Retail / wholesale", "Retail = MASS, STANDARD, VIRTUAL, ULTIMATE, STAFF, DIASPORA, NON RESIDENT KENYANS, "
                           "DIASPORA PERSONAL/ULTIMATE BANKING; all else wholesale."),
    ("Segment", "customer_category BUSISEG today: the deposit snapshots carry no segment of their own."),
    ("Core by volatility", "1 - the worst 12-month fall at the 1st percentile of rolling 12-month changes."),
    ("Core by minimum", "Lowest month-end balance of the last 12 months / today's balance."),
    ("Core recommended", "The lower of the two, capped by BCBS IRRBB (2016): retail transactional 90%, retail "
                         "non-transactional 70%, wholesale 50%."),
    ("Behavioural maturity", "Static pools (accounts with a balance each December) followed forward; monthly decay "
                             "= worst 1 - (retained)^(1/k), k = 12/24/36; average life = 1/decay, capped at 5 / 4.5 / "
                             "4 years (BCBS)."),
    ("Maturity profile", "Non-core in overnight - 1 month; core slotted by survival (1 - decay)^t."),
    ("Rate sensitivity", "Correlation of monthly CASA growth with changes in the TD book rate, and in CBR and the "
                         "91-day T-bill as entered on the page."),
    ("TD maturity", "A TD with a balance at a month-end whose expiry falls before the next month-end."),
    ("Rolled over", "Same account with a later expiry at the next month-end; value rolled = min(new, old) balance."),
    ("Moved to a new account", "Gone at the next month-end, and the same customer has a new TD starting within "
                               "{} days before to {} days after the old expiry; value = old balance, scaled down when "
                               "the new TDs are smaller.".format(NEW_ACCOUNT_DAYS_BEFORE, NEW_ACCOUNT_DAYS_AFTER)),
    ("Run-off", "1 - (value rolled + value moved) / matured balance."),
    ("Limits", "Monthly snapshots: a TD renewed twice inside one month shows once."),
]

DATA_REQUIREMENTS = [
    ("Deposit balances, products, rates, start and expiry dates", "In the warehouse (eom_deposits)",
     "Month-ends from Jan 2016; the analysis uses the last 60."),
    ("Customer segment", "In the warehouse (customer_category BUSISEG)", "Today's segment only - no history kept."),
    ("Central Bank Rate by month", "Not in the warehouse", "Entered on this page (Market rates)."),
    ("91-day Treasury bill rate by month", "Treasury's KES AND SOFR RATES file (lake, from Sep 2026)",
     "Read automatically; months before the file, or a different figure, are entered on this page."),
    ("Daily TD placements and withdrawals", "Not used", "Monthly snapshots suffice for monthly run-off; a TD "
                                                         "renewed twice inside one month shows once."),
]


def _kinds(frame):
    levels = {"CASA rate %", "TD rate %", "Rate before %", "Rate on rollover %", "CBR %", "91-day T-bill %"}
    out = {}
    for c in frame.columns:
        if c in levels or "(pts)" in c or c == "Correlation" or "months)" in c or "(years)" in c or "(days)" in c:
            out[c] = "dec"
        elif c.endswith("%") or c == "Worst 12-month fall (1st percentile)":
            out[c] = "pct"
    return out


def S(key, name, heading, frame):
    return sheet(key, name, heading, frame, kinds=_kinds(frame))


def build(data, rates=None):
    from django.utils import timezone

    rates = rates or {}
    trend = with_market_rates(casa_trend(data), rates)
    core, profile, pools = core_analysis(data)
    ret, ret_sum = retention(data)
    sens, sens_data = rate_sensitivity(trend)
    td_month = td_view(data, "idx", "Month")
    td_tenor = td_view(data, "tenor", "Tenor")
    td_group = td_view(data, "grp", "Group")
    td_size = td_view(data, "size_band", "Size")
    rate_env = td_rate_environment(td_month, trend)
    renew = data["renewals"].rename(columns={"renewals": "Renewals", "grp": "Group", "accounts": "Accounts",
                                             "bal": "Balance"})
    ends = data["ends"]
    rec_sheet = sheet("recommended", "Recommended Parameters", "Recommended behavioural parameters for ALM / IRRBB",
                      recommendations(core, td_tenor), kinds={"Share %": "pct", "Years": "dec", "Basis": "text",
                                                              "Parameter": "text"})
    sheets = [
        rec_sheet,
        S("casa_trend", "CASA Trend", "Month-end balances, accounts and balance-weighted rates", trend),
        S("segment_mix", "Segment Mix", "Balances by segment at the latest month-end", segment_mix(data)),
        S("core", "Core and Maturity", "Core / non-core and behavioural maturity by category and group", core),
        S("profile", "Maturity Profile", "Behavioural maturity profile of CASA and call (KES)", profile),
        S("pools", "Static Pools", "Balance retained by the accounts holding a balance each December", pools),
        S("retention_summary", "Retention Summary", "Average monthly attrition, last 36 months", ret_sum),
        S("retention", "Retention Monthly", "Accounts closed or emptied and new accounts, every month", ret),
        S("sensitivity", "Rate Sensitivity", "CASA growth against interest-rate changes", sens),
        S("rate_data", "Rate Data", "Monthly CASA growth and the rates used for the sensitivity", sens_data),
        S("td_month", "TD by Month", "Term deposit maturities, rollover and run-off by month", td_month),
        S("td_tenor", "TD by Tenor", "By original tenor (start to expiry)", td_tenor),
        S("td_tenor_group", "TD Tenor x Group", "By tenor and customer group together", td_cross(data, "grp")),
        S("td_tenor_segment", "TD Tenor x Segment", "By tenor and customer segment together",
          td_cross(data, "segment")),
        S("td_segment", "TD by Segment", "By customer segment", td_view(data, "segment_code", "Segment")),
        S("td_group", "TD by Group", "Retail and wholesale", td_group),
        S("td_size", "TD by Size", "By deposit size (KES)", td_size),
        S("td_rate", "TD by Rate", "By interest rate before maturity", td_view(data, "rate_band", "Rate band")),
        S("td_currency", "TD by Currency", "By currency", td_view(data, "ccy", "Currency")),
        S("td_rate_env", "TD Rate Environment", "Rollover against the rate environment", rate_env),
        S("td_renewals", "TD Renewal Counts", "Times renewed, term deposits on the latest book", renew),
        S("method", "Method", "How every figure is counted", pd.DataFrame(METHOD, columns=["Term", "Meaning"])),
        S("data_requirements", "Data Requirements", "What the analysis needs and where it comes from",
          pd.DataFrame(DATA_REQUIREMENTS, columns=["Data", "Where", "Note"])),
    ]
    return {
        "meta": {"computed_at": timezone.now().isoformat(timespec="seconds"),
                 "source": "delta.gold_db.eom_deposits (Profits month-end deposit snapshots)",
                 "period": "{} to {} ({} month-ends)".format(ends[0].isoformat(), ends[-1].isoformat(), len(ends)),
                 "latest_month_end": ends[-1].isoformat(),
                 "months": [d.strftime("%Y-%m") for d in ends],
                 "market_rate_months": sum(1 for v in rates.values() if v.get("cbr") is not None
                                           or v.get("tbill_91") is not None)},
        "summary": headline(data, trend, core, td_tenor),
        "kpis": kpis(data, trend, core, td_tenor),
        "observations": observations(data, trend, core, ret_sum, td_tenor, td_group, td_tenor, td_size, sens,
                                     rate_env),
        "charts": {
            "casa": [{"month": r["Month"], "ca": r["CA"], "sa": r["SA"], "call": r["CALL"], "td": r["TD balance"]}
                     for _, r in trend.iterrows()],
            "rollover": [{"month": r["Month"], "rollover": r["Rollover rate (value) %"],
                          "runoff": r["Run-off rate (value) %"]}
                         for _, r in td_month[td_month["Month"] != "Total"].iterrows()],
            "core": core_chart(core) if len(core) else [],
            "tenor": [{"tenor": r["Tenor"], "rollover": r["Rollover rate (value) %"],
                       "runoff": r["Run-off rate (value) %"], "matured": r["Matured balance"]}
                      for _, r in td_tenor[td_tenor["Tenor"] != "Total"].iterrows()],
        },
        "sheets": sheets,
    }


#: Treasury's monthly "KES AND SOFR RATES" file, loaded to the lake (first one:
#: 30 Sep 2026). Its 91-day KES yield fills the T-bill for a month nobody typed.
TREASURY_SQL = """
SELECT report_date, kes_ytm FROM delta.gold_db.kes_and_sofr_rates
WHERE TRIM(kes_tenor) = '91 D' AND kes_ytm IS NOT NULL
"""


def treasury_rates(fetch):
    """{"YYYY-MM": 91-day yield in %} from the Treasury file; {} if unreadable."""
    try:
        t = fetch(TREASURY_SQL)
    except Exception:  # noqa: BLE001 - an extra source, never the run
        return {}
    out = {}
    for _, r in t.sort_values("report_date").iterrows():
        out[pd.Timestamp(r["report_date"]).strftime("%Y-%m")] = round(float(r["kes_ytm"]) * 100, 3)
    return out


#: The CBR as core banking applies it. Since December 2025 the bank prices its
#: risk-based loans off a Profits base rate named "CBR-RBCP BASE ..." (BRATE
#: 40032, "CBR-RBCP BASE FEB 2026 8.75%" when checked on 17 Dec 2026); every
#: loan on it carries the base's value in eom_loans.base_spread, day by day:
#: 9.25 on 11 Dec 2025, 9.00 from 22 Dec 2025, 8.75 from 19 Feb 2026. A month's
#: CBR is the value on its last snapshot day, and only when every loan on such
#: a base agrees that day. Before December 2025 no base followed the CBR
#: (40004 stopped at 9.0/9.5 after 2019, 40006 moved to the bank's own rates),
#: so those months stay as typed.
PROFITS_CBR_SQL = """
WITH b AS (
    SELECT DISTINCT CAST(serial_num AS INTEGER) AS code
    FROM delta.gold_db.generic_detail
    WHERE TRIM(fk_generic_headpar) = 'BRATE' AND UPPER(TRIM(description)) LIKE 'CBR-RBCP%'
),
d AS (
    SELECT l.eom_date, MIN(l.base_spread) AS lo, MAX(l.base_spread) AS hi, COUNT(*) AS loans
    FROM delta.gold_db.eom_loans l
    JOIN b ON b.code = CAST(l.fk_base_ratefk_gd AS INTEGER)
    WHERE l.partition_year >= 2025 AND l.lc_gross_total > 0
    GROUP BY l.eom_date
)
SELECT date_format(eom_date, '%Y-%m') AS month, max(eom_date) AS as_of,
       max_by(lo, eom_date) AS lo, max_by(hi, eom_date) AS hi, max_by(loans, eom_date) AS loans
FROM d
GROUP BY 1
"""


def profits_cbr(fetch):
    """{"YYYY-MM": CBR in %} from core banking's CBR-linked base; {} if unreadable."""
    try:
        t = fetch(PROFITS_CBR_SQL)
    except Exception:  # noqa: BLE001 - an extra source, never the run
        return {}
    out = {}
    for _, r in t.iterrows():
        lo, hi = r["lo"], r["hi"]
        if lo is None or hi is None or pd.isna(lo) or pd.isna(hi) or float(lo) != float(hi):
            continue
        out[str(r["month"])] = round(float(hi), 3)
    return dict(sorted(out.items()))


def merged_rates(typed, treasury, cbr=None):
    """Typed rates win; the Treasury file fills a T-bill left blank, core
    banking a CBR left blank."""
    out = {k: dict(v) for k, v in (typed or {}).items()}
    for month, tb in treasury.items():
        row = out.setdefault(month, {"cbr": None, "tbill_91": None})
        if row.get("tbill_91") is None:
            row["tbill_91"] = tb
    for month, rate in (cbr or {}).items():
        row = out.setdefault(month, {"cbr": None, "tbill_91": None})
        if row.get("cbr") is None:
            row["cbr"] = rate
    return out


def run(fetch, months=60, rates=None):
    treasury = treasury_rates(fetch)
    cbr = profits_cbr(fetch)
    result = build(load(fetch, months), rates=merged_rates(rates, treasury, cbr))
    result["meta"]["treasury_91d"] = treasury
    result["meta"]["profits_cbr"] = cbr
    return result
