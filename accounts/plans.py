"""Plans, monthly tag allowances and usage.

Prices are working estimates, set in Stripe; this file only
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


STARTER = "starter"

PLANS = {
    FREE: Plan(FREE, "Free", 25, "Free"),
    STARTER: Plan(STARTER, "Starter", 300, "$49 / month", "STRIPE_PRICE_STARTER"),
    DEALER: Plan(DEALER, "Dealer", 1500, "$99 / month", "STRIPE_PRICE_DEALER"),
    # Not offered any more; kept so a business already on it keeps working.
    RESTAURANT: Plan(RESTAURANT, "Restaurant", 300, "$29 / month", "STRIPE_PRICE_RESTAURANT"),
}
PAID = (STARTER, DEALER, RESTAURANT)
OFFERED = (STARTER, DEALER)          # the plans the billing page sells, smallest first
PLAN_CHOICES = [(p.key, p.name) for p in PLANS.values()]

# A paid plan keeps reading past its monthly tags, so a busy month never leaves gaps in the
# receiving log; the business is asked to move up instead. Reading stops only at this multiple
# of the plan's tags, which bounds the reading bill.
PAID_CEILING = 2


def plan_for_price(price_id):
    """The plan key a Stripe price ID belongs to, or None."""
    for plan in PLANS.values():
        if price_id and plan.stripe_price == price_id:
            return plan.key
    return None

# Subscription states in which a paid plan's allowance applies.
ACTIVE_STATUSES = ("active", "trialing", "past_due")


def month_start(now=None):
    now = timezone.localtime(now or timezone.now())
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def plan_for(company):
    """The plan in force: a paid plan only while its subscription is active (or set by staff)."""
    plan = PLANS.get(company.plan, PLANS[FREE])
    if plan.key in PAID and company.stripe_subscription_id and company.subscription_status not in ACTIVE_STATUSES:
        return PLANS[FREE]
    return plan


def tags_this_month(company):
    from tags.models import TagScan

    return TagScan.objects.filter(company=company, created_at__gte=month_start()).count()


def ceiling(plan):
    """The most tags a month that will be read on this plan."""
    return plan.monthly_tags * (PAID_CEILING if plan.key in PAID else 1)


def limit(company):
    """The most tags this business can have read this month.

    During the free trial no card has been charged yet, and a new business (a new email) gets a
    new trial, so a trial reads only the plan's own amount, and no more than TRIAL_TAG_LIMIT."""
    plan = plan_for(company)
    if company.subscription_status == "trialing":
        return min(plan.monthly_tags, settings.TRIAL_TAG_LIMIT)
    return ceiling(plan)


def remaining(company):
    """Tags that can still be read this month before reading stops."""
    return max(0, limit(company) - tags_this_month(company))


def included_left(company):
    """Tags left in the plan's monthly amount (negative once past it)."""
    return plan_for(company).monthly_tags - tags_this_month(company)


def next_plan(plan):
    """The offered plan above this one, or None."""
    sizes = [PLANS[k] for k in OFFERED if PLANS[k].monthly_tags > plan.monthly_tags]
    return min(sizes, key=lambda p: p.monthly_tags) if sizes else None
