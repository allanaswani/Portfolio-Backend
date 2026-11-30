"""The segment lines on the Ultimate CSO and Diaspora CSM cards.

Their Active Clients / Digital Activation rows on the back-office template are
the segment's row of the desk's Digital Mondays report (``digital_mondays.py``,
``create_mom_segment_activity_dataframe``), not the person's:

    score(month m) = (customers active in m - customers active in December
                      of last year) / round(growth * m / 12)

* a customer is ACTIVE in a month with any transaction_diary row that month
  whose i_id_justific is not one of the report's excluded codes; DIGITALLY
  active with a row whose trx_usr contains "koce" or "esb" (the mobile app);
* the customers are those with an account (``accounts``) whose
  ``customers.segment`` the report's CASE puts in the segment - ULTIMATE is
  PRIVATE, DIASPORA the four diaspora values;
* growth is the report's own table (segment_active_customers_target_data,
  segment_digital_active_customers_target_data).

Read-only. Nothing here is on a card until segment_card_probe has shown it
gives the desk's January-September figures.

**Errors** (RBO_Account_Errors on the Ultimate CSO's card) IS on the card:
returned actions over all actions by the person's iApply login, in the
month, every segment - the desk's figure in each of January to September
2026 for Anne Muthama (AMUTHAMA): 0, 0.0769, 0, 0, 0.25, 0, 0, 0.0667,
0.0323 (segment_card_probe, 30 Nov 2026).
"""
from __future__ import annotations

import datetime

#: generate_total_trx_activity_sql_query's NOT IN list, as the report has it.
EXCLUDED_JUSTIFIC = (
    '43008', '32799', '31810', '31811', '99988', '16042', '39058', '1301', '1195',
    '1201', '37001', '32037', '32033', '32036', '99099', '99095', '99893', '31636',
    '92521', '39041', '31807', '31806', '39039', '31622', '80023', '80017', '80004',
    '31634', '31639', '31637', '31638', '33107', '92501', '99897', '31633', '31629',
    '31632', '99891', '16041', '93036', '99001', '99989', '99098', '32035', '32034',
    '32039', '32038', '99973', '31627', '31619', '31808', '31809', '39066', '31003',
    '32029', '39042', '40065', '40064', '40063', '40062', '31818', '35502', '39065',
    '99896', '44121', '99101', '99100', '99986', '99890', '99990', '74013', '43007',
    '99987', '99991', '34001', '33100', '43001', '34002', '33102', '49012', '99892',
    '33101', '31631', '31605', '99097', '32012', '99096', '93916', '34007', '31021',
    '31023', '39101', '39100', '34038', '16006', '99977', '99998', '16051', '39037',
    '39044', '31623', '33011', '31606', '31630', '99968', '40606', '40483', '40461',
    '99969', '3892', '3891', '99967', '99895', '31804', '34003', '31805', '99971',
    '31617', '31624', '39038', '21962', '99009', '16044', '16444', '16441', '32014',
    '32010', '31607', '32007', '16007', '16001', '34011', '34012', '39064', '74008',
    '31609', '32002', '39067', '16053', '16061', '16112', '74393', '31640', '31626',
    '99008', '99006', '99007', '39001', '35501', '31625', '31321', '44122', '99894',
    '31610', '31603', '31604', '32011', '0', '21973', '21999')

#: The report's CASE: card segment -> customers.segment values.
SEGMENTS = {
    "ULTIMATE": ("PRIVATE",),
    "DIASPORA": ("DIASPORA", "DIASPORA BUSINESS BANKING",
                 "DIASPORA PERSONAL BANKING", "DIASPORA ULTIMATE BANKING"),
}

#: growth_target from the report's two segment tables.
GROWTH = {("ULTIMATE", "active"): 573, ("ULTIMATE", "digital"): 79,
          ("DIASPORA", "active"): 79, ("DIASPORA", "digital"): 89}

ACTIVITY_SQL = """
WITH seg AS (
    SELECT DISTINCT a.cust_id, trim(c.segment) AS segment
    FROM accounts a
    LEFT JOIN customers c ON a.cust_id = c.cust_id
    WHERE trim(c.segment) = ANY(%(raw)s)
)
SELECT s.segment,
       date_trunc('month', t.tmstamp::timestamp)::date AS month,
       count(DISTINCT t.fk_customercust_id)
           FILTER (WHERE t.i_id_justific NOT IN (__EXCLUDED__)) AS active,
       count(DISTINCT t.fk_customercust_id)
           FILTER (WHERE lower(t.trx_usr) LIKE '%%koce%%'
                      OR lower(t.trx_usr) LIKE '%%esb%%') AS digital
FROM transaction_diary t
JOIN seg s ON s.cust_id = t.fk_customercust_id
WHERE t.tmstamp::timestamp::date >= %(start)s
  AND t.tmstamp::timestamp::date < %(end)s
GROUP BY 1, 2
"""
# Written into the statement as the report writes it - quoted literals - so
# the comparison is the report's whatever type i_id_justific has. (A bound
# tuple is not expanded by psycopg 3: the first run on the server failed on
# it.) The codes are this module's own digits, never input.
ACTIVITY_SQL = ACTIVITY_SQL.replace(
    "__EXCLUDED__", ", ".join(f"'{c}'" for c in EXCLUDED_JUSTIFIC))


def activity_counts(year, raw_segments, timeout_ms=1_200_000):
    """{(raw segment, month start): (active, digital)} from December of the
    year before to the end of ``year``."""
    from django.db import connection, transaction

    with transaction.atomic(), connection.cursor() as cur:
        cur.execute(f"SET LOCAL statement_timeout = {int(timeout_ms)}")
        cur.execute(ACTIVITY_SQL, {
            "raw": list(raw_segments),
            "start": datetime.date(year - 1, 12, 1),
            "end": datetime.date(year + 1, 1, 1)})
        return {(seg, month): (int(active or 0), int(digital or 0))
                for seg, month, active, digital in cur.fetchall()}


def scores(by_month, growth, year, upto):
    """{month number: score} as the report computes it, from
    {month start: count} that includes December of the year before."""
    base = by_month.get(datetime.date(year - 1, 12, 1), 0)
    out = {}
    for m in range(1, upto + 1):
        step = round(growth * m / 12)
        if not step:
            continue
        out[m] = (by_month.get(datetime.date(year, m, 1), 0) - base) / step
    return out


#: The cards whose RBO_Account_Errors line is proven to be :func:`returned_share`.
ERRORS_SHEETS = {"CSO_UB_SCORECARD"}


def returned_share(login, year, month, timeout_ms=15_000):
    """Returned actions / actions by one iApply login in one month, or None
    when the login actioned nothing then (or the table cannot be read)."""
    from django.core.cache import cache
    from django.db import connection, transaction

    user = str(login or "").strip().upper()
    if not user:
        return None
    key = f"segment_cards:errors:{user}:{year}-{month:02d}"
    kept = cache.get(key)
    if kept is not None:
        return kept[0]
    start = datetime.date(year, month, 1)
    end = datetime.date(year + (month == 12), month % 12 + 1, 1)
    try:
        with transaction.atomic(), connection.cursor() as cur:
            cur.execute(f"SET LOCAL statement_timeout = {int(timeout_ms)}")
            cur.execute("""
                SELECT count(*) FILTER (WHERE returned_application), count(*)
                FROM account_tat_individuals_application_data_dump
                WHERE upper(trim(action_user)) = %s
                  AND action_date >= %s AND action_date < %s""", [user, start, end])
            returned, actions = cur.fetchone()
    except Exception:  # noqa: BLE001 - the desk's figure stands
        return None
    value = (int(returned or 0) / int(actions)) if actions else None
    cache.set(key, [value], 3600)
    return value
