"""HFDI Master Scorecard: staff_list keyed by staff_id, mapping as its
Constants, Excel table references (sales_roles_targets[]) in the target
formulas, active rows only, a template whose January is column E. A small
workbook built here, the real engine."""
import datetime
import io

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from openpyxl import Workbook
from openpyxl.worksheet.table import Table

from . import workbook_cards as wc

URL = "/staff_management/scorecard-automation/manual-figures/bo-actuals/"
ACTUAL = ('=+VLOOKUP($C$2,INDIRECT("[Scorecard_Actual_Template_2026.xlsx]"&$M7&"!" '
          '&"$B:$P"),$O$1,0)')


def master():
    wb = Workbook()
    sl = wb.active
    sl.title = "staff_list"
    sl.append(["staff_id", "staff_name", "role", "primary_project", "employment_date",
               "Vintage", "begin", "months_in_year", "email", "team_leader", "email2",
               "sales_manager", "email3", "active"])
    sl.append([101, "Pat Advisor", "Property Advisor", "Fahari", None, None, None, 12,
               None, "Tim Lead", None, None, None, 1])
    sl.append([102, "Old Leaver", "Property Advisor", "Fahari", None, None, None, 12,
               None, "Tim Lead", None, None, None, 0])
    t = wb.create_sheet("targets")
    t.append([])
    t.append(["role", "a", "b", "Own Project Sales"])
    t.append(["Property Advisor", 0, 0, 12])
    t.add_table(Table(displayName="sales_roles_targets", ref="A2:D3"))
    m = wb.create_sheet("mapping")
    m["A1"], m["B1"], m["A3"], m["B3"], m["A4"], m["B4"] = (
        "Year", 2026, "Month_column", "=B4+3", "Month_count", 10)
    s = wb.create_sheet("Monthly_Summ")
    for _ in range(5):
        s.append([])
    s.append(["staff_id", "staff_name", "role", "primary_project", "Jan"])
    s.append([101, "Pat Advisor", "Property Advisor", "Fahari"] + [None] * 9 + [0.5])
    card = wb.create_sheet("Property_Advisor")
    card["B2"], card["C2"], card["J2"] = "Staff Name:", "x", "=J9"
    card["N1"], card["O1"] = "=mapping!$B$4", "=mapping!$B$3"
    card["B6"], card["C6"], card["D6"], card["E6"] = "Perspective", "KPI", "Measure", "Weight"
    card["C7"], card["D7"], card["E7"] = "Sales", "-Own Project Sales", 1
    card["F7"] = "=VLOOKUP(\"Property Advisor\",sales_roles_targets[],4,0)"
    card["G7"] = "=F7*($N$1/12)"
    card["H7"], card["M7"] = ACTUAL, "own_project_sales"
    card["I7"], card["J7"] = "=IFERROR(MIN(H7/G7,1.2),0)", "=I7*E7"
    card["B9"], card["J9"] = "Total", "=SUM(J7:J7)"
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def template():
    wb = Workbook()
    head = ["Employee Code", "Employee Name", "staff_role", "Primary Project"] + [
        m for m in ("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split())]
    for i, sheet in enumerate(sorted(wc.HFDI_TEMPLATE_SHEETS)):
        ws = wb.active if i == 0 else wb.create_sheet()
        ws.title = sheet
        ws.append(head)
        # own_project_sales: 5 by October (target 12 x 10/12 = 10 -> 50%).
        ws.append([101, "Pat Advisor", "Property Advisor", "Fahari"]
                  + [m / 2 for m in range(1, 11)])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


class HfdiTests(TestCase):
    def test_read_and_proof(self):
        data = master()
        self.assertTrue(wc.is_hfdi_workbook(data))
        self.assertFalse(wc.is_ib_workbook(data))
        book = wc.read_hfdi(data)
        self.assertEqual(book["problems"], [])            # the table reference resolved
        self.assertEqual(wc.ib_run_month(book), 10)       # mapping B4
        self.assertEqual(wc.book_year(book), 2026)        # mapping B1
        self.assertEqual([h.sales_code for h in wc.holders(book)], ["101"])   # active only
        actuals = wc.read_actuals(io.BytesIO(template()))
        self.assertEqual(wc.actuals_book(actuals), wc.HFDI)
        self.assertEqual(wc.template_months(actuals, first=4), list(range(1, 11)))
        proof = wc.ib_proof(book, actuals)
        self.assertEqual(len(proof), 1)
        self.assertTrue(proof[0]["same"], proof)          # 5 / 10 = 0.5, desk 0.5

    def test_probe_sets_each_sheet_beside_its_reader(self):
        from io import StringIO
        from unittest import mock

        from django.core.management import call_command

        wc.save_file(wc.SPECS[wc.HFDI].files[0], wc.read_hfdi(master()), "m.xlsm", "t", year=2026)
        wc.save_file(wc.SPECS[wc.HFDI].files[1], wc.read_actuals(io.BytesIO(template())),
                     "t.xlsx", "t", year=2026)
        # own_project_sales for Pat at October is 5; the reader gives 5.
        got = {"property_units": {"value": 5}, "property_value": {"value": 0}}
        out = StringIO()
        with mock.patch("apps.staff_management.live_scorecard.live_actuals", return_value=got):
            call_command("hfdi_feed_probe", "--year", "2026", stdout=out)
        text = out.getvalue()
        self.assertIn("1 active people, the desk's month 10", text)
        self.assertRegex(text, r"own_project_sales\s+property units .*\s+1\s+1\s+1 ")

    def test_live_takes_the_rule_whose_change_gives_the_desks(self):
        import datetime
        from unittest import mock

        from django.core.cache import cache

        from . import hfdi_live
        from .live_scorecard import name_tokens

        cache.clear()
        self.addCleanup(cache.clear)
        book = wc.read_hfdi(master())
        actuals = wc.read_actuals(io.BytesIO(template()))
        # own_project_sales: the desk has Sep 4.5, Oct 5 for Pat. Rule A's
        # change Sep->Oct is +2 (wrong); rule B's is +0.5 (the desk's), and
        # it reads 8 by November.
        wrong = {"PA1": [0] * 8 + [1, 3, 3, 3]}
        right = {"PA1": [0] * 8 + [4.5, 5, 8, 8]}
        candidates = {"own_project_sales": [("rule A", lambda y: wrong),
                                            ("rule B", lambda y: right)]}
        holder = next(h for h in wc.holders(book) if h.sales_code == "101")
        with mock.patch.object(hfdi_live, "CANDIDATES", candidates), \
                mock.patch.object(hfdi_live, "code_map",
                                  return_value={frozenset(name_tokens("Pat Advisor")): "PA1"}):
            found = hfdi_live.proof(book, actuals, 2026)
            self.assertEqual(found["own_project_sales"]["pa"][0], "rule B")
            self.assertIn("rule B: its change to Oct gives the desk's for all 1 people",
                          found["_detail"]["own_project_sales"])
            card = hfdi_live.live_hfdi_card(book, actuals, holder, datetime.date(2026, 11, 30))
        line = card["perspectives"][0]["lines"][0]
        self.assertEqual(line["ytd_actual"], 8.0)          # 5 + (8 - 5)
        self.assertIn("own_project_sales (rule B)", card["coverage_note"])

    def test_an_unmatched_line_runs_on_and_never_scores_below_the_desk(self):
        """9 Dec 2026: Properties cards stayed on the desk's October figure
        every month after for anyone the rule did not reproduce. Now they run
        on - the desk's figure plus the source's movement since - and a
        reading that scores lower keeps the desk's figure."""
        from unittest import mock

        from django.core.cache import cache

        from . import hfdi_live

        book = wc.read_hfdi(master())
        actuals = wc.read_actuals(io.BytesIO(template()))
        holder = next(h for h in wc.holders(book) if h.sales_code == "101")
        # The desk: Sep 4.5, Oct 5. Neither source gives +0.5 nor 5.
        up = hfdi_live._by_pf(lambda y: {"101": [0] * 8 + [1, 3, 6, 6]})
        down = hfdi_live._by_pf(lambda y: {"101": [0] * 8 + [1, 3, 1, 1]})
        for src, want, words in ((up, 8.0, "run on from the desk's figure"),
                                 (down, 5.0, "Kept at the desk's October figure")):
            cache.clear()
            with mock.patch.object(hfdi_live, "CANDIDATES",
                                   {"own_project_sales": [("report", src)]}), \
                    mock.patch.object(hfdi_live, "code_map", return_value={}):
                found = hfdi_live.proof(book, actuals, 2026)
                self.assertFalse(found["own_project_sales"]["pa"][4])      # not proven
                card = hfdi_live.live_hfdi_card(book, actuals, holder,
                                                datetime.date(2026, 11, 30))
            line = card["perspectives"][0]["lines"][0]
            self.assertEqual(line["ytd_actual"], want)
            self.assertIn(words, card["coverage_note"])
            if want == 8.0:     # run on: the line says so, not plain "live"
                self.assertIn("not yet matched to this person's own October figure",
                              line["as_at"])
        cache.clear()

    def test_relationship_officer_collections_and_case_tat_as_the_reports_work_them(self):
        """projects_weekly_collections_report: an RM's collections are the
        verified payments on the projects whose active target names them;
        case_manager_daily_report: an agent's TAT is the mean time to close
        of the cases closed in the month (last handler, last non-blank
        values, closed on last_action_date else date_stamp)."""
        from unittest import mock

        from . import hfdi_live

        def rows(sql, params):
            if "hfdi_performance_target_feedback" in sql:
                return [("Fahari", "June Muthoni"), ("Kazi", "Other Rm")]
            if "hfdi_projects_daily_collections_data" in sql:
                return [("Fahari", datetime.date(2026, 2, 3), 100),
                        ("Fahari", datetime.date(2026, 5, 3), 50),
                        ("Kazi", datetime.date(2026, 5, 3), 7),
                        ("Fahari", datetime.date(2025, 12, 3), 999)]
            if "properties_crm_case_manager_cases_data" in sql:
                return [(1, "Someone", "2026-10-01 00:00:00", None, None, "OPEN"),
                        (1, "June Muthoni", "2026-10-02 00:00:00", None,
                         "2026-10-03 00:00:00", "RESOLVED"),           # 24 h, last handler June
                        (2, "June Muthoni", "2026-10-10 00:00:00", "2026-10-13 00:00:00",
                         None, "CLOSED"),                               # 72 h off date_stamp
                        (3, "June Muthoni", "2026-10-10 00:00:00", None, None, "OPEN")]
            return []

        june = hfdi_live._name_key("June Muthoni")
        with mock.patch.object(hfdi_live, "_rows", side_effect=rows):
            got = hfdi_live.collections_verified(2026)
            tat = hfdi_live.case_tat_hours(ytd=False)(2026)
        self.assertEqual(got[june][:5], [0, 100, 100, 100, 150])
        self.assertEqual(tat[june][9], 48.0)          # (24 + 72) / 2

        class H:
            role = "Relationship Officer"
        self.assertEqual(hfdi_live.role_group(H()), "ro")

    def test_a_desk_that_stopped_filling_runs_on_from_its_last_figure(self):
        """June Muthoni's collections_value: the desk filled Feb, Mar and May
        only; the card ran 0. Now: the desk's May figure plus the source's
        movement since."""
        from unittest import mock

        from django.core.cache import cache

        from . import hfdi_live

        cache.clear()
        self.addCleanup(cache.clear)
        book = wc.read_hfdi(master())
        actuals = wc.read_actuals(io.BytesIO(template()))
        row = actuals["own_project_sales"][1]
        for m in range(6, 11):                        # Jun..Oct blank; May = 2.5
            row[3 + m] = None
        holder = next(h for h in wc.holders(book) if h.sales_code == "101")
        src = hfdi_live._by_pf(lambda y: {"101": [0] * 4 + [1, 1, 2, 2, 3, 3, 4, 4]})
        with mock.patch.object(hfdi_live, "CANDIDATES", {"own_project_sales": [("report", src)]}), \
                mock.patch.object(hfdi_live, "code_map", return_value={}):
            card = hfdi_live.live_hfdi_card(book, actuals, holder, datetime.date(2026, 11, 30))
        self.assertEqual(card["perspectives"][0]["lines"][0]["ytd_actual"], 5.5)   # 2.5 + (4 - 1)

    def test_the_person_dump_prints_formulas(self):
        from io import StringIO

        from django.core.management import call_command

        wc.save_file(wc.SPECS[wc.HFDI].files[0], wc.read_hfdi(master()), "m.xlsm", "t", year=2026)
        wc.save_file(wc.SPECS[wc.HFDI].files[1], wc.read_actuals(io.BytesIO(template())),
                     "t.xlsx", "t", year=2026)
        out = StringIO()
        call_command("properties_card_dump", "--year", "2026", "--person", "101", stdout=out)
        text = out.getvalue()
        self.assertIn("== Formulas, row by row", text)
        self.assertIn("own_project_sales", text)
        self.assertRegex(text, r"actual .*INDIRECT")

    def test_a_line_with_no_desk_figure_does_not_claim_one(self):
        """June Muthoni's card (9 Dec 2026): a 0 the desk never entered was
        labelled "the desk's October figure"."""
        from unittest import mock

        from django.core.cache import cache

        from . import hfdi_live

        cache.clear()
        self.addCleanup(cache.clear)
        book = wc.read_hfdi(master())
        actuals = wc.read_actuals(io.BytesIO(template()))
        actuals["own_project_sales"] = actuals["own_project_sales"][:1]     # no row for Pat
        holder = next(h for h in wc.holders(book) if h.sales_code == "101")
        with mock.patch.object(hfdi_live, "CANDIDATES", {}), \
                mock.patch.object(hfdi_live, "code_map", return_value={}):
            card = hfdi_live.live_hfdi_card(book, actuals, holder, datetime.date(2026, 11, 30))
        self.assertIn("no row for this person", card["perspectives"][0]["lines"][0]["as_at"])

    def test_a_source_keyed_by_pf_needs_no_sales_code(self):
        import datetime
        from unittest import mock

        from django.core.cache import cache

        from . import hfdi_live

        cache.clear()
        self.addCleanup(cache.clear)
        book = wc.read_hfdi(master())
        actuals = wc.read_actuals(io.BytesIO(template()))
        by_pf = hfdi_live._by_pf(lambda y: {"101": [0] * 8 + [4.5, 5, 6, 6]})
        holder = next(h for h in wc.holders(book) if h.sales_code == "101")
        with mock.patch.object(hfdi_live, "CANDIDATES",
                               {"own_project_sales": [("seller summary", by_pf)]}), \
                mock.patch.object(hfdi_live, "code_map", return_value={}):   # no sales code
            found = hfdi_live.proof(book, actuals, 2026)
            self.assertTrue(found["own_project_sales"]["pa"][2])       # by PF
            card = hfdi_live.live_hfdi_card(book, actuals, holder, datetime.date(2026, 11, 30))
        self.assertEqual(card["perspectives"][0]["lines"][0]["ytd_actual"], 6.0)   # 5 + (6 - 5)

    def test_a_rate_is_the_sources_own_figure_and_proven_on_the_desks(self):
        """A rate/average line (TAT, conversion, leave): proven on the desk's
        own October figure, and November is the source's November figure -
        not the desk's plus a change. A source off by one is refused."""
        from unittest import mock

        from django.core.cache import cache

        from . import hfdi_live

        cache.clear()
        self.addCleanup(cache.clear)
        book = wc.read_hfdi(master())
        actuals = wc.read_actuals(io.BytesIO(template()))
        pat = hfdi_live._name_key("Pat Advisor")
        off = hfdi_live._level(hfdi_live._by_name(lambda y: {pat: [None] * 9 + [4.0, 7.25, None]}))
        right = hfdi_live._level(hfdi_live._by_name(lambda y: {pat: [None] * 9 + [5.0, 7.25, None]}))
        holder = next(h for h in wc.holders(book) if h.sales_code == "101")
        with mock.patch.object(hfdi_live, "CANDIDATES",
                               {"own_leads": [("off", off), ("right", right)]}), \
                mock.patch.object(hfdi_live, "code_map", return_value={}):
            found = hfdi_live.proof(book, actuals, 2026)
            self.assertEqual(found["own_leads"]["pa"][0], "right")
            card = hfdi_live.live_hfdi_card(book, actuals, holder, datetime.date(2026, 11, 30))
        self.assertIn("own_leads (right)", card["coverage_note"])

    def test_a_name_keyed_count_runs_on_the_desks_figure(self):
        from unittest import mock

        from django.core.cache import cache

        from . import hfdi_live

        cache.clear()
        self.addCleanup(cache.clear)
        book = wc.read_hfdi(master())
        actuals = wc.read_actuals(io.BytesIO(template()))
        pat = hfdi_live._name_key("advisor PAT")             # word order and case do not matter
        src = hfdi_live._by_name(lambda y: {pat: [0] * 8 + [10, 10.5, 12, 12]})
        with mock.patch.object(hfdi_live, "CANDIDATES", {"leads_followups": [("crm", src)]}), \
                mock.patch.object(hfdi_live, "code_map", return_value={}):
            found = hfdi_live.proof(book, actuals, 2026)
        self.assertEqual(found["leads_followups"]["pa"][0], "crm")   # +0.5, the desk's change

    def test_followups_as_the_followups_tat_report_works_them(self):
        """followups_tat_report steps 2-6: gaps since the lead's previous
        follow-up (the first 0), each lead in its FIRST follow-up's month,
        first-follow-up TAT over each lead's first two."""
        from unittest import mock

        from . import hfdi_live

        hfdi_live._FOLLOWUPS_MEMO.clear()
        self.addCleanup(hfdi_live._FOLLOWUPS_MEMO.clear)
        rows = [(1, 11, "Pat Advisor", "2026-10-01 09:00:00"),
                (1, 12, "Pat Advisor", "2026-10-01 21:00:00"),     # +12 h
                (1, 13, "Pat Advisor", "2026-11-02 21:00:00"),     # +768 h, still October's lead
                (2, 21, "Pat Advisor", "2026-11-01 00:00:00"),
                (2, 22, "Pat Advisor", "2026-11-01 06:00:00")]     # +6 h
        pat = hfdi_live._name_key("Pat Advisor")
        with mock.patch.object(hfdi_live, "_rows", return_value=rows):
            self.assertEqual(hfdi_live.leads_followups(2026)[pat][9:11], [3, 5])
            month_tat = hfdi_live._tat_series("tat", ytd=False)(2026)[pat]
            first_tat = hfdi_live._tat_series("first", ytd=False)(2026)[pat]
            first_ytd = hfdi_live._tat_series("first", ytd=True)(2026)[pat]
        self.assertEqual(month_tat[9], (0 + 12 + 768) / 3)
        self.assertEqual(month_tat[10], 3.0)
        self.assertEqual(first_tat[9], 6.0)                  # (0 + 12) / 2
        self.assertEqual(first_ytd[10], (0 + 12 + 0 + 6) / 4)

    def test_weighted_dashboard_sales_as_the_report_splits_them(self):
        """weighted_sales_report: property advisors only, own = the unit's
        project is the seller's primary project AS OF the sale (Jedidah
        Mwangi was on Ngong Town in January), every project in sales value."""
        from unittest import mock

        from . import hfdi_live

        staff = [("Jedidah Mwangi", "Property Advisor", "Fahari", "JM1", "Property Sales", None, None),
                 ("Tim Lead", "Team Leader", "Fahari", "TL1", "Property Sales", None, None),
                 ("Other Unit", "Property Advisor", "Fahari", "OU1", "Collections", None, None)]
        sales = [("Jedidah Mwangi", "Ngong Town", "U1", datetime.date(2026, 1, 15), 5_000_000),
                 ("Jedidah Mwangi", "Ngong Town", "U2", datetime.date(2026, 3, 15), 6_000_000),
                 ("Jedidah Mwangi", "Fahari", "U3", datetime.date(2026, 3, 20), 7_000_000),
                 ("Tim Lead", "Fahari", "U4", datetime.date(2026, 3, 20), 1),
                 ("Other Unit", "Fahari", "U5", datetime.date(2026, 3, 20), 1),
                 ("Jedidah Mwangi", "Fahari", "U6", datetime.date(2025, 12, 20), 1)]

        def rows(sql, params):
            if "hfdi_performance_target_feedback" in sql:
                return []
            return staff if "FROM hfdi_employee_data" in sql else sales

        jm =hfdi_live._name_key("Jedidah Mwangi")
        with mock.patch.object(hfdi_live, "_rows", side_effect=rows):
            own = hfdi_live.ws_sales(2026, own=True)
            cross = hfdi_live.ws_sales(2026, own=False)
            value = hfdi_live.ws_sales(2026, value=True)
        self.assertEqual(own[jm][:3], [1, 1, 2])          # Jan Ngong Town (posting), Mar Fahari
        self.assertEqual(cross[jm][:3], [0, 0, 1])        # Mar Ngong Town, no longer hers
        self.assertEqual(value[jm][2], 18_000_000)
        self.assertEqual(set(own), {jm})                  # team leader, other unit, 2025: out

    def test_team_leaders_carry_their_projects_and_team_as_the_report_does(self):
        """calculate_team_leader_performance: every sale of the projects a
        team leader leads, their advisors' cross sales, the value of both
        counted once, and the funded accounts of their team and themself.
        Advisors and team leaders are proven apart, each on its own rule."""
        from unittest import mock

        from . import hfdi_live

        staff = [("Ann Seller", "Property Advisor", "Fahari", "AS1", "Property Sales", "Tom Lead", None),
                 ("Tom Lead", "Team Leader", "Fahari", "TL1", "Property Sales", None, None)]
        targets_sm = [("Fahari", "Sam Manager")]
        projects = [("Fahari", "Tom Lead", "Sam Manager"), ("Kazi", "Kim Other", "Sam Manager")]
        sales = [("Ann Seller", "Fahari", "U1", datetime.date(2026, 3, 1), 10),   # own project
                 ("Ann Seller", "Kazi", "U2", datetime.date(2026, 3, 2), 20),     # cross sale
                 ("Tom Lead", "Fahari", "U3", datetime.date(2026, 4, 1), 30)]
        accounts = [("AS1", datetime.date(2026, 5, 1), 100, 0), ("TL1", datetime.date(2026, 5, 2), 0, 5),
                    ("AS1", datetime.date(2026, 5, 3), 0, 0)]                     # unfunded

        def rows(sql, params):
            if "t.team_leader" in sql:
                return projects
            if "t.sales_manager FROM" in sql:
                return targets_sm
            if "FROM hfdi_employee_data" in sql and "staff_unit" in sql:
                return staff
            if "daily_sales_accounts_with_cto" in sql:
                return accounts
            return sales

        tom, ann = hfdi_live._name_key("Tom Lead"), hfdi_live._name_key("Ann Seller")
        with mock.patch.object(hfdi_live, "_rows", side_effect=rows):
            own = hfdi_live.ws_team_sales(2026, "tl", "own")
            cross = hfdi_live.ws_team_sales(2026, "tl", "cross")
            value = hfdi_live.ws_team_sales(2026, "tl", "value")
            acc = hfdi_live.ws_accounts(2026, "tl")
            acc_pa = hfdi_live.ws_accounts(2026)
        self.assertEqual(own[tom][3], 2)        # U1 + U3, the projects he leads
        self.assertEqual(cross[tom][2], 1)      # U2, Ann's cross sale
        self.assertEqual(value[tom][3], 60)     # 10 + 20 + 30, U1 once though he is both
        self.assertEqual(acc[tom][4], 2)        # Ann's funded + his own
        self.assertEqual(acc_pa, {ann: [0.0] * 4 + [1.0] * 8})

        class H:
            def __init__(self, role):
                self.role = role
        self.assertEqual([hfdi_live.role_group(H(r)) for r in
                          ("Property Advisor", "Team Leader", "Sales Manager")], ["pa", "tl", "sm"])

    def test_one_person_off_no_longer_keeps_the_rest_on_the_desks_figure(self):
        """Proven per person: the best rule goes live for the people it
        reproduces - by the desk's change, or by its year to date where the
        desk's previous month was off - and nobody else."""
        from . import hfdi_live

        class H:
            def __init__(self, name):
                self.name, self.role, self.sales_code = name, "Property Advisor", ""

        ann, bob, cat, dan = H("Ann A"), H("Bob B"), H("Cat C"), H("Dan D")
        k = {h: " ".join(sorted(hfdi_live._name_key(h.name))) for h in (ann, bob, cat, dan)}
        pairs = [(ann, 5.0, 3.0),        # desk +2
                 (bob, 4.0, 4.0),        # desk +0
                 (cat, 1373.0, 3616.0),  # the desk's Sep was off: its Oct is the YTD
                 (dan, 9.0, 1.0)]        # desk +8, the source has +1: not reproduced
        src = {hfdi_live._name_key("Ann A"): [0] * 8 + [3, 5, 5, 5],
               hfdi_live._name_key("Bob B"): [0] * 8 + [4, 4, 4, 4],
               hfdi_live._name_key("Cat C"): [0] * 8 + [1300, 1373, 1373, 1373],
               hfdi_live._name_key("Dan D"): [0] * 8 + [1, 2, 2, 2]}
        weak = {hfdi_live._name_key("Bob B"): [0] * 8 + [4, 4, 4, 4]}
        cands = [("weak", hfdi_live._by_name(lambda y: weak)),
                 ("good", hfdi_live._by_name(lambda y: src))]
        rule, tries = hfdi_live._prove("own_leads", "pa", pairs, cands, 2026, 10, {}, {})
        self.assertEqual(rule[0], "good")
        self.assertEqual(rule[3], frozenset({k[ann], k[bob], k[cat]}))
        self.assertIn("reproduces 3 of 4 people", "\n".join(tries))

    def test_employed_follows_exit_dates_and_hrs_latest_listing(self):
        """An exit date means exited even if the record says active; HR's
        latest listing decides the rest; a later listing outranks an old
        exit (rehired)."""
        from apps.hfdi.roster import Roster

        r = Roster.__new__(Roster)
        r.today = datetime.date(2026, 12, 8)
        r.hr = {1: (False, None), 2: (False, None), 3: (True, datetime.date(2025, 3, 1)),
                4: (False, None)}
        r.listing_date, r.listed = datetime.date(2026, 11, 20), {1, 3, 5}
        self.assertEqual(r.status(1)[0], True)                                # listed
        self.assertEqual(r.status(2)[:2], (False, "not on HR's listing of 20 Nov 2026"))
        self.assertEqual(r.status(3)[0], True)                                # rehired after 2025 exit
        self.assertEqual(r.status(1, datetime.date(2026, 11, 30))[:2],
                         (False, "exit date 30 Nov 2026"))                    # left after the listing
        self.assertEqual(r.status(5)[0], True)                                # new, not on roster yet
        self.assertIsNone(r.status(9)[0])                                     # HR never had
        r.listing_date, r.listed = None, set()
        self.assertEqual(r.status(4)[0], True)                                # roster, no exit
        self.assertEqual(r.status(3)[0], False)                               # HR exit date

    def test_the_employee_upload_keeps_hrs_listing_as_the_snapshot(self):
        import pandas as pd

        from .employee_master_views import _listing_date, listing_snapshot_rows

        titled = pd.DataFrame([["Date : 20-Nov-2026", None, None],
                               [None, None, None],
                               ["Employee Code", "Employee Name", "Date Hired"],
                               [4122.0, "Linda Makena", pd.Timestamp("2024-02-01")],
                               [4122.0, "Linda Makena", pd.Timestamp("2024-02-01")],
                               [None, None, None]],
                              columns=["Printed By : x", "u1", "u2"])
        self.assertEqual(_listing_date(titled), datetime.date(2026, 11, 20))
        # HR's Oct export has no "Date :" line, only the heading ("Date Hired"
        # is not it): the month in the file's name, its last day.
        plain = pd.DataFrame([[415, "George Mburu", "02-Jan-1991"]],
                             columns=["Employee Code", "Employee Name", "Date Hired"])
        self.assertEqual(_listing_date(plain, "Employee_Listing_Report-Oct 2026.xls"),
                         datetime.date(2026, 10, 31))
        body = pd.DataFrame([[4122.0, "Linda Makena", pd.Timestamp("2024-02-01"), float("nan")]],
                            columns=["Employee Code", "Employee Name", "Date Hired", "Email"])
        self.assertEqual(listing_snapshot_rows(body),
                         [{"pf_number": 4122, "name": "Linda Makena",
                           "date_hired": datetime.date(2024, 2, 1), "email": ""}])

    def test_code_map_does_not_trust_the_active_flag(self):
        from unittest import mock

        from . import hfdi_live

        pat = hfdi_live._name_key("Pat Advisor")
        with mock.patch.object(hfdi_live, "_rows", return_value=[("PA1", "Pat Advisor", 0)]):
            self.assertEqual(hfdi_live.code_map(), {pat: "PA1"})      # inactive still counts
        with mock.patch.object(hfdi_live, "_rows",
                               return_value=[("PA1", "Pat Advisor", 0), ("PA2", "Pat Advisor", 1)]):
            self.assertEqual(hfdi_live.code_map(), {pat: "PA2"})      # two codes: the active one
        with mock.patch.object(hfdi_live, "_rows",
                               return_value=[("PA1", "Pat Advisor", 1), ("PA2", "Pat Advisor", 1)]):
            self.assertEqual(hfdi_live.code_map(), {})                # still two: no guess

    def test_partial_insurance_codes_as_the_report_resolves_them(self):
        from . import hfdi_live

        employees = {"EWK3561", "MM4251", "AB1111", "CD1111"}
        got = hfdi_live.resolve_partial_codes(
            {"3561", "3561.0", "MM4251", "1111", "9999", "XY3561"}, employees)
        # Four digits one employee code ends in: theirs. Shared digits, unknown
        # digits, a full code already an employee's, a lettered code: left.
        self.assertEqual(got, {"3561": "EWK3561", "3561.0": "EWK3561"})

    def test_the_sales_code_opens_the_staff_id_card(self):
        import datetime

        from django.db import connection

        from . import hfdi_live
        from .models import BoScorecard

        with connection.cursor() as cur:
            cur.execute("CREATE TABLE IF NOT EXISTS hfdi_employee_data "
                        "(sales_code varchar(20), staff_name varchar(100), active varchar(5))")
            cur.execute("SELECT column_name, data_type, is_nullable, column_default "
                        "FROM information_schema.columns WHERE table_name = 'hfdi_employee_data'")
            meta = cur.fetchall()
            cols = {r[0] for r in meta}
            values = {"sales_code": "LM4122", "staff_name": "LINDA MAKENA", "active": "1",
                      "staff_pf_number": 4122}
            # Every other required column the table has, a neutral value.
            for name, kind, nullable, default in meta:
                if name in values or nullable == "YES" or default is not None:
                    continue
                values[name] = (0 if kind in ("integer", "bigint", "smallint", "numeric",
                                              "double precision", "real")
                                else False if kind == "boolean"
                                else datetime.date(2026, 1, 1) if kind.startswith(("date", "timestamp"))
                                else "x")
            names = [c for c in values if c in cols]
            cur.execute(f"INSERT INTO hfdi_employee_data ({', '.join(names)}) "
                        f"VALUES ({', '.join(['%s'] * len(names))})", [values[c] for c in names])
        BoScorecard.objects.create(book="hfdi", sales_code="4122", staff_name="Linda Makena",
                                   sheet="Property_Advisor", month=datetime.date(2026, 10, 1))
        self.assertEqual(hfdi_live.hfdi_card_code("lm4122"), "4122")
        self.assertIsNone(hfdi_live.hfdi_card_code("ZZ9999"))   # not an HFDI code
        self.assertIsNone(hfdi_live.hfdi_card_code("4122"))     # already a staff_id

    def test_load_and_card(self):
        from django.contrib.auth.models import User
        from rest_framework.test import APIClient

        from .live_scorecard import build_card

        client = APIClient()
        client.force_authenticate(User.objects.create_superuser("root.admin", password="x"))
        for name, data, extra in (("Master Scorecard - 2026.xlsm", master(), {}),
                                  ("Scorecard_Actual_Template_2026.xlsx", template(),
                                   {"year": "2026"})):
            r = client.post(URL, {"file": SimpleUploadedFile(name, data), "apply": "1",
                                  **extra}, format="multipart")
            self.assertEqual(r.status_code, 200, r.data)
        self.assertIn("1 of 1 cards the desk scored for month 10 recompute", r.data["detail"])
        card = build_card("101", as_at=datetime.date(2026, 10, 31))
        self.assertAlmostEqual(card["performance_score"], 0.5)
        # November: the card shows - no source proven here, so every line is
        # the desk's October figure, labelled so (5 against 11 months' target).
        november = build_card("101", as_at=datetime.date(2026, 11, 30))
        self.assertTrue(november["has_card"])
        self.assertAlmostEqual(november["performance_score"], 5 / 11, places=4)
        self.assertIn("Every line is the desk's October figure", november["coverage_note"])
        self.assertEqual(november["perspectives"][0]["lines"][0]["as_at"],
                         "the desk's October figure")
