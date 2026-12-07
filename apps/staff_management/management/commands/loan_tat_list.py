"""List the loan applications behind a card's "TAT (Loan)" figure, worst first.

The card's TAT (Loan) (live_scorecard._tat_ytd) is the average
``total_bank_tat`` of this year's rows in ``iapply_loan_approvals_data_dump``:
the holder's own seller code first; a back-office holder, who is never the
seller, reads their branch (or, for the RBO team, the bank). This prints the
same rows, so the average shown here is the card's figure, and writes them to
an Excel file to send to whoever has to clear them.

    python manage.py loan_tat_list --code DSR123
    python manage.py loan_tat_list --branch 500
    python manage.py loan_tat_list --bank
    python manage.py loan_tat_list --branch 500 --year 2026 --out /tmp/x.xlsx
    python manage.py loan_tat_list --code VJK1459 --email <your work address>

--email sends the Excel file to that address (repeat it for more), so the
file never has to be copied off the server.

Reads only; changes nothing.
"""
import datetime

from django.core.management.base import BaseCommand, CommandError

COLUMNS = [
    ("application_id", "Application"),
    ("name", "Customer"),
    ("branch", "Branch"),
    ("product_name", "Product"),
    ("seller", "Seller"),
    ("seller_code", "Seller code"),
    ("creation_date", "Created"),
    ("status_to", "Current status"),
    ("open_closed", "Open / closed"),
    ("amount_requested", "Amount requested"),
    ("total_bank_tat", "Bank TAT (days)"),
]


class Command(BaseCommand):
    help = "List the applications behind a TAT (Loan) figure, worst first."

    def add_arguments(self, parser):
        who = parser.add_mutually_exclusive_group(required=True)
        who.add_argument("--code", help="the person's seller / sales code")
        who.add_argument("--branch", type=int, help="the numeric branch code")
        who.add_argument("--bank", action="store_true", help="every branch")
        parser.add_argument("--year", type=int, default=datetime.date.today().year)
        parser.add_argument("--sla", type=int, default=7,
                            help="days counted as inside the standard (card: 7)")
        parser.add_argument("--show", type=int, default=30,
                            help="rows printed on screen (all go to the file)")
        parser.add_argument("--out", help="Excel file to write")
        parser.add_argument("--email", action="append", default=[],
                            help="mail the Excel file to this address (repeatable)")

    def handle(self, *args, **o):
        from django.db import connection

        if o["code"]:
            who = "UPPER(TRIM(COALESCE(seller_code, ''))) = UPPER(TRIM(%s))"
            key, label = [o["code"].strip()], f"seller {o['code'].strip().upper()}"
        elif o["branch"] is not None:
            who, key, label = "branch = %s", [o["branch"]], f"branch {o['branch']}"
        else:
            who, key, label = "TRUE", [], "bank"

        cols = ", ".join(c for c, _ in COLUMNS)
        sql = (f"SELECT {cols} FROM iapply_loan_approvals_data_dump "
               f"WHERE EXTRACT(YEAR FROM creation_date) = %s AND {who} "
               f"AND total_bank_tat IS NOT NULL "
               f"ORDER BY total_bank_tat DESC, creation_date")
        with connection.cursor() as cur:
            cur.execute(sql, [o["year"]] + key)
            rows = cur.fetchall()

        w = self.stdout.write
        if not rows:
            msg = f"No {o['year']} applications with a bank TAT for {label}."
            if o["code"]:
                msg += (" A back-office card then reads the branch: run again "
                        "with --branch <branch number>.")
            raise CommandError(msg)

        tat = [float(r[-1]) for r in rows]
        mean = sum(tat) / len(tat)
        over = sum(1 for t in tat if t > o["sla"])
        w(f"{label}, {o['year']}: {len(rows)} rows, average bank TAT "
          f"{mean:.1f} days (the card's figure); {over} over {o['sla']} days.")
        # How far the few worst pull the average up - the point of the list.
        for n in (5, 10, 20):
            if len(tat) > n:
                rest = tat[n:]
                w(f"  without the worst {n:>2}: {sum(rest) / len(rest):.1f} days")
        w("")
        w(f"{'Application':<16} {'Days':>7}  {'Status':<28} {'Customer':<30} Seller")
        for r in rows[:o["show"]]:
            d = dict(zip((c for c, _ in COLUMNS), r))
            w(f"{str(d['application_id'] or ''):<16} {float(d['total_bank_tat']):>7.1f}  "
              f"{str(d['status_to'] or '')[:28]:<28} {str(d['name'] or '')[:30]:<30} "
              f"{d['seller'] or ''} ({d['seller_code'] or ''})")

        out = o["out"] or (f"/tmp/loan_tat_{label.replace(' ', '_')}_"
                           f"{o['year']}.xlsx")
        self._write(out, rows, label, o["year"], mean)
        w("")
        w(f"All {len(rows)} rows written to {out}")
        to = [a.strip() for a in o["email"] if a and a.strip()]
        if to:
            self._mail(to, out, label, o["year"], len(rows), mean, over, o["sla"])
            w(f"Mailed to {', '.join(to)}")

    def _mail(self, to, path, label, year, count, mean, over, sla):
        import os

        from django.conf import settings
        from django.core.mail import EmailMessage

        msg = EmailMessage(
            subject=f"TAT (Loan) - {label}, {year}",
            body=(f"{label}, {year}: {count} applications, average bank TAT "
                  f"{mean:.1f} days; {over} over {sla} days.\n\n"
                  f"The attached file lists every application, worst first."),
            from_email=settings.DEFAULT_FROM_EMAIL, to=to)
        with open(path, "rb") as fh:
            msg.attach(os.path.basename(path), fh.read(),
                       "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        # A send that failed must say so, not print "Mailed".
        msg.send(fail_silently=False)

    def _write(self, path, rows, label, year, mean):
        from openpyxl import Workbook
        from openpyxl.styles import Font

        wb = Workbook()
        ws = wb.active
        ws.title = "Loans by TAT"
        ws.append([f"TAT (Loan) - {label}, {year}: average bank TAT "
                   f"{mean:.1f} days over {len(rows)} rows, worst first"])
        ws["A1"].font = Font(bold=True)
        ws.append([h for _, h in COLUMNS])
        for cell in ws[2]:
            cell.font = Font(bold=True)
        for r in rows:
            ws.append([v.replace(tzinfo=None) if isinstance(v, datetime.datetime)
                       and v.tzinfo else (float(v) if hasattr(v, "is_finite") else v)
                       for v in r])
        for col, width in zip("ABCDEFGHIJK", (16, 34, 8, 30, 26, 12, 18, 30, 12, 16, 14)):
            ws.column_dimensions[col].width = width
        ws.freeze_panes = "A3"
        wb.save(path)
