"""Put back the ``trade_finance_data`` row of every register entry that has lost it.

The Trade Finance upload deletes the year's rows and inserts the file
(``staff_management/legacy_views.py``). An entry raised in the register keeps its
data but loses its link (``on_delete=SET_NULL``); when the uploaded file does not
carry that transaction, nothing re-links it (the mirror only goes TF -> register)
and the weekly Trade Finance Income report, which reads only
``trade_finance_data``, no longer sees it. Found 28 Dec 2026: HFCB/GTE/260910/01
(entry 20, raised 10 Sep 2026) - 2026 then held 518 rows with consecutive ids, one
upload batch.

For each entry with no linked row:
* a ``trade_finance_data`` row with the same reference and issue date that no entry
  holds is LINKED (no new row);
* otherwise the row is CREATED from the entry, exactly as the entry's own save
  would write it (``sync_to_trade_finance``). The entry itself is not re-saved, so
  its commission, reference and dates stay as recorded.

Lists only, unless --apply. Deletes nothing.

    python manage.py restore_trade_finance_rows            # list
    python manage.py restore_trade_finance_rows --apply    # write
    python manage.py restore_trade_finance_rows --year 2026 --apply
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from ...mirror import parse_tf_date
from ...models import TradeRegisterEntry


class Command(BaseCommand):
    help = "Re-create (or re-link) trade_finance_data rows for register entries that lost theirs."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="write; without it the entries are only listed")
        parser.add_argument("--year", help="only entries issued in this year (e.g. 2026)")

    def handle(self, *args, **opts):
        from apps.staff_management.models import TradeFinanceData

        orphans = TradeRegisterEntry.objects.filter(tf__isnull=True).order_by("issue_date", "pk")
        if opts.get("year"):
            orphans = orphans.filter(issue_date__year=int(opts["year"]))
        held = set(TradeRegisterEntry.objects.exclude(tf__isnull=True).values_list("tf_id", flat=True))

        linked = created = 0
        rows = []
        for e in orphans:
            ref = (e.guarantee_ref or "").strip()
            match = None
            if ref:
                for tf in TradeFinanceData.objects.filter(guarantee_ref__iexact=ref).exclude(pk__in=held):
                    if parse_tf_date(tf.issue_date) == e.issue_date:
                        match = tf
                        break
            what = "link to trade_finance_data {}".format(match.pk) if match else "create trade_finance_data row"
            rows.append((e, what))
            if not opts["apply"]:
                continue
            with transaction.atomic():
                if match:
                    TradeRegisterEntry.objects.filter(pk=e.pk).update(tf=match)
                    held.add(match.pk)
                    linked += 1
                else:
                    e.sync_to_trade_finance()
                    held.add(e.tf_id)
                    created += 1

        self.stdout.write("Register entries with no trade_finance_data row: {}".format(len(rows)))
        for e, what in rows:
            self.stdout.write("  entry {:>5}  {:<28} {:<10} {:<14} {:<22} commission {:>14,.2f}  -> {}".format(
                e.pk, e.guarantee_ref or "(no ref)", e.issue_date.isoformat() if e.issue_date else "",
                (e.segment or "")[:14], (e.originating_branch or "")[:22], float(e.commission or 0), what))
        if opts["apply"]:
            self.stdout.write(self.style.SUCCESS("Done: {} rows created, {} re-linked.".format(created, linked)))
        else:
            self.stdout.write("Nothing written. Run again with --apply to write.")
