from functools import wraps

from urllib.parse import urlencode

from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme

from .forms import BusinessForm, SignupForm


def company_required(view):
    """Login required, and the login must belong to a company. Sets request.company."""

    @login_required
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        profile = getattr(request.user, "profile", None)
        if profile is None:
            return redirect(f"{reverse('business_setup')}?{urlencode({'next': request.get_full_path()})}")
        request.company = profile.company
        return view(request, *args, **kwargs)

    return wrapped


def signup(request):
    if request.user.is_authenticated:
        return redirect("tags:dashboard")
    form = SignupForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        login(request, form.save())
        return redirect("tags:dashboard")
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


@company_required
def company_settings(request):
    if request.method == "POST":
        request.company.auto_confirm = request.POST.get("auto_confirm") == "1"
        request.company.save(update_fields=["auto_confirm"])
    return redirect("billing")
