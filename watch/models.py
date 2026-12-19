import secrets

from django.db import models


class Area(models.Model):
    """One harvest area (or closure zone) as a state agency publishes it, with its latest status."""

    OPEN, CLOSED = "open", "closed"
    STATUSES = [(OPEN, "Open"), (CLOSED, "Closed")]

    state = models.CharField(max_length=2, db_index=True)
    key = models.CharField(max_length=120)
    name = models.CharField(max_length=300)
    kind = models.CharField(max_length=80, help_text='e.g. "Harvest area", "Biotoxin closure"')
    status = models.CharField(max_length=10, choices=STATUSES)
    detail = models.CharField(max_length=500, blank=True)
    status_since = models.DateTimeField(help_text="When this status was first seen.")
    geometry = models.JSONField(null=True, blank=True, help_text="Outline as GeoJSON (WGS84, simplified).")
    first_seen = models.DateTimeField(auto_now_add=True)
    last_seen = models.DateTimeField()

    class Meta:
        unique_together = [("state", "key")]
        ordering = ["state", "name"]

    def __str__(self):
        return f"{self.state} {self.name}: {self.status}"


class StatusChange(models.Model):
    """A change in an area's status, kept for good: nobody else archives these."""

    area = models.ForeignKey(Area, on_delete=models.CASCADE, related_name="changes")
    old_status = models.CharField(max_length=10)
    new_status = models.CharField(max_length=10)
    old_detail = models.CharField(max_length=500, blank=True)
    new_detail = models.CharField(max_length=500, blank=True)
    detected_at = models.DateTimeField(db_index=True)

    class Meta:
        ordering = ["-detected_at", "-id"]

    @property
    def summary(self):
        if self.new_status == Area.CLOSED and self.old_status == Area.CLOSED:
            return "closure changed"
        return "closed" if self.new_status == Area.CLOSED else "reopened"


class FetchRun(models.Model):
    """Each time a state's data was fetched: when, whether it worked, and what the agency's data said
    about its own freshness."""

    state = models.CharField(max_length=2, db_index=True)
    started_at = models.DateTimeField()
    finished_at = models.DateTimeField(null=True, blank=True)
    ok = models.BooleanField(default=False)
    error = models.TextField(blank=True)
    areas = models.PositiveIntegerField(default=0)
    closed = models.PositiveIntegerField(default=0)
    changes = models.PositiveIntegerField(default=0)
    source_updated_at = models.DateTimeField(null=True, blank=True,
                                             help_text="The agency's own last-edit time for the data.")

    class Meta:
        ordering = ["-started_at"]


def new_token():
    return secrets.token_urlsafe(24)


class Subscriber(models.Model):
    """A person signed up for the free alert. Nothing is sent until they confirm."""

    email = models.EmailField(unique=True)
    states = models.CharField(max_length=60, help_text="Comma-separated state codes.")
    token = models.CharField(max_length=64, unique=True, default=new_token)
    created_at = models.DateTimeField(auto_now_add=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    unsubscribed_at = models.DateTimeField(null=True, blank=True)
    last_alert_at = models.DateTimeField(null=True, blank=True)
    last_digest_at = models.DateTimeField(null=True, blank=True)
    note = models.CharField(max_length=200, blank=True, help_text="What kind of business, if they said.")
    # States asked for on the sign-up form; they take effect only when the link in the email is
    # clicked, so nobody can change (or restart) another person's alerts by typing their address.
    pending_states = models.CharField(max_length=60, blank=True)
    confirmation_sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.email

    @property
    def state_list(self):
        return [s for s in self.states.split(",") if s]

    @property
    def pending_state_list(self):
        return [s for s in self.pending_states.split(",") if s]

    @property
    def active(self):
        return bool(self.confirmed_at and not self.unsubscribed_at)
