"""Property sales no feed carries (auction, facilitated), entered by
Administration and counted on the person's and the branch manager's
property line - Hannah Muthoni's auction sale, Charline Audrey's Bongo
Gardens plot (Dec 2026)."""
import datetime
from types import SimpleNamespace
from unittest import mock

from django.test import TestCase

from . import workbook_cards as wc
from .live_scorecard import PROPERTY_ENTRIES, entered_property_sales

URL = "/staff_management/scorecard-automation/manual-figures/property-sales/"


def entries():
    return {"HM1001": [
        {"id": "a", "property": "Karuku Court 343", "date": "2026-10-07",
         "amount": 13_550_000, "kind": "auction", "branch": "Upper Hill"},
        {"id": "b", "property": "Old sale", "date": "2025-12-01",
         "amount": 1, "kind": "other", "branch": "Upper Hill"}],
        "CA2002": [{"id": "c", "property": "Bongo Gardens plot 95", "date": "2026-11-16",
                    "amount": 580_000, "kind": "facilitated", "branch": "Upper Hill Branch"}]}


class EnteredPropertySalesTests(TestCase):
    def test_the_person_the_branch_and_the_month(self):
        wc.save_file(PROPERTY_ENTRIES, entries(), "t", "t")
        units, value, latest, _ = entered_property_sales("hm1001", 2026)
        self.assertEqual((units, value, latest), (1, 13_550_000, datetime.date(2026, 10, 7)))
        # A September card does not take an October sale.
        self.assertEqual(entered_property_sales("HM1001", 2026,
                                                up_to=datetime.date(2026, 9, 30))[0], 0)
        # The branch manager's card: both, "Upper Hill" however it is spelt.
        units, value, _l, _e = entered_property_sales(year=2026, branch="UPPER HILL")
        self.assertEqual((units, value), (2, 14_130_000))

    def test_nothing_entered_is_nothing(self):
        self.assertEqual(entered_property_sales("HM1001", 2026)[:2], (0, 0.0))

    def test_the_property_line_adds_them_even_off_every_feed(self):
        from . import live_scorecard as ls

        wc.save_file(PROPERTY_ENTRIES, entries(), "t", "t")
        with mock.patch.object(ls, "_property_sales_ytd", return_value=(0, 0.0, False, None, [])), \
                mock.patch.object(ls, "_afh_property_ytd", return_value=(0, 0.0, False)):
            got = ls.live_actuals("HM1001", staff_name="Hannah Muthoni",
                                  wanted={"property_units", "property_value"},
                                  as_at=datetime.date(2026, 11, 30))
        self.assertEqual(got["property_units"]["value"], 1)
        self.assertEqual(got["property_value"]["value"], 13_550_000)
        self.assertIn("entered by Administration", got["property_units"]["as_at_label"])


class PropertySaleCommandTests(TestCase):
    def test_dry_run_apply_repeat_list_remove(self):
        from io import StringIO

        from django.core.management import CommandError, call_command

        person = SimpleNamespace(name="Hannah Muthoni", branch="Upper Hill")
        with mock.patch("apps.staff_management.live_scorecard.resolve_person",
                        lambda code: person if code == "HM1001" else None), \
                mock.patch("apps.staff_management.live_scorecard.roster_row", lambda c: None), \
                mock.patch("apps.staff_management.live_scorecard.pf_for", lambda c, r: "1001"), \
                mock.patch("apps.staff_management.management.commands.card_doctor._by_name",
                           lambda who: [("HM1001", "Hannah Muthoni")]):
            args = ["Hannah Muthoni", "--property", "Karuku Court 343", "--buyer",
                    "Victor Gitau Ndirangu", "--date", "2026-10-07", "--amount",
                    "13,550,000", "--kind", "auction"]
            out = StringIO()
            call_command("property_sale", *args, stdout=out)
            self.assertIn("Nothing saved", out.getvalue())
            self.assertEqual(entered_property_sales("HM1001", 2026)[0], 0)
            out = StringIO()
            call_command("property_sale", *args, "--apply", stdout=out)
            self.assertIn("13,550,000", out.getvalue())
            self.assertEqual(entered_property_sales("HM1001", 2026)[:2], (1, 13_550_000))
            with self.assertRaises(CommandError):
                call_command("property_sale", *args, "--apply", stdout=StringIO())
            out = StringIO()
            call_command("property_sale", "--list", stdout=out)
            ident = out.getvalue().split()[0]
            call_command("property_sale", "--remove", ident, stdout=StringIO())
            self.assertEqual(entered_property_sales("HM1001", 2026)[0], 0)


class PropertySaleScreenTests(TestCase):
    def setUp(self):
        from django.contrib.auth.models import User
        from rest_framework.test import APIClient

        self.client = APIClient()
        self.client.force_authenticate(User.objects.create_superuser("root.admin", password="x"))
        person = SimpleNamespace(name="Hannah Muthoni", branch="Upper Hill")
        for target, value in (("resolve_person", lambda code: person if code == "HM1001" else None),
                              ("roster_row", lambda code: None),
                              ("pf_for", lambda code, row: "1001")):
            p = mock.patch(f"apps.staff_management.live_scorecard.{target}", value)
            p.start()
            self.addCleanup(p.stop)

    def test_only_an_administrator(self):
        from django.contrib.auth.models import User

        self.client.force_authenticate(User.objects.create_user("some.one"))
        self.assertEqual(self.client.get(URL).status_code, 403)
        self.assertEqual(self.client.post(URL, {}, format="json").status_code, 403)

    def test_add_list_refuse_a_repeat_and_remove(self):
        sale = {"sales_code": "hm 1001", "property": "Karuku Court, South B, House 343",
                "buyer": "Victor Gitau Ndirangu", "date": "2026-10-07",
                "amount": "13,550,000", "kind": "auction"}
        r = self.client.post(URL, sale, format="json")
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(r.data["entry"]["branch"], "Upper Hill")
        self.assertEqual(entered_property_sales("HM1001", 2026)[:2], (1, 13_550_000))
        self.assertEqual(self.client.post(URL, sale, format="json").status_code, 400)
        self.assertEqual(self.client.post(URL, dict(sale, sales_code="ZZ9"),
                                          format="json").status_code, 400)
        listed = self.client.get(URL).data["entries"]
        self.assertEqual(listed[0]["sales_code"], "HM1001")
        gone = self.client.delete(f"{URL}?sales_code=HM1001&id={r.data['entry']['id']}")
        self.assertEqual(gone.status_code, 200)
        self.assertEqual(entered_property_sales("HM1001", 2026)[0], 0)
