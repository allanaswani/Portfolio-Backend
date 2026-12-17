"""Where the Asset Finance desk's figures come from, read live.

* The book - core banking (Profits) daily loan snapshots, delta.gold_db.eom_loans:
  the products, balances and segments of the etls asset_finance_report.py
  that goes to the desk every Monday, plus each account's days overdue,
  bank grade, next instalment date and collector. (Profits' recovery fields -
  arrears date, 90/40-day notices, auctioneer, auction date - and the loan
  officer, salesperson and instalment amount were empty on every Asset
  Finance loan on 17 Dec 2026, so they are not read.)
* The pipeline - iApply's trail, iapply_loan_tat in this backend's database
  (a row per application per status change; see pipeline.py).
* The assets - iApply's application master in the lake
  (delta.bronze_db.b_cr_lamast, loaded every night): the asset-finance
  description and price an application was captured with.
"""
from __future__ import annotations

#: The ASSET_FINANCE products of the etls asset_tracking_report.py, as the
#: emailed Asset Finance report counts them.
AF_PRODUCTS = {
    40005: "ASSET FINANCE",
    40020: "STAFF VEHICLE",
    40075: "ASSET FINANCE - PURCHASE LOAN",
    40076: "ASSET FINANCE - LOG BOOK LOAN",
}
AF_IDS = ", ".join(str(p) for p in sorted(AF_PRODUCTS))

#: The CEO loan book's segment rule (etls avg_loan_balance_report.py, which
#: asset_finance_report.py imports), copied so this page shows the segments
#: of the emailed workbook: these customers take no BUSISEG segment.
EXCLUDED_IDS = """145863, 197033, 138414, 192837, 192860, 192957, 192573, 166153, 192875, 192951, 192963, 174236,
185531, 192965, 192151, 185129, 193811, 172974, 207505, 185695, 206303, 189178, 190103, 202526, 151102, 198375,
73352, 153267, 111132, 135175, 204315, 167300, 135268, 165245, 172975, 173907, 172634, 176712, 178778, 182697,
182620, 185175, 179233, 187928, 188614, 180011, 179570, 190938, 190919, 189726, 188290, 191354, 571, 1170, 1058,
634, 516, 1008, 1767, 1790, 1996, 2968, 3886, 4905, 5532, 5662, 6016, 6252, 1048, 8109, 8241, 8348, 8427, 10428,
10487, 13509, 14060, 14109, 14493, 14706, 16942, 17012, 17063, 17104, 17182, 17256, 17269, 17762, 17847, 18368,
18394, 18586, 18712, 19017, 19092, 19167, 19660, 20960, 20994, 21079, 21976, 22129, 22412, 22752, 23004, 23128,
23172, 23628, 23943, 24023, 24059, 24506, 24839, 25698, 25930, 26069, 26090, 26263, 26383, 26745, 27308, 27382,
27566, 27957, 28377, 28707, 28754, 28996, 29392, 29539, 29983, 30060, 30096, 35822, 35835, 36031, 36382, 36694,
36974, 36994, 37004, 22473, 37221, 37297, 37335, 37445, 37597, 33825, 27322, 24479, 38455, 15902, 17825, 38082,
37659, 13433, 2709, 39303, 41051, 38354, 39113, 25724, 9547, 9492, 9612, 9564, 9609, 9549, 85693, 91102, 45602,
13944, 100393, 88991, 101457, 99645, 102496, 101349, 108134, 93767, 108170, 105823, 107959, 111204, 108264,
58707, 50219, 117183, 117418, 121623, 105458, 121590, 121962, 121586, 122273, 98746, 120633, 123363, 120938,
49189, 116102, 121562, 123225, 127177, 125421, 24241, 91747, 123780, 108154, 110385, 129439, 129350, 111572,
130372, 133173, 118105, 92580, 132176, 132671, 132231, 129201, 129014, 135005, 136693, 131944, 116646, 128885,
132619, 126010, 94253, 90313, 140828, 144705, 147310, 149382, 148681, 151099, 141694, 121517, 150225, 151695,
151358, 149331, 143162, 129833, 150894, 152017, 138094, 154162, 145486, 139035, 156308, 151777, 149057, 149398,
153974, 168983, 165947, 161866, 155912, 155892, 156077, 144904, 164653, 167845, 145160, 151416, 161150, 174174,
168062, 175776, 168316, 165628, 159791, 179349, 160468, 146162, 175933, 121980, 188832, 146638, 164224, 167654,
185407"""

SEGMENTS = """
    CASE
        WHEN s.segment_name IS NULL THEN 'Un_Segmented'
        WHEN s.segment_name = 1 THEN 'INSTITUTIONAL BANKING'
        WHEN s.segment_name = 2 THEN 'PROJECT FINANCE'
        WHEN s.segment_name = 3 THEN 'SCHEME'
        WHEN s.segment_name = 4 THEN 'LARGE ENTERPRISES'
        WHEN s.segment_name = 5 THEN 'MEDIUM ENTERPRISES'
        WHEN s.segment_name = 6 THEN 'SMALL ENTERPRISES'
        WHEN s.segment_name = 7 THEN 'ULTIMATE'
        WHEN s.segment_name = 8 THEN 'STANDARD'
        WHEN s.segment_name = 9 THEN 'MASS'
        WHEN s.segment_name = 10 THEN 'VIRTUAL'
        WHEN s.segment_name = 11 THEN 'INTERNAL ACCOUNTS'
        WHEN s.segment_name = 12 THEN 'FINANCIAL INSTITUTIONS'
        WHEN s.segment_name = 13 THEN 'STAFF'
        WHEN s.segment_name = 14 THEN 'DIASPORA'
        WHEN s.segment_name = 15 THEN 'IB NON PUBLIC SECTOR'
        WHEN s.segment_name = 16 THEN 'GLOBAL MARKETS'
        WHEN s.segment_name = 17 THEN 'NON RESIDENT KENYANS'
        WHEN s.segment_name = 18 THEN 'DIASPORA PERSONAL BANKING'
        WHEN s.segment_name = 19 THEN 'DIASPORA ULTIMATE BANKING'
        WHEN s.segment_name = 20 THEN 'DIASPORA BUSINESS BANKING'
        ELSE 'UNKNOWN'
    END"""


def _d(col):
    """A date column, blank where Profits holds a year-0000 style placeholder."""
    return f"CASE WHEN year({col}) > 1990 THEN {col} END"


#: Every Asset Finance account with a balance on the latest snapshot day (up
#: to the bank's previous business date), the last day of the previous month
#: or the last day of the previous year - asset_finance_report.py's BOOK_SQL
#: with the latest day's arrears, grade, instalment and recovery fields.
BOOK_SQL = """
WITH params AS (
    SELECT previous_date AS prev_date FROM delta.gold_db.bank_parameters
),
d AS (
    SELECT
        MAX(CASE WHEN la.partition_year = year(p.prev_date) AND la.eom_date <= p.prev_date
                 THEN la.eom_date END) AS d_now,
        MAX(CASE WHEN la.eom_date < date_trunc('month', p.prev_date)
                 THEN la.eom_date END) AS d_mon,
        MAX(CASE WHEN la.partition_year = year(p.prev_date) - 1
                 THEN la.eom_date END) AS d_ye
    FROM delta.gold_db.eom_loans la CROSS JOIN params p
    WHERE la.partition_year IN (year(p.prev_date) - 1, year(p.prev_date))
),
seg AS (
    SELECT fk_customercust_id AS cif, MAX(fk_generic_detaser) AS segment_name
    FROM delta.gold_db.customer_category
    WHERE TRIM(fk_categorycategor) = 'BUSISEG'
      AND fk_customercust_id NOT IN ({excluded})
    GROUP BY fk_customercust_id
),
base AS (
    SELECT la.*, d.d_now, d.d_mon, d.d_ye
    FROM delta.gold_db.eom_loans la CROSS JOIN d
    WHERE la.partition_year IN (year(d.d_ye), year(d.d_now))
      AND la.eom_date IN (d.d_now, d.d_mon, d.d_ye)
      AND try_cast(la.id_product AS INTEGER) IN ({af_ids})
      AND la.lc_gross_total > 0
),
acc AS (
    SELECT TRIM(account_number) AS account,
           max_by(cust_id, eom_date) AS cust_id,
           max_by(TRIM(customer_name), eom_date) AS customer_name,
           max_by(id_product, eom_date) AS id_product,
           max_by(TRIM(product_desc), eom_date) AS product_desc,
           max_by(monotoring_unit, eom_date) AS brn_code,
           max_by(TRIM(unit_name), eom_date) AS branch,
           max_by(TRIM(currency), eom_date) AS currency,
           SUM(CASE WHEN eom_date = d_now THEN lc_gross_total ELSE 0 END) AS bal_now,
           SUM(CASE WHEN eom_date = d_mon THEN lc_gross_total ELSE 0 END) AS bal_mon,
           SUM(CASE WHEN eom_date = d_ye THEN lc_gross_total ELSE 0 END) AS bal_ye,
           MAX(CASE WHEN eom_date = d_now THEN overdue_days END) AS dpd,
           MAX(CASE WHEN eom_date = d_now THEN try_cast(final_sub_class AS INTEGER) END) AS grade,
           MAX(CASE WHEN eom_date = d_now THEN NULLIF(TRIM(final_class_name), '') END) AS grade_name,
           MAX(CASE WHEN eom_date = d_now THEN try_cast(loan_status AS INTEGER) END) AS loan_status,
           MAX(CASE WHEN eom_date = d_now THEN {next_due} END) AS next_due,
           MAX(CASE WHEN eom_date = d_now THEN {first_dd} END) AS first_drawdown,
           MAX(CASE WHEN eom_date = d_now THEN drawdown_fst_amn END) AS first_drawdown_amount,
           MAX(CASE WHEN eom_date = d_now THEN NULLIF(TRIM(delay_officer_name), '') END) AS collector,
           MAX(d_now) AS d_now, MAX(d_mon) AS d_mon, MAX(d_ye) AS d_ye
    FROM base
    GROUP BY 1
)
SELECT
    a.account,
    CAST(a.cust_id AS BIGINT) AS cust_id,
    a.customer_name,
    CAST(a.id_product AS INTEGER) AS prod_id,
    a.product_desc,
    CAST(a.brn_code AS INTEGER) AS brn_code,
    a.branch,
    CASE WHEN a.currency = 'KES' THEN 'LCY' ELSE 'FCY' END AS ccy,
    CASE WHEN ltrim(a.account, '0') = '630000378' THEN 'MEDIUM ENTERPRISES' ELSE {segments} END AS segment,
    a.bal_ye, a.bal_mon, a.bal_now, a.dpd, a.grade, a.grade_name, a.loan_status,
    a.next_due, a.first_drawdown, a.first_drawdown_amount, a.collector, a.d_ye, a.d_mon, a.d_now
FROM acc a
LEFT JOIN seg s ON s.cif = a.cust_id
""".format(excluded=EXCLUDED_IDS, af_ids=AF_IDS, segments=SEGMENTS,
           next_due=_d("install_next_dt"), first_dd=_d("drawdown_fst_dt"))

#: The book on the last snapshot day of every month from January two years
#: back (the current month's being the latest day), by product: balance, accounts,
#: balance in arrears, 30+ and 90+ days overdue (90+ includes written off,
#: loan status 4), and graded NPL (bank grade 3-5).
TREND_SQL = """
WITH me AS (
    SELECT MAX(eom_date) AS d
    FROM delta.gold_db.eom_loans
    WHERE partition_year >= year(current_date) - 2
      AND eom_date <= (SELECT previous_date FROM delta.gold_db.bank_parameters)
    GROUP BY year(eom_date), month(eom_date)
)
SELECT l.eom_date AS day, CAST(try_cast(l.id_product AS INTEGER) AS INTEGER) AS prod_id,
       COUNT(DISTINCT TRIM(l.account_number)) AS accounts,
       SUM(l.lc_gross_total) AS balance,
       SUM(CASE WHEN l.overdue_days > 0 THEN l.lc_gross_total ELSE 0 END) AS in_arrears,
       SUM(CASE WHEN l.overdue_days > 30 THEN l.lc_gross_total ELSE 0 END) AS dpd30,
       SUM(CASE WHEN l.overdue_days > 90 OR try_cast(l.loan_status AS INTEGER) = 4
                THEN l.lc_gross_total ELSE 0 END) AS dpd90,
       SUM(CASE WHEN try_cast(l.final_sub_class AS INTEGER) BETWEEN 3 AND 5
                THEN l.lc_gross_total ELSE 0 END) AS npl
FROM delta.gold_db.eom_loans l
JOIN me ON l.eom_date = me.d
WHERE l.partition_year >= year(current_date) - 2
  AND try_cast(l.id_product AS INTEGER) IN ({af_ids})
  AND l.lc_gross_total > 0
GROUP BY 1, 2
""".format(af_ids=AF_IDS)

#: New Asset Finance loans by the month of their first drawdown (Profits),
#: from 24 months back: one row per account, its first drawdown and amount.
DRAWDOWNS_SQL = """
SELECT TRIM(account_number) AS account,
       max_by(CAST(try_cast(id_product AS INTEGER) AS INTEGER), eom_date) AS prod_id,
       max_by(TRIM(unit_name), eom_date) AS branch,
       MIN({first_dd}) AS first_drawdown,
       MAX(drawdown_fst_amn) AS amount
FROM delta.gold_db.eom_loans
WHERE partition_year >= year(current_date) - 3
  AND try_cast(id_product AS INTEGER) IN ({af_ids})
GROUP BY 1
HAVING MIN({first_dd}) >= date_add('month', -24, date_trunc('month', current_date))
""".format(af_ids=AF_IDS, first_dd=_d("drawdown_fst_dt"))

#: iApply's application master, newest load of each application: what the
#: asset was (la_afdesc), its price (la_totprem), the amounts, the agent
#: (dealerid - the ISA agent code) and the Profits loan account once booked.
ASSETS_SQL = """
WITH l AS (
    SELECT *, row_number() OVER (PARTITION BY la_id ORDER BY etl_load_ts DESC) AS rn
    FROM delta.bronze_db.b_cr_lamast
    WHERE try_cast(TRIM(CAST(la_produ AS varchar)) AS DOUBLE) IN ({af_ids})
)
SELECT TRIM(CAST(la_id AS varchar)) AS application,
       CAST(la_date AT TIME ZONE 'Africa/Nairobi' AS date) AS applied_on,
       CAST(try_cast(TRIM(CAST(la_produ AS varchar)) AS DOUBLE) AS INTEGER) AS prod_id,
       try_cast(TRIM(CAST(la_branc AS varchar)) AS DOUBLE) AS brn_code,
       NULLIF(TRIM(CAST(la_afdesc AS varchar)), '') AS asset,
       try_cast(CAST(la_totprem AS varchar) AS DOUBLE) AS asset_price,
       try_cast(CAST(la_reqamt AS varchar) AS DOUBLE) AS requested,
       try_cast(CAST(la_appamt AS varchar) AS DOUBLE) AS approved,
       try_cast(CAST(disb_amount AS varchar) AS DOUBLE) AS disbursed,
       NULLIF(TRIM(CAST(dealerid AS varchar)), '') AS agent,
       NULLIF(NULLIF(TRIM(CAST(gr_loanaccnr AS varchar)), ''), '0') AS loan_account,
       etl_load_ts AS loaded_at
FROM l
WHERE rn = 1
""".format(af_ids=AF_IDS)


def fetch(sql):
    """The Credit/ALM connection to the lake (TRINO_*), one query -> DataFrame."""
    from apps.credit_alm.lake import fetch as lake_fetch

    return lake_fetch(sql)
