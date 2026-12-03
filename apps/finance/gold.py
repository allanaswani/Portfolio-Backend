"""Read-only access to the warehouse's annex result in the lake.

``delta.gold_db.annex_mapping`` holds one row per deposit account per
``report_date`` with the warehouse's ``new_classification``. ``account_number``
is stored as a double there, so it is read back as a whole-number string.
On 3 Dec 2026 it held one report_date only, 2026-05-31 (245,717 accounts).
"""
from __future__ import annotations

ACCOUNT = "CAST(CAST(account_number AS bigint) AS varchar)"
CHUNK = 500


def _rows(sql, params=()):
    from apps.agent import trino_tools

    conn = trino_tools._connect()
    try:
        cur = conn.cursor()
        cur.execute(sql, list(params))
        return cur.fetchall()
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001 - a failed close must not mask the result
            pass


def report_dates():
    """Every Gold run, newest first."""
    return [r[0] for r in _rows(
        "SELECT DISTINCT report_date FROM delta.gold_db.annex_mapping "
        "WHERE report_date IS NOT NULL ORDER BY 1 DESC")]


def classifications(report_date):
    """The classifications Gold uses on that run - the only values an
    adjustment may propose."""
    return [r[0] for r in _rows(
        "SELECT DISTINCT new_classification FROM delta.gold_db.annex_mapping "
        "WHERE report_date = ? AND new_classification IS NOT NULL ORDER BY 1", [report_date])]


def lookup(accounts, report_date):
    """{account number: (name, classification)} for the accounts Gold has on
    that run. An account missing from the answer is not in Gold."""
    accounts = sorted({str(a).strip() for a in accounts if str(a).strip()})
    found = {}
    for i in range(0, len(accounts), CHUNK):
        part = accounts[i:i + CHUNK]
        marks = ", ".join("?" for _ in part)
        for acc, name, cls in _rows(
                f"SELECT {ACCOUNT}, name, new_classification FROM delta.gold_db.annex_mapping "
                f"WHERE report_date = ? AND {ACCOUNT} IN ({marks})", [report_date, *part]):
            found[str(acc)] = (name or "", cls or "")
    return found


# The read-only review view: what the warehouse classified, browsed by run,
# classification and account. ``total`` is the balance column the annex sums
# (KES 64.14B on the 31 May 2026 run; euro_book_bal reads 63.61B).
VIEW_COLUMNS = ("account_number", "name", "new_classification", "segmentation", "product",
                "currency", "type", "demand", "total")
_SELECT = (f"{ACCOUNT} AS account_number, name, new_classification, segmentation, product, "
           f"currency, type, demand, total")


def _where(report_date, classification=None, search=None):
    sql, params = ["report_date = ?"], [report_date]
    if classification == "__none__":
        sql.append("(new_classification IS NULL OR trim(new_classification) = '')")
    elif classification:
        sql.append("new_classification = ?")
        params.append(classification)
    search = (search or "").strip()
    if search:
        if search.isdigit():
            sql.append(f"{ACCOUNT} LIKE ?")
            params.append(search + "%")
        else:
            sql.append("lower(name) LIKE ?")
            params.append("%" + search.lower() + "%")
    return " AND ".join(sql), params


def summary(report_date):
    """Per classification: accounts and balance, biggest balance first."""
    rows = _rows(
        "SELECT new_classification, count(*), sum(total) FROM delta.gold_db.annex_mapping "
        "WHERE report_date = ? GROUP BY 1 ORDER BY 3 DESC NULLS LAST", [report_date])
    return [{"classification": c, "accounts": int(n), "balance": float(b or 0)} for c, n, b in rows]


def accounts(report_date, classification=None, search=None, page=1, size=50):
    """(count, rows) of one page, biggest balances first."""
    where, params = _where(report_date, classification, search)
    count = _rows(f"SELECT count(*) FROM delta.gold_db.annex_mapping WHERE {where}", params)[0][0]
    rows = _rows(
        f"SELECT {_SELECT} FROM delta.gold_db.annex_mapping WHERE {where} "
        f"ORDER BY total DESC NULLS LAST, account_number "
        f"OFFSET {(int(page) - 1) * int(size)} LIMIT {int(size)}", params)
    return int(count), [dict(zip(VIEW_COLUMNS, r)) for r in rows]


def all_accounts(report_date, classification=None, search=None, batch=5000):
    """Every matching row, fetched in batches - for the download."""
    from apps.agent import trino_tools

    where, params = _where(report_date, classification, search)
    conn = trino_tools._connect()
    try:
        cur = conn.cursor()
        cur.execute(f"SELECT {_SELECT} FROM delta.gold_db.annex_mapping WHERE {where} "
                    f"ORDER BY total DESC NULLS LAST, account_number", params)
        while True:
            part = cur.fetchmany(batch)
            if not part:
                return
            for r in part:
                yield dict(zip(VIEW_COLUMNS, r))
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass
