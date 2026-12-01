"""Print what an ETL report's Excel output holds for some words. Read-only.

    docker run --rm -v /data/apps/datascience/etls/attachments:/att:ro \
        hf-backend:latest python manage.py report_file_probe \
        "/att/Branch Customers Transactions Activity - 29-Nov-26.xlsx" ULTIMATE DIASPORA

Every sheet's name and size, then each sheet's header rows and every row
holding one of the words (case-insensitive), first 40 columns.
"""
from django.core.management.base import BaseCommand


def _fmt(v):
    if isinstance(v, float):
        return f"{v:.4f}"
    return "" if v is None else str(v)


class Command(BaseCommand):
    help = "Show rows of an ETL report workbook that mention the given words."

    def add_arguments(self, parser):
        parser.add_argument("path")
        parser.add_argument("words", nargs="*")
        parser.add_argument("--headers", type=int, default=3,
                            help="leading rows of each sheet to print (default 3)")

    def handle(self, *args, **options):
        import openpyxl

        words = [w.upper() for w in options["words"]]
        wb = openpyxl.load_workbook(options["path"], read_only=True, data_only=True)
        for ws in wb.worksheets:
            rows = list(ws.iter_rows(values_only=True))
            self.stdout.write(f"\n=== {ws.title} ({len(rows)} rows)")
            shown = 0
            for i, row in enumerate(rows):
                cells = [_fmt(c) for c in row[:40]]
                if not any(cells):
                    continue
                hit = any(w in c.upper() for c in cells for w in words)
                if shown < options["headers"] or hit:
                    self.stdout.write(f"{i + 1:>4}: " + " | ".join(cells))
                    if not hit:
                        shown += 1
