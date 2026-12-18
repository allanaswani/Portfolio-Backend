"""One person's bancassurance policies, row by row, and what the card does with each.

    python manage.py banca_policy_trace SMA3898 --insured "hillary manga"

Reads insurance_policies (the bancassurance report's table) for the year: every
row under the person's codes (former DSR codes included, as the card reads them)
and, with --insured, every row whose insured name holds all the given words,
whoever it is tagged to. Each row is classified with the card's own function
(bb_live_feeds.banca_part, the report's VIC rule) and the reason it does or does
not reach a line is printed. Ends with the totals the live card reads. Read-only.
"""
import datetime

from django.core.management.base import BaseCommand
from django.db import connection, transaction

LINE = {"vic_life": "VIC life line (VIC Premiums)",
        "vic_non_life": "VIC non-life line (non-life as per assigned Target)",
        "non_vic": "not VIC: all-premiums total only",
        None: "product not in the report's product list: all-premiums total only"}


class Command(BaseCommand):
    help = "One person's bancassurance policies and what the card does with each (read-only)."

    def add_arguments(self, parser):
        parser.add_argument("code")
        parser.add_argument("--insured", default="", help='words of the client name, e.g. "hillary manga"')
        parser.add_argument("--year", type=int, default=datetime.date.today().year)

    def handle(self, *args, **opts):
        from apps.staff_management.bb_live_feeds import (
            BANCA_EXCLUDED, banca_by_seller, banca_part)
        from apps.staff_management.bb_banca_products import PRODUCTS
        from apps.staff_management.loan_applications import seller_codes

        w = self.stdout.write
        code = opts["code"].strip().upper().replace(" ", "")
        year = opts["year"]
        today = datetime.date.today()
        codes = sorted({str(c).replace(" ", "").upper() for c in seller_codes(code)} | {code})
        words = [x for x in opts["insured"].upper().split() if x]

        cond = "UPPER(REPLACE(TRIM(COALESCE(code::text, '')), ' ', '')) = ANY(%s)"
        params = [codes]
        if words:
            cond = f"({cond} OR (" + " AND ".join(
                ["UPPER(COALESCE(insured::text, '')) LIKE %s"] * len(words)) + "))"
            params += [f"%{x}%" for x in words]
        sql = f"""
            WITH cte AS (
                SELECT *, ROW_NUMBER() OVER (
                    PARTITION BY r_number, starting_date, policy_no, product, premiums, paid, sales_person, code
                    ORDER BY id DESC) AS rn
                FROM insurance_policies)
            SELECT id, rn, year::text, month::text, starting_date, code::text, sales_person::text,
                   insured::text, underwriter::text, product::text, policy_no::text,
                   premiums, paid, updated_at
            FROM cte WHERE TRIM(year::text) = %s AND {cond}
            ORDER BY starting_date, id"""
        with transaction.atomic(), connection.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout = 120000")
            cur.execute(sql, [str(year)] + params)
            rows = cur.fetchall()

        w(f"== insurance_policies {year}: codes {', '.join(codes)}"
          + (f" or insured like {opts['insured']!r}" if words else "") + f" - {len(rows)} row(s) ==")
        for (pid, rn, yr, mon, started, raw, person, insured, under, product, pol,
             prem, paid, updated) in rows:
            seller = (raw or "").replace(" ", "").upper()
            kind = banca_part(product, under)
            w("")
            w(f"  id {pid} | started {started} | year {yr} month {mon} | loaded/updated {updated}")
            w(f"    insured {insured!r} | policy {pol!r}")
            w(f"    code {raw!r} | sales_person {person!r}")
            w(f"    underwriter {under!r} | product {product!r}"
              + ("" if product in PRODUCTS else " (no exact match in the report's product list)"))
            w(f"    premiums {prem} | paid {paid}")
            why = []
            if rn != 1:
                why.append("an exact repeat of another row: dropped")
            if not isinstance(started, datetime.date) or started.year != year:
                why.append(f"start date {started} is not in {year}: not counted")
            elif started > today:
                why.append(f"start date {started} is after today: not counted yet")
            if insured in BANCA_EXCLUDED:
                why.append("insured is on the report's excluded list: not counted")
            if seller not in codes:
                why.append(f"tagged to code {seller or '(blank)'}, not {code}: counts for that code, not this card")
            value = float(int(float(paid or 0)))
            if not why and value <= 0:
                why.append("paid is 0 or blank: counts 0 (the card counts paid premiums)")
            w("    CARD: " + ("; ".join(why) if why else f"counts {value:,.0f} on the {LINE[kind]}")
              + f"  [kind {kind}]")

        w("")
        sellers = banca_by_seller(today.year, today.month, 120_000, as_at=today)
        tot = {"vic_life": 0.0, "vic_non_life": 0.0, "non_vic": 0.0, "all": 0.0}
        for c in codes:
            for k in tot:
                tot[k] += (sellers.get(c) or {}).get(k, 0.0)
        w(f"== What the live card reads for {code} as at {today} (codes {', '.join(codes)}) ==")
        w(f"  VIC life {tot['vic_life']:,.0f} | VIC non-life {tot['vic_non_life']:,.0f} | "
          f"non-VIC {tot['non_vic']:,.0f} | all paid premiums {tot['all']:,.0f}")
