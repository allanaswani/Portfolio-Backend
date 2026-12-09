from django.contrib.auth.models import Group
import io
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.hfdi.models import (
    Project, Sales, HfdiTargets, CrmProject, LegacyProject,
    CrmSalesRecord, LegacySalesRecord, HfdiManualFinanceEntry,
    AffordableHousingApplication, AffordableHousingRegistrations,
)

BASE = "/hfdi/"
THIS_MONTH = date.today().replace(day=1)


def _seed():
    project = Project.objects.create(name="Riverside")
    Sales.objects.create(
        project=project, pm="PM", month=THIS_MONTH,
        mtd_volume=5, ytd_volume=5,
        mtd_value=Decimal("100"), ytd_value=Decimal("100"), ytd_income=Decimal("20"),
    )
    HfdiTargets.objects.create(
        project_id=project.id, pm="PM", rm="RM", month=str(THIS_MONTH),
        target_start_date=str(THIS_MONTH.replace(month=1)),
        target_sales_end_date=str(date(THIS_MONTH.year, 12, 31)),
        target_collections_end_date=str(date(THIS_MONTH.year, 12, 31)),
        volume=10, value=Decimal("200"), income=Decimal("50"), collections_value=Decimal("150"),
    )
    CrmProject.objects.create(project_id=1001, project_name="Riverside")
    LegacyProject.objects.create(project_id=1002, project_name="Hillview")
    CrmSalesRecord.objects.create(
        project_id=1001, sale_month=THIS_MONTH, mtd_volume=3, ytd_volume=3,
        mtd_value=Decimal("60"), ytd_value=Decimal("60"),
    )
    LegacySalesRecord.objects.create(
        project_id=1002, sale_month=THIS_MONTH, mtd_volume=2, ytd_volume=2,
        mtd_value=Decimal("40"), ytd_value=Decimal("40"),
    )
    HfdiManualFinanceEntry.objects.create(
        project_id=1001, sale_month=THIS_MONTH,
        ytd_revenue_booked=Decimal("30"), mtd_revenue_booked=Decimal("30"),
    )


class HfdiDashboardAggregationTests(TestCase):
    def setUp(self):
        _seed()
        self.user = get_user_model().objects.create_user(username="hfdi", password="pw12345")
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_all_aggregation_endpoints_run(self):
        for path in [
            "hfdi_sales_months_recorded/",
            "projects_monthly_performance_hfdi_list/",
            "hfdi_api_sales_data_monthly_volume_sumary_api_data/",
            "hfdi_api_sales_data_monthly_value_sumary_api_data/",
            "hfdi_api_sales_data_monthly_ytd_income_sumary_api_data/",
            "hfdi-ytd_performance_hfdi_list/",
            "hfdi-ytd_performance_hfdi_list_per_project/",
            "hfdi-combined-projects-list/",
        ]:
            resp = self.client.get(BASE + path)
            self.assertEqual(resp.status_code, 200, f"{path} -> {resp.status_code}: {resp.content}")
            self.assertIsInstance(resp.data, list)

    def test_volume_summary_pivots_current_month(self):
        resp = self.client.get(BASE + "hfdi_api_sales_data_monthly_volume_sumary_api_data/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data), 1)
        month_key = ["jan", "feb", "march", "apr", "may", "june",
                     "july", "aug", "sept", "oct", "nov", "dec"][THIS_MONTH.month - 1]
        self.assertEqual(resp.data[0][month_key], 5)

    def test_combined_projects_merges_crm_and_legacy(self):
        resp = self.client.get(BASE + "hfdi-combined-projects-list/")
        self.assertEqual(resp.status_code, 200, resp.content)
        names = {r["project_name"] for r in resp.data}
        self.assertIn("Riverside", names)
        self.assertIn("Hillview", names)

    def test_crud_alias_paths_resolve(self):
        for path in ["hfdi_target_feedback/", "hfdi_sales_data/", "obligation_summary/",
                     "hfdi_crm_projects/", "hfdi_sales_legacy/", "hfdi-targets/"]:
            resp = self.client.get(BASE + path)
            self.assertEqual(resp.status_code, 200, f"{path} -> {resp.status_code}")


def _csv_upload(rows, fieldnames):
    import csv
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    for r in rows:
        writer.writerow(r)
    return SimpleUploadedFile("upload.csv", buf.getvalue().encode("utf-8"), content_type="text/csv")


class AffordableHousingCsvUploadTests(TestCase):
    """The two affordable-housing uploaders amend columns + upsert (legacy contract)."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(username="afh", password="pw12345")
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_application_upload_amends_and_upserts(self):
        cols = ["application_id", "timestamp", "name", "assisted_by", "preferred_typology",
                "typology", "mode_of_payment", "need_deposit_assitance", "status",
                "phone_number", "email", "deposits", "unit_price"]
        row = {c: "" for c in cols}
        row.update({
            "application_id": "APP-1", "timestamp": "05, March 2024 14:30", "name": "Jane",
            "preferred_typology": "Two Bedroom (2BR)", "phone_number": "254700000001",
            "deposits": "1,200", "unit_price": "3,500,000",
        })
        resp = self.client.post(
            BASE + "affordable-housing-applications/upload-csv/",
            {"file": _csv_upload([row], cols)}, format="multipart",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIn("application/zip", resp["Content-Type"])

        obj = AffordableHousingApplication.objects.get(phone_number=254700000001)
        self.assertEqual(obj.house_type, "2BR")               # last parenthesised group
        self.assertEqual(obj.deposits, Decimal("1200"))         # commas stripped
        self.assertEqual(obj.unit_price, Decimal("3500000"))

        # timestamp is a DateTimeField, so the parsed value comes back as a
        # datetime and not as the ISO string the uploader handed it. This used
        # to compare against the string and could never have passed.
        #
        # And it comes back in UTC: "05, March 2024 14:30" on the form is
        # Nairobi local time, which is stored as 11:30 UTC. Asserting on the
        # raw datetime would pin the test to the UTC offset, so it is read back
        # in the project's own timezone - which is also the hour a person
        # looking at the screen expects to see.
        local = timezone.localtime(obj.timestamp)
        self.assertEqual(
            (local.year, local.month, local.day, local.hour, local.minute),
            (2024, 3, 5, 14, 30))

        # The five blank columns are what the real export looks like for a
        # fresh application: nobody named in "assisted by", no status yet,
        # typology and payment not decided. The row must land rather than be
        # refused for being incomplete, because incomplete is what an
        # application IS at the start - and the scorecard's property line
        # reads this table.
        self.assertEqual(obj.assisted_by, "")
        self.assertEqual(obj.status, "")
        self.assertEqual(obj.typology, "")

        # Re-upload same phone+timestamp → update, not duplicate.
        row["name"] = "Jane Updated"
        resp = self.client.post(
            BASE + "affordable-housing-applications/upload-csv/",
            {"file": _csv_upload([row], cols)}, format="multipart",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(AffordableHousingApplication.objects.filter(phone_number=254700000001).count(), 1)
        self.assertEqual(AffordableHousingApplication.objects.get(phone_number=254700000001).name, "Jane Updated")

    def test_registrations_upload_amends_and_upserts(self):
        cols = ["timestamp", "name", "phone_number", "email", "assisted_by",
                "user_deposits", "typology", "project", "unit_price"]
        row = {c: "" for c in cols}
        row.update({
            "timestamp": "05, March 2024 14:30", "name": "Ken", "phone_number": "254700000002",
            "assisted_by": "Agent", "user_deposits": "-", "typology": "Studio (STD)",
            "project": "Pangani", "unit_price": "2,000,000",
        })
        resp = self.client.post(
            BASE + "affordable-housing-registrations/upload-csv/",
            {"file": _csv_upload([row], cols)}, format="multipart",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIn("application/zip", resp["Content-Type"])

        obj = AffordableHousingRegistrations.objects.get(phone_number=254700000002)
        self.assertEqual(obj.house_type, "STD")
        self.assertEqual(obj.user_deposits, Decimal("0"))       # '-' → 0
        self.assertEqual(obj.unit_price, Decimal("2000000"))

        # Re-upload same phone → update existing instance, no duplicate.
        row["name"] = "Ken Updated"
        resp = self.client.post(
            BASE + "affordable-housing-registrations/upload-csv/",
            {"file": _csv_upload([row], cols)}, format="multipart",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(AffordableHousingRegistrations.objects.filter(phone_number=254700000002).count(), 1)
        self.assertEqual(AffordableHousingRegistrations.objects.get(phone_number=254700000002).name, "Ken Updated")

    def test_missing_columns_rejected(self):
        resp = self.client.post(
            BASE + "affordable-housing-applications/upload-csv/",
            {"file": _csv_upload([{"name": "x"}], ["name"])}, format="multipart",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("missing", str(resp.data).lower())


def _model_csv(model, rows, excluded=("id",)):
    """CSV covering every editable column of ``model`` with type-valid defaults."""
    import csv
    from django.db import models as dm
    excluded = set(excluded)
    fields = [f for f in model._meta.concrete_fields if f.editable and f.name not in excluded]
    cols = [f.name for f in fields]

    def default_for(f):
        if isinstance(f, dm.EmailField):
            return "a@b.com"
        if isinstance(f, (dm.IntegerField, dm.BigIntegerField, dm.DecimalField, dm.FloatField)):
            return "0"
        if isinstance(f, dm.DateTimeField):
            return "2024-01-01T00:00:00"
        if isinstance(f, dm.DateField):
            return "2024-01-01"
        return "x"

    by_name = {f.name: f for f in fields}
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=cols)
    writer.writeheader()
    for r in rows:
        writer.writerow({c: r[c] if c in r else default_for(by_name[c]) for c in cols})
    return SimpleUploadedFile("u.csv", buf.getvalue().encode("utf-8"), content_type="text/csv")


class HfdiAmendingUploaderTests(TestCase):
    """The HFDI uploaders that upsert / amend columns (ported from the old backend)."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="up", password="pw12345", first_name="Up", last_name="Loader")
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_mortgages_upserts_on_project_unit(self):
        from apps.hfdi.models import HfdiCustomersHfcMortgages
        url = BASE + "hfdi_customers_hfc_mortgages/upload-csv/"
        for stage in ("A", "B"):
            r = self.client.post(
                url, {"file": _model_csv(HfdiCustomersHfcMortgages,
                      [{"project": "Riverside", "unit": "U1", "mortgage_stage": stage}])},
                format="multipart")
            self.assertEqual(r.status_code, 200, r.content)
            self.assertIn("application/zip", r["Content-Type"])
        self.assertEqual(HfdiCustomersHfcMortgages.objects.filter(project="Riverside", unit="U1").count(), 1)
        self.assertEqual(HfdiCustomersHfcMortgages.objects.get(project="Riverside", unit="U1").mortgage_stage, "B")

    def test_pipeline_upserts_and_cleans_units(self):
        from apps.hfdi.models import AffordableHousingProjectsPipeline
        url = BASE + "affordable_housing_pipeline/upload-csv/"
        r = self.client.post(
            url, {"file": _model_csv(AffordableHousingProjectsPipeline,
                  [{"project_name": "Pangani", "units": "1,200"}])}, format="multipart")
        self.assertEqual(r.status_code, 200, r.content)
        obj = AffordableHousingProjectsPipeline.objects.get(project_name="Pangani")
        self.assertEqual(obj.units, 1200)   # comma stripped

    def test_seller_mapping_upserts_on_staff_id(self):
        from apps.hfdi.models import AFHSellerMapping
        url = BASE + "afh_seller_mapping/upload-csv/"
        for unit in ("Sales", "Ops"):
            r = self.client.post(
                url, {"file": _model_csv(AFHSellerMapping, [{"staff_id": "S1", "staff_unit": unit}])},
                format="multipart")
            self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(AFHSellerMapping.objects.filter(staff_id="S1").count(), 1)

    def test_seller_mapping_upload_keeps_a_second_afh_name(self):
        """A person linked under a second Boma Yangu spelling keeps it when
        the mapping file (with only the first spelling) is uploaded again."""
        from apps.hfdi.models import AFHSellerMapping
        AFHSellerMapping.objects.create(staff_id="3116", afh_name="Abed kibet lelgo",
                                        org_unit="Commercial Banking")
        url = BASE + "afh_seller_mapping/upload-csv/"
        for unit in ("Commercial Banking", "Corporate"):
            r = self.client.post(
                url, {"file": _model_csv(AFHSellerMapping, [
                    {"staff_id": "3116", "afh_name": "Abed Lelgo", "org_unit": unit}])},
                format="multipart")
            self.assertEqual(r.status_code, 200, r.content)
        names = sorted(AFHSellerMapping.objects.filter(staff_id="3116")
                       .values_list("afh_name", flat=True))
        self.assertEqual(names, ["Abed Lelgo", "Abed kibet lelgo"])
        self.assertEqual(AFHSellerMapping.objects.get(afh_name="Abed Lelgo").org_unit,
                         "Corporate")

    def test_employee_sales_existence_and_duplicate_guards(self):
        from apps.hfdi.models import HfdiEmployeeData, HfdiEmployeeDataSalesRecord
        HfdiEmployeeData.objects.create(staff_pf_number=5001, staff_name="Jane")
        url = BASE + "employee_sales/upload-csv/"
        row = {"staff_pf_number": "5001", "sale_month": "2024-03-15", "mtd_volume": "3"}
        r = self.client.post(url, {"file": _model_csv(HfdiEmployeeDataSalesRecord, [row])}, format="multipart")
        self.assertEqual(r.status_code, 200, r.content)
        rec = HfdiEmployeeDataSalesRecord.objects.get(staff_pf_number=5001)
        self.assertEqual(str(rec.sale_month), "2024-03-01")        # normalised to 1st
        self.assertEqual(rec.input_user, "Up Loader")              # stamped from request user

        # Duplicate (same pf + month) is skipped, unknown pf is rejected.
        self.client.post(url, {"file": _model_csv(HfdiEmployeeDataSalesRecord, [row])}, format="multipart")
        self.assertEqual(HfdiEmployeeDataSalesRecord.objects.filter(staff_pf_number=5001).count(), 1)
        bad = {"staff_pf_number": "9999", "sale_month": "2024-03-15", "mtd_volume": "3"}
        self.client.post(url, {"file": _model_csv(HfdiEmployeeDataSalesRecord, [bad])}, format="multipart")
        self.assertFalse(HfdiEmployeeDataSalesRecord.objects.filter(staff_pf_number=9999).exists())


class HfdiTargetsWriteTests(TestCase):
    """The Add New Target modal's exact payload must round-trip.

    A create also writes a simple_history row, so this covers both tables the
    write path touches. It passing against a freshly migrated schema while
    production returns 500 means the production schema has drifted from the
    migrations, not that the view is wrong.
    """

    def setUp(self):
        self.user = get_user_model().objects.create_user(username="hfdi_t", password="pw12345")
        for _g in ("hfdi_admin",):  # the role whose screen makes these changes
            self.user.groups.add(Group.objects.get_or_create(name=_g)[0])
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_create_target_with_the_modals_payload(self):
        payload = {
            "project_id": 1, "pm": "Lucy Gathoni", "rm": "Lucy Gathoni",
            "sales_manager": "", "team_leader": "", "month": "",
            "target_start_date": "2026-07-01",
            "target_sales_end_date": "2028-06-30",
            "target_collections_end_date": "2028-12-31",
            # The modal posts numerics as strings and blanks as null.
            "volume": "191", "value": "50", "income": "100000000",
            "collections_value": "500000000", "historical_value": "0",
            "current_sales_value": "500000000", "is_active": True,
            # recording_date is omitted on purpose — the model defaults to today.
        }
        r = self.client.post(BASE + "hfdi-targets/", payload, format="json")
        self.assertEqual(r.status_code, 201, r.content)

        row = HfdiTargets.objects.get(pk=r.data["id"])
        self.assertEqual(row.volume, 191)
        self.assertEqual(row.recording_date, date.today())
        self.assertEqual(row.history.count(), 1)          # history table wrote too

    def test_site_admin_round_trips_and_can_be_filtered_on(self):
        """site_admin sits beside team_leader: saved, returned, filterable."""
        r = self.client.post(BASE + "hfdi-targets/", {
            "project_id": 2, "pm": "Lucy Gathoni", "team_leader": "Peter Mwangi",
            "site_admin": "Grace Wanjiru", "volume": "10",
        }, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.data["site_admin"], "Grace Wanjiru")

        row = HfdiTargets.objects.get(pk=r.data["id"])
        self.assertEqual(row.site_admin, "Grace Wanjiru")
        self.assertEqual(row.history.first().site_admin, "Grace Wanjiru",
                         "the history table carries it too")

        listed = self.client.get(BASE + "hfdi-targets/",
                                 {"site_admin": "Grace Wanjiru"})
        self.assertEqual(listed.data["count"], 1)
        self.assertEqual(
            self.client.get(BASE + "hfdi-targets/",
                            {"site_admin": "Nobody"}).data["count"], 0)


class TargetTextDateTests(TestCase):
    """A date column holding "Sep" must not take the dashboard down.

    hfdi_performance_target_feedback stores four dates as varchar(50), so anyone
    who can edit targets can type anything. On 6 Oct 2026 one such row returned
    500 on both YTD revenue endpoints for the whole bank:
    `DataError: invalid input syntax for type date: "Sep"`.
    """

    def setUp(self):
        self.user = get_user_model().objects.create_user(username="hfdidate", password="pw12345")
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        _seed()                       # one project with well-formed target dates
        self.bad = HfdiTargets.objects.create(
            project_id=1001, pm="PM", month="Sep",
            target_start_date="Sep", target_sales_end_date="",
            target_collections_end_date="not a date",
            volume=99, value=Decimal("999"), income=Decimal("99"),
            collections_value=Decimal("99"),
        )

    def test_both_ytd_endpoints_survive_a_text_month(self):
        for path in ["hfdi-ytd_performance_hfdi_list/",
                     "hfdi-ytd_performance_hfdi_list_per_project/"]:
            resp = self.client.get(BASE + path)
            self.assertEqual(resp.status_code, 200,
                             f"{path} -> {resp.status_code}: {resp.content}")

    def test_the_well_formed_project_still_reports_its_target(self):
        """The bad row is skipped; it does not blank the projects around it."""
        resp = self.client.get(BASE + "hfdi-ytd_performance_hfdi_list/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data), 1)
        self.assertEqual(resp.data[0]["volume_target"], 10,
                         "the valid project's target must survive untouched")

    def test_the_unusable_rows_are_reported_not_swallowed(self):
        from apps.hfdi import services
        bad = services.unparseable_target_dates()
        self.assertEqual([r["project_id"] for r in bad], [1001])
        self.assertEqual(bad[0]["month"], "Sep")

    def test_a_blank_default_is_not_a_date_either(self):
        """target_sales_end_date defaults to "", which ::date also rejected."""
        from apps.hfdi import services
        HfdiTargets.objects.all().delete()
        HfdiTargets.objects.create(project_id=1001, month=str(THIS_MONTH), volume=1)
        self.assertEqual(len(services.unparseable_target_dates()), 1)
        self.assertEqual(
            self.client.get(BASE + "hfdi-ytd_performance_hfdi_list/").status_code, 200)

    def test_clean_data_reports_nothing(self):
        from apps.hfdi import services
        self.bad.delete()
        self.assertEqual(services.unparseable_target_dates(), [])
