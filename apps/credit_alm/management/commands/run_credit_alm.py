"""Compute a Credit / ALM analysis now, in this process, and keep it as a run
- the same as the page's "Run again".

    python manage.py run_credit_alm deposits
    python manage.py run_credit_alm portfolio_vintage
    python manage.py run_credit_alm restructured
    python manage.py run_credit_alm all
"""
from django.core.management.base import BaseCommand, CommandError

from apps.credit_alm import lake
from apps.credit_alm.models import AlmRun


class Command(BaseCommand):
    help = "Compute a Credit / ALM analysis (deposits, portfolio_vintage, restructured or all)."

    def add_arguments(self, parser):
        parser.add_argument("kind", choices=[k for k, _ in AlmRun.KINDS] + ["all"])
        parser.add_argument("--months", type=int, default=60, help="deposits: months of history (default 60)")

    def handle(self, *args, **opts):
        kinds = [k for k, _ in AlmRun.KINDS] if opts["kind"] == "all" else [opts["kind"]]
        failed = []
        for kind in kinds:
            params = {"months": opts["months"]} if kind == AlmRun.DEPOSITS else {}
            self.stdout.write("{}: computing...".format(kind))
            run = lake.start(kind, requested_by="manage.py run_credit_alm", params=params, synchronous=True)
            if run.status == AlmRun.DONE:
                self.stdout.write(self.style.SUCCESS("{}: done, run {}".format(kind, run.id)))
                for measure, value in (run.result or {}).get("summary") or []:
                    self.stdout.write("  {} | {}".format(measure, value))
            elif run.status == AlmRun.RUNNING:
                self.stdout.write("{}: already running (run {}), left alone".format(kind, run.id))
            else:
                failed.append(kind)
                self.stdout.write(self.style.ERROR("{}: failed - {}".format(kind, run.error.split(chr(10))[0])))
        if failed:
            raise CommandError("failed: " + ", ".join(failed))
