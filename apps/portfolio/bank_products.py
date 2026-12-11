"""The bank's own products, from ``product_mapping``.

One row per product code - the latest row of a code (``ctid DESC``), as
everywhere else that table is read - grouped by its ``product_map``. Read by
the feedback form's Product dropdown and by the Referrals form, so both offer
the same list and neither keeps a copy of its own.
"""

from django.db import connection

_SQL = """
    SELECT code, product_description, product_map FROM (
        SELECT DISTINCT ON (code) code::text AS code, TRIM(product_description) AS product_description,
               NULLIF(TRIM(product_map::text), '') AS product_map
        FROM product_mapping
        WHERE code IS NOT NULL AND NULLIF(TRIM(product_description), '') IS NOT NULL
        ORDER BY code, ctid DESC
    ) p
    ORDER BY product_map NULLS LAST, product_description
"""


def bank_products():
    """[{"code", "name", "group"}], grouped then by name."""
    with connection.cursor() as cur:
        cur.execute(_SQL)
        return [{"code": str(c).strip(), "name": n, "group": g or "Other"}
                for c, n, g in cur.fetchall()]


def find_product(code):
    """The product with this code, or None."""
    code = str(code or "").strip()
    if not code:
        return None
    return next((p for p in bank_products() if p["code"] == code), None)
