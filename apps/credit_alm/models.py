"""Credit / ALM analytics (Dec 2026, Charles Mbitu's two requests).

Three analyses, each computed from the lake's month-end snapshots behind the
page and kept as a run:

* ``deposits``          CASA behaviour, core / non-core, behavioural maturity,
                        term-deposit rollover and run-off (deposits.py);
* ``portfolio_vintage`` the whole loan book by disbursement cohort
                        (portfolio.py);
* ``restructured``      Credit's restructured listing followed month by month,
                        against performing book loans of the same months
                        (vintage.py).

A run keeps every table it produced, so the page and the Excel download show
exactly the figures of that run, with when and from what they were computed.
"""
from django.db import models


class AlmRun(models.Model):
    DEPOSITS, PORTFOLIO, RESTRUCTURED = "deposits", "portfolio_vintage", "restructured"
    KINDS = ((DEPOSITS, "Deposit behaviour"), (PORTFOLIO, "Portfolio vintage"),
             (RESTRUCTURED, "Restructured loans vintage"))
    RUNNING, DONE, FAILED = "running", "done", "failed"
    STATUSES = ((RUNNING, "Running"), (DONE, "Done"), (FAILED, "Failed"))

    kind = models.CharField(max_length=30, choices=KINDS, db_index=True)
    status = models.CharField(max_length=10, choices=STATUSES, default=RUNNING, db_index=True)
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    requested_by = models.CharField(max_length=150, blank=True, default="")
    #: What the run was asked for: months of history, the listing it read.
    params = models.JSONField(default=dict, blank=True)
    #: {"summary": [[measure, value]...], "observations": [...],
    #:  "sheets": [{"key", "name", "heading", "columns", "kinds", "rows"}], "meta": {...}}
    result = models.JSONField(default=dict, blank=True)
    error = models.TextField(blank=True, default="")
    listing = models.ForeignKey("RestructureListing", null=True, blank=True,
                                on_delete=models.SET_NULL, related_name="runs")

    class Meta:
        db_table = "credit_alm_run"
        ordering = ("-started_at",)


class RestructureListing(models.Model):
    """Credit's restructured-loans listing as uploaded on the page. The newest
    one is what the restructured vintage reads; earlier ones stay for the
    record of what each run read."""

    file_name = models.CharField(max_length=255)
    sha256 = models.CharField(max_length=64)
    uploaded_at = models.DateTimeField(auto_now_add=True)
    uploaded_by = models.CharField(max_length=150, blank=True, default="")
    event_count = models.IntegerField(default=0)
    account_count = models.IntegerField(default=0)
    first_month = models.DateField(null=True, blank=True)
    last_month = models.DateField(null=True, blank=True)
    #: One dict per restructure event (vintage.read_listing), dates as ISO text.
    events = models.JSONField(default=list, blank=True)
    #: The rows not used, and why.
    skipped = models.JSONField(default=list, blank=True)

    class Meta:
        db_table = "credit_alm_restructure_listing"
        ordering = ("-uploaded_at",)


class RestructureSource(models.Model):
    """Where the restructured vintage reads its restructures (one row): Profits
    postings under the chosen justification codes (automatic, the default), or
    Credit's uploaded listing. Changing it starts a new run."""

    PROFITS, LISTING = "profits", "listing"
    SOURCES = ((PROFITS, "Profits postings"), (LISTING, "Credit's listing"))

    source = models.CharField(max_length=10, choices=SOURCES, default=PROFITS)
    codes = models.JSONField(default=list, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.CharField(max_length=150, blank=True, default="")

    class Meta:
        db_table = "credit_alm_restructure_source"

    @classmethod
    def current(cls):
        """-> (source, codes tuple). No row yet = Profits with the default codes."""
        from .vintage import DEFAULT_PROFITS_CODES, clean_codes

        row = cls.objects.order_by("-updated_at").first()
        if row is None:
            return cls.PROFITS, clean_codes(DEFAULT_PROFITS_CODES)
        try:
            codes = clean_codes(row.codes)
        except ValueError:
            codes = clean_codes(DEFAULT_PROFITS_CODES)
        return row.source, codes


class MarketRate(models.Model):
    """Market rates the warehouse does not hold, entered on the page by month:
    CBK's Central Bank Rate and the 91-day Treasury bill rate (month-end or
    the month's last auction, as Credit/ALM decide). The deposit analysis
    measures CASA and rollover sensitivity against them once six months or
    more are entered."""

    month = models.DateField(unique=True, help_text="First day of the month")
    cbr = models.DecimalField(max_digits=6, decimal_places=3, null=True, blank=True)
    tbill_91 = models.DecimalField(max_digits=6, decimal_places=3, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.CharField(max_length=150, blank=True, default="")

    class Meta:
        db_table = "credit_alm_market_rate"
        ordering = ("month",)
