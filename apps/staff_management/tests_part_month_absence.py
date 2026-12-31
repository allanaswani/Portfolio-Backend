"""An absence HR gives in part months (Hildah Nkatha Mwirabua, 1.5 months
from 18 Jan 2026: 10.5 months worked) takes exactly that out of the target."""

from django.test import SimpleTestCase

from . import workbook_cards as wc


class BranchTransferMovesTheCardTests(SimpleTestCase):
    """Anitah Onchong'a (AGO4352), Teller: the back-office List said Buruburu,
    the roster says Thika; a branch move recorded on the Proration screen puts
    her card at Thika from its month (31 Dec 2026)."""

    def _call(self, month):
        import datetime
        from unittest import mock

        spec = wc.SPECS[wc.BACK_OFFICE]
        holder = type("H", (), {"sales_code": "AGO4352", "role": "Teller",
                                "sheet": spec.role_sheets["Teller"],
                                "branch": "Buruburu"})()
        col = spec.list_cols["branch"]
        row = [""] * (col + 1)
        rows = [list(row), list(row), list(row)]
        rows[1][col], rows[2][col] = "Buruburu", "Thika"
        book = {"cards": {}, "tables": {"List": rows}}
        with mock.patch.object(wc, "proration", return_value={
                "AGO4352": [{"reason": "transfer", "from": "2026-11"}]}), \
                mock.patch.object(wc, "roster_roles", return_value={
                    "AGO4352": ("Anitah", "Teller", "THIKA BRANCH", "4352", True)}):
            return wc.role_after_change(spec, book, holder,
                                        datetime.date(2026, month, 28))

    def test_from_the_move_the_card_sits_at_the_rosters_branch(self):
        spec = wc.SPECS[wc.BACK_OFFICE]
        self.assertEqual(self._call(12), ("Teller", spec.role_sheets["Teller"], "Thika"))

    def test_before_the_move_the_list_stands(self):
        self.assertIsNone(self._call(10))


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
