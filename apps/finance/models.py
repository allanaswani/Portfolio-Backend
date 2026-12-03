"""Finance adjustments to the CBK annex classification (BSM).

The data warehouse classifies each deposit account into a CBK sector
(``delta.gold_db.annex_mapping.new_classification``). Finance reviews that
result and may change an account's sector. Gold is never written: a change is
an override kept here, with maker-checker approval and versions, and only an
APPROVED_CURRENT override replaces Gold's value in reporting (decided 3 Dec
2026, option A: workflow and evidence in the tool's database, approved
overrides published for the lake).

Version key: account + reporting period + adjustment type.
* First submission is V1; draft edits and returned corrections keep the version.
* A new adjustment after an approval or a rejection takes the next version.
* One APPROVED_CURRENT per key; the one before it becomes SUPERSEDED.
* Pending, returned and rejected versions never affect reporting.
"""
from django.conf import settings
from django.db import models
from django.db.models import Q

ANNEX_CLASSIFICATION = "ANNEX_CLASSIFICATION"


class AdjustmentBatch(models.Model):
    """One submission: a single change or an uploaded file. The checker decides
    on the whole batch; every row must pass validation before it can exist."""

    DRAFT, PENDING, RETURNED, REJECTED, APPROVED = (
        "DRAFT", "PENDING_APPROVAL", "RETURNED", "REJECTED", "APPROVED")
    STATUSES = [(s, s) for s in (DRAFT, PENDING, RETURNED, REJECTED, APPROVED)]

    reporting_period = models.DateField()
    adjustment_type = models.CharField(max_length=40, default=ANNEX_CLASSIFICATION)
    kind = models.CharField(max_length=10, choices=[("single", "single"), ("bulk", "bulk")])
    status = models.CharField(max_length=20, choices=STATUSES, default=DRAFT)
    gold_report_date = models.DateField(help_text="The Gold run the originals were read from.")
    maker = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                              related_name="finance_batches_made")
    checker = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True,
                                blank=True, related_name="finance_batches_checked")
    created_at = models.DateTimeField(auto_now_add=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.TextField(blank=True)
    source_file_name = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["-created_at"]


class Adjustment(models.Model):
    """One account's proposed classification - the fields needed to identify and
    apply an override, never the whole Gold record."""

    DRAFT, PENDING, RETURNED, REJECTED, CURRENT, SUPERSEDED = (
        "DRAFT", "PENDING_APPROVAL", "RETURNED", "REJECTED", "APPROVED_CURRENT", "SUPERSEDED")
    STATUSES = [(s, s) for s in (DRAFT, PENDING, RETURNED, REJECTED, CURRENT, SUPERSEDED)]

    batch = models.ForeignKey(AdjustmentBatch, on_delete=models.PROTECT, related_name="rows")
    account_number = models.CharField(max_length=40)
    reporting_period = models.DateField()
    adjustment_type = models.CharField(max_length=40, default=ANNEX_CLASSIFICATION)
    original_gold_classification = models.CharField(max_length=255, blank=True)
    previous_effective_classification = models.CharField(max_length=255, blank=True)
    proposed_classification = models.CharField(max_length=255)
    reason = models.TextField()
    version = models.PositiveIntegerField()
    status = models.CharField(max_length=20, choices=STATUSES, default=DRAFT)
    supersedes = models.ForeignKey("self", on_delete=models.PROTECT, null=True, blank=True,
                                   related_name="superseded_by")
    created_at = models.DateTimeField(auto_now_add=True)
    approved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["account_number", "version"]
        indexes = [models.Index(fields=["reporting_period", "account_number"])]
        constraints = [
            models.UniqueConstraint(
                fields=["account_number", "reporting_period", "adjustment_type"],
                condition=Q(status="APPROVED_CURRENT"),
                name="finance_one_approved_current_per_key"),
        ]


class Evidence(models.Model):
    """A supporting document (audit schedule, working paper, approval). Kept in
    the database, not on the container's disk, which a redeploy replaces."""

    batch = models.ForeignKey(AdjustmentBatch, on_delete=models.PROTECT, related_name="evidence")
    file_name = models.CharField(max_length=255)
    content_type = models.CharField(max_length=120, blank=True)
    size = models.PositiveIntegerField()
    sha256 = models.CharField(max_length=64)
    data = models.BinaryField()
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                    related_name="+")
    uploaded_at = models.DateTimeField(auto_now_add=True)


class AuditEvent(models.Model):
    """Every action on a batch: who, when, from which address (NFR-16). Rows are
    only ever added."""

    batch = models.ForeignKey(AdjustmentBatch, on_delete=models.PROTECT, related_name="events")
    action = models.CharField(max_length=30)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    at = models.DateTimeField(auto_now_add=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    detail = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["at", "id"]
