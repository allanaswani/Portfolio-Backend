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
