from functools import wraps

from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden
from django.shortcuts import redirect, render

from .forms import SignupForm


def company_required(view):
    """Login required, and the login must belong to a company. Sets request.company."""

    @login_required
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        profile = getattr(request.user, "profile", None)
        if profile is None:
            return HttpResponseForbidden(
                "This login is not attached to a business yet. Ask whoever set up your account."
            )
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
