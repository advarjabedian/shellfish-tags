from django.db import models


class Recall(models.Model):
    """A recall or advisory, entered from the agency's notice.

    FDA publishes each shellfish advisory as its own web page with no feed, so recalls are typed
    in (by staff, in the admin) from the notice. Advisories name product the way tags do: by
    harvest state or country, harvest area, harvest dates and certificate numbers, which is what
    `matching.py` checks each tag against.
    """

    title = models.CharField(max_length=300)
    agency = models.CharField(max_length=120, default="FDA")
    source_url = models.URLField("Notice", max_length=500, help_text="Link to the agency's notice.")
    published_on = models.DateField("Issued")
    species = models.CharField(max_length=200, blank=True, help_text='As the notice says, e.g. "Raw oysters".')
    reason = models.CharField(max_length=200, blank=True, help_text='e.g. "Norovirus", "Paralytic shellfish poison".')

    harvest_states = models.CharField(
        max_length=200, blank=True,
        help_text="Two-letter state codes or country names, separated by commas. Blank = any.",
    )
    harvest_areas = models.TextField(
        blank=True, help_text="One harvest area per line, as the notice names it (e.g. Hammersley Inlet).",
    )
    cert_numbers = models.TextField(
        "Certificate numbers", blank=True,
        help_text="Dealer or shipper certificate numbers named in the notice, one per line.",
    )
    harvest_from = models.DateField(null=True, blank=True)
    harvest_to = models.DateField(null=True, blank=True)

    notes = models.TextField(blank=True, help_text="Anything else in the notice a buyer should know.")
    active = models.BooleanField(default=True, help_text="Untick when the agency lifts the advisory.")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-published_on", "-id"]

    def __str__(self):
        return self.title

    @staticmethod
    def _lines(text, sep=None):
        parts = text.split(sep) if sep else text.splitlines()
        return [p.strip() for p in parts if p.strip()]

    @property
    def state_list(self):
        return self._lines(self.harvest_states, ",")

    @property
    def area_list(self):
        return self._lines(self.harvest_areas)

    @property
    def cert_list(self):
        return self._lines(self.cert_numbers)
