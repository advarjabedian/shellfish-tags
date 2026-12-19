"""Stripe: checkout for a plan, the customer portal, and the webhook that records the result.

Nothing here runs without STRIPE_SECRET_KEY; the billing page then says billing is not set up
and staff can still set a plan by hand in the admin.
"""

import logging
from datetime import datetime, timezone as dt_timezone

import stripe
from django.conf import settings
from django.contrib import messages
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .models import Company
from .plans import ACTIVE_STATUSES, OFFERED, PAID, PLANS, plan_for, plan_for_price, tags_this_month
from .views import company_required, needs_card

logger = logging.getLogger(__name__)


def enabled():
    return bool(settings.STRIPE_SECRET_KEY)


def client():
    return stripe.StripeClient(settings.STRIPE_SECRET_KEY)


def _absolute(request, name):
    return request.build_absolute_uri(reverse(name))


def trial_days(company):
    """Days free before the first charge: one trial per business, never a second."""
    return 0 if company.stripe_subscription_id else settings.TRIAL_DAYS


def _subscribed(company):
    """True while the business has a running Stripe subscription (trial included)."""
    return bool(company.stripe_subscription_id) and company.subscription_status in ACTIVE_STATUSES


def _change_plan(request, company, plan):
    """Move a running subscription to another plan's price: no second subscription, no second
    trial. The difference for the rest of the month is added to the next bill."""
    try:
        sub = _plain(client().v1.subscriptions.retrieve(company.stripe_subscription_id))
        item = sub["items"]["data"][0]["id"]
        updated = client().v1.subscriptions.update(company.stripe_subscription_id, params={
            "items": [{"id": item, "price": plan.stripe_price}],
            "proration_behavior": "create_prorations",
            "metadata": {**(sub.get("metadata") or {}), "plan": plan.key},
        })
    except (stripe.StripeError, KeyError, IndexError):
        logger.exception("Changing plan failed for company %s", company.pk)
        messages.error(request, "The plan could not be changed. Try again in a minute.")
        return redirect("billing")
    _apply_subscription(updated)
    messages.success(request, f"You are now on the {plan.name} plan: {plan.price_label}, "
                              f"up to {plan.monthly_tags:,} tags a month.")
    return redirect("billing")


@company_required(allow_unpaid=True)
def billing_page(request):
    company = request.company
    plan = plan_for(company)
    return render(request, "accounts/billing.html", {
        "company": company,
        "plan": plan,
        "used": tags_this_month(company),
        # The plans on sale that have a Stripe price, plus whatever plan is current. There is no
        # free plan to choose: a card is needed to start, with a free trial first.
        "plans": [PLANS[k] for k in PAID
                  if (k in OFFERED and (PLANS[k].stripe_price or not enabled())) or k == plan.key],
        "needs_card": needs_card(request.user, company),
        "trial_days": trial_days(company),
        "subscribed": _subscribed(company),
        "enabled": enabled(),
    })


@company_required(allow_unpaid=True)
@require_POST
def checkout(request):
    plan = PLANS.get(request.POST.get("plan", ""))
    if not enabled() or not plan or plan.key not in OFFERED or not plan.stripe_price:
        messages.error(request, "That plan cannot be bought online yet.")
        return redirect("billing")
    company = request.company
    if _subscribed(company):
        if company.plan == plan.key:
            return redirect("billing")
        return _change_plan(request, company, plan)
    params = {
        "mode": "subscription",
        "line_items": [{"price": plan.stripe_price, "quantity": 1}],
        "client_reference_id": str(company.pk),
        # Lets a pilot customer (or a live test) enter a promotion code such as a free first month.
        "allow_promotion_codes": True,
        "metadata": {"company_id": str(company.pk), "plan": plan.key},
        "subscription_data": {"metadata": {"company_id": str(company.pk), "plan": plan.key},
                              **({"trial_period_days": trial_days(company)} if trial_days(company) else {})},
        # A card is taken even when the first weeks are free; it is charged when the trial ends.
        "payment_method_collection": "always",
        "success_url": _absolute(request, "billing") + "?done=1",
        "cancel_url": _absolute(request, "billing"),
    }
    if company.stripe_customer_id:
        params["customer"] = company.stripe_customer_id
    else:
        params["customer_email"] = request.user.email
    try:
        session = client().v1.checkout.sessions.create(params=params)
    except stripe.StripeError:
        logger.exception("Stripe checkout failed for company %s", company.pk)
        messages.error(request, "Payment could not be started. Try again in a minute.")
        return redirect("billing")
    return redirect(session.url)


@company_required(allow_unpaid=True)
@require_POST
def portal(request):
    company = request.company
    if not enabled() or not company.stripe_customer_id:
        return redirect("billing")
    try:
        session = client().v1.billing_portal.sessions.create(params={
            "customer": company.stripe_customer_id, "return_url": _absolute(request, "billing"),
        })
    except stripe.StripeError:
        logger.exception("Stripe portal failed for company %s", company.pk)
        messages.error(request, "The billing page could not be opened. Try again in a minute.")
        return redirect("billing")
    return redirect(session.url)


def _plain(obj):
    """Stripe hands back its own objects, which are not dicts; work on a plain copy."""
    return obj.to_dict() if hasattr(obj, "to_dict") else (obj or {})


def _apply_subscription(sub):
    """Record a Stripe subscription (object or dict) on its company."""
    sub = _plain(sub)
    metadata = sub.get("metadata") or {}
    company = Company.objects.filter(stripe_subscription_id=sub["id"]).first()
    if company is None and metadata.get("company_id"):
        company = Company.objects.filter(pk=metadata["company_id"]).first()
    if company is None:
        logger.warning("Stripe subscription %s matches no company", sub["id"])
        return
    # The price decides the plan (it stays right if the plan is changed in Stripe itself); the
    # metadata written at checkout is the fallback.
    items = (sub.get("items") or {}).get("data") or [{}]
    price = items[0].get("price")
    plan_key = plan_for_price(price.get("id") if isinstance(price, dict) else price) or metadata.get("plan")
    company.stripe_subscription_id = sub["id"]
    company.stripe_customer_id = sub.get("customer") or company.stripe_customer_id
    company.subscription_status = sub.get("status", "")
    if plan_key in PLANS:
        company.plan = plan_key
    if sub.get("status") in ("canceled", "incomplete_expired", "unpaid"):
        company.plan = "free"
    period_end = sub.get("current_period_end") or (
        ((sub.get("items") or {}).get("data") or [{}])[0].get("current_period_end")
    )
    if period_end:
        company.current_period_end = datetime.fromtimestamp(int(period_end), tz=dt_timezone.utc)
    company.save()


@csrf_exempt
@require_POST
def webhook(request):
    if not settings.STRIPE_WEBHOOK_SECRET:
        return HttpResponseBadRequest("Webhook not configured.")
    try:
        event = client().construct_event(
            request.body, request.headers.get("Stripe-Signature"), settings.STRIPE_WEBHOOK_SECRET
        )
    except (ValueError, stripe.SignatureVerificationError):
        return HttpResponseBadRequest("Bad signature.")
    obj = _plain(event.data.object)
    if event.type == "checkout.session.completed":
        company = Company.objects.filter(pk=(obj.get("client_reference_id") or 0)).first()
        if company and obj.get("customer"):
            company.stripe_customer_id = obj["customer"]
            company.save(update_fields=["stripe_customer_id"])
        if obj.get("subscription"):
            _apply_subscription(client().v1.subscriptions.retrieve(obj["subscription"]))
    elif event.type == "customer.subscription.deleted":
        _apply_subscription(obj)            # final: nothing later can follow it
    elif event.type in ("customer.subscription.created", "customer.subscription.updated"):
        # Events can arrive out of order; the subscription as Stripe has it now is always right,
        # where a late "updated" event would write an old status back.
        _apply_subscription(client().v1.subscriptions.retrieve(obj["id"]))
    return HttpResponse("ok")
