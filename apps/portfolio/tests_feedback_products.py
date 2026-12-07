"""The feedback form's Product dropdown lists the bank's products from product_mapping
(RM meeting, Dec 2026: Deposit / Loan / Both did not cover what they sell)."""
from django.contrib.auth.models import User
from django.db import connection
from django.test import TestCase
from rest_framework.test import APIClient


class FeedbackProductsTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        with connection.cursor() as cur:
            cur.execute("CREATE TABLE IF NOT EXISTS product_mapping "
                        "(code text, product_description text, product_map text)")

    def setUp(self):
        with connection.cursor() as cur:
            cur.execute("TRUNCATE product_mapping")
            cur.execute("""INSERT INTO product_mapping VALUES
                ('40050','OLD NAME','LOAN'), ('40050',' HOME LOAN ','LOAN'),
                ('10001','SAVINGS ACCOUNT','SA'), ('10002','',  'SA'), ('10003','NO GROUP', NULL)""")
        self.client = APIClient()
        self.client.force_authenticate(User.objects.create(username="rm1"))

    def test_one_row_per_code_grouped_and_named(self):
        rows = self.client.get("/portfolio/feedback_products/").json()
        self.assertEqual(rows, [
            {"code": "40050", "name": "HOME LOAN", "group": "LOAN"},
            {"code": "10001", "name": "SAVINGS ACCOUNT", "group": "SA"},
            {"code": "10003", "name": "NO GROUP", "group": "Other"},
        ])

    def test_a_product_name_longer_than_32_characters_is_stored(self):
        from apps.portfolio.models import Feedback
        name = "STAFF MORTGAGE LOAN - TENANT PURCHASE SCHEME"
        Feedback.objects.create(cust_id=1, category="Sales", product_type=name, lead="Active", verbatim="x")
        self.assertEqual(Feedback.objects.get().product_type, name)
