import datetime as dt
import io
import math
from unittest import mock

import pandas as pd
from django.contrib.auth.models import Group, User
from django.test import TestCase
from rest_framework.test import APIClient

from . import deposits, lake, portfolio, sheets, vintage
from .models import AlmRun, MarketRate, RestructureListing, RestructureSource

D = dt.date


def listing_csv(rows):
    """Rows laid out as Credit's sheet: 0 ACCT NO., 1 Period, 2 name, 3 months,
    4 amount, 7 product, 10 classification, 22 reason, 23 what changed."""
    out = io.StringIO()
    for r in rows:
        cells = [""] * 24
        for i, v in r.items():
            cells[i] = v
        out.write(",".join('"{}"'.format(c) for c in cells) + "\n")
    return out.getvalue().encode("utf-8")


HEADER = {0: "ACCT NO.", 1: "Period", 2: "ACCOUNT NAME"}


class ListingTests(TestCase):

    def test_events_repeats_and_rows_not_used(self):
        data = listing_csv([
            HEADER,
            {0: "00123", 1: "2024-03-31T00:00:00", 2: "A", 4: "1000", 7: "VUNA HELA", 10: "2.WATCH",
             23: "EXTENSION & CAPITALIZATION"},
            {0: "123", 1: "Mar 2024", 2: "A again"},                 # same account and month
            {0: "123", 1: "Sep 2025", 23: "CAPITALIZTION OF ARREARS"},  # second restructure
            {0: "456", 1: "", 2: "no period"},
            {0: "Total", 1: "Mar 2024"},
            {0: "789", 1: "1 Jan 2022", 23: "MORATORIUM"},
        ])
        ev, sk = vintage.read_listing_bytes("listing.csv", data)
        self.assertEqual(len(ev), 3)
        self.assertEqual(list(ev[ev["account"] == "123"]["event_no"]), [1, 2])
        first = ev[(ev["account"] == "123") & (ev["event_no"] == 1)].iloc[0]
        self.assertEqual(first["restructure_month"], D(2024, 3, 31))
        self.assertEqual(first["grade_listed"], 2)
        self.assertEqual(first["restructure_type"], "Capitalisation & Extension")
        self.assertEqual(set(sk["Reason"]), {"same account and month listed again", "no readable Period",
                                             "account is not a number"})

    def test_restructure_types(self):
        self.assertEqual(vintage.restructure_type("ARREARS CAPITALISATION"), "Capitalisation")
        self.assertEqual(vintage.restructure_type("MORATORIUM & CAPITALIZATION"), "Capitalisation & Moratorium")
        self.assertEqual(vintage.restructure_type("REDUCED INSTALMENT"), "Other")
        self.assertEqual(vintage.restructure_type("  "), "Not stated")

    def test_events_before_the_graded_history_are_not_used(self):
        data = listing_csv([{0: "1", 1: "Sep 2021"}, {0: "2", 1: "Oct 2021"}, {0: "3", 1: "Jan 2022"}])
        ev, sk = vintage.read_listing_bytes("l.csv", data)
        ld = vintage.usable(vintage.ListingData(events=ev, skipped=sk))
        self.assertEqual(sorted(ld.events["account"]), ["2", "3"])
        self.assertIn("30 Sep 2021", ld.skipped.iloc[-1]["Reason"])

    def test_a_file_that_is_not_a_listing(self):
        with self.assertRaises(ValueError):
            vintage.read_listing_bytes("l.csv", b"a,b,c\n1,2,3\n")
        with self.assertRaises(ValueError):
            vintage.read_listing_bytes("l.pdf", b"x")


class ProfitsRestructureTests(TestCase):

    def test_events_from_postings(self):
        raw = pd.DataFrame({
            "account": ["123", "123", None, "456"],
            "restructure_month": [D(2024, 3, 31), D(2024, 4, 30), D(2024, 3, 31), D(2025, 1, 31)],
            "codes": ["44122,99100", "44122", "99101", "99910"],
            "postings": [3, 1, 1, 1], "amount": [100.0, 50.0, 1.0, 9.0],
            "product": ["VUNA", "VUNA", None, "UPL"], "u": [1, 1, 2, 3], "t": [5, 5, 5, 4], "s": [9, 9, 8, 7]})
        seen = []
        ld = vintage.profits_events(lambda sql: seen.append(sql) or raw, codes=[99100, 44122, 7])
        self.assertIn("justification_code IN (44122, 99100)", seen[0])     # unknown code dropped
        self.assertIn("reversed_flg = '0'", seen[0])
        self.assertEqual(ld.source, "profits")
        self.assertEqual(ld.codes, (44122, 99100))
        self.assertEqual(len(ld.events), 3)
        self.assertEqual(list(ld.events[ld.events["account"] == "123"]["event_no"]), [1, 2])
        first = ld.events.iloc[0]
        self.assertEqual(first["restructure_type"], "Loan restructure & Arrears capitalisation")
        self.assertEqual(ld.events[ld.events["account"] == "456"].iloc[0]["restructure_type"],
                         "Rebooked as a new loan")
        self.assertEqual(len(ld.skipped), 1)                                # key not on the loan book
        with self.assertRaises(ValueError):
            vintage.clean_codes([1, 2])

    def test_against_listing(self):
        ev = pd.DataFrame({"account": ["1", "1", "2"], "restructure_month": [D(2024, 3, 31), D(2025, 6, 30),
                                                                             D(2024, 8, 31)]})
        listed = pd.DataFrame({"account": ["1", "3"], "restructure_month": [D(2024, 4, 30), D(2024, 5, 31)]})
        flags, t = vintage.against_listing(ev, listed)
        self.assertEqual(flags, [True, False, False])
        a = t[t["Year"] == "All"].iloc[0]
        self.assertEqual((a["Profits events"], a["Also in Credit's listing"], a["Listing events"],
                          a["Also in Profits"]), (3, 1, 2, 1))
        self.assertAlmostEqual(a["Share of listing found in Profits"], 0.5)


class VintageMathTests(TestCase):

    def frame(self):
        # three events Normal going in, two in month k=10, one in k=20
        return pd.DataFrame({
            "performing_at_restructure": [True, True, True, False],
            "k": [10, 10, 20, 10], "vintage_year": [2024, 2024, 2025, 2024],
            "months_observed": [24, 24, 12, 24], "default_mob": [3, None, 6, 2],
        })

    def test_vintage_against_the_book_of_its_own_months(self):
        rates = {10: {"loans": 100, "rates": {m: 0.01 * m for m in range(1, 25)}},
                 20: {"loans": 100, "rates": {m: 0.02 * m for m in range(1, 13)}}}
        t = vintage.compare_with_book(self.frame(), rates, mobs=[6, 12, 24])
        all_ = t[t["Restructured in"] == "All"].iloc[0]
        # month 6: events 1, 2, 3 observed; 2 of 3 defaulted; book = (2*0.06 + 1*0.12) / 3
        self.assertAlmostEqual(all_["Restructured M6"], 2 / 3)
        self.assertAlmostEqual(all_["Book M6"], (2 * 0.06 + 0.12) / 3)
        # month 24: only the two k=10 events are observed
        self.assertAlmostEqual(all_["Restructured M24"], 0.5)
        self.assertAlmostEqual(all_["Book M24"], 0.24)
        y25 = t[t["Restructured in"] == 2025].iloc[0]
        self.assertTrue(pd.isnull(y25["Restructured M24"]))        # not reached: blank, not zero

    def test_book_rates_are_cut_where_the_month_has_not_reached(self):
        base = pd.DataFrame({"k": [10, 10, 10], "default_mob": [2, 5, None], "loans": [1, 1, 8],
                             "balance": [1, 1, 1]})
        r = vintage.baseline_rates(base, last_i=14)
        self.assertEqual(sorted(r[10]["rates"]), [1, 2, 3, 4])
        self.assertAlmostEqual(r[10]["rates"][2], 0.1)
        self.assertAlmostEqual(r[10]["rates"][4], 0.1)

    def test_baseline_sql_holds_the_rules(self):
        sql = vintage.BASELINE_SQL
        self.assertIn("lt IN ('4', '5')", sql)                    # no overdrafts, no type-6 mobile
        self.assertIn("NOT LIKE '%MOBILE%'", sql)
        self.assertIn("acc NOT IN ({accounts})", sql)              # restructured accounts are not the book
        self.assertIn("bd.i > p.k", sql)                           # default after the restructure month
        self.assertIn("s.first_i BETWEEN a.last_i - 1 AND a.last_i + 1", sql)   # successor account


def td_frame(**over):
    row = {"idx": 1, "grp": "Retail", "segment_code": 9, "ccy": "KES", "tenor": "1 - 3 months",
           "size_band": "< 1M", "rate_band": "8% - 10%", "matured": 10, "matured_bal": 1000.0,
           "old_bal_x_rate": 9000.0, "old_bal_rated": 1000.0, "rolled": 6, "rolled_bal": 600.0,
           "topup_bal": 50.0, "new_bal_x_rate": 5600.0, "new_bal_rated": 700.0, "new_term_days": 540,
           "held": 1, "held_bal": 100.0, "moved": 2, "moved_bal": 150.0}
    row.update(over)
    return pd.DataFrame([row])


class DepositMathTests(TestCase):

    def test_moved_to_a_new_account_counts_as_rolled_over(self):
        r = deposits._td_row(td_frame(), "Tenor", "1 - 3 months")
        self.assertAlmostEqual(r["Rollover rate (value) %"], 0.75)
        self.assertAlmostEqual(r["Rollover rate, same account only (value) %"], 0.60)
        self.assertAlmostEqual(r["Run-off rate (value) %"], 0.25)
        self.assertAlmostEqual(r["Rollover rate (count) %"], 0.8)
        self.assertAlmostEqual(r["Rate before %"], 9.0)
        self.assertAlmostEqual(r["Rate on rollover %"], 8.0)
        self.assertAlmostEqual(r["Average new term (days)"], 90.0)

    def test_tenor_by_segment_together(self):
        data = {"td": pd.concat([td_frame(), td_frame(segment_code=4, grp="Wholesale", tenor="Over 12 months")]),
                "ends": [D(2026, 10, 31), D(2026, 11, 30)]}
        t = deposits.td_cross(data, "segment")
        self.assertEqual(list(t["Tenor"]), ["1 - 3 months", "Over 12 months"])
        self.assertEqual(list(t["Segment"]), ["MASS", "LARGE ENTERPRISES"])

    def test_the_td_query_follows_a_new_account(self):
        sql = deposits.TD_SQL.format(before=3, after=7)
        self.assertIn("INTERVAL '3' DAY", sql)
        self.assertIn("INTERVAL '7' DAY", sql)
        self.assertIn("nt.cust = g.cust AND nt.idx = g.idx + 1", sql)
        self.assertIn("LEAST(1e0", sql)                            # never more than the matured balance

    def test_core_is_capped_and_maturity_slotted(self):
        ends = [D(2020 + (i + 11) // 12, (i + 11) % 12 + 1, 28) for i in range(25)]
        tot = [{"idx": i, "me": ends[i], "cat": "CA", "grp": "Retail", "segment_code": 9, "accounts": 10,
                "bal": 100.0 + i, "bal_x_rate": 0.0, "bal_rated": 0.0} for i in range(25)]
        pools = [{"pool": 0, "idx": i, "cat": "CA", "grp": "Retail", "accounts": 10, "bal": 100.0 * 0.99 ** i}
                 for i in range(25)]
        data = {"ends": ends, "totals": pd.DataFrame(tot), "pools": pd.DataFrame(pools)}
        core, prof, _ = deposits.core_analysis(data)
        r = core.iloc[0]
        self.assertEqual(r["Core recommended %"], 0.90)            # growing balance: the BCBS cap decides
        self.assertEqual(r["Core set by"], "BCBS cap")
        self.assertAlmostEqual(r["Monthly decay (worst pool) %"], 0.01, places=6)
        self.assertEqual(r["Behavioural maturity used (months)"], 60.0)   # 100 months measured, cap 60
        total = prof[prof["Category"] == "Total"].iloc[0]
        self.assertAlmostEqual(total["Total"], 124.0)
        self.assertAlmostEqual(sum(total[b[0]] for b in deposits.BANDS), 124.0, places=6)

    def test_treasury_fills_only_a_blank_tbill(self):
        f = lambda sql: pd.DataFrame({"report_date": [D(2026, 9, 30)], "kes_ytm": [0.087781]})  # noqa: E731
        tr = deposits.treasury_rates(f)
        self.assertEqual(tr, {"2026-09": 8.778})
        m = deposits.merged_rates({"2026-09": {"cbr": 9.5, "tbill_91": 8.1}, "2026-08": {"cbr": 9.75,
                                                                                          "tbill_91": None}}, tr)
        self.assertEqual(m["2026-09"]["tbill_91"], 8.1)                    # typed wins
        m = deposits.merged_rates({}, tr)
        self.assertEqual(m["2026-09"], {"cbr": None, "tbill_91": 8.778})
        self.assertEqual(deposits.treasury_rates(lambda sql: 1 / 0), {})  # unreadable: no rates, no failure

    def test_cbr_from_core_banking_fills_a_blank_cbr(self):
        f = lambda sql: pd.DataFrame({"month": ["2025-12", "2026-02", "2026-03"],  # noqa: E731
                                      "lo": [9.0, 8.75, 8.5], "hi": [9.0, 8.75, 8.75]})
        cbr = deposits.profits_cbr(f)
        self.assertEqual(cbr, {"2025-12": 9.0, "2026-02": 8.75})           # loans disagree in March: left out
        m = deposits.merged_rates({"2026-02": {"cbr": 9.1, "tbill_91": None}}, {}, cbr)
        self.assertEqual(m["2026-02"]["cbr"], 9.1)                          # typed wins
        self.assertEqual(m["2025-12"], {"cbr": 9.0, "tbill_91": None})
        self.assertEqual(deposits.profits_cbr(lambda sql: 1 / 0), {})

    def test_market_rates_join_the_trend_by_month(self):
        trend = pd.DataFrame({"Month End": [D(2026, 10, 31), D(2026, 11, 30)]})
        t = deposits.with_market_rates(trend, {"2026-11": {"cbr": 9.5, "tbill_91": None}})
        self.assertTrue(pd.isnull(t["CBR %"].iloc[0]))            # no rate entered: blank
        self.assertEqual(t["CBR %"].iloc[1], 9.5)


class PortfolioTests(TestCase):

    def test_curves_leave_unreached_months_blank(self):
        rows = pd.DataFrame({
            "cohort_year": [2024, 2024, 2026], "accounts": [80, 20, 50], "amount": [800.0, 200.0, 500.0],
            "default_mob": [None, 5, 1], "graded_mob": [None, 6, None], "age": [24, 24, 3],
        })
        c = portfolio.curve(rows, "cohort_year", max_mob=12).set_index("cohort_year")
        self.assertAlmostEqual(c.loc[2024, "M4"], 0.0)
        self.assertAlmostEqual(c.loc[2024, "M5"], 0.2)
        self.assertAlmostEqual(c.loc[2026, "M1"], 1.0)
        self.assertTrue(pd.isnull(c.loc[2026, "M4"]))
        g = portfolio.curve(rows, "cohort_year", max_mob=12, mob_col="graded_mob").set_index("cohort_year")
        self.assertAlmostEqual(g.loc[2024, "M6"], 0.2)

    def test_the_cohort_query_holds_the_rules(self):
        sql = portfolio.COHORTS_SQL.format(restructured="FALSE", first="2016-01-01", dpd=90,
                                           graded_from="2021-09-30", first_graded="2021-10-01")
        self.assertIn("lt <> '2'", sql)                            # overdrafts out
        self.assertIn("dpd > 90", sql)
        self.assertIn("me >= DATE '2021-09-30'", sql)              # grades only once they exist
        self.assertIn("disb < DATE '2021-10-01' THEN NULL", sql)
        self.assertIn("year(drawdown_fst_dt) > 1990", sql.replace("l.", ""))   # year-0000 placeholders

    def test_graded_cohorts_start_in_october_2021(self):
        f = pd.DataFrame({"y": [2021, 2021, 2022], "m": [9, 10, 1]})
        self.assertEqual(list(portfolio.graded_cohorts(f)["m"]), [10, 1])


class SheetTests(TestCase):

    def test_clean_and_workbook(self):
        res = sheets.clean({"summary": [["a", float("nan")]], "charts": {"x": [math.inf, 1]},
                            "sheets": [sheets.sheet("k", "Name", "H", pd.DataFrame(
                                {"Month End": [D(2026, 1, 31)], "Share %": [0.5], "Count": [3],
                                 "Label": ["x"]}))]})
        self.assertIsNone(res["summary"][0][1])
        self.assertIsNone(res["charts"]["x"][0])
        self.assertEqual(res["sheets"][0]["kinds"], ["date", "pct", "int", "text"])
        from openpyxl import load_workbook

        wb = load_workbook(io.BytesIO(sheets.workbook("T", res)))
        self.assertEqual(wb.sheetnames, ["Summary", "Name"])
        self.assertEqual(wb["Name"].cell(3, 2).value, 0.5)


class AutoRefreshTests(TestCase):

    def setUp(self):
        # no lake in tests: the dates are unknown unless a test sets them
        p = mock.patch.object(lake, "lake_latest", return_value=None)
        self.latest = p.start()
        self.addCleanup(p.stop)

    def test_a_newer_day_in_the_lake_recomputes(self):
        dates = {"loans": "2026-12-15", "deposits": "2026-11-30", "treasury": "2026-09-30"}
        self.latest.return_value = {"dates": dates}
        for kind in (AlmRun.DEPOSITS, AlmRun.PORTFOLIO, AlmRun.RESTRUCTURED):
            params = {"lake": lake.input_key(kind, dates)}
            if kind != AlmRun.DEPOSITS:
                params.update(lake.source_params())
            AlmRun.objects.create(kind=kind, status=AlmRun.DONE, params=params)
        with mock.patch.object(lake, "start") as start:
            self.assertIsNone(lake.auto_refresh())                     # everything read today's day
            start.assert_not_called()
        self.latest.return_value = {"dates": {**dates, "loans": "2026-12-16"}}
        with mock.patch.object(lake, "start"):
            self.assertEqual(lake.auto_refresh(), AlmRun.PORTFOLIO)     # deposits did not move
        self.latest.return_value = {"dates": dates}
        MarketRate.objects.create(month=D(2026, 11, 1), cbr=9.5)
        with mock.patch.object(lake, "start"):
            self.assertEqual(lake.auto_refresh(), AlmRun.DEPOSITS)      # a typed rate is an input

    def test_lake_dates_and_input_keys(self):
        f = lambda sql: pd.DataFrame({"loans": [D(2026, 12, 15)], "deposits": [D(2026, 11, 30)],  # noqa: E731
                                      "treasury": [None]})
        dates = lake.read_lake_dates(f)
        self.assertEqual(dates, {"loans": "2026-12-15", "deposits": "2026-11-30", "treasury": None})
        self.assertEqual(lake.input_key(AlmRun.PORTFOLIO, dates), "loans 2026-12-15")
        self.assertTrue(lake.input_key(AlmRun.DEPOSITS, dates).startswith("deposits 2026-11-30 treasury None typed 0"))
        self.assertIsNone(lake.input_key(AlmRun.PORTFOLIO, None))

    def test_one_run_at_a_time_and_a_new_listing_is_due(self):
        with mock.patch.object(lake, "start") as start:
            self.assertEqual(lake.auto_refresh(), AlmRun.DEPOSITS)
            start.assert_called_once()
        AlmRun.objects.create(kind=AlmRun.DEPOSITS, status=AlmRun.RUNNING)
        with mock.patch.object(lake, "start") as start:
            self.assertIsNone(lake.auto_refresh())               # something is running
            start.assert_not_called()
        AlmRun.objects.all().update(status=AlmRun.DONE)
        AlmRun.objects.create(kind=AlmRun.PORTFOLIO, status=AlmRun.DONE)
        with mock.patch.object(lake, "start") as start:
            # Profits is the default source: due with no listing at all
            self.assertEqual(lake.auto_refresh(), AlmRun.RESTRUCTURED)
        AlmRun.objects.create(kind=AlmRun.RESTRUCTURED, status=AlmRun.DONE, params=lake.source_params())
        with mock.patch.object(lake, "start") as start:
            self.assertIsNone(lake.auto_refresh())               # up to date
        RestructureSource.objects.create(source="profits", codes=[99100, 99101])
        with mock.patch.object(lake, "start") as start:
            self.assertEqual(lake.auto_refresh(), AlmRun.RESTRUCTURED)   # codes changed
        AlmRun.objects.create(kind=AlmRun.RESTRUCTURED, status=AlmRun.DONE, params=lake.source_params())
        old = RestructureListing.objects.create(file_name="a.ods", sha256="x")
        RestructureSource.objects.all().update(source="listing")
        AlmRun.objects.create(kind=AlmRun.RESTRUCTURED, status=AlmRun.DONE, listing=old,
                              params=lake.source_params())
        with mock.patch.object(lake, "start") as start:
            self.assertIsNone(lake.auto_refresh())
        RestructureListing.objects.create(file_name="b.ods", sha256="y")
        with mock.patch.object(lake, "start") as start:
            self.assertEqual(lake.auto_refresh(), AlmRun.RESTRUCTURED)   # a newer listing

    def test_a_run_that_died_with_its_worker_is_released(self):
        run = AlmRun.objects.create(kind=AlmRun.DEPOSITS, status=AlmRun.RUNNING)
        AlmRun.objects.filter(pk=run.pk).update(started_at=run.started_at - dt.timedelta(hours=4))
        self.assertIsNone(lake.running(AlmRun.DEPOSITS))
        self.assertEqual(AlmRun.objects.get(pk=run.pk).status, AlmRun.FAILED)

    def test_a_failed_computation_is_recorded(self):
        with mock.patch.object(lake, "compute", side_effect=RuntimeError("lake down")):
            run = lake.start(AlmRun.DEPOSITS, synchronous=True)
        self.assertEqual(run.status, AlmRun.FAILED)
        self.assertIn("lake down", run.error)


class RestructureSourcesTests(TestCase):

    def test_matches_by_account_and_by_customer(self):
        import tempfile
        from django.core.management import call_command
        from .management.commands import restructure_sources as rs

        self.assertEqual(rs.digits("0040012345"), "40012345")
        self.assertEqual(rs.digits(40012345.0), "40012345")
        steps = [("DCR Processing  Restructure for approval", 3, 3)]
        trail = [("A1", "555", "0000123", "VUNA", dt.datetime(2024, 3, 10), "STORED"),   # account match
                 ("A2", "777", "", "UPL", dt.datetime(2025, 6, 1), "STORED"),            # customer match
                 ("A3", "999", "888", "UPL", dt.datetime(2025, 1, 5), "CANCEL")]          # not listed
        cur = mock.MagicMock()
        cur.__enter__.return_value = cur
        cur.fetchall.side_effect = [steps, trail]
        data = listing_csv([HEADER, {0: "123", 1: "Mar 2024"}, {0: "456", 1: "Jun 2025"}, {0: "789", 1: "Jan 2023"}])
        with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as fh:
            fh.write(data)
        out = io.StringIO()
        with mock.patch.object(rs.connection, "cursor", return_value=cur), \
                mock.patch.object(lake, "fetch", return_value=pd.DataFrame(
                    {"account": ["123", "456", "789"], "cust_id": [1, 777, 2]})):
            call_command("restructure_sources", file=fh.name, stdout=out)
        text = out.getvalue()
        self.assertIn("by loan account: 1 of 3", text)
        self.assertIn("by customer:     1 of 3", text)
        self.assertIn("either:          2 of 3", text)
        self.assertIn("NOT matched to the listing: 1", text)


RESULT = {"meta": {"latest_month_end": "2026-11-30"}, "summary": [["History", "61 month-ends"]],
          "observations": ["CASA grew."], "charts": {"casa": []},
          "sheets": [sheets.table("small", "Small", "h", ["A"], [[1]], ["int"]),
                     sheets.table("big", "Big", "h", ["A"], [[i] for i in range(1600)], ["int"])]}


class ViewTests(TestCase):

    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_superuser("a", "a@a", "x")
        p = mock.patch.object(lake, "auto_refresh", return_value=None)
        p.start()
        self.addCleanup(p.stop)

    def test_only_administrators_and_the_group(self):
        u = User.objects.create_user("rm", password="x")
        self.client.force_authenticate(u)
        self.assertEqual(self.client.get("/credit_alm/overview/").status_code, 403)
        u.groups.add(Group.objects.get_or_create(name="credit_alm")[0])
        self.assertEqual(self.client.get("/credit_alm/overview/").status_code, 200)

    def test_result_sheet_and_download(self):
        self.client.force_authenticate(self.admin)
        got = self.client.get("/credit_alm/deposits/").json()
        self.assertIsNone(got["run"])
        AlmRun.objects.create(kind=AlmRun.DEPOSITS, status=AlmRun.DONE, result=RESULT)
        got = self.client.get("/credit_alm/deposits/").json()
        self.assertEqual(got["summary"], [["History", "61 month-ends"]])
        dep = [k for k in self.client.get("/credit_alm/overview/").json()["kinds"] if k["kind"] == "deposits"][0]
        self.assertEqual((dep["finding"], dep["meta"]["latest_month_end"]), ("CASA grew.", "2026-11-30"))
        small, big = got["sheets"]
        self.assertEqual(small["rows"], [[1]])
        self.assertNotIn("rows", big)                              # sent on request only
        self.assertEqual(big["row_count"], 1600)
        self.assertEqual(len(self.client.get("/credit_alm/deposits/sheet/big/").json()["rows"]), 1600)
        resp = self.client.get("/credit_alm/deposits/download/")
        self.assertEqual(resp.status_code, 200)
        from openpyxl import load_workbook

        wb = load_workbook(io.BytesIO(resp.content))
        self.assertEqual(wb.sheetnames, ["Summary", "Small", "Big"])
        self.assertEqual(self.client.get("/credit_alm/nonsense/").status_code, 404)

    def test_restructure_source(self):
        self.client.force_authenticate(self.admin)
        got = self.client.get("/credit_alm/restructure-source/").json()
        self.assertEqual(got["source"], "profits")
        self.assertEqual(got["codes"], sorted(vintage.DEFAULT_PROFITS_CODES))
        # listing chosen with none uploaded
        self.assertEqual(self.client.post("/credit_alm/restructure-source/", {"source": "listing"},
                                          format="json").status_code, 409)
        self.assertEqual(self.client.post("/credit_alm/restructure-source/", {"source": "profits", "codes": [1]},
                                          format="json").status_code, 400)
        with mock.patch.object(lake, "start", return_value=AlmRun.objects.create(kind=AlmRun.RESTRUCTURED)) as st:
            r = self.client.post("/credit_alm/restructure-source/", {"source": "profits", "codes": [99101, 99100]},
                                 format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(st.call_args.args[0], AlmRun.RESTRUCTURED)
        self.assertEqual(RestructureSource.current(), ("profits", (99100, 99101)))
        self.assertEqual(self.client.get("/credit_alm/overview/").json()["restructure_source"]["codes"],
                         [99100, 99101])

    def test_run_needs_a_listing_for_the_restructured_vintage(self):
        self.client.force_authenticate(self.admin)
        with mock.patch.object(lake, "start", return_value=AlmRun.objects.create(kind=AlmRun.RESTRUCTURED)):
            self.assertEqual(self.client.post("/credit_alm/restructured/run/").status_code, 202)  # Profits
        RestructureSource.objects.create(source="listing", codes=[99100])
        self.assertEqual(self.client.post("/credit_alm/restructured/run/").status_code, 409)
        with mock.patch.object(lake, "start", return_value=AlmRun.objects.create(kind=AlmRun.DEPOSITS)) as st:
            self.assertEqual(self.client.post("/credit_alm/deposits/run/", {"months": 500},
                                              format="json").status_code, 202)
            self.assertEqual(st.call_args.kwargs["params"], {"months": 120})

    def test_listing_upload_starts_a_run(self):
        self.client.force_authenticate(self.admin)
        data = listing_csv([HEADER, {0: "123", 1: "Mar 2024"}, {0: "456", 1: "Jun 2025"}])
        f = io.BytesIO(data)
        f.name = "Restructured.csv"
        with mock.patch.object(lake, "start",
                               return_value=AlmRun.objects.create(kind=AlmRun.RESTRUCTURED)) as st:
            resp = self.client.post("/credit_alm/listing/", {"file": f}, format="multipart")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(st.call_args.args[0], AlmRun.RESTRUCTURED)
        listing = RestructureListing.objects.get()
        self.assertEqual((listing.event_count, listing.account_count), (2, 2))
        self.assertEqual(listing.first_month, D(2024, 3, 31))
        ld = vintage.listing_data(listing)
        self.assertEqual(ld.events.iloc[0]["restructure_month"], D(2024, 3, 31))
        bad = io.BytesIO(b"nothing here")
        bad.name = "x.csv"
        self.assertEqual(self.client.post("/credit_alm/listing/", {"file": bad}, format="multipart").status_code,
                         400)

    def test_market_rates(self):
        self.client.force_authenticate(self.admin)
        r = self.client.post("/credit_alm/market-rates/", {"rates": [
            {"month": "2026-10", "cbr": "9.75", "tbill_91": 8.1}, {"month": "2026-11", "cbr": 9.5}]},
            format="json")
        self.assertEqual(r.json()["saved"], 2)
        self.assertEqual(float(MarketRate.objects.get(month=D(2026, 10, 1)).cbr), 9.75)
        self.assertEqual(deposits.saved_rates()["2026-11"], {"cbr": 9.5, "tbill_91": None})
        AlmRun.objects.create(kind=AlmRun.DEPOSITS, status=AlmRun.DONE, result={"meta": {
            "months": ["2026-09", "2026-10", "2026-11"], "treasury_91d": {"2026-09": 8.778}}})
        got = self.client.get("/credit_alm/market-rates/").json()["rows"]
        self.assertEqual([r["month"] for r in got], ["2026-11", "2026-10", "2026-09"])   # every run month
        self.assertEqual(got[2]["treasury_91d"], 8.778)
        self.assertIsNone(got[2]["tbill_91"])
        r = self.client.post("/credit_alm/market-rates/", {"rates": [{"month": "2026-11", "cbr": ""}]},
                             format="json")
        self.assertEqual(r.json()["removed"], 1)
        r = self.client.post("/credit_alm/market-rates/", {"rates": [{"month": "Nov", "cbr": 9},
                                                                     {"month": "2026-12", "cbr": 90}]},
                             format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("YYYY-MM", r.json()["detail"])
        self.assertIn("outside", r.json()["detail"])
