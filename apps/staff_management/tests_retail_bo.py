"""The Retail Back Office scorecards workbook (2026_Retail_Back_Office_
Scorecards - H1.xlsm): its cards run on their own formulas, the desk's typed
figures and the figures its run read off the template; it is refused unless
every card recomputes to the score the desk's run cached on it."""
import datetime
from unittest import mock

from django.test import TestCase

from . import workbook_cards as wc

t = wc.formula_tokens
INDIRECT = ('=ABS(+VLOOKUP($C$2,INDIRECT("[2026_Actual_Template_Retail_Back_office.xlsx]"'
            '&$K{n}&"!" &"$c:$R"),$P$1,0))')


def rbo_book(cached_crm=2.0, run_month=9):
    """One RO_COMMERCIAL card the workbook's way: a typed line (approvals),
    a template line (CRM), and a line reading INITIATIVES_SRM's total. Rows
    are 0-based; the grid holds the values the desk's run cached."""
    grid = [[None] * 16 for _ in range(12)]
    grid[1][2], grid[1][4] = "Terry Simpson", "RELATIONSHIP OFFICER - COMMERCIAL"
    grid[4][1] = "KPI"
    # row 6 (index 5): typed 170 approvals, FY 100
    grid[5][1], grid[5][2], grid[5][4], grid[5][5], grid[5][7] = (
        "Financial Perspective", "BS", 0.5, 100.0, 170.0)
    # row 7 (index 6): CRM off the template, FY 120
    grid[6][2], grid[6][4], grid[6][5], grid[6][7], grid[6][10] = (
        "CRM", 0.3, 120.0, cached_crm, "Commercial_CRM")
    # row 8 (index 7): the initiatives' total
    grid[7][2], grid[7][4], grid[7][5] = "Key Initiatives", 0.2, 0.2
    grid[10][0] = "Reviewee Name:"
    f = {"0,15": t("=Constants!$B$1")}                     # P1
    for r in (5, 6, 7):
        n = r + 1
        f[f"{r},6"] = t(f"=$F{n}*((Constants!$B$2-$L{n})/12)")
        f[f"{r},8"] = t(f"=IFERROR(IF(H{n}/G{n}>1.2,1.2,H{n}/G{n}),0)")
        f[f"{r},9"] = t(f"=I{n}*E{n}")
        f[f"{r},11"] = t(f"=VLOOKUP($C$2,List!$C:$K,9,0)")
    f["6,7"] = t(INDIRECT.format(n=7))
    f["7,7"] = t("=INITIATIVES_SRM!$I$6")
    f["1,8"] = t("=SUM(J6:J8)")                            # I2
    # Its cached values, as the run for Terry in month 9 left them.
    ytd = {5: 100 * run_month / 12, 6: 120 * run_month / 12, 7: 0.2 * run_month / 12}
    initiative = min(0.1 / (1 * run_month / 12), 1.2) * 0.2   # see the sheet below
    act = {5: 170.0, 6: cached_crm, 7: initiative}
    total = 0.0
    for r in (5, 6, 7):
        grid[r][6] = ytd[r]
        grid[r][8] = min(act[r] / ytd[r], 1.2)
        grid[r][9] = grid[r][8] * grid[r][4]
        total += grid[r][9]
    grid[7][7] = initiative
    grid[1][8] = total
    # INITIATIVES_SRM: one initiative, weight 0.2 (D), FY 1 (E), F its YTD
    # target by month, G typed achievement 0.1, H score, I weighted.
    ini = [[None] * 10 for _ in range(7)]
    ini[4][3], ini[4][4], ini[4][6] = 0.2, 1.0, 0.1
    fi = {"4,5": t("=E5*Constants!$B$2/12"),
          "4,7": t("=IFERROR(IF(G5/F5>1.2,1.2,G5/F5),0)"),
          "4,8": t("=H5*D5"),
          "5,8": t("=SUM(I5:I5)")}
    lst = [["staff_pf", "sales_code", "staff_name", "staff_role", "staff_branch",
            "staff_zone", "reports_to", "reports_role", "email_cc", "email_to",
            "prorate_new", "prorate_role_change", "prorate_promotion",
            "prorate_acting_other"],
           [3966, "TS3966", "Terry Simpson", "RELATIONSHIP OFFICER - COMMERCIAL",
            "Head Office", "Head Office", "Floyd Mathias", "HEAD", "", "", 0, 0, 0, 0],
           [3521, "SN3521", "Sarah Nzeli", "RELATIONSHIP OFFICER - COMMERCIAL",
            "Head Office", "Head Office", "Floyd Mathias", "HEAD", "", "", 0, 0, 0, 0]]
    summary = [["staff_pf", "sales_code", "staff_name", "staff_role", "staff_branch",
                "staff_zone"] + [None] * 12,
               # June recorded; "October" a copy of June, after the run month.
               [3966, "TS3966", "Terry Simpson", "RO", "HO", "HO",
                None, None, None, None, None, 0.7, None, None, None, 0.7]]
    book = {"book": wc.RETAIL_BO,
            "cards": {"RO_COMMERCIAL": {"grid": grid, "f": f},
                      "INITIATIVES_SRM": {"grid": ini, "f": fi}},
            "tables": {"List": lst, "Monthly_Summary": summary,
                       "Constants": [["Month_column", run_month + 4.0],
                                     ["Month_count", float(run_month)],
                                     [None], [None], ["Year", 2026.0]]},
            "problems": []}
    return book


class RetailBackOfficeTests(TestCase):

    def setUp(self):
        for name, value in (("proration", {}), ("no_card", {})):
            patcher = mock.patch.object(wc, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_the_desks_run_is_its_figures_and_every_card_recomputes(self):
        book = rbo_book()
        actuals = wc.rbo_desk_actuals(book)
        # Terry's CRM at September, in the template's own layout.
        row = actuals["Commercial_CRM"][1]
        self.assertEqual(row[:3], [3966, "TS3966", "Terry Simpson"])
        self.assertEqual(row[6 + 8], 2.0)
        proof = wc.rbo_proof(book, actuals)
        self.assertEqual(len(proof), 1)
        self.assertTrue(proof[0]["same"], proof)

    def test_a_card_that_does_not_recompute_is_shown_as_different(self):
        book = rbo_book()
        actuals = wc.rbo_desk_actuals(book)
        book["cards"]["RO_COMMERCIAL"]["grid"][1][8] = 0.99   # not what it gives
        self.assertFalse(wc.rbo_proof(book, actuals)[0]["same"])

    def test_only_months_up_to_the_desks_run_are_its_scores(self):
        recorded = wc.recorded_scores(rbo_book())
        self.assertEqual(recorded, {("TS3966", 6): 0.7})   # not "October"

    def test_the_initiatives_sheet_follows_the_month(self):
        """INITIATIVES_SRM's YTD target is E*months/12: evaluated with the
        card, not its cached September value."""
        book = rbo_book()
        actuals = wc.rbo_desk_actuals(book)
        terry = next(h for h in wc.holders(book) if h.sales_code == "TS3966")
        sep = wc.compute(book, actuals, terry, 9)["lines"][2]
        jun = wc.compute(book, actuals, terry, 6)["lines"][2]
        self.assertAlmostEqual(sep["actual"], min(0.1 / 0.75, 1.2) * 0.2)
        self.assertAlmostEqual(jun["actual"], min(0.1 / 0.5, 1.2) * 0.2)

    def test_somebody_the_desk_did_not_run_has_no_figure_not_a_zero(self):
        book = rbo_book()
        actuals = wc.rbo_desk_actuals(book)
        sarah = next(h for h in wc.holders(book) if h.sales_code == "SN3521")
        card = wc.compute(book, actuals, sarah, 9)
        crm = card["lines"][1]
        self.assertEqual(crm["actual"], {"e": "#N/A"})

    def test_an_open_month_scores_the_desks_figures_at_its_own_month(self):
        """November, nothing live: the typed approvals and the template's CRM
        are the desk's year to date to September, scored at September's
        target - the card is the desk's September card."""
        from .live_scorecard import build_card

        book = rbo_book()
        actuals = wc.rbo_desk_actuals(book)
        spec = wc.SPECS[wc.RETAIL_BO]
        wc.save_file(spec.files[0], book, year=2026)
        wc.save_file(spec.files[1], actuals, year=2026)
        self.assertEqual(wc.rebuild(book, actuals), 2)
        sep = build_card("TS3966", as_at=datetime.date(2026, 9, 30))
        self.assertAlmostEqual(sep["performance_score"],
                               round(book["cards"]["RO_COMMERCIAL"]["grid"][1][8], 4))
        nov = build_card("TS3966", as_at=datetime.date(2026, 11, 25))
        self.assertTrue(nov["live"])
        lines = [ln for p in nov["perspectives"] for ln in p["lines"]]
        approvals, crm = lines[0], lines[1]
        self.assertEqual((approvals["ytd_target"], approvals["ytd_actual"]), (75.0, 170))
        self.assertIn("year to date to Sep 2026", approvals["as_at"])
        self.assertEqual((crm["ytd_target"], crm["ytd_actual"]), (90.0, 2.0))
        self.assertAlmostEqual(nov["performance_score"], sep["performance_score"])
        self.assertEqual(nov["staff"]["role_code"], "rbo_ro_commercial")


class RetailBackOfficeFeedTests(TestCase):
    """The individual lines' live figures (rbo_live_feeds)."""

    def setUp(self):
        for name, value in (("proration", {}), ("no_card", {})):
            patcher = mock.patch.object(wc, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_the_role_view_by_the_user_who_acted(self):
        """Per ActionUserName: mean of the non-zero step times, returns from
        DecisionType, turnaround per the desk's product category (SME split at
        20m)."""
        from . import rbo_live_feeds as rlf

        sep = datetime.datetime
        # app, action, created, loaded, to, from, user, NAME, code, seller,
        # branch, DecisionType, ProductCategory, ApprovedAmount, segment
        rows = [
            ("A1", sep(2026, 9, 3), sep(2026, 9, 1), sep(2026, 9, 3, 1), "BBM Review",
             "CCA Processing", "CCA mm", "MMUSYOKA", "C1", "S", 200,
             "Approve", "BL", "25000000", "SME"),
            ("A1", sep(2026, 9, 9), sep(2026, 9, 1), sep(2026, 9, 9, 1),
             "STORED Archived - Disbursed", "BBM Review", "BBM x", "Someone Else",
             "C1", "S", 200, "Approve", "BL", "25000000", "SME"),
            ("A2", sep(2026, 9, 5), sep(2026, 9, 1), sep(2026, 9, 5, 1),
             "RM Processing Application Returned by CCA", "CCA Processing", "CCA mm",
             "MMUSYOKA", "C2", "S", 200, "Return", "AF", "900000", "PB"),
        ]
        users = rlf.user_month(rows, 2026, 9)
        mm = users["MMUSYOKA"]["own"]
        # The report also files the generated current-status row under the name.
        self.assertEqual(users["MMUSYOKA"]["all"]["rts"], 2)
        self.assertEqual(mm["rts"], 1)
        self.assertEqual(mm["by_category"]["sme>=20m"], 2.0)          # 1 to 3 Sep
        self.assertEqual(mm["by_category"]["Asset Finance loans"], 4.0)
        self.assertEqual(mm["tat"], 3.0)
        # A quiet month still has Henry's sign-in from another month.
        months = {9: users, 8: {"HKILONZI": {"own": {"tat": 0.0, "rts": 0, "actions": 0,
                                                     "by_category": {}}}}}
        with mock.patch.object(rlf, "iapply_users",
                               side_effect=lambda y, m, **kw: months.get(m, {})):
            # iApply holds the SIGN-IN (MMUSYOKA), not the name.
            v, label, _why = rlf.iapply_value("RTS", "Mwanzi Musyoka", 2026, 9)
            self.assertEqual(v, 1.0)
            self.assertIn("sign-in MMUSYOKA", label)
            self.assertEqual(rlf.iapply_value("SME_above_20M", "Mwanzi Musyoka", 2026, 9)[0], 2.0)
            v, _label, why = rlf.iapply_value("TOTAL_TAT", "Henry Kilonzi", 2026, 9)
            self.assertIsNone(v)                          # no action: not 0 days
            self.assertIn("no iApply action by HKILONZI", why)
            # Nobody's sign-in fits: no figure - not 0 returns at full marks.
            v, _label, why = rlf.iapply_value("RTS", "Brenda Akumu", 2026, 9)
            self.assertIsNone(v)
            self.assertIn("no iApply sign-in fits Brenda Akumu", why)

    def test_the_sign_in_is_found_only_beyond_doubt(self):
        from . import rbo_live_feeds as rlf

        users = {"ALIDEDE": {}, "ECHEGE": {}, "SACHEGE": {}, "MMUSYOKA": {}}
        # iApply spells her longer than the List: one sign-in fits.
        self.assertEqual(rlf.login_for("AL4067", "Aileen Lided", users)[0], "ALIDEDE")
        # James Chege: neither JCHEGE nor CJAMES is there; ECHEGE is
        # somebody else's initial - no guess.
        self.assertIsNone(rlf.login_for("JGC2024", "James Chege", users)[0])
        # Confirmed by an administrator: that wins.
        wc.save_file(rlf.LOGINS_KIND, {"JGC2024": "ECHEGE"})
        self.assertEqual(rlf.login_for("JGC2024", "James Chege", users),
                         ("ECHEGE", "confirmed"))
        # The server's own list (25 Nov 2026).
        server = {"MWMUSYOKA": {}, "CMUSYOKA": {}, "HKILONZO": {}, "EKILONZI": {},
                  "JWANGARI": {}, "LWANGARI": {}, "NDUNGUP": {}, "SNNDUNGU": {}}
        self.assertEqual(rlf.login_for("MM3977", "Mwanzi Musyoka", server)[0], "MWMUSYOKA")
        self.assertEqual(rlf.login_for("HKK1735", "Henry Kilonzi", server)[0], "HKILONZO")
        self.assertIsNone(rlf.login_for("TN4111", "Teresia Ngari", server)[0])
        self.assertIsNone(rlf.login_for("FKN3723", "Francis Ndungu", server)[0])
        self.assertIsNone(rlf.login_for("JO4015", "James Ogworo", server)[0])
        # Two sign-ins that both fit the name: none chosen.
        self.assertIsNone(rlf.login_for("X1", "Mary Ann Musyoka",
                                        {"MMUSYOKA": {}, "AMUSYOKA": {}})[0])

    def test_the_mapping_is_the_desks(self):
        from . import rbo_live_feeds as rlf

        self.assertEqual(rlf._category("CL", None), "Unsecured Business Loans")
        self.assertEqual(rlf._category("SP", "19999999"), "sme<20m")
        self.assertEqual(rlf._category("BL", "20000000"), "sme>=20m")
        self.assertEqual(rlf._category("HL", None), "Secured Personal")
        self.assertIsNone(rlf._category("ZZ", None))

    def _live(self, proven, got=(5.0, "CX return", "")):
        from . import rbo_live_feeds as rlf
        from .live_scorecard import build_card

        book = rbo_book()
        actuals = wc.rbo_desk_actuals(book)
        spec = wc.SPECS[wc.RETAIL_BO]
        wc.save_file(spec.files[0], book, year=2026)
        wc.save_file(spec.files[1], actuals, year=2026)
        wc.rebuild(book, actuals)
        with mock.patch.object(rlf, "proven", return_value=proven), \
                mock.patch.object(rlf, "value", return_value=got):
            cards = {c: build_card(c, as_at=datetime.date(2026, 11, 25))
                     for c in ("TS3966", "SN3521")}
        return {c: [ln for p in card["perspectives"] for ln in p["lines"]][1]
                for c, card in cards.items()}

    def test_a_proven_line_reads_live(self):
        crm = self._live({"Commercial_CRM": {"live": True, "matched": 2, "people": 2,
                                             "evidence": 2, "definition": None,
                                             "month": "2026-09"}})
        self.assertEqual(crm["TS3966"]["ytd_actual"], 5.0)
        self.assertIn("proven: gave the desk's figure for 2 of 2", crm["TS3966"]["as_at"])

    def test_an_unproven_line_reads_but_cannot_score_below_the_desk(self):
        unproven = {"Commercial_CRM": {"live": False, "matched": 0, "people": 1,
                                       "evidence": 0, "definition": None,
                                       "month": "2026-09"}}
        # Read 5 CRM logs: above Terry's desk 2, so it is his figure; Sarah,
        # whom the desk has none for, gets it too.
        crm = self._live(unproven)
        self.assertEqual(crm["TS3966"]["ytd_actual"], 5.0)
        self.assertEqual(crm["SN3521"]["ytd_actual"], 5.0)
        self.assertIn("not proven: gave the desk's figure for 0 of 1 people", crm["SN3521"]["as_at"])
        self.assertNotIn("all 0", crm["SN3521"]["as_at"])
        self.assertNotIn("matched", crm["SN3521"]["as_at"])
        # Read 1: below Terry's desk 2 on a reading not yet proven - the
        # desk's stands and the card says what was read.
        crm = self._live(unproven, got=(1.0, "CX return", ""))
        self.assertEqual(crm["TS3966"]["ytd_actual"], 2.0)
        self.assertIn("reads 1", crm["TS3966"]["as_at"])
        self.assertEqual(crm["SN3521"]["ytd_actual"], 1.0)

    def test_no_figure_waits_with_the_reason(self):
        crm = self._live({}, got=(None, "", "no row for this name on the CX return"))
        self.assertIsNone(crm["SN3521"]["score"])
        self.assertIn("no row for this name", crm["SN3521"]["pending"])

    def test_the_proof_keeps_the_reading_that_gives_the_desks_figures(self):
        from . import rbo_live_feeds as rlf

        book = rbo_book()
        actuals = wc.rbo_desk_actuals(book)
        spec = wc.SPECS[wc.RETAIL_BO]
        wc.save_file(spec.files[0], book, year=2026)
        wc.save_file(spec.files[1], actuals, year=2026)
        # One person agreeing is not proof: two non-zero desk figures must.
        with mock.patch.object(rlf, "value", return_value=(2.0, "x", "")):
            result = rlf.prove(2026, out=lambda *_: None)
        self.assertEqual(result["Commercial_CRM"]["evidence"], 1)
        self.assertFalse(result["Commercial_CRM"]["live"])
        # Sarah's desk CRM is 2 too: now two people with a real figure agree.
        sarah = [3521, "SN3521", "Sarah Nzeli", None, None, None] + [None] * 12
        sarah[6 + 8] = 2.0
        actuals["Commercial_CRM"].append(sarah)
        wc.save_file(spec.files[1], actuals, year=2026)
        with mock.patch.object(rlf, "value", return_value=(2.0, "x", "")):
            result = rlf.prove(2026, out=lambda *_: None)
        self.assertTrue(result["Commercial_CRM"]["live"])
        # Every desk figure 0 and the reader 0: never live.
        for row in actuals["Commercial_CRM"][1:]:
            row[6 + 8] = 0.0
        wc.save_file(spec.files[1], actuals, year=2026)
        with mock.patch.object(rlf, "value", return_value=(0.0, "x", "")):
            result = rlf.prove(2026, out=lambda *_: None)
        self.assertEqual((result["Commercial_CRM"]["matched"],
                          result["Commercial_CRM"]["live"]), (2, False))
        for row in actuals["Commercial_CRM"][1:]:
            row[6 + 8] = 2.0
        wc.save_file(spec.files[1], actuals, year=2026)
        self.assertEqual(rlf.proven()["Commercial_CRM"]["month"], "2026-09")
        with mock.patch.object(rlf, "value", return_value=(3.0, "x", "")):
            result = rlf.prove(2026, out=lambda *_: None)
        self.assertFalse(result["Commercial_CRM"]["live"])

        # An iApply line: the definition that matches is the one kept.
        def by_definition(feed, holder, year, month, definition=None, wait=False):
            return ({"year/own": 2.0}.get(definition, 9.0), "x", "")

        actuals["RTS"] = [actuals["Commercial_CRM"][0]] + [
            list(r) for r in actuals["Commercial_CRM"][1:]]
        wc.save_file(spec.files[1], actuals, year=2026)
        with mock.patch.object(rlf, "value", side_effect=by_definition):
            result = rlf.prove(2026, out=lambda *_: None)
        self.assertEqual(result["RTS"]["definition"], "year/own")
        self.assertTrue(result["RTS"]["live"])

    def test_the_explain_command_runs_on_the_real_table(self):
        import io

        from django.core.management import call_command
        from django.db import connection

        from . import rbo_live_feeds as rlf

        book = rbo_book()
        book["cards"]["RO_COMMERCIAL"]["grid"][6][10] = "RTS"     # an iApply line
        actuals = wc.rbo_desk_actuals(book)
        spec = wc.SPECS[wc.RETAIL_BO]
        wc.save_file(spec.files[0], book, year=datetime.date.today().year)
        wc.save_file(spec.files[1], actuals, year=datetime.date.today().year)
        with connection.cursor() as cur:
            cur.execute('CREATE TABLE IF NOT EXISTS iapply_loan_tat ('
                        '"ActionUserName" varchar(100), "ActionUser" varchar(40), '
                        '"ActionDate" varchar(40))')
            cur.execute("INSERT INTO iapply_loan_tat VALUES "
                        "('TSIMPSON', 'TSIMPSON', '2026-09-03 10:00:00')")
        out = io.StringIO()
        users = {"TSIMPSON": {"own": {"tat": 2.0, "rts": 2, "actions": 1,
                                           "by_category": {}},
                                   "all": {"tat": 2.0, "rts": 3, "actions": 2,
                                           "by_category": {}}}}
        with mock.patch.object(rlf, "iapply_users", return_value=users):
            call_command("rbo_tat_explain", "--month", "2026-09", stdout=out)
        text = out.getvalue()
        self.assertIn("ActionUserName='TSIMPSON'  ActionUser='TSIMPSON'  actions=1", text)
        self.assertIn("sign-in used: TSIMPSON - initial and name", text)
        self.assertIn("month/own=2.00", text)
        self.assertIn("month/all=3.00", text)

    def test_a_tat_line_can_be_a_count_and_the_proof_tries_it(self):
        """Mwanzi's desk TOTAL_TAT is 38 against 1.31 days of his steps, and
        Brenda's Asset Finance 10: the counts are read and offered to the proof."""
        from . import rbo_live_feeds as rlf

        sep = datetime.datetime
        rows = [
            ("A1", sep(2026, 9, 3), sep(2026, 9, 1), sep(2026, 9, 3, 1), "BBM Review",
             "CCA Processing", "CCA", "BAKUMU", "C1", "S", 200, "Approve", "AF", "1", "PB"),
            ("A1", sep(2026, 9, 4), sep(2026, 9, 1), sep(2026, 9, 4, 1), "BBM Review 2",
             "BBM Review", "CCA", "BAKUMU", "C1", "S", 200, "Approve", "AF", "1", "PB"),
            ("A2", sep(2026, 9, 5), sep(2026, 9, 1), sep(2026, 9, 5, 1), "BBM Review",
             "CCA Processing", "CCA", "BAKUMU", "C1", "S", 200, "Approve", "AP", "1", "PB"),
        ]
        users = rlf.user_month(rows, 2026, 9)
        own = users["BAKUMU"]["own"]
        self.assertEqual(own["by_category_actions"]["Asset Finance loans"], 3)
        self.assertEqual(own["by_category_apps"]["Asset Finance loans"], 2)
        self.assertEqual((own["actions"], own["apps"]), (3, 2))
        with mock.patch.object(rlf, "iapply_users", side_effect=lambda y, m, **kw:
                               users if m == 9 else {}):
            v, label, _ = rlf.iapply_value("ASSET_FINANCE", "Brenda Akumu", 2026, 9,
                                           "month/own/apps")
            self.assertEqual(v, 2.0)
            self.assertIn("applications counted", label)
            # A count with no action is a real 0, not a missing figure.
            v, _, _ = rlf.iapply_value("TRADE", "Brenda Akumu", 2026, 9, "month/own/actions")
            self.assertEqual(v, 0.0)
        self.assertIn("month/own/actions", rlf.DEFINITIONS["TOTAL_TAT"])
        self.assertEqual(rlf.DEFINITIONS["RTS"], rlf.IAPPLY_DEFINITIONS)

    def test_a_month_kept_without_the_counts_is_no_figure_not_zero(self):
        """The proof read SME/SP/Trade counts as 0 off months kept before the
        counts existed, and called it agreement with the desk's noughts."""
        from . import rbo_live_feeds as rlf

        old = {"BAKUMU": {"own": {"tat": 2.0, "rts": 0, "actions": 3,
                                  "by_category": {"sme<20m": 2.0}}}}
        with mock.patch.object(rlf, "iapply_users", return_value=old):
            v, _, why = rlf.iapply_value("SME_below_20M", "Brenda Akumu", 2026, 9,
                                         "month/own/actions")
        self.assertIsNone(v)
        self.assertIn("no per-category actions count", why)


class NoCodeWhenKpisChangeTests(TestCase):
    """New roles, renamed sheets, new template sheets and a new TAT mapping
    take effect from the files and settings - no code (asked 26 Nov 2026)."""

    def setUp(self):
        for name, value in (("proration", {}), ("no_card", {})):
            patcher = mock.patch.object(wc, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_a_new_role_on_a_renamed_sheet_gets_its_card_from_the_workbook(self):
        book = rbo_book()
        card = book["cards"].pop("RO_COMMERCIAL")
        card["grid"][1][4] = "CREDIT ANALYST - SME"          # E2: the new role
        book["cards"]["SME_ANALYST_2027"] = card
        for row in book["tables"]["List"][1:]:
            row[3] = "CREDIT ANALYST - SME"
        wc._rbo_layout(book)
        self.assertEqual(book["role_sheets"], {"CREDIT ANALYST - SME": "SME_ANALYST_2027"})
        self.assertEqual(book["evaluate_sheets"], ["INITIATIVES_SRM"])
        terry = next(h for h in wc.holders(book) if h.sales_code == "TS3966")
        self.assertEqual(terry.sheet, "SME_ANALYST_2027")
        actuals = wc.rbo_desk_actuals(book)
        proof = wc.rbo_proof(book, actuals)
        self.assertEqual([p["same"] for p in proof], [True])
        self.assertEqual(wc.rbo_role_code("SME_ANALYST_2027"), "rbo_sme_analyst_2027")

    def test_a_new_template_sheet_is_a_setting(self):
        from . import rbo_live_feeds as rlf

        self.assertFalse(rlf.handles("Insurance_Leads"))
        wc.save_file(rlf.SOURCES_KIND, {"Insurance_Leads": "cx_crm", "VIC_life": ""})
        self.assertTrue(rlf.handles("Insurance_Leads"))
        self.assertEqual(rlf.reader_of("Insurance_Leads"), "cx_crm")
        # Switched off: the desk's figure only.
        self.assertFalse(rlf.handles("VIC_life"))
        self.assertTrue(rlf.handles("training_hrs"))           # defaults stand
        self.assertFalse(rlf.valid_reader("nonsense"))
        self.assertTrue(rlf.valid_reader("iapply:category:trade"))

    def test_the_tat_mapping_uploads_through_the_workbook_panel(self):
        import io

        from django.contrib.auth.models import User
        from openpyxl import Workbook
        from rest_framework.test import APIRequestFactory, force_authenticate

        from . import rbo_live_feeds as rlf
        from .workbook_views import BoActualsUploadView

        wb = Workbook()
        ws = wb.active
        ws.append([None, None, None, "ProductCategory", "Product", "Product Name",
                   "Product Class", "product_name", "credit_analyst_mapping"])
        ws.append([None, None, None, "AF", 40005, "ASSET FINANCE", "A", "a", "Asset Finance loans"])
        ws.append([None, None, None, "BL", 40050, "SECURED BUSINESS LOAN", "C", "b", "sme"])
        ws.append([None, None, None, "CF", 40007, "CONTRACT", "T", "c", "trade",
                   None, None, None, "sme", "SME files- Above Kes.30m", ">=30m"])
        buf = io.BytesIO()
        wb.save(buf)
        upload = io.BytesIO(buf.getvalue())
        upload.name = "2027_loan_tat_mapping.xlsx"
        req = APIRequestFactory().post("/x", {"file": upload, "apply": "1"}, format="multipart")
        force_authenticate(req, user=User.objects.create_superuser("a", "a@a", "x"))
        got = BoActualsUploadView.as_view()(req)
        self.assertEqual(got.status_code, 200, got.data)
        self.assertTrue(got.data["applied"])
        m = rlf.tat_mapping()
        self.assertEqual(m["split"], {"category": "sme", "at": 30_000_000.0})
        self.assertEqual(rlf._category("BL", "25000000"), "sme<30m")
        self.assertEqual(rlf._category("AF", None), "Asset Finance loans")


class CommercialTeamLineTests(TestCase):
    """The typed commercial disbursement line reads the commercial segment's
    drawdowns (asked 11 Dec 2026); other typed lines keep the desk's figure."""

    def test_the_card_measure_finds_its_reader_however_spaced(self):
        from . import rbo_live_feeds as rlf

        self.assertEqual(rlf.team_line("Commercial Loans '000  Disbusements "),
                         "commercial_drawdowns")
        self.assertIsNone(rlf.team_line("Commercial FX Income"))
        self.assertIsNone(rlf.team_line("Reporting"))
