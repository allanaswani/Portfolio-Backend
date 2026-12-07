from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from .models import Note


class NotesTests(TestCase):
    def setUp(self):
        self.me = User.objects.create(username="rm1")
        self.other = User.objects.create(username="rm2")
        self.c = APIClient()
        self.c.force_authenticate(self.me)

    def test_create_and_list_only_my_notes(self):
        r = self.c.post("/rm_notes/notes/", {"title": " Call Jane ", "body": "about the FD",
                                             "cust_id": 123, "customer_name": "JANE DOE"}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()["title"], "Call Jane")
        Note.objects.create(user=self.other, title="not mine")
        rows = self.c.get("/rm_notes/notes/").json()
        self.assertEqual([n["title"] for n in rows], ["Call Jane"])
        self.assertEqual(len(self.c.get("/rm_notes/notes/?q=123").json()), 1)
        self.assertEqual(len(self.c.get("/rm_notes/notes/?q=fd").json()), 1)

    def test_blank_title_refused(self):
        r = self.c.post("/rm_notes/notes/", {"title": "  "}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_due_reminders_feed_the_bell_until_done_or_snoozed(self):
        now = timezone.now()
        due = Note.objects.create(user=self.me, title="due", remind_at=now - timedelta(minutes=1))
        Note.objects.create(user=self.me, title="later", remind_at=now + timedelta(days=1))
        Note.objects.create(user=self.me, title="no reminder")
        Note.objects.create(user=self.other, title="theirs", remind_at=now - timedelta(days=1))
        bell = self.c.get("/rm_notes/notes/due/").json()
        self.assertEqual(bell["count"], 1)
        self.assertEqual(bell["items"][0]["title"], "due")
        self.assertTrue(bell["items"][0]["is_due"])
        # snooze
        self.c.patch(f"/rm_notes/notes/{due.pk}/", {"remind_at": (now + timedelta(hours=2)).isoformat()},
                     format="json")
        self.assertEqual(self.c.get("/rm_notes/notes/due/").json()["count"], 0)
        # due again, then done
        Note.objects.filter(pk=due.pk).update(remind_at=now - timedelta(minutes=1))
        r = self.c.patch(f"/rm_notes/notes/{due.pk}/", {"done": True}, format="json").json()
        self.assertIsNotNone(r["done_at"])
        self.assertEqual(self.c.get("/rm_notes/notes/due/").json()["count"], 0)
        r = self.c.patch(f"/rm_notes/notes/{due.pk}/", {"done": False}, format="json").json()
        self.assertIsNone(r["done_at"])

    def test_cannot_touch_someone_elses_note(self):
        n = Note.objects.create(user=self.other, title="theirs")
        self.assertEqual(self.c.patch(f"/rm_notes/notes/{n.pk}/", {"done": True}, format="json").status_code, 404)
        self.assertEqual(self.c.delete(f"/rm_notes/notes/{n.pk}/").status_code, 404)
        self.assertTrue(Note.objects.filter(pk=n.pk).exists())
