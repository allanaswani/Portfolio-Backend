"""Which applications make one person's Weighted TAT what it is this month.

    python manage.py weighted_tat_explain SM1234
    python manage.py weighted_tat_explain SM1234 --month 2026-12
    python manage.py weighted_tat_explain --name "stephen mwenda"

The ETL ``weighted_tat_dashboard.py`` rebuilds the month every morning into
``weighted_tat_scores``. A person's TAT and error-rate parts are taken over
every iApply ACTION DATED IN THE MONTH on an application filed under their
sales code (``SellerCode``) - whoever took the action and whenever the
application was started. So an application opened in November and still being
worked in December counts in December.

This prints the stored row, then every such action with its step time, worked
out the way the ETL does it (accounts_tat.py / loan_tat_iapply_automation.py),
and the part figures those rows give beside the stored ones - when they agree,
the list is what the score was built from.

Read-only.
"""
import datetime

from django.core.management.base import BaseCommand, CommandError
from django.db import connection

#: accounts_tat.py's _STAGE_MAP, verbatim.
_ACC_STAGES = {}
for _stage, _names in (
    ("CSO APPLICATION", (
        "CSO Dispatch tools to customer", "CSO New Application Created",
        "CSO Pending missing documents", "CSO Processing Application With Corrections",
        "CSO Processing Application With Corrections returned by CPC",
        "CSO Processing Approved Application documents", "CSO Processing Rejected Application",
        "CSO To Dispatch tools to Customer", "CSO Unfunded Account",
        "DAO Processing Application With Corrections returned by CPC",
        "DAO Processing Application With Corrections", "DAO New Application Created",
        "DAO Dispatch tools to customer", "DAO Pending missing documents",
        "DAO Processing Rejected Application", "AO Application Created")),
    ("BOM APPLICATION", (
        "BOM Approve application after account opening",
        "BOM Approve application after account opening returned by CPC",
        "BOM Approve customer application documents", "BOM Processing approved application",
        "BOM To activate account after search",
        "BOM Approve created application & debit search fees",
        "BOM Processing Application Returned by RBO", "BOM Approve created application")),
    ("RBO APPLICATION", (
        "RBO Update Details in PROFITS after Search", "RBO Update Account Details in PROFITS")),
    ("CPC ACCOUNT MAINTENANCE", (
        "CPC Processing Approved Application", "CPC Processing approved application")),
    ("CPC GOV", (
        "GOV Validate application details vs details captured in the system",
        "GOV Awaiting receipt of tools", "GOV Processing Approved Application",
        "GOV To cancel application")),
    ("CPC CHANNELS", ("CHA Funded Account", "CHA To Order tools", "CHA To order tools")),
    ("LEGAL", ("LO Conduct Company Search", "LO Conduct Search")),
):
    for _n in _names:
        _ACC_STAGES[_n] = _stage

#: accounts_tat.py calculate_tat's terminal set, verbatim.
_ACC_TERMINAL = {
    "stored", "cancel", "reject", "decline", "archive", "complete",
    "stored archived - cancelled", "stored archived - approved",
    "stored archived - declined", "stored archived cancelled",
    "stored archived approved",
}
_KEY = "UPPER(REPLACE(TRIM({c}::text), ' ', ''))"
_ACC_COLS = ["ApplicationId", "ActionDate", "CreationDate", "StatusFrom", "StatusTo",
             "ActionUser", "ActionUserName", "DecisionType", "SellerCode"]


def _key(v):
    return str(v).replace(" ", "").upper()


def _mean_non_zero(values):
    values = values[values != 0]
    return float(values.mean()) if len(values) else 0.0


class Command(BaseCommand):
    help = "List the applications behind one person's Weighted TAT for a month."

    def add_arguments(self, parser):
        parser.add_argument("sales_code", nargs="?")
        parser.add_argument("--name", help="find the code by name in weighted_tat_scores")
        parser.add_argument("--month", help="YYYY-MM; default this month")

    def handle(self, *args, **opts):
        today = datetime.date.today()
        month = opts["month"] or f"{today:%Y-%m}"
        try:
            first = datetime.datetime.strptime(month, "%Y-%m").date()
        except ValueError:
            raise CommandError("--month is YYYY-MM")
        w = self.stdout.write

        code = _key(opts["sales_code"] or "")
        with connection.cursor() as cur:
            if not code:
                if not opts["name"]:
                    raise CommandError("Give a sales code or --name.")
                cur.execute("SELECT DISTINCT key, name FROM weighted_tat_scores "
                            "WHERE kind = 'person' AND name ILIKE %s",
                            [f"%{opts['name'].strip()}%"])
                found = cur.fetchall()
                if len(found) != 1:
                    raise CommandError(f"{len(found)} people match: {found}")
                code = found[0][0]
            cur.execute("""SELECT name, role, branch, tat_accounts, tat_accounts_score, tat_loans,
                                  tat_loans_score, account_error_rate, account_error_rate_score,
                                  loans_error_rate, loans_error_rate_score, ces_score,
                                  tat_sla_crm_score, weighted_score, computed_at
                           FROM weighted_tat_scores
                           WHERE report_month = %s AND kind = 'person' AND key = %s""",
                        [first, code])
            stored = cur.fetchone()

        w(f"\n{code}  -  Weighted TAT, {first:%B %Y}")
        if stored:
            (name, role, branch, ta, tas, tl, tls, ea, eas, el, els, ces, sla, ws, at) = stored
            w(f"  {name} · {role} · {branch}   (stored {at:%d %b %Y %H:%M})")
            w(f"  TAT accounts        {ta:8.2f} days  -> {tas}")
            w(f"  TAT loans           {tl:8.2f} days  -> {tls}")
            w(f"  Account error rate  {ea:8.3f}       -> {eas}")
            w(f"  Loans error rate    {el:8.3f}       -> {els}")
            w(f"  CES {ces}  ·  TAT SLA CRM {sla}  (no source table: scored at target)")
            w(f"  Weighted score      {ws:.4f}")
        else:
            w("  No stored row for this month (the ETL had not written it, or the role "
              "is not on the dashboard).")

        acc = self._accounts(code, first)
        loans = self._loans(code, first)
        self._print("ACCOUNT APPLICATIONS", acc, w)
        self._print("LOAN APPLICATIONS", loans, w)
        if stored:
            w("\nAgreement with the stored row:")
            for label, ours, theirs in (
                    ("TAT accounts", acc["tat"] if acc else 0.0, stored[3]),
                    ("TAT loans", loans["tat"] if loans else 0.0, stored[5]),
                    ("Account error rate", acc["err"] if acc else 0.0, stored[7]),
                    ("Loans error rate", loans["err"] if loans else 0.0, stored[9])):
                same = abs(ours - (theirs or 0.0)) < 0.005
                w(f"  {label:<20} rows give {ours:8.3f}  stored {theirs or 0:8.3f}  "
                  f"{'same' if same else 'DIFFERENT (the trail moved since the ETL ran)'}")

    # ── accounts: accounts_tat.py's dump, as weighted_tat_dashboard reads it ──
    def _accounts(self, code, first):
        import numpy as np
        import pandas as pd

        after = (first.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)
        cols = ", ".join(f'iat."{c}"' for c in _ACC_COLS)
        good = "'^[0-9]{4}-[0-9]{2}-[0-9]{2}'"
        act = f'CASE WHEN "ActionDate"::text ~ {good} THEN "ActionDate"::text::timestamp END'
        sql = f"""
            SELECT {cols}
            FROM iapply_accounts_tat iat
            LEFT JOIN customers c ON iat."Customerid"::int = c.cust_id::int
            WHERE iat."ApplicationId" IN (
                SELECT "ApplicationId" FROM iapply_accounts_tat
                WHERE {_KEY.format(c='"SellerCode"')} = %s AND {act} >= %s AND {act} < %s)
        """
        # A day either side: the exact month is cut from the parsed dates below.
        with connection.cursor() as cur:
            cur.execute("SET statement_timeout = 180000")
            cur.execute(sql, [code, first - datetime.timedelta(days=1),
                              after + datetime.timedelta(days=1)])
            rows = cur.fetchall()
        df = pd.DataFrame(rows, columns=_ACC_COLS)
        if df.empty:
            return None
        # accounts_tat.clean_dates: parsed, then any zone dropped keeping the
        # wall-clock time (not converted to UTC).
        for col in ("ActionDate", "CreationDate"):
            df[col] = pd.to_datetime(pd.to_datetime(df[col], errors="coerce").apply(
                lambda x: x.tz_localize(None) if pd.notnull(x) and getattr(x, "tz", None) else x),
                errors="coerce")
        for col in df.select_dtypes(include="object").columns:
            df[col] = df[col].astype(str).str.strip()
        df["stage"] = df["StatusFrom"].map(_ACC_STAGES).fillna("UNMAPPED")
        df = df.sort_values(["ApplicationId", "ActionDate"])
        df["TAT"] = df.groupby("ApplicationId")["ActionDate"].diff().fillna(
            df["ActionDate"] - df["CreationDate"])
        terminal = (df["StatusTo"].str.strip().str.lower().isin(_ACC_TERMINAL)
                    | df["ActionUserName"].str.split().str.get(0).str.strip()
                    .str.lower().isin(_ACC_TERMINAL))
        df.loc[terminal, "TAT"] = pd.Timedelta(0)
        df = df.reset_index(drop=True)
        df["TAT"] = pd.to_numeric(df["TAT"] / np.timedelta64(1, "D"), errors="coerce").fillna(0)
        df = df[df["TAT"] >= 0].copy()
        df["TAT"] = df.groupby(["ApplicationId", "stage", "ActionUser"])["TAT"].transform("cumsum")
        df["returned"] = df["DecisionType"].str.lower().str.contains("return", na=False)
        df["generated"] = False
        return self._month(df, code, first)

    # ── loans: loan_tat_iapply_automation.py's dump (loan_tat_seller) ─────────
    def _loans(self, code, first):
        from apps.staff_management import loan_tat_seller as lts

        cols = lts.COLUMNS + ["DecisionType"]
        after = (first.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)
        action = lts._DATE.format(c='"ActionDate"')
        created = lts._DATE.format(c='"createdAt"')
        select = ", ".join(f'ilt."{c}"' for c in cols)
        sql = f"""
            SELECT {select}, {lts.SEGMENT_SQL} AS banking_segment
            FROM {lts.TABLE} ilt
            LEFT JOIN customers c ON ilt."Customerid"::decimal = c.cust_id::decimal
            WHERE ilt."ApplicationId" IN (
                SELECT "ApplicationId" FROM {lts.TABLE}
                WHERE {_KEY.format(c='"SellerCode"')} = %s
                  AND (({action} >= %s AND {action} < %s) OR ({created} >= %s AND {created} < %s)))
        """
        with connection.cursor() as cur:
            cur.execute("SET statement_timeout = 180000")
            cur.execute(sql, [code, first, after, first, after])
            rows = cur.fetchall()
        df = lts._month_steps(rows, first.year, first.month, cols)
        if df is None or df.empty:
            return None
        df = df.copy()
        df["returned"] = df["DecisionType"].str.lower().str.contains("return", na=False)
        return self._month(df, code, first, already_month=True)

    @staticmethod
    def _month(df, code, first, already_month=False):
        if not already_month:
            df = df[df["ActionDate"].dt.strftime("%Y-%m") == f"{first:%Y-%m}"]
        df = df[df["SellerCode"].map(_key) == code]
        if df.empty:
            return None
        acted = df[~df["generated"]]
        return {
            "rows": df.sort_values(["ApplicationId", "ActionDate"]),
            "tat": _mean_non_zero(df["TAT"]),
            "err": (int(acted["returned"].sum()) / len(acted)) if len(acted) else 0.0,
            "actions": len(acted), "returned": int(acted["returned"].sum()),
        }

    @staticmethod
    def _print(title, part, w):
        w(f"\n{title}")
        if not part:
            w("  none with an action this month")
            return
        rows = part["rows"]
        w(f"  {rows['ApplicationId'].nunique()} application(s), {part['actions']} action(s), "
          f"{part['returned']} returned  ->  TAT {part['tat']:.2f} days (mean of the non-zero "
          f"steps), error rate {part['err']:.3f}")
        for app, g in rows.groupby("ApplicationId", sort=False):
            created = g["CreationDate"].min()
            w(f"\n  {app}   started {created:%d %b %Y}" if created == created else f"\n  {app}")
            for _, r in g.iterrows():
                tag = "  (current status, not an action)" if r["generated"] else (
                    "  RETURNED" if r["returned"] else "")
                when = f"{r['ActionDate']:%d %b %H:%M}" if r["ActionDate"] == r["ActionDate"] else "-"
                w(f"    {when:<13} {str(r['StatusFrom'])[:46]:<46} -> {str(r['StatusTo'])[:30]:<30} "
                  f"{str(r['ActionUser'])[:14]:<14} {r['TAT']:7.2f}d{tag}")
