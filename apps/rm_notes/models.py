"""My Notes: a person's own notes, each optionally a reminder.

Asked for in the RM/sales meeting (Dec 2026): somewhere to keep notes that remind
them of tasks they might otherwise forget. A note with ``remind_at`` becomes due at
that time and shows on the bell in the top bar until it is marked done or snoozed.
Notes are private: every endpoint reads only the caller's own.
"""
from django.conf import settings
from django.db import models


class Note(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name="rm_notes")
    title = models.CharField(max_length=200)
    body = models.TextField(blank=True, default="")
    # Optional: the customer the note is about, so the note can link back to them.
    cust_id = models.BigIntegerField(null=True, blank=True)
    customer_name = models.CharField(max_length=255, blank=True, default="")
    remind_at = models.DateTimeField(null=True, blank=True, db_index=True)
    done = models.BooleanField(default=False)
    done_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "rm_notes"
        ordering = ["done", "remind_at", "-created_at"]
        indexes = [models.Index(fields=["user", "done", "remind_at"])]

    def __str__(self):
        return f"{self.user_id} · {self.title}"
