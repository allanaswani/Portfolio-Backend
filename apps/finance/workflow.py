"""The maker-checker workflow for annex adjustments.

* A batch exists only when EVERY row passes validation: no partial batch.
* The maker submits; a checker who is not the maker approves, returns or rejects
  the WHOLE batch.
* Returned: the maker corrects and resubmits, the versions stay.
* Approved: each row becomes APPROVED_CURRENT and the key's earlier approval
  becomes SUPERSEDED.
"""
from __future__ import annotations

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from . import gold
from .models import ANNEX_CLASSIFICATION, Adjustment, AdjustmentBatch, AuditEvent

OPEN = (Adjustment.DRAFT, Adjustment.PENDING, Adjustment.RETURNED)


class WorkflowError(ValueError):
    """The action is not allowed; the message says why."""


def log(batch, action, user, ip=None, **detail):
    AuditEvent.objects.create(batch=batch, action=action, actor=user, ip_address=ip,
                              detail=detail)


def effective(account, period, adjustment_type=ANNEX_CLASSIFICATION):
    """The key's APPROVED_CURRENT adjustment, or None."""
    return Adjustment.objects.filter(account_number=account, reporting_period=period,
                                     adjustment_type=adjustment_type,
                                     status=Adjustment.CURRENT).first()


def validate(rows, period, gold_date, lookup=None, allowed=None):
    """``rows``: [{"account_number", "proposed_classification", "reason"}] ->
    (clean rows, errors). ``errors`` lists every failing row with why; a batch
    is created only when it is empty."""
    lookup = lookup if lookup is not None else gold.lookup(
        [r.get("account_number") for r in rows], gold_date)
    allowed = allowed if allowed is not None else set(gold.classifications(gold_date))
    clean, errors, seen = [], [], set()
    for n, row in enumerate(rows, start=1):
        acc = str(row.get("account_number") or "").strip()
        if acc.endswith(".0"):
            acc = acc[:-2]
        proposed = " ".join(str(row.get("proposed_classification") or "").split())
        reason = str(row.get("reason") or "").strip()
        why = []
        if not acc:
            why.append("account number is missing")
        elif acc in seen:
            why.append("account appears more than once in this batch")
        elif acc not in lookup:
            why.append(f"account is not in the warehouse result of {gold_date}")
        canon = {" ".join(a.split()): a for a in allowed}
        if not proposed:
            why.append("proposed classification is missing")
        elif proposed not in canon:
            why.append("proposed classification is not one the warehouse uses")
        if not reason:
            why.append("reason is missing")
        if acc and acc in lookup and proposed in canon:
            current = effective(acc, period)
            now = current.proposed_classification if current else lookup[acc][1]
            if canon[proposed] == now:
                why.append(f"account is already classified as {now}")
            if Adjustment.objects.filter(account_number=acc, reporting_period=period,
                                         adjustment_type=ANNEX_CLASSIFICATION,
                                         status__in=OPEN).exists():
                why.append("account already has an adjustment awaiting a decision")
        seen.add(acc)
        if why:
            errors.append({"row": n, "account_number": acc, "errors": why})
        else:
            clean.append({"account_number": acc, "proposed_classification": canon[proposed],
                          "reason": reason, "gold": lookup[acc][1]})
    return clean, errors


@transaction.atomic
def create_batch(user, period, gold_date, clean, kind, file_name="", ip=None):
    batch = AdjustmentBatch.objects.create(reporting_period=period, gold_report_date=gold_date,
                                           kind=kind, maker=user, source_file_name=file_name)
    for row in clean:
        current = effective(row["account_number"], period)
        last = Adjustment.objects.filter(
            account_number=row["account_number"], reporting_period=period,
            adjustment_type=ANNEX_CLASSIFICATION).aggregate(v=Max("version"))["v"] or 0
        Adjustment.objects.create(
            batch=batch, account_number=row["account_number"], reporting_period=period,
            original_gold_classification=row["gold"],
            previous_effective_classification=(current.proposed_classification if current
                                               else row["gold"]),
            proposed_classification=row["proposed_classification"], reason=row["reason"],
            version=last + 1, supersedes=current)
    log(batch, "created", user, ip, rows=len(clean), kind=kind, file=file_name)
    return batch


def _lock(batch_id):
    return AdjustmentBatch.objects.select_for_update().get(pk=batch_id)


@transaction.atomic
def submit(batch_id, user, ip=None):
    batch = _lock(batch_id)
    if batch.maker_id != user.id:
        raise WorkflowError("Only the maker can submit this batch.")
    if batch.status not in (AdjustmentBatch.DRAFT, AdjustmentBatch.RETURNED):
        raise WorkflowError(f"A batch that is {batch.status} cannot be submitted.")
    batch.status, batch.submitted_at = AdjustmentBatch.PENDING, timezone.now()
    batch.save(update_fields=["status", "submitted_at"])
    batch.rows.update(status=Adjustment.PENDING)
    log(batch, "submitted", user, ip)
    return batch


@transaction.atomic
def decide(batch_id, user, decision, note="", ip=None):
    """``decision``: approve, return or reject - for the whole batch."""
    batch = _lock(batch_id)
    if batch.status != AdjustmentBatch.PENDING:
        raise WorkflowError(f"A batch that is {batch.status} is not awaiting a decision.")
    if batch.maker_id == user.id:
        raise WorkflowError("The maker cannot decide on their own batch.")
    if decision in ("return", "reject") and not note.strip():
        raise WorkflowError("Say why the batch is returned or rejected.")
    now = timezone.now()
    if decision == "approve":
        for row in batch.rows.select_for_update():
            Adjustment.objects.filter(
                account_number=row.account_number, reporting_period=row.reporting_period,
                adjustment_type=row.adjustment_type, status=Adjustment.CURRENT,
            ).update(status=Adjustment.SUPERSEDED)
            row.status, row.approved_at = Adjustment.CURRENT, now
            row.save(update_fields=["status", "approved_at"])
        batch.status = AdjustmentBatch.APPROVED
    elif decision == "return":
        batch.rows.update(status=Adjustment.RETURNED)
        batch.status = AdjustmentBatch.RETURNED
    elif decision == "reject":
        batch.rows.update(status=Adjustment.REJECTED)
        batch.status = AdjustmentBatch.REJECTED
    else:
        raise WorkflowError("The decision is approve, return or reject.")
    batch.checker, batch.decided_at, batch.decision_note = user, now, note.strip()
    batch.save(update_fields=["status", "checker", "decided_at", "decision_note"])
    log(batch, decision, user, ip, note=note.strip())
    return batch


@transaction.atomic
def correct(batch_id, user, changes, ip=None):
    """The maker corrects a returned batch: {account: {"proposed_classification",
    "reason"}}. Versions stay; every corrected row is checked again."""
    batch = _lock(batch_id)
    if batch.maker_id != user.id or batch.status != AdjustmentBatch.RETURNED:
        raise WorkflowError("Only the maker can correct a returned batch.")
    allowed = {" ".join(a.split()): a for a in gold.classifications(batch.gold_report_date)}
    for row in batch.rows.all():
        change = changes.get(row.account_number)
        if not change:
            continue
        proposed = " ".join(str(change.get("proposed_classification")
                                or row.proposed_classification).split())
        if proposed not in allowed:
            raise WorkflowError(f"{row.account_number}: that classification is not one the "
                                f"warehouse uses.")
        if allowed[proposed] == row.previous_effective_classification:
            raise WorkflowError(f"{row.account_number}: already classified as {proposed}.")
        row.proposed_classification = allowed[proposed]
        row.reason = str(change.get("reason") or row.reason).strip()
        row.save(update_fields=["proposed_classification", "reason"])
    log(batch, "corrected", user, ip, accounts=sorted(changes))
    return batch


def approved_overrides(period):
    """What reporting applies over Gold for a period: APPROVED_CURRENT only."""
    return Adjustment.objects.filter(reporting_period=period, status=Adjustment.CURRENT,
                                     adjustment_type=ANNEX_CLASSIFICATION
                                     ).order_by("account_number")
