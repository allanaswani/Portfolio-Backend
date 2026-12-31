"""An absence HR gives in part months (Hildah Nkatha Mwirabua, 1.5 months
from 18 Jan 2026: 10.5 months worked) takes exactly that out of the target."""

from django.test import SimpleTestCase

from . import workbook_cards as wc


class PartMonthAbsenceTests(SimpleTestCase):
    entry = {"reason": "compassionate_leave", "from": "2026-01", "to": "2026-02",
             "months": 1.5}

    def test_after_the_absence_the_months_given_are_out(self):
        self.assertEqual(wc.excluded_months(self.entry, 2026, 12), 1.5)

    def test_inside_the_absence_never_more_than_the_span_reached(self):
        self.assertEqual(wc.excluded_months(self.entry, 2026, 1), 1)

    def test_without_months_every_month_of_the_span_is_out(self):
        entry = {k: v for k, v in self.entry.items() if k != "months"}
        self.assertEqual(wc.excluded_months(entry, 2026, 12), 2)

    def test_a_dated_reason_ignores_months(self):
        entry = {"reason": "promotion", "from": "2026-08", "months": 1.5}
        self.assertEqual(wc.excluded_months(entry, 2026, 12), 8)
