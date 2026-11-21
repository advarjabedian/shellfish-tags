"""Plans, monthly tag allowances and usage.

Prices are working estimates (docs/reports/Business plan.md), set in Stripe; this file only
knows each plan's name and how many tags it reads a month. A tag counts when its photo is
uploaded; reading it again is free.
"""

from dataclasses import dataclass

from django.conf import settings
from django.utils import timezone

FREE, RESTAURANT, DEALER = "free", "restaurant", "dealer"


@dataclass(frozen=True)
class Plan:
    key: str
    name: str
    monthly_tags: int
    price_label: str
    price_setting: str = ""   # settings attribute holding the Stripe price ID

    @property
    def stripe_price(self):
        return getattr(settings, self.price_setting, "") if self.price_setting else ""


PLANS = {
    FREE: Plan(FREE, "Free", 25, "Free"),
    RESTAURANT: Plan(RESTAURANT, "Restaurant", 300, "$29 a month", "STRIPE_PRICE_RESTAURANT"),
    DEALER: Plan(DEALER, "Dealer", 1500, "$99 a month", "STRIPE_PRICE_DEALER"),
}
PAID = (RESTAURANT, DEALER)
PLAN_CHOICES = [(p.key, p.name) for p in PLANS.values()]

# Subscription states in which a paid plan's allowance applies.
ACTIVE_STATUSES = ("active", "trialing", "past_due")


def month_start(now=None):
    now = timezone.localtime(now or timezone.now())
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


EARLY = "early"


def early_access():
    return Plan(EARLY, "Early access", settings.EARLY_ACCESS_TAGS, "Free while we get started")


def plan_for(company):
    """The plan in force: a paid plan only while its subscription is active (or set by staff).
    With charging off, everyone is on early access whatever plan is stored."""
    if not settings.CHARGING_ENABLED:
        return early_access()
    plan = PLANS.get(company.plan, PLANS[FREE])
    if plan.key in PAID and company.stripe_subscription_id and company.subscription_status not in ACTIVE_STATUSES:
        return PLANS[FREE]
    return plan


def tags_this_month(company):
    from tags.models import TagScan

    return TagScan.objects.filter(company=company, created_at__gte=month_start()).count()


def remaining(company):
    return max(0, plan_for(company).monthly_tags - tags_this_month(company))
