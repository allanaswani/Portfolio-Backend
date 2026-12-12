"""Read-only proof for ISA (Independent Sales Agent) commission automation.

    python manage.py isa_probe

Writes nothing. Prints ids, accounts, amounts and codes only - no customer
names - so the output can be pasted back from the jump server.

What it proves, against the deals the desk already paid (Jul/Aug/Sep memos
SD/2026/08/1799, SD/2026/09/2069, SD/2026/10/2348):

1. the agent code typed on the iApply application (b_cr_lamast.dealerid);
2. which iApply customer field equals the core cust_id on the drawdown
   (b_cr_remast LACU -> b_cr_cumast), so an application can be tied to its
   drawdown without the desk's hand lookup;
3. the automatic per-month, per-agent drawdown totals to set beside the memos;
4. the iApply decision vocabulary (offer / approval / commitment fee steps);
5. which Postgres tables carry application_id with a loan account, and what
   iapply_loan_approvals_data_dump holds for the paid applications.

Lake credentials come from the TRINO_* environment, as in
apps.hf_collections.collateral.
"""
from __future__ import annotations

import datetime
import decimal
import os
from collections import defaultdict

from django.core.management.base import BaseCommand

# application -> (agent paid by the desk, desk loan account or "", amount, paying month)
DESK_PAID = {
    "RL20417": ("AGT012", "9307", 7000000, "2026-08"),
    "RL20473": ("AGT006", "9330", 3000000, "2026-08"),
    "CL11153": ("AGT038", "490001069", 1000000, "2026-09"),
    "CL11821": ("AGT014", "460002870", 54999000, "2026-09"),
    "CL11822": ("AGT014", "460002871", 9602158, "2026-09"),
    "RL20652": ("AGT012", "9376", 1520000, "2026-09"),
    "RL20721": ("AGT010", "9379", 1500000, "2026-09"),
    "RL20617": ("AGT006", "9382", 3570000, "2026-09"),
    "RL20618": ("AGT006", "9383", 3410000, "2026-09"),
    "RL20677": ("AGT006", "9405", 3570000, "2026-09"),
    "RL20817": ("AGT010", "9409", 2385000, "2026-09"),
    "RL20681": ("AGT011", "50001836", 1960000, "2026-09"),
    "RL20891": ("AGT012", "9419", 1021000, "2026-10"),
    "RL20874": ("AGT012", "9432", 7000000, "2026-10"),
    "RL20882": ("AGT010", "9430", 1200000, "2026-10"),
    "RL21128": ("AGT017", "460002906", 453070, "2026-10"),
    "AF1523": ("AGT017", "50001858", 4400000, "2026-10"),
    "AF1524": ("AGT017", "50001859", 3150000, "2026-10"),
    "RL20624": ("AGT004", "", 1890000, "2026-10"),
    "RL20959": ("AGT039", "", 3000000, "2026-10"),
    "RL20369": ("AGT010", "approval", 82000000, "2026-10"),
    "RL20055": ("AGT004", "approval", 5997114, "2026-10"),
}
CUSTOMER_FIELDS = ("cu_clnum", "crm_id", "cbs_global", "cu_idori", "cu_ucn")


def norm(value):
    """Ids/accounts as text without padding: ' 0000009376 ' -> '9376', 1224437.00 -> '1224437'."""
    if value is None:
        return ""
    if isinstance(value, float):
        value = decimal.Decimal(str(value))
    if isinstance(value, decimal.Decimal):
        value = value.to_integral_value() if value == value.to_integral_value() else value
    text = str(value).strip()
    if text.endswith(".0"):
        text = text[:-2]
    return text.lstrip("0")


def as_date(value):
    if isinstance(value, datetime.datetime):
        return value.date()
    return value


def quoted(values):
    return ",".join("'" + str(v).replace("'", "''") + "'" for v in values)


class Command(BaseCommand):
    help = "Read-only: prove the ISA agent -> application -> drawdown chain against the paid memos."

    def handle(self, *args, **options):
        self.lake = self._lake()
        apps = self.applications()
        customers = self.customers({c for a in apps.values() for c in a["customers"]})
        drawdowns = self.drawdowns()
        links, winner = self.link(apps, customers, drawdowns)
        self.desk_check(apps, links)
        self.monthly(apps, links, drawdowns)
        self.field_report(winner)
        self.dealer_values()
        self.decisions()
        self.postgres()

    # ---------------------------------------------------------------- lake
    def _lake(self):
        import trino
        import urllib3
        from trino.auth import BasicAuthentication

        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        user = (os.environ.get("TRINO_USER") or "").strip().strip("'\"")
        password = (os.environ.get("TRINO_PASSWORD") or "").strip().strip("'\"")
        if not os.environ.get("TRINO_HOST") or not user or not password:
            raise SystemExit("TRINO_HOST / TRINO_USER / TRINO_PASSWORD are not set in this container.")
        return trino.dbapi.connect(
            host=os.environ["TRINO_HOST"], port=int(os.environ.get("TRINO_PORT", "8443")), user=user,
            auth=BasicAuthentication(user, password), catalog=os.environ.get("TRINO_CATALOG", "delta"),
            http_scheme=os.environ.get("TRINO_HTTP_SCHEME", "https"), verify=False)

    def q(self, sql):
        cur = self.lake.cursor()
        cur.execute(sql)
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]

    def say(self, text=""):
        self.stdout.write(text)

    def applications(self):
        rows = self.q(
            "SELECT la.la_id, TRIM(la.dealerid) AS dealerid, la.la_produ, la.la_date, la.la_appamt, "
            "la.gr_loanaccnr, re.id2 AS cu_id "  # one row per applicant link; collapsed below
            "FROM bronze_db.b_cr_lamast la LEFT JOIN bronze_db.b_cr_remast re "
            "ON re.id1 = la.la_id AND re.inf = 'LACU' AND re.typ = 'AP' "
            "WHERE UPPER(TRIM(la.dealerid)) LIKE 'AGT%' OR la.la_id IN (" + quoted(DESK_PAID) + ")")
        apps = {}
        for r in rows:
            a = apps.setdefault(r["la_id"], {
                "dealer": (r["dealerid"] or "").upper(), "product": norm(r["la_produ"]),
                "date": as_date(r["la_date"]), "amount": float(r["la_appamt"] or 0),
                "account": norm(r["gr_loanaccnr"]), "customers": set()})
            if r["cu_id"]:
                a["customers"].add(r["cu_id"].strip())
        self.say(f"== 1. iApply applications: {len(apps)} "
                 f"({sum(1 for a in apps.values() if a['dealer'].startswith('AGT'))} carry an AGT code, "
                 f"{sum(1 for a in apps.values() if not a['customers'])} with no LACU customer link)")
        return apps

    def customers(self, ids):
        out = {}
        ids = sorted(ids)
        for i in range(0, len(ids), 500):
            for r in self.q("SELECT cu_id, " + ", ".join(CUSTOMER_FIELDS) + " FROM bronze_db.b_cr_cumast "
                            "WHERE cu_id IN (" + quoted(ids[i:i + 500]) + ")"):
                out[r["cu_id"].strip()] = {f: norm(r[f]) for f in CUSTOMER_FIELDS if norm(r[f])}
        return out

    def drawdowns(self):
        """drawdown_daily (Postgres) is what the desk's drawdown report reads; the lake's
        rpt_ceo_drawdowns was found missing account 9383 (RL20618), so it is only the fallback."""
        from django.db import connection

        sql = ("SELECT account_number, cust_id, drawdown_dt, id_product, net_drawdown "
               "FROM {t} WHERE drawdown_dt >= DATE '2026-01-01'")
        try:
            with connection.cursor() as cur:
                cur.execute(sql.format(t="drawdown_daily"))
                cols = [c[0] for c in cur.description]
                rows = [dict(zip(cols, r)) for r in cur.fetchall()]
            source = "Postgres drawdown_daily"
        except Exception as exc:  # noqa: BLE001
            self.say(f"   drawdown_daily not readable here ({str(exc)[:80]}); using the lake copy")
            rows = self.q(sql.format(t="gold_db.rpt_ceo_drawdowns"))
            source = "lake gold_db.rpt_ceo_drawdowns"
        out = [{"account": norm(r["account_number"]), "cust": norm(r["cust_id"]),
                "date": as_date(r["drawdown_dt"]), "product": norm(r["id_product"]),
                "amount": float(r["net_drawdown"] or 0)} for r in rows]
        have = {d["account"] for d in out}
        self.say(f"   drawdowns since 1 Jan 2026 from {source}: {len(out)}; account 9383 present: {'9383' in have}")
        return out

    def link(self, apps, customers, drawdowns):
        """application -> drawdown: the account iApply holds, else same core customer + product,
        on/after the application date, closest amount; one drawdown serves one application."""
        by_account = {d["account"]: d for d in drawdowns}
        by_cust = defaultdict(list)
        for d in drawdowns:
            by_cust[d["cust"]].append(d)
        used, links, winner = set(), {}, defaultdict(int)
        for la_id in sorted(apps, key=lambda k: apps[k]["date"] or datetime.date.min):
            a = apps[la_id]
            if a["account"] and a["account"] in by_account and a["account"] not in used:
                links[la_id] = (by_account[a["account"]], "iapply account")
                used.add(a["account"])
                continue
            found = []
            for cu in a["customers"]:
                for field, core in customers.get(cu, {}).items():
                    for d in by_cust.get(core, []):
                        if d["account"] in used or d["product"] != a["product"]:
                            continue
                        if a["date"] and d["date"] and d["date"] < a["date"]:
                            continue
                        found.append((abs(d["amount"] - a["amount"]), d["date"], field, d))
            if found:
                found.sort(key=lambda f: (f[0], f[1]))
                _, _, field, d = found[0]
                links[la_id] = (d, f"customer {field}")
                used.add(d["account"])
                winner[field] += 1
        return links, winner

    def desk_check(self, apps, links):
        self.say("\n== 2. Deals the desk paid vs the automatic chain")
        self.say(f"{'app':9} {'desk':7} {'iApply':8} {'desk acct':11} {'auto acct':11} {'auto amt':>12} {'desk amt':>12} how / result")
        ok = 0
        for la_id, (agent, account, amount, month) in DESK_PAID.items():
            a = apps.get(la_id, {})
            d, how = links.get(la_id, (None, ""))
            auto_acct = d["account"] if d else ""
            auto_amt = f"{d['amount']:,.0f}" if d else ""
            if account == "approval":
                verdict = "approval only (no drawdown expected)"
            elif not account:
                verdict = "desk account not known"
            else:
                verdict = "MATCH" if auto_acct == account and a.get("dealer") == agent else "DIFFERENT"
                ok += verdict == "MATCH"
            self.say(f"{la_id:9} {agent:7} {a.get('dealer') or '-':8} {account:11} {auto_acct or '-':11} "
                     f"{auto_amt:>12} {amount:>12,.0f} {how} -> {verdict}")
        self.say(f"   {ok} of {sum(1 for v in DESK_PAID.values() if v[1] and v[1] != 'approval')} "
                 "drawdowns the desk paid are matched end to end.")

    def monthly(self, apps, links, drawdowns):
        self.say("\n== 3. Automatic agent drawdowns by drawdown month (AGT-coded applications only)")
        tot = defaultdict(lambda: [0, 0.0])
        for la_id, (d, _) in links.items():
            agent = apps[la_id]["dealer"]
            if agent.startswith("AGT") and d["date"]:
                key = (d["date"].strftime("%Y-%m"), agent)
                tot[key][0] += 1
                tot[key][1] += d["amount"]
        month_tot = defaultdict(lambda: [0, 0.0])
        for (month, agent), (n, amt) in sorted(tot.items()):
            self.say(f"   {month} {agent:7} {n:3} {amt:>15,.2f}")
            month_tot[month][0] += n
            month_tot[month][1] += amt
        for month, (n, amt) in sorted(month_tot.items()):
            self.say(f"   {month} TOTAL   {n:3} {amt:>15,.2f}")
        unlinked = [k for k, a in apps.items() if a["dealer"].startswith("AGT") and k not in links]
        self.say(f"   AGT applications with no drawdown found (pending, declined or not linked): {len(unlinked)}")
        self.say("\n== 3b. Each linked AGT drawdown since 1 Oct 2026 (app, agent, app date, account, date, product, amount)")
        for la_id, (d, how) in sorted(links.items(), key=lambda x: (x[1][0]["date"] or datetime.date.min)):
            a = apps[la_id]
            if a["dealer"].startswith("AGT") and d["date"] and d["date"] >= datetime.date(2026, 10, 1):
                self.say(f"   {la_id:9} {a['dealer']:7} {a['date']} {d['account']:11} {d['date']} "
                         f"{d['product']:6} {d['amount']:>15,.2f} {how}")

    def field_report(self, winner):
        self.say("\n== 4. iApply customer field that equals the drawdown cust_id: "
                 + (", ".join(f"{f}={n}" for f, n in sorted(winner.items(), key=lambda x: -x[1])) or "none"))

    def dealer_values(self):
        self.say("\n== 5. Values typed in iApply dealerid (top 80, to catch typos)")
        rows = self.q("SELECT TRIM(dealerid) AS v, COUNT(*) AS n, MIN(la_date) AS first, MAX(la_date) AS last "
                      "FROM bronze_db.b_cr_lamast WHERE dealerid IS NOT NULL AND TRIM(dealerid) <> '' "
                      "GROUP BY TRIM(dealerid) ORDER BY 2 DESC LIMIT 80")
        for r in rows:
            self.say(f"   {r['v']!r:14} {r['n']:6} {as_date(r['first'])} .. {as_date(r['last'])}")

    def decisions(self):
        self.say("\n== 6. iApply decision steps on AGT applications (to find offer acceptance / commitment fee)")
        rows = self.q(
            "SELECT dec_type, dec_code, dec_role, SUBSTR(COALESCE(dec_desc, ''), 1, 50) AS dec_desc, COUNT(*) AS n "
            "FROM bronze_db.b_cr_lamast_dec WHERE la_id IN (SELECT la_id FROM bronze_db.b_cr_lamast "
            "WHERE UPPER(TRIM(dealerid)) LIKE 'AGT%') GROUP BY 1, 2, 3, 4 ORDER BY 5 DESC LIMIT 60")
        for r in rows:
            self.say(f"   {r['dec_type']!s:6} {r['dec_code']!s:10} {r['dec_role']!s:10} {r['n']:5} {r['dec_desc']}")

    # ------------------------------------------------------------ postgres
    def postgres(self):
        from django.db import connection

        self.say("\n== 7. Postgres")
        try:
            with connection.cursor() as cur:
                cur.execute(
                    "SELECT table_name, string_agg(column_name, ',' ORDER BY ordinal_position) "
                    "FROM information_schema.columns WHERE table_schema = 'public' GROUP BY table_name "
                    "HAVING bool_or(column_name = 'application_id') "
                    "AND bool_or(column_name ILIKE '%%account%%')")
                for name, cols in cur.fetchall():
                    acc = [c for c in cols.split(",") if "account" in c.lower()]
                    self.say(f"   table with application_id + account: {name} ({', '.join(acc)})")
                cur.execute("SELECT * FROM iapply_loan_approvals_data_dump WHERE application_id IN ("
                            + quoted(DESK_PAID) + ")")
                cols = [c[0] for c in cur.description]
                keep = [c for c in ("application_id", "product", "amount_approved", "amount_disbursed",
                                    "status_to", "approval_date", "offer_letter_generation",
                                    "drawdown_initiation_credit", "approval_month", "seller_code") if c in cols]
                rows = cur.fetchall()
                self.say(f"   iapply_loan_approvals_data_dump rows for the paid applications: {len(rows)}")
                self.say("   " + " | ".join(keep))
                last = {}
                for r in rows:
                    rec = dict(zip(cols, r))
                    last[rec["application_id"]] = rec
                for app in DESK_PAID:
                    rec = last.get(app)
                    self.say("   " + (" | ".join(str(rec.get(c)) for c in keep) if rec else f"{app} | not in table"))
        except Exception as exc:  # noqa: BLE001 - report and finish; this is a probe
            self.say(f"   Postgres part could not run here: {str(exc)[:200]}")
