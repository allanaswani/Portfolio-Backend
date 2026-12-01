"""Which warehouse reading gives the desk's figures on the Ultimate CSO
(CSO_UB) and Diaspora CSM (CSM_DB) cards' segment lines. Read-only.

    docker exec hf-backend python manage.py segment_card_probe

For each line it prints the desk's monthly figure off the stored back-office
actuals template beside the candidate readings:

* Active_Customers / Digital_Activation - the Digital Mondays segment score
  (segment_cards), on the report's PRIVATE and on a raw "ULTIMATE" value;
* Account_Opening_UB - mean non-zero step TAT on
  account_tat_individuals_application_data_dump: the ULTIMATE segment, the
  person's own iApply login in it, their login on every segment, and the
  Ultimate RMs' applications;
* RBO_Account_Errors - returned / all, by actions and by applications, for
  the same four populations;
* RE_activation - dormant accounts in the segment today (the desk's sheet
  stops at October);
* CASA - funded accounts opened by the segment's RMs (staff_unit) per RM.
"""
import datetime

from django.core.management.base import BaseCommand

CARDS = (("CSO_UB", "ULTIMATE"), ("CSM_DB", "DIASPORA"))
SHEETS = ("Active_Customers", "Digital_Activation", "CASA", "RE_activation",
          "Account_Opening_UB", "RBO_Account_Errors")
TIMEOUT_MS = 1_200_000


def _fmt(v):
    if v is None:
        return "-"
    if isinstance(v, float):
        return f"{v:.4f}"
    return str(v)


class Command(BaseCommand):
    help = "Compare candidate readings with the desk's Ultimate / Diaspora card figures."

    def add_arguments(self, parser):
        parser.add_argument("--year", type=int, default=2026)
        parser.add_argument("--skip-diary", action="store_true",
                            help="leave out the transaction_diary scan (slow)")
        parser.add_argument("--only", choices=("activity", "tat", "casa"),
                            help="one part only")

    def handle(self, *args, **options):
        from apps.staff_management import workbook_cards as wc

        year = options["year"]
        actuals = wc.saved(wc.SPECS[wc.BACK_OFFICE].files[1], year) or {}
        if not actuals:
            self.stdout.write("No back-office actuals template stored for that year.")
            return
        upto = datetime.date.today().month if year == datetime.date.today().year else 12
        self.months = list(range(1, upto + 1))
        self.year = year

        desk, logins = {}, {}
        for role, segment in CARDS:
            for sheet in SHEETS:
                name = wc._sheet_named(actuals, sheet)
                for row in (actuals.get(name) or [])[1:] if name else []:
                    if len(row) > 3 and str(row[3] or "").strip().upper() == role:
                        desk[(role, sheet)] = {m: row[5 + m] for m in range(1, 13)
                                               if len(row) > 5 + m}
                        if sheet == "RBO_Account_Errors":
                            logins[role] = str(row[1] or "").strip().upper()
                        desk.setdefault((role, "who"), f"{row[2]} ({row[1]})")
                        break

        rms = self._rms()
        for role, segment in CARDS:
            self.stdout.write(f"\n===== {role} - {desk.get((role, 'who'), '?')} - "
                              f"segment {segment}")
            self.stdout.write(f"{segment} RMs (staff_unit): {len(rms.get(segment, []))} "
                              f"{sorted(rms.get(segment, []))}")
        only = options.get("only")
        if only in (None, "activity") and not options["skip_diary"]:
            self._activity(desk)
        if only in (None, "tat"):
            self._tat_by_rms(desk)
        if only is None:
            self._tat_and_errors(desk, logins, rms)
            self._dormancy()
        if only in (None, "casa"):
            self._casa(desk, rms)
            self._casa_by_list(desk)

    # ── helpers ──────────────────────────────────────────────────────────
    def _table(self, title, desk_row, columns):
        self.stdout.write(f"\n-- {title}")
        self.stdout.write("month  " + "  ".join(f"{h:>14}" for h in ["desk"] + list(columns)))
        for m in self.months:
            cells = [(desk_row or {}).get(m)] + [columns[h].get(m) for h in columns]
            self.stdout.write(f"{m:>5}  " + "  ".join(f"{_fmt(c):>14}" for c in cells))

    def _query(self, sql, params):
        from django.db import connection, transaction

        try:
            with transaction.atomic(), connection.cursor() as cur:
                cur.execute(f"SET LOCAL statement_timeout = {TIMEOUT_MS}")
                cur.execute(sql, params)
                return cur.fetchall()
        except Exception as exc:  # noqa: BLE001 - a probe reports and goes on
            self.stdout.write(f"   could not read: {type(exc).__name__}: {exc}")
            return None

    def _rms(self):
        rows = self._query(
            "SELECT upper(trim(sales_code)), upper(staff_unit) FROM staff_employee_data "
            "WHERE is_active AND sales_code IS NOT NULL AND trim(sales_code) <> '' "
            "AND (staff_unit ILIKE '%%ultimate%%' OR staff_unit ILIKE '%%diaspora%%')", [])
        out = {"ULTIMATE": set(), "DIASPORA": set()}
        for code, unit in rows or []:
            out["ULTIMATE" if "ULTIMATE" in unit else "DIASPORA"].add(code)
        return out

    # ── Active_Customers / Digital_Activation ────────────────────────────
    def _activity(self, desk):
        from apps.staff_management import segment_cards as sc

        raw = [v for vals in sc.SEGMENTS.values() for v in vals] + ["ULTIMATE"]
        self.stdout.write("\nReading transaction_diary (several minutes)...")
        try:
            counts = sc.activity_counts(self.year, raw, TIMEOUT_MS)
        except Exception as exc:  # noqa: BLE001
            self.stdout.write(f"   could not read: {type(exc).__name__}: {exc}")
            return
        for role, segment in CARDS:
            variants = {"report": sc.SEGMENTS[segment]}
            if segment == "ULTIMATE":
                variants["raw ULTIMATE"] = ("ULTIMATE",)
                variants["both"] = ("PRIVATE", "ULTIMATE")
            for kind, sheet in (("active", "Active_Customers"),
                                ("digital", "Digital_Activation")):
                cols = {}
                for label, vals in variants.items():
                    by_month = {}
                    for (seg, month), pair in counts.items():
                        if seg in vals:
                            by_month[month] = by_month.get(month, 0) + pair[kind == "digital"]
                    cols[f"{label}"] = sc.scores(by_month, sc.GROWTH[(segment, kind)],
                                                 self.year, self.months[-1])
                    cols[f"{label} n"] = {m: by_month.get(datetime.date(self.year, m, 1))
                                          for m in self.months}
                    if label == "report":
                        dec = by_month.get(datetime.date(self.year - 1, 12, 1))
                        self.stdout.write(f"\n{role} {sheet}: December base ({label}) = {dec}")
                self._table(f"{role} {sheet}", desk.get((role, sheet)), cols)

    # ── Account_Opening_UB / RBO_Account_Errors ──────────────────────────
    def _tat_and_errors(self, desk, logins, rms):
        role = "CSO_UB"
        login = logins.get(role) or ""
        codes = sorted(rms.get("ULTIMATE", []))
        start = datetime.date(self.year, 1, 1)
        populations = {
            "segment": ("banking_segment = 'ULTIMATE'", []),
            "own in seg": ("banking_segment = 'ULTIMATE' AND upper(trim(action_user)) = %s",
                           [login]),
            "own all": ("upper(trim(action_user)) = %s", [login]),
            "UB RMs": ("upper(trim(seller_code)) = ANY(%s)", [codes]),
        }
        tat, err_rows, err_apps = {}, {}, {}
        for label, (where, params) in populations.items():
            rows = self._query(f"""
                SELECT extract(month FROM action_date)::int,
                       AVG(tat_days) FILTER (WHERE tat_days <> 0),
                       count(*) FILTER (WHERE returned_application),
                       count(*),
                       count(DISTINCT application_id) FILTER (WHERE returned_application),
                       count(DISTINCT application_id)
                FROM account_tat_individuals_application_data_dump
                WHERE {where} AND action_date >= %s AND action_date < %s
                GROUP BY 1""", params + [start, datetime.date(self.year + 1, 1, 1)])
            tat[label], err_rows[label], err_apps[label] = {}, {}, {}
            for m, avg, rr, r, ra, a in rows or []:
                tat[label][m] = float(avg) if avg is not None else None
                err_rows[label][m] = (rr / r) if r else None
                err_apps[label][m] = (ra / a) if a else None
        self.stdout.write(f"\n{role} iApply login on the template: {login or '(none)'}")
        self._table(f"{role} Account_Opening_UB (mean non-zero step TAT)",
                    desk.get((role, "Account_Opening_UB")), tat)
        self._table(f"{role} RBO_Account_Errors (returned actions / actions)",
                    desk.get((role, "RBO_Account_Errors")), err_rows)
        self._table(f"{role} RBO_Account_Errors (returned applications / applications)",
                    desk.get((role, "RBO_Account_Errors")), err_apps)

    # ── RE_activation ────────────────────────────────────────────────────
    def _dormancy(self):
        from apps.staff_management import bo_branch_measures as bm

        rows = self._query("""
            SELECT trim(c.segment), count(*)
            FROM accounts a LEFT JOIN customers c ON c.cust_id = a.cust_id
            WHERE upper(trim(a.account_status)) = 'DORMANT'
            GROUP BY 1 ORDER BY 2 DESC""", [])
        self.stdout.write("\n-- Dormant accounts today by customers.segment")
        for seg, n in rows or []:
            self.stdout.write(f"   {seg!s:<35} {n}")
        for key, (base, months) in bm._SEGMENTS.items():
            self.stdout.write(f"   desk {key}: base {base}, Jan-Oct {months}")

    # ── CASA ─────────────────────────────────────────────────────────────
    def _casa(self, desk, rms):
        from apps.staff_management import bo_branch_measures as bm

        for role, segment in CARDS:
            codes = rms.get(segment, set())
            total, mean_all, mean_active = {}, {}, {}
            for m in self.months:
                found = bm.funded_accounts(self.year, m)
                if found is None:
                    self.stdout.write("   daily_sales could not be read")
                    return
                mine = [found.get(c, 0) for c in codes]
                total[m] = sum(mine)
                mean_all[m] = (sum(mine) / len(mine)) if mine else None
                sellers = [n for n in mine if n]
                mean_active[m] = (sum(sellers) / len(sellers)) if sellers else None
            self._table(f"{role} CASA (funded accounts by {segment} RMs, year to date)",
                        desk.get((role, "CASA")),
                        {"total": total, "per RM": mean_all, "per selling RM": mean_active})

    # ── Account_Opening_UB by every banking_segment value ────────────────
    def _tat_by_segment(self, desk):
        rows = self._query("""
            SELECT coalesce(banking_segment, '(none)'),
                   extract(month FROM action_date)::int,
                   AVG(tat_days) FILTER (WHERE tat_days <> 0), count(*)
            FROM account_tat_individuals_application_data_dump
            WHERE action_date >= %s AND action_date < %s
            GROUP BY 1, 2""", [datetime.date(self.year, 1, 1),
                               datetime.date(self.year + 1, 1, 1)])
        cols, sizes = {}, {}
        for seg, m, avg, n in rows or []:
            cols.setdefault(seg, {})[m] = float(avg) if avg is not None else None
            sizes[seg] = sizes.get(seg, 0) + int(n)
        self.stdout.write("\n-- banking_segment values this year (steps): "
                          + ", ".join(f"{k} {v}" for k, v in sorted(sizes.items())))
        self._table("CSO_UB Account_Opening_UB by banking_segment (mean non-zero step TAT)",
                    desk.get(("CSO_UB", "Account_Opening_UB")), cols)

    # ── the segment's RMs as the sales actuals template lists them ───────
    def _template_rms(self):
        """{segment: {code: (name, role, {month: CASA on the template})}} off the
        stored sales actuals template's CASA sheet - leavers included."""
        from apps.staff_management import workbook_cards as wc

        actuals = wc.saved(wc.SPECS[wc.SALES].files[1], self.year) or {}
        name = wc._sheet_named(actuals, "CASA")
        out = {"ULTIMATE": {}, "DIASPORA": {}}
        for r in (actuals.get(name) or [])[1:] if name else []:
            if len(r) < 4:
                continue
            role = str(r[3] or "").upper()
            code = str(r[1] or "").strip().upper()
            for seg in out:
                if seg in role and code:
                    out[seg][code] = (r[2], role, {m: r[5 + m] for m in range(1, 13)
                                                    if len(r) > 5 + m})
        return out

    # ── CASA over those RMs ──────────────────────────────────────────────
    def _casa_by_list(self, desk):
        from apps.staff_management import bo_branch_measures as bm

        found = {m: bm.funded_accounts(self.year, m) or {} for m in self.months}
        for role, seg in CARDS:
            rms = self._template_rms()[seg]
            self.stdout.write(f"\n{role}: {len(rms)} {seg} RMs on the sales actuals "
                              f"template's CASA sheet")
            self.stdout.write("code        what       " + " ".join(f"{m:>6}" for m in self.months))
            for code, (who, r, tpl) in sorted(rms.items()):
                self.stdout.write(f"{code:<11} template   " + " ".join(
                    f"{_fmt(tpl.get(m)):>6}" for m in self.months) + f"  {who} ({r})")
                self.stdout.write(f"{'':<11} warehouse  " + " ".join(
                    f"{found[m].get(code, 0):>6}" for m in self.months))
            cols = {}
            tpl_vals = {m: [t.get(m) for _, _, t in rms.values()
                            if isinstance(t.get(m), (int, float))] for m in self.months}
            cols["tpl mean"] = {m: (sum(v) / len(v)) if v else None for m, v in tpl_vals.items()}
            cols["tpl n"] = {m: len(v) for m, v in tpl_vals.items()}
            wh = {m: [found[m].get(c, 0) for c in rms] for m in self.months}
            cols["wh mean"] = {m: (sum(v) / len(v)) if v else None for m, v in wh.items()}
            have = {m: [found[m].get(c, 0) for c, (_, _, t) in rms.items()
                        if isinstance(t.get(m), (int, float))] for m in self.months}
            cols["wh mean listed"] = {m: (sum(v) / len(v)) if v else None
                                      for m, v in have.items()}
            self._table(f"{role} CASA against the template's {seg} RMs",
                        desk.get((role, "CASA")), cols)

    # ── Ultimate TAT over those RMs / PRIVATE customers ──────────────────
    def _tat_by_rms(self, desk):
        codes = sorted(self._template_rms()["ULTIMATE"])
        self.stdout.write(f"\nUltimate RMs on the sales template: {codes}")
        start, end = datetime.date(self.year, 1, 1), datetime.date(self.year + 1, 1, 1)
        base = """
            SELECT extract(month FROM d.action_date)::int,
                   AVG(d.tat_days) FILTER (WHERE d.tat_days <> 0),
                   AVG(d.tat_max) FILTER (WHERE d.tat_max <> 0),
                   count(DISTINCT d.application_id)
            FROM account_tat_individuals_application_data_dump d
            {join}
            WHERE {where} AND d.action_date >= %s AND d.action_date < %s
            GROUP BY 1"""
        # A semi-join on text: a regexp per dump row timed out (1 Dec 2026).
        priv = ("d.customer_id IN (SELECT cust_id::text FROM customers "
                "WHERE trim(segment) IN %s)")
        cols = {}
        for label, join, where, params in (
                ("UB RMs", "", "upper(trim(d.seller_code)) = ANY(%s)", [codes]),
                ("PRIVATE", "", priv % "('PRIVATE')", []),
                ("PRIV+ULT", "", priv % "('PRIVATE','ULTIMATE')", []),
                ("RMs&PRIV", "", "upper(trim(d.seller_code)) = ANY(%s) AND "
                                 + priv % "('PRIVATE')", [codes])):
            rows = self._query(base.format(join=join, where=where), params + [start, end])
            cols[label] = {m: float(a) if a is not None else None for m, a, _, _ in rows or []}
            cols[label + " max"] = {m: float(b) if b is not None else None
                                    for m, _, b, _ in rows or []}
        self._table("CSO_UB Account_Opening_UB (mean non-zero step TAT / TAT_MAX)",
                    desk.get(("CSO_UB", "Account_Opening_UB")), cols)
        self._tat_rm_average(desk, codes)

    def _tat_rm_average(self, desk, codes):
        """accounts_tat.py's seller_monthly_volume_value sheet: a row per
        (SellerCode, banking_segment), a column per month of mean non-zero
        TAT, 0 where none (fill_value=0) - then averaged over the Ultimate
        RMs' rows four ways."""
        rows = self._query("""
            SELECT upper(trim(seller_code)), coalesce(banking_segment, ''),
                   extract(month FROM action_date)::int,
                   AVG(tat_days) FILTER (WHERE tat_days <> 0)
            FROM account_tat_individuals_application_data_dump
            WHERE upper(trim(seller_code)) = ANY(%s)
              AND action_date >= %s AND action_date < %s
            GROUP BY 1, 2, 3""", [codes, datetime.date(self.year - 1, 12, 1),
                                  datetime.date(self.year + 1, 1, 1)])
        cell, combos, sellers = {}, set(), {}
        for code, seg, m, avg in rows or []:
            combos.add((code, seg))
            cell[(code, seg, m)] = float(avg or 0)
        seller_rows = self._query("""
            SELECT upper(trim(seller_code)), extract(month FROM action_date)::int,
                   AVG(tat_days) FILTER (WHERE tat_days <> 0)
            FROM account_tat_individuals_application_data_dump
            WHERE upper(trim(seller_code)) = ANY(%s)
              AND action_date >= %s AND action_date < %s
            GROUP BY 1, 2""", [codes, datetime.date(self.year, 1, 1),
                               datetime.date(self.year + 1, 1, 1)])
        for code, m, avg in seller_rows or []:
            sellers[(code, m)] = float(avg or 0)
        cols = {"cells": {}, "rows+0": {}, "sellers": {}, "RMs+0": {}, "segPB": {}}
        for m in self.months:
            got = [cell[(c, s, m)] for c, s in combos if cell.get((c, s, m))]
            cols["cells"][m] = sum(got) / len(got) if got else None
            every = [cell.get((c, s, m), 0) for c, s in combos]
            cols["rows+0"][m] = sum(every) / len(every) if every else None
            per = [sellers[(c, m)] for c in codes if sellers.get((c, m))]
            cols["sellers"][m] = sum(per) / len(per) if per else None
            allr = [sellers.get((c, m), 0) for c in codes]
            cols["RMs+0"][m] = sum(allr) / len(allr) if allr else None
            pb = [cell[(c, s, m)] for c, s in combos
                  if s == "PERSONAL BANKING" and cell.get((c, s, m))]
            cols["segPB"][m] = sum(pb) / len(pb) if pb else None
        self._table("CSO_UB Account_Opening_UB, average over the Ultimate RMs' own TAT",
                    desk.get(("CSO_UB", "Account_Opening_UB")), cols)
