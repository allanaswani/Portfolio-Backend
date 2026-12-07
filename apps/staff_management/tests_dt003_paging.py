"""QA defect DT-003 (Dec 2026): Branch Drawdowns, Insurance Policies and Weighted
Sales each showed exactly 5,000 rows. The screens crawled the list a page at a
time in the browser and stopped at 500 pages of 10; Export used the same rows.

The screens now page on the server. These lists must report the true total,
search on the server, and download the WHOLE filtered list in one request."""
import csv
import datetime
import io

from django.contrib.auth.models import Group, User
from django.db import connection
from django.test import override_settings
from rest_framework.test import APITestCase

from .models import DailyDormancyConvertedAccount, DailySalesAccountsWithCto, DrawdownDaily, InsurancePolicy

UNMANAGED = (DrawdownDaily, DailySalesAccountsWithCto, DailyDormancyConvertedAccount)


def _csv_rows(response):
    body = b"".join(response.streaming_content).decode("utf-8-sig")
    return list(csv.reader(io.StringIO(body)))


# The warehouse tables are created in the test database, so nothing is routed to
# the real warehouse (same as tests_portfolio_allocations).
@override_settings(DATABASE_ROUTERS=[])
class ServerPagedListsTests(APITestCase):
    N = 25

    def setUp(self):
        with connection.schema_editor() as editor:
            for model in UNMANAGED:
                editor.create_model(model)
        self.addCleanup(self._drop)
        admin = User.objects.create_user(username="viewer")
        admin.groups.add(Group.objects.get_or_create(name="admin_viewer")[0])
        self.client.force_authenticate(admin)

        day = datetime.date(2026, 11, 2)
        DrawdownDaily.objects.bulk_create([DrawdownDaily(
            drawdown_dt=day, drawdown_dt_1=day, account_number=9783700000 + i, cust_id=1000 + i,
            customer_name="ACME LTD" if i == 7 else f"CUSTOMER {i}", salesperson="DSR507" if i < 3 else "RM1",
            id_product=1, product_desc="OVERDRAFT", loan_officer_id="X", loan_officer_name="X",
            final_interest=13.0, loan_term_days=0, loan_term_months=0, unit_code=19, net_drawdown=1000.0,
            gross_drawdown=1000.0, customer_segment="MASS", fkgd_category=1, description="X",
        ) for i in range(self.N)])
        InsurancePolicy.objects.bulk_create([InsurancePolicy(
            insured="ACME LTD" if i == 7 else f"INSURED {i}", policy_no=f"P{i}", code="DSR1",
            month="Nov", year="2026") for i in range(self.N)])
        DailySalesAccountsWithCto.objects.bulk_create([DailySalesAccountsWithCto(
            acc_num=f"97830{i:05d}", full_name="ACME LTD" if i == 7 else f"NAME {i}", sale_code="DSR1",
        ) for i in range(self.N)])
        DailyDormancyConvertedAccount.objects.bulk_create([DailyDormancyConvertedAccount(
            acc_num=f"97831{i:05d}", full_name="ACME LTD" if i == 7 else f"NAME {i}",
        ) for i in range(self.N)])

    def _drop(self):
        with connection.schema_editor() as editor:
            for model in UNMANAGED:
                editor.delete_model(model)

    URLS = (
        "/staff_management/drawdown-daily/",
        "/staff_management/insurance-policy/",
        "/staff_management/weighted-sales-daily-accounts/",
        "/staff_management/weighted-sales-dormancy-converted/",
    )

    def test_each_list_reports_the_true_total_and_pages_through_all_of_it(self):
        for url in self.URLS:
            first = self.client.get(url, {"page_size": 10}).json()
            self.assertEqual(first["count"], self.N, url)
            last = self.client.get(url, {"page_size": 10, "page": 3}).json()
            self.assertEqual(len(last["results"]), self.N - 20, url)
            seen = {r["id"] for p in (1, 2, 3)
                    for r in self.client.get(url, {"page_size": 10, "page": p}).json()["results"]}
            self.assertEqual(len(seen), self.N, url)       # no row repeated or skipped

    def test_search_runs_on_the_server(self):
        for url in self.URLS:
            found = self.client.get(url, {"search": "acme"}).json()
            self.assertEqual(found["count"], 1, url)

    def test_search_matches_a_seller_code_and_an_account_number(self):
        url = "/staff_management/drawdown-daily/"
        self.assertEqual(self.client.get(url, {"search": "DSR507"}).json()["count"], 3)
        self.assertEqual(self.client.get(url, {"search": "9783700007"}).json()["count"], 1)

    def test_download_is_the_whole_filtered_list_in_one_request(self):
        for url in self.URLS:
            everything = _csv_rows(self.client.get(url, {"download": "csv"}))
            self.assertEqual(len(everything) - 1, self.N, url)          # minus the header row
            filtered = _csv_rows(self.client.get(url, {"download": "csv", "search": "acme"}))
            self.assertEqual(len(filtered) - 1, 1, url)

    def test_insurance_summary_counts_every_policy(self):
        InsurancePolicy.objects.filter(policy_no="P0").update(premiums=100, sum_insured=500000, product=" MOTOR ")
        InsurancePolicy.objects.filter(policy_no="P1").update(premiums=50, sum_insured=500000, product="MOTOR")
        InsurancePolicy.objects.filter(policy_no="P2").update(premiums=30, product="")
        s = self.client.get("/staff_management/insurance-policy/summary/").json()
        self.assertEqual(s["policies"], self.N)
        self.assertEqual(s["premiums"], 180.0)
        self.assertEqual(s["sum_insured"], 1000000.0)
        motor = next(p for p in s["by_product"] if p["label"] == "MOTOR")
        self.assertEqual((motor["count"], motor["premiums"]), (2, 150.0))
        other = next(p for p in s["by_product"] if p["label"] == "Other")
        self.assertEqual(other["count"], self.N - 2)   # blank and missing products are "Other"

    def test_trade_finance_summary_is_in_shillings(self):
        """amount x fx_rate, as the report's amount_lcy (trade_finance_report.py:768)."""
        from .models import TradeFinanceData
        base = dict(originating_branch="HQ", rm_name="R", guarantee_ref="G", customer_id=1, segment="S",
                    our_customer="C", beneficiary="B", issue_date="", expiry_date="", month="NOVEMBER",
                    year="2026")
        TradeFinanceData.objects.create(**base, product_type="BID BOND", currency="USD", amount_fcy=1000,
                                        fx_rate=129.5, commission_lcy=2000)
        TradeFinanceData.objects.create(**base, product_type="BID BOND", currency="KES", amount_fcy=500000,
                                        fx_rate=1, commission_lcy=60000)
        TradeFinanceData.objects.create(**dict(base, year="2025"), product_type="LC", currency="KES",
                                        amount_fcy=1, fx_rate=1, commission_lcy=0)
        s = self.client.get("/staff_management/trade-finance/summary/", {"year": "2026"}).json()
        self.assertEqual(s["facilities"], 2)
        self.assertEqual(s["amount_kes"], 629500.0)          # 1,000 x 129.5 + 500,000 x 1
        self.assertEqual(s["commission_kes"], 62000.0)
        self.assertEqual(s["by_product"], [{"label": "BID BOND", "count": 2, "amount_kes": 629500.0}])
        usd = next(c for c in s["by_currency"] if c["currency"] == "USD")
        self.assertEqual((usd["amount_fcy"], usd["amount_kes"]), (1000.0, 129500.0))
        self.assertEqual(self.client.get("/staff_management/trade-finance/summary/").json()["facilities"], 3)

    def test_excel_download(self):
        response = self.client.get("/staff_management/drawdown-daily/", {"download": "xlsx"})
        self.assertEqual(response.status_code, 200)
        self.assertIn("spreadsheetml", response["Content-Type"])
