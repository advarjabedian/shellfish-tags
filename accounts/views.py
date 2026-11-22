from functools import wraps

from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme

from .forms import BusinessForm, SignupForm
from .plans import PAID, plan_for


def needs_card(user, company):
    """With charging on, a business gets past the billing page only on a paid plan (a running
    subscription, including its free trial, or a plan set by staff). Staff are never stopped."""
    return settings.CHARGING_ENABLED and not user.is_staff and plan_for(company).key not in PAID


def company_required(view=None, *, allow_unpaid=False):
    """Login required, and the login must belong to a company. Sets request.company.

    With charging on, a business without a paid plan is sent to the billing page to add a card,
    except on the pages marked allow_unpaid (billing itself, and its settings)."""
    if view is None:
        return lambda v: company_required(v, allow_unpaid=allow_unpaid)

    @login_required
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        profile = getattr(request.user, "profile", None)
        if profile is None:
            return redirect(f"{reverse('business_setup')}?{urlencode({'next': request.get_full_path()})}")
        request.company = profile.company
        if not allow_unpaid and needs_card(request.user, request.company):
            return redirect("billing")
        return view(request, *args, **kwargs)

    return wrapped


def signup(request):
    if request.user.is_authenticated:
        return redirect("tags:dashboard")
    form = SignupForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        login(request, form.save())
        return redirect("billing" if settings.CHARGING_ENABLED else "tags:dashboard")
    return render(request, "accounts/signup.html", {"form": form})


@login_required
def business_setup(request):
    """A login with no business sets one up here, then carries on where it was going."""
    if getattr(request.user, "profile", None) is not None:
        return redirect("tags:dashboard")
    form = BusinessForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        form.save(request.user)
        nxt = request.GET.get("next", "")
        if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}):
            return redirect(nxt)
        return redirect("tags:dashboard")
    return render(request, "accounts/business_setup.html", {"form": form})


@company_required(allow_unpaid=True)
def company_settings(request):
    if request.method == "POST":
        company = request.company
        company.auto_confirm = request.POST.get("auto_confirm") == "1"
        name = request.POST.get("name", "").strip()[:200]
        if name:
            company.name = name
        company.save(update_fields=["auto_confirm", "name"])
    return redirect("billing")
