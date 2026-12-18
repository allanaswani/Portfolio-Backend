"""Where a staff member's seller / sales codes, and some iApply applications,
actually sit in the warehouse - before any code is mapped to another.

    python manage.py seller_code_probe --codes CM4115,CO4115,1443,1705 \
        --apps PA139577,RL21273,RL20940

For every table whose column name looks like a seller or sales code, it counts
the rows holding each code (spaces and case ignored). For every table with an
application-id column, it prints each application's seller columns. Read-only.
"""
import re

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

CODE_COL = re.compile(r"^(seller_?code|sales_?code|salescode|sale_code|sellercode|seller|rm_code)$", re.I)
APP_COL = re.compile(r"^(application_?id|applicationid|la_id)$", re.I)
SELLER_COL = re.compile(r"seller|sales_?code|account_?officer|rm_code", re.I)


def _rows(sql, params=None):
    with transaction.atomic(), connection.cursor() as cur:
        cur.execute("SET LOCAL statement_timeout = 120000")
        cur.execute(sql, params or [])
        return cur.fetchall()


def _q(name):
    return '"' + name.replace('"', '""') + '"'


class Command(BaseCommand):
    help = "Where seller/sales codes and iApply applications sit in the warehouse (read-only)."

    def add_arguments(self, parser):
        parser.add_argument("--codes", required=True, help="comma-separated codes, e.g. CM4115,CO4115")
        parser.add_argument("--apps", default="", help="comma-separated iApply application ids")
        parser.add_argument("--name", default="", help='seller name for insurance_policies, e.g. "terry simpson"')

    def handle(self, *args, **opts):
        codes = [c.strip().upper().replace(" ", "") for c in opts["codes"].split(",") if c.strip()]
        apps = [a.strip().upper() for a in opts["apps"].split(",") if a.strip()]
        if not codes:
            raise CommandError("--codes is empty")
        w = self.stdout.write
        cols = _rows("SELECT table_name, column_name FROM information_schema.columns "
                     "WHERE table_schema = 'public' ORDER BY table_name, ordinal_position")
        by_table = {}
        for t, c in cols:
            by_table.setdefault(t, []).append(c)

        w(f"== Rows holding each code ({', '.join(codes)}) ==")
        for t, cs in by_table.items():
            for c in cs:
                if not CODE_COL.match(c):
                    continue
                try:
                    found = _rows(
                        f"SELECT UPPER(REPLACE(TRIM({_q(c)}::text), ' ', '')) AS v, count(*) FROM {_q(t)} "
                        f"WHERE UPPER(REPLACE(TRIM({_q(c)}::text), ' ', '')) = ANY(%s) GROUP BY 1", [codes])
                except Exception as exc:  # noqa: BLE001 - say it and go on
                    w(f"  {t}.{c}: not readable ({type(exc).__name__})")
                    continue
                for v, n in found:
                    w(f"  {t}.{c} = {v}: {n} row(s)")

        # The bancassurance report's table names its code column plain
        # ``code`` and also carries the seller's NAME, so neither is matched
        # above (Terry Simpson TS3966, 18 Dec 2026). Read it directly.
        w("")
        w("== insurance_policies (the bancassurance report's table), by code"
          + (f" or sales_person like {opts['name']!r}" if opts["name"] else "") + " ==")
        words = [x for x in (opts["name"] or "").upper().split() if x]
        cond = "UPPER(REPLACE(TRIM(code::text), ' ', '')) = ANY(%s)"
        params = [codes]
        if words:
            cond += " OR (" + " AND ".join(["UPPER(sales_person::text) LIKE %s"] * len(words)) + ")"
            params += [f"%{x}%" for x in words]
        try:
            found = _rows(
                f"SELECT year::text, code::text, sales_person::text, underwriter::text, "
                f"COUNT(*), COUNT(*) FILTER (WHERE CASE WHEN TRIM(COALESCE(paid::text, '')) "
                f"~ '^-?[0-9]*[.]?[0-9]+$' THEN TRIM(paid::text)::numeric > 0 ELSE false END) "
                f"FROM insurance_policies WHERE {cond} GROUP BY 1, 2, 3, 4 ORDER BY 1, 2, 3, 4",
                params)
        except Exception as exc:  # noqa: BLE001 - say it and go on
            w(f"  not readable: {type(exc).__name__}: {exc}")
            found = None
        if found is not None and not found:
            w("  no policy under these codes" + (" or this name" if words else ""))
        for year, code, person, under, n, paid in found or []:
            w(f"  {year} | code {code!r} | {person} | {under}: {n} polic"
              f"{'y' if n == 1 else 'ies'}, {paid} paid")

        if not apps:
            return
        w("")
        w(f"== The {len(apps)} application(s): seller columns per table ==")
        for t, cs in by_table.items():
            app_cols = [c for c in cs if APP_COL.match(c)]
            if not app_cols:
                continue
            sellers = [c for c in cs if SELLER_COL.search(c) and c not in app_cols]
            if not sellers:
                continue
            a = app_cols[0]
            sel = ", ".join(f"{_q(c)}::text" for c in sellers)
            try:
                found = _rows(
                    f"SELECT DISTINCT UPPER(TRIM({_q(a)}::text)), {sel} FROM {_q(t)} "
                    f"WHERE UPPER(TRIM({_q(a)}::text)) = ANY(%s) ORDER BY 1", [apps])
            except Exception as exc:  # noqa: BLE001
                w(f"  {t}: not readable ({type(exc).__name__})")
                continue
            if not found:
                continue
            w(f"  {t}  [{', '.join(sellers)}]")
            seen = {r[0] for r in found}
            for r in found:
                w("    " + r[0] + ": " + " | ".join("-" if v is None else str(v) for v in r[1:]))
            missing = [x for x in apps if x not in seen]
            if missing:
                w(f"    not in this table: {', '.join(missing)}")
