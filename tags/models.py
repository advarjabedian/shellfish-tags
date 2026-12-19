import uuid
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone

from accounts.models import Company

from .reader import fields as tag_fields


# Shellstock is received at 45°F or below on the state receiving forms; warmer is flagged for a person.
MAX_RECEIVING_TEMP_F = 45


def photo_path(scan, filename):
    # Stored under the company so one business's photos are never mixed with another's, with a
    # random name so a path cannot be guessed. Photos are served only through the login.
    return f"tags/{scan.company_id}/{timezone.now():%Y/%m}/{uuid.uuid4().hex}.jpg"


class TagScan(models.Model):
    """One received container: the photo of its tag and the record made from it.

    The tag's own fields are plain columns named after reader.fields.FIELDS. `ai_fields` keeps
    what the reader first returned, untouched, so a person's corrections can be compared with it
    later (that comparison is the accuracy measured from real use).
    """

    WAITING, READ, CONFIRMED, FAILED = "waiting", "read", "confirmed", "failed"
    STATUSES = [
        (WAITING, "Being read"),
        (READ, "Needs checking"),
        (CONFIRMED, "Confirmed"),
        (FAILED, "Could not be read"),
    ]
    TAG_TYPES = [
        (tag_fields.HARVESTER, "Harvester tag"),
        (tag_fields.DEALER, "Dealer tag"),
        (tag_fields.UNKNOWN, "Not sure"),
    ]

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="scans")
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    photo = models.FileField(upload_to=photo_path, max_length=300)
    photo_sha256 = models.CharField(max_length=64, db_index=True)
    original_name = models.CharField(max_length=255, blank=True)
    # Photos uploaded together share a batch, so they can be checked and exported together.
    batch = models.CharField(max_length=32, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    status = models.CharField(max_length=12, choices=STATUSES, default=WAITING, db_index=True)
    error = models.TextField(blank=True)

    # Receiving details the tag does not carry.
    received_on = models.DateField(default=timezone.localdate, db_index=True)
    # State receiving forms ask for these; New York requires both.
    received_time = models.TimeField("Time received", null=True, blank=True)
    receiving_temp_f = models.DecimalField("Temperature at receipt (°F)", max_digits=4, decimal_places=1,
                                           null=True, blank=True)
    supplier = models.CharField("Bought from", max_length=200, blank=True)
    invoice_ref = models.CharField("Invoice or PO", max_length=80, blank=True)
    emptied_on = models.DateField("Container emptied", null=True, blank=True)
    notes = models.TextField(blank=True)

    # What the tag says.
    tag_type = models.CharField(max_length=12, choices=TAG_TYPES, default=tag_fields.UNKNOWN)
    species = models.CharField(max_length=200, blank=True)
    quantity = models.CharField(max_length=80, blank=True)
    harvest_date = models.DateField(null=True, blank=True, db_index=True)
    final_harvest_date = models.DateField(null=True, blank=True)
    harvest_time = models.CharField(max_length=80, blank=True)
    harvest_state = models.CharField(max_length=40, blank=True, db_index=True)
    harvest_area = models.CharField(max_length=200, blank=True)
    harvester_id = models.CharField(max_length=80, blank=True)
    harvester_name = models.CharField(max_length=200, blank=True)
    dealer_name = models.CharField(max_length=200, blank=True)
    dealer_address = models.CharField(max_length=300, blank=True)
    dealer_cert = models.CharField(max_length=80, blank=True)
    original_shipper_cert = models.CharField(max_length=80, blank=True)
    ship_date = models.DateField(null=True, blank=True)
    wet_storage = models.CharField(max_length=200, blank=True)
    lot_number = models.CharField(max_length=80, blank=True)
    other_text = models.TextField(blank=True)

    # How it was read.
    uncertain_fields = models.JSONField(default=list, blank=True)
    ai_fields = models.JSONField(default=dict, blank=True)
    ai_tag_type = models.CharField(max_length=12, blank=True)
    model_id = models.CharField(max_length=80, blank=True)
    input_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    read_seconds = models.FloatField(default=0)

    # True when confirmed without a person: the reader had no doubts and the record passed the checks.
    auto_confirmed = models.BooleanField(default=False)
    # Each "Read again" is a paid read, so customers get a few per tag (staff are not limited).
    rereads = models.PositiveSmallIntegerField(default=0)
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    confirmed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-received_on", "-id"]
        indexes = [models.Index(fields=["company", "status"]), models.Index(fields=["company", "received_on"])]

    def __str__(self):
        return f"{self.species or 'Tag'} received {self.received_on:%m/%d/%Y}"

    # --- the tag's fields as a dict ---------------------------------------------------------

    def field_values(self):
        """{key: text} for every tag field, dates as YYYY-MM-DD."""
        out = {}
        for key in tag_fields.FIELD_KEYS:
            value = getattr(self, key)
            out[key] = value.isoformat() if hasattr(value, "isoformat") else (value or "")
        return out

    def apply_reading(self, reading):
        """Fill the record from a reader.Reading and remember exactly what the reader said."""
        from .reader.normalize import parse_date

        for key, value in reading.fields.items():
            setattr(self, key, parse_date(value) if key in tag_fields.DATE_KEYS else value)
        self.tag_type = reading.tag_type
        self.uncertain_fields = list(reading.uncertain)
        self.ai_fields = dict(reading.fields)
        self.ai_tag_type = reading.tag_type
        self.model_id = reading.model
        self.input_tokens = reading.input_tokens
        self.output_tokens = reading.output_tokens
        self.read_seconds = reading.seconds
        self.status = self.READ
        self.error = ""

    def doubts(self):
        """Reasons a person should check this reading; empty when it can be confirmed on its own."""
        # Only fields a recall or traceback is matched on hold a tag up (see tag_fields.TRACE_KEYS).
        reasons = []
        unsure = [k for k in tag_fields.UNSURE_HOLDS_KEYS if k in (self.uncertain_fields or [])]
        if unsure:
            labels = ", ".join(tag_fields.BY_KEY[k].label.lower() for k in unsure)
            reasons.append(f"the {labels} {'was' if len(unsure) == 1 else 'were'} hard to read")
        missing = [k for k in tag_fields.missing_keys(self.tag_type, self.field_values()) if k in tag_fields.TRACE_KEYS]
        if "harvest_state" in missing and tag_fields.FEDERAL_AREA.match(self.harvest_area or ""):
            missing.remove("harvest_state")
        if missing:
            labels = ", ".join(tag_fields.BY_KEY[k].label.lower() for k in missing)
            reasons.append(f"no {labels} was found on the tag")
        if self.tag_type == tag_fields.UNKNOWN:
            reasons.append("the kind of tag is unclear")
        if self.harvest_date and self.received_on and self.harvest_date > self.received_on:
            reasons.append("the harvest date is after the day it was received")
        if self.harvest_date and self.final_harvest_date and self.final_harvest_date < self.harvest_date:
            reasons.append("the final harvest date is before the harvest date")
        if self.harvest_date and self.received_on and (self.received_on - self.harvest_date).days > 60:
            reasons.append("the harvest date is more than 60 days before receiving")
        if self.temp_too_warm:
            reasons.append(f"it was received at {self.receiving_temp_f}°F, above {MAX_RECEIVING_TEMP_F}°F")
        return reasons

    @property
    def temp_too_warm(self):
        return self.receiving_temp_f is not None and self.receiving_temp_f > MAX_RECEIVING_TEMP_F

    @property
    def status_label(self):
        if self.status == self.CONFIRMED and self.auto_confirmed:
            return "Read, no doubts"
        return self.get_status_display()

    # --- what the rules ask ----------------------------------------------------------------

    @property
    def missing_fields(self):
        """Labels of required fields that are blank on this record."""
        keys = tag_fields.missing_keys(self.tag_type, self.field_values())
        return [tag_fields.BY_KEY[k].label for k in keys]

    @property
    def retain_until(self):
        """The last day the paper tag must be kept: 90 days after the container was emptied."""
        if not self.emptied_on:
            return None
        return self.emptied_on + timedelta(days=settings.TAG_RETENTION_DAYS)

    @property
    def can_discard_tag(self):
        return bool(self.retain_until and timezone.localdate() > self.retain_until)


class Movement(models.Model):
    """Where product from a received container went. Together with the receiving record this is
    the dealer's transaction record, and it is what a recall is matched against."""

    SOLD, USED, DISCARDED, RETURNED = "sold", "used", "discarded", "returned"
    KINDS = [
        (SOLD, "Sold or shipped"),
        (USED, "Used in house"),
        (DISCARDED, "Discarded"),
        (RETURNED, "Returned to supplier"),
    ]

    scan = models.ForeignKey(TagScan, on_delete=models.CASCADE, related_name="movements")
    kind = models.CharField(max_length=12, choices=KINDS, default=SOLD)
    moved_on = models.DateField(default=timezone.localdate)
    customer = models.CharField("Customer", max_length=200, blank=True)
    quantity = models.CharField(max_length=80, blank=True)
    reference = models.CharField("Invoice or order", max_length=80, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["moved_on", "id"]

    def __str__(self):
        return f"{self.get_kind_display()} {self.quantity} {self.customer}".strip()


class DemoScan(models.Model):
    """One free scan from the front page, by someone not signed in. Kept only to count them, so
    the free scans cannot run up the reading bill: no photo and no reading are stored."""

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    network = models.CharField(max_length=64, db_index=True)   # hashed IP address, never the address
    read_ok = models.BooleanField(default=False)
