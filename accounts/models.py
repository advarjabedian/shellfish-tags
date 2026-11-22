from django.conf import settings
from django.db import models


class Company(models.Model):
    """One customer: a shellfish dealer or a restaurant. Every record belongs to exactly one."""

    DEALER, RESTAURANT = "dealer", "restaurant"
    KINDS = [(DEALER, "Shellfish dealer or distributor"), (RESTAURANT, "Restaurant or retailer")]

    name = models.CharField(max_length=200)
    kind = models.CharField(max_length=20, choices=KINDS, default=DEALER)
    state = models.CharField("State", max_length=2, blank=True, help_text="Two-letter code, e.g. CA")
    cert_number = models.CharField("Shellfish certificate number", max_length=80, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    auto_confirm = models.BooleanField(
        "Confirm tags read with no doubts", default=True,
        help_text="When off, a person checks every tag.",
    )

    # Billing. Stripe is the source of truth; the webhook keeps these in step. Staff may set a
    # plan by hand (with no subscription ID) for a pilot.
    plan = models.CharField(max_length=20, default="free",
                            choices=[("free", "Free"), ("starter", "Starter"), ("dealer", "Dealer"),
                                     ("restaurant", "Restaurant (no longer sold)")])
    stripe_customer_id = models.CharField(max_length=80, blank=True)
    stripe_subscription_id = models.CharField(max_length=80, blank=True)
    subscription_status = models.CharField(max_length=30, blank=True)
    current_period_end = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name_plural = "companies"
        ordering = ["name"]

    def __str__(self):
        return self.name


class Profile(models.Model):
    """Ties a login to its company. A login without a profile cannot open the app."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="profile")
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="profiles")

    def __str__(self):
        return f"{self.user} @ {self.company}"
