"""Show, step by step, where one loan application's "Bank TAT" days went.

The card's TAT (Loan) is ``total_bank_tat`` (see loan_tat_list). The iApply
report (datawarehouse-etls loan_tat_iapply_automation.py) builds it from
``iapply_loan_tat``, a row per status change:

* each step's days = its ActionDate minus the previous step's ActionDate; the
  first step counts from the application's CreationDate (calculate_tat);
* a step whose new status (or acting user) is stored / cancel / reject /
  decline / archive counts 0 (calculate_tat, mask_terminal);
* total_bank_tat = all steps added up, across EVERY stage of the application,
  not only the branch (TAT_MAX -> Total_Bank_TAT).

This prints the same steps with that arithmetic, and the total the summary
table holds, so the two can be compared.

    python manage.py loan_tat_trail CL12195
    python manage.py loan_tat_trail CL12195 --email <address>

Reads only; changes nothing.
"""
import datetime

from django.core.management.base import BaseCommand, CommandError

TERMINAL = {'stored', 'cancel', 'reject', 'decline', 'archive',
            'stored archived - cancelled', 'stored archived - declined',
            'stored archived - disbursed', 'stored archived cancelled',
            'stored archived disbursed', 'stored cancelled & archive',
            'stored declined & archived', 'stored disbursed'}


def _ts(value):
    if value in (None, ""):
        return None
    if isinstance(value, datetime.datetime):
        return value.replace(tzinfo=None)
    try:
        return datetime.datetime.fromisoformat(str(value).strip()[:19])
    except ValueError:
        return None


class Command(BaseCommand):
    help = "Step-by-step trail behind one application's Bank TAT."

    def add_arguments(self, parser):
        parser.add_argument("application")
        parser.add_argument("--email", action="append", default=[],
                            help="mail the trail to this address (repeatable)")

    def handle(self, *args, **o):
        from django.db import connection

        app = o["application"].strip().upper()
        with connection.cursor() as cur:
            cur.execute(
                'SELECT "CreationDate"::text, "ActionDate"::text, "StatusFrom"::text, '
                '"StatusTo"::text, "ActionUserName"::text, "ActionUser"::text '
                'FROM iapply_loan_tat WHERE UPPER(TRIM("ApplicationId"::text)) = %s',
                [app])
            steps = cur.fetchall()
            cur.execute(
                "SELECT total_bank_tat, status_to, seller, seller_code, creation_date "
                "FROM iapply_loan_approvals_data_dump "
                "WHERE UPPER(TRIM(application_id)) = %s", [app])
            summary = cur.fetchone()
        if not steps:
            raise CommandError(f"{app}: no rows in iapply_loan_tat.")

        steps = sorted(steps, key=lambda s: _ts(s[1]) or datetime.datetime.max)
        created = _ts(steps[0][0])
        lines = [f"{app} - created {created:%d %b %Y %H:%M}" if created else f"{app}"]
        if summary:
            lines.append(f"Seller {summary[2]} ({summary[3]}); current status: {summary[1]}")
        lines.append("")
        lines.append(f"{'Action date':<18} {'Days':>7} {'Running':>8}  Step (from -> to), by")
        prev, total = created, 0.0
        for c, a, frm, to, name, user in steps:
            at = _ts(a)
            days = ((at - prev).total_seconds() / 86400) if (at and prev) else 0.0
            first = (str(user or "").split() or [""])[0].strip().lower()
            terminal = str(to or "").strip().lower() in TERMINAL or first in TERMINAL
            counted = 0.0 if terminal else days
            total += counted
            note = "  (closing step, counted 0)" if terminal else ""
            lines.append(f"{(at.strftime('%d %b %Y %H:%M') if at else '?'):<18} "
                         f"{counted:>7.2f} {total:>8.2f}  {frm or ''} -> {to or ''}, "
                         f"{name or user or ''}{note}")
            prev = at or prev
        lines.append("")
        lines.append(f"Total from the steps: {total:.2f} days")
        if summary and summary[0] is not None:
            lines.append(f"total_bank_tat on the card's table: {float(summary[0]):.2f} days")
        text = "\n".join(lines)
        self.stdout.write(text)

        to = [a.strip() for a in o["email"] if a and a.strip()]
        if to:
            from django.conf import settings
            from django.core.mail import EmailMessage
            EmailMessage(subject=f"TAT (Loan) trail - {app}", body=text,
                         from_email=settings.DEFAULT_FROM_EMAIL, to=to).send(fail_silently=False)
            self.stdout.write(f"\nMailed to {', '.join(to)}")
