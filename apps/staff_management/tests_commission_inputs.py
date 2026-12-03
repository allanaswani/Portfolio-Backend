import base64

from django.contrib.auth.models import Group, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework.test import APIClient

from .commission_inputs import kind_for
from .models import BoWorkbookFile

URL = "/staff_management/commission-inputs/"


class CommissionInputsTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user("admin1", password="x")
        self.admin.groups.add(Group.objects.create(name="staff_mgt"))
        self.rm = User.objects.create_user("rm1", password="x")
        self.client = APIClient()

    def upload(self, name, data=b"PK\x03\x04 sheet bytes"):
        return self.client.post(URL, {"file": SimpleUploadedFile(name, data)}, format="multipart")

    def test_admin_uploads_lists_replaces_and_deletes(self):
        self.client.force_authenticate(self.admin)
        r = self.upload("Telesales Dashboard_30th November 2026.xlsx")
        self.assertEqual(r.status_code, 201, r.content)
        row = BoWorkbookFile.objects.get(kind=kind_for("Telesales Dashboard_30th November 2026.xlsx"))
        self.assertEqual(base64.b64decode(row.payload["b64"]), b"PK\x03\x04 sheet bytes")
        self.assertEqual(len(row.kind) <= 40, True)
        self.upload("Telesales Dashboard_30th November 2026.xlsx", b"new")   # same name replaces
        self.assertEqual(BoWorkbookFile.objects.filter(kind__startswith="cin:").count(), 1)
        listed = self.client.get(URL).json()["results"]
        self.assertEqual([x["name"] for x in listed], ["Telesales Dashboard_30th November 2026.xlsx"])
        self.assertEqual(listed[0]["size"], 3)
        r = self.client.delete(URL + "?name=Telesales Dashboard_30th November 2026.xlsx")
        self.assertEqual(r.status_code, 200)
        self.assertFalse(BoWorkbookFile.objects.filter(kind__startswith="cin:").exists())

    def test_non_admin_refused_and_bad_type_rejected(self):
        self.client.force_authenticate(self.rm)
        self.assertEqual(self.upload("a.xlsx").status_code, 403)
        self.assertEqual(self.client.get(URL).status_code, 403)
        self.client.force_authenticate(self.admin)
        self.assertEqual(self.upload("a.pdf").status_code, 400)
