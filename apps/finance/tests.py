"""Annex adjustments: validation, maker-checker, versions, the resolved overrides.
Gold is replaced by a fake; nothing here reaches the lake."""
import datetime
from unittest import mock

from django.contrib.auth.models import Group, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework.test import APIClient

from . import workflow
from .models import Adjustment, AdjustmentBatch

RUN = datetime.date(2026, 5, 31)
GOLD = {"1001": ("A Church", "Individuals"), "1002": ("A Sacco", "Individuals"),
        "1003": ("A Ministry", "Central Govt- Budgetary accounts (Annex I)")}
CLASSES = ["Individuals", "Non-Profit Institutions", "Deposit-Taking  SACCOs (Annex VII)",
           "Central Govt- Budgetary accounts (Annex I)"]


def fake_gold():
    return mock.patch.multiple(
        "apps.finance.gold",
        report_dates=mock.Mock(return_value=[RUN]),
        classifications=mock.Mock(return_value=CLASSES),
        lookup=mock.Mock(side_effect=lambda accs, d: {a: GOLD[a] for a in accs if a in GOLD}))


class Base(TestCase):
    def setUp(self):
        self.maker = User.objects.create_user("maker", password="x")
        self.maker.groups.add(Group.objects.get_or_create(name="finance")[0])
        self.checker = User.objects.create_user("checker", password="x")
        self.checker.groups.add(Group.objects.get_or_create(name="finance_checker")[0])
        self.both = User.objects.create_user("both", password="x")
        self.both.groups.add(Group.objects.get(name="finance"), Group.objects.get(name="finance_checker"))
        self.stranger = User.objects.create_user("stranger", password="x")
        self.p = fake_gold()
        self.p.start()

    def tearDown(self):
        self.p.stop()

    def api(self, user):
        c = APIClient()
        c.force_authenticate(user)
        return c

    def single(self, user, acc, cls, reason="CBK list"):
        return self.api(user).post("/finance/annex/batches/", {
            "report_date": str(RUN), "account_number": acc,
            "proposed_classification": cls, "reason": reason}, format="json")


class ValidationTests(Base):
    def test_one_bad_row_saves_nothing_and_says_why(self):
        body = ("account_number,proposed_classification,reason\n"
                "1001,Non-Profit Institutions,church\n"
                "9999,Individuals,x\n"
                "1002,Made Up,x\n"
                "1003,Central Govt- Budgetary accounts (Annex I),x\n")
        r = self.api(self.maker).post("/finance/annex/batches/", {
            "report_date": str(RUN),
            "file": SimpleUploadedFile("a.csv", body.encode())}, format="multipart")
        self.assertEqual(r.status_code, 400)
        self.assertEqual([e["row"] for e in r.data["errors"]], [2, 3, 4])
        self.assertIn("not in the warehouse", r.data["errors"][0]["errors"][0])
        self.assertIn("already classified", r.data["errors"][2]["errors"][0])
        self.assertFalse(AdjustmentBatch.objects.exists())

    def test_spacing_in_a_classification_does_not_matter(self):
        r = self.single(self.maker, "1002", "Deposit-Taking SACCOs (Annex VII)")
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.data["rows"][0]["proposed_classification"],
                         "Deposit-Taking  SACCOs (Annex VII)")

    def test_only_makers_create_and_strangers_see_nothing(self):
        self.assertEqual(self.single(self.checker, "1001", "Non-Profit Institutions").status_code, 403)
        self.assertEqual(self.api(self.stranger).get("/finance/annex/batches/").status_code, 403)


class WorkflowTests(Base):
    def approve(self, acc, cls):
        b = self.single(self.maker, acc, cls).data["id"]
        self.api(self.maker).post(f"/finance/annex/batches/{b}/", {"action": "submit"}, format="json")
        r = self.api(self.checker).post(f"/finance/annex/batches/{b}/", {"action": "approve"},
                                        format="json")
        self.assertEqual(r.status_code, 200, r.data)
        return b

    def test_maker_cannot_decide_own_batch_even_holding_both_roles(self):
        b = self.single(self.both, "1001", "Non-Profit Institutions").data["id"]
        self.api(self.both).post(f"/finance/annex/batches/{b}/", {"action": "submit"}, format="json")
        r = self.api(self.both).post(f"/finance/annex/batches/{b}/", {"action": "approve"},
                                     format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("own batch", r.data["detail"])

    def test_versions_supersede_and_only_the_current_approval_reports(self):
        self.approve("1001", "Non-Profit Institutions")
        self.approve("1001", "Deposit-Taking  SACCOs (Annex VII)")
        rows = list(Adjustment.objects.filter(account_number="1001").order_by("version"))
        self.assertEqual([(r.version, r.status) for r in rows],
                         [(1, "SUPERSEDED"), (2, "APPROVED_CURRENT")])
        self.assertEqual(rows[1].original_gold_classification, "Individuals")
        self.assertEqual(rows[1].previous_effective_classification, "Non-Profit Institutions")
        out = self.api(self.checker).get("/finance/annex/overrides/", {"report_date": str(RUN)}).data
        self.assertEqual([(o["account_number"], o["classification"]) for o in out],
                         [("1001", "Deposit-Taking  SACCOs (Annex VII)")])

    def test_pending_and_returned_never_report_and_return_keeps_the_version(self):
        b = self.single(self.maker, "1002", "Non-Profit Institutions").data["id"]
        self.api(self.maker).post(f"/finance/annex/batches/{b}/", {"action": "submit"}, format="json")
        self.assertEqual(list(workflow.approved_overrides(RUN)), [])
        r = self.api(self.checker).post(f"/finance/annex/batches/{b}/", {"action": "return"},
                                        format="json")
        self.assertEqual(r.status_code, 400)          # a return needs a reason
        self.api(self.checker).post(f"/finance/annex/batches/{b}/",
                                    {"action": "return", "note": "wrong sector"}, format="json")
        self.api(self.maker).post(f"/finance/annex/batches/{b}/", {
            "action": "correct",
            "changes": {"1002": {"proposed_classification": "Deposit-Taking  SACCOs (Annex VII)"}}},
            format="json")
        self.api(self.maker).post(f"/finance/annex/batches/{b}/", {"action": "submit"}, format="json")
        self.api(self.checker).post(f"/finance/annex/batches/{b}/", {"action": "approve"}, format="json")
        row = Adjustment.objects.get(account_number="1002")
        self.assertEqual((row.version, row.status, row.proposed_classification),
                         (1, "APPROVED_CURRENT", "Deposit-Taking  SACCOs (Annex VII)"))
        actions = [e["action"] for e in self.api(self.maker).get(
            f"/finance/annex/batches/{b}/").data["events"]]
        self.assertEqual(actions[:6], ["created", "submitted", "return", "corrected",
                                       "submitted", "approve"])

    def test_an_open_adjustment_blocks_a_second_one(self):
        self.single(self.maker, "1001", "Non-Profit Institutions")
        r = self.single(self.maker, "1001", "Deposit-Taking  SACCOs (Annex VII)")
        self.assertEqual(r.status_code, 400)
        self.assertIn("awaiting a decision", r.data["errors"][0]["errors"][0])

    def test_evidence_is_kept_with_its_hash_and_only_before_submitting(self):
        b = self.single(self.maker, "1001", "Non-Profit Institutions").data["id"]
        r = self.api(self.maker).post(f"/finance/annex/batches/{b}/evidence/", {
            "file": SimpleUploadedFile("cbk.pdf", b"%PDF-1 test")}, format="multipart")
        self.assertEqual(r.status_code, 201)
        ev = r.data["evidence"][0]
        self.assertEqual(len(ev["sha256"]), 64)
        got = self.api(self.checker).get(f"/finance/annex/batches/{b}/evidence/", {"id": ev["id"]})
        self.assertEqual(got.content, b"%PDF-1 test")
        self.api(self.maker).post(f"/finance/annex/batches/{b}/", {"action": "submit"}, format="json")
        late = self.api(self.maker).post(f"/finance/annex/batches/{b}/evidence/", {
            "file": SimpleUploadedFile("x.pdf", b"x")}, format="multipart")
        self.assertEqual(late.status_code, 403)


class OverridesDownloadTests(Base):
    def test_the_csv_download_reaches_the_view(self):
        # ?format= is DRF's own override and 404s before the view; export= is ours.
        r = self.api(self.checker).get("/finance/annex/overrides/",
                                       {"report_date": str(RUN), "export": "csv"})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content.decode().startswith("account_number"))


class AccountsViewTests(Base):
    def test_rows_show_the_approved_override_and_open_changes_beside_gold(self):
        rows = [{"account_number": "1001", "name": "A Church", "new_classification": "Individuals",
                 "segmentation": "", "product": "", "currency": "KES", "type": "CA",
                 "demand": "Demand", "total": 10.0},
                {"account_number": "1002", "name": "A Sacco", "new_classification": "Individuals",
                 "segmentation": "", "product": "", "currency": "KES", "type": "CA",
                 "demand": "Demand", "total": 5.0}]
        b = self.single(self.maker, "1001", "Non-Profit Institutions").data["id"]
        self.api(self.maker).post(f"/finance/annex/batches/{b}/", {"action": "submit"}, format="json")
        self.api(self.checker).post(f"/finance/annex/batches/{b}/", {"action": "approve"}, format="json")
        self.single(self.maker, "1002", "Deposit-Taking  SACCOs (Annex VII)")
        with mock.patch("apps.finance.gold.accounts", return_value=(2, [dict(r) for r in rows])) as acc:
            r = self.api(self.checker).get("/finance/annex/accounts/", {
                "report_date": str(RUN), "classification": "Individuals", "search": "10", "page": 2})
        self.assertEqual(r.status_code, 200)
        acc.assert_called_once_with(RUN, "Individuals", "10", 2, 50)
        got = {x["account_number"]: x for x in r.data["results"]}
        self.assertEqual(got["1001"]["effective_classification"], "Non-Profit Institutions")
        self.assertTrue(got["1001"]["overridden"])
        self.assertEqual(got["1002"]["effective_classification"], "Individuals")
        self.assertEqual(got["1002"]["open_change"]["status"], "DRAFT")

    def test_summary_totals_and_strangers_are_refused(self):
        data = [{"classification": "Individuals", "accounts": 2, "balance": 15.0},
                {"classification": "Non-Profit Institutions", "accounts": 1, "balance": 3.0}]
        with mock.patch("apps.finance.gold.summary", return_value=data):
            r = self.api(self.maker).get("/finance/annex/summary/", {"report_date": str(RUN)})
        self.assertEqual((r.data["accounts"], r.data["balance"]), (3, 18.0))
        self.assertEqual(self.api(self.stranger).get(
            "/finance/annex/accounts/", {"report_date": str(RUN)}).status_code, 403)

    def test_download_streams_every_row(self):
        row = {"account_number": "1001", "name": "A", "new_classification": "Individuals",
               "segmentation": "", "product": "", "currency": "KES", "type": "CA",
               "demand": "Demand", "total": 1.0}
        with mock.patch("apps.finance.gold.all_accounts", return_value=iter([row, row])):
            r = self.api(self.maker).get("/finance/annex/accounts/",
                                         {"report_date": str(RUN), "download": "csv"})
            body = b"".join(r.streaming_content)     # streamed: read inside the patch
        lines = body.decode("utf-8-sig").strip().splitlines()
        self.assertEqual(len(lines), 3)
