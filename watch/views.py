from datetime import timedelta

from django import forms
from django.contrib import messages
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from recalls.models import Recall

from . import emails
from .models import Area, FetchRun, StatusChange, Subscriber
from .sources import SOURCES, STATE_CHOICES


class SubscribeForm(forms.Form):
    email = forms.EmailField(label="Your email")
    states = forms.MultipleChoiceField(label="States", choices=STATE_CHOICES, widget=forms.CheckboxSelectMultiple)
    note = forms.CharField(label="Your business (optional)", max_length=200, required=False)
    website = forms.CharField(required=False, widget=forms.HiddenInput)   # left empty by people, filled by bots


def _state_summary(state):
    source = SOURCES[state]
    run = FetchRun.objects.filter(state=state, ok=True).first()
    week_ago = timezone.now() - timedelta(days=7)
    return {
        "source": source,
        "run": run,
        "closed": Area.objects.filter(state=state, status=Area.CLOSED).count(),
        "areas": Area.objects.filter(state=state).count(),
        "changes_week": StatusChange.objects.filter(area__state=state, detected_at__gte=week_ago).count(),
    }


def index(request):
    form = SubscribeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if form.cleaned_data["website"]:
            return redirect("watch:index")
        email = form.cleaned_data["email"].strip().lower()
        sub, _ = Subscriber.objects.get_or_create(email=email, defaults={"states": ""})
        sub.states = ",".join(form.cleaned_data["states"])
        sub.note = form.cleaned_data["note"]
        sub.unsubscribed_at = None
        sub.save()
        if not sub.confirmed_at:
            emails.send_confirmation(sub)
        messages.success(request, "Check your email for a link to confirm. Nothing is sent until you do.")
        return redirect("watch:index")
    return render(request, "watch/index.html", {
        "form": form,
        "states": [_state_summary(s) for s in SOURCES],
        "recent": StatusChange.objects.select_related("area")[:15],
        "recalls": Recall.objects.filter(active=True)[:10],
    })


def state_detail(request, state):
    state = state.upper()
    if state not in SOURCES:
        raise Http404("That state is not covered yet.")
    return render(request, "watch/state.html", {
        **_state_summary(state),
        "closed_areas": Area.objects.filter(state=state, status=Area.CLOSED).order_by("name"),
        "recent": StatusChange.objects.filter(area__state=state).select_related("area")[:50],
    })


def confirm(request, token):
    sub = get_object_or_404(Subscriber, token=token)
    if not sub.confirmed_at:
        sub.confirmed_at = sub.last_alert_at = timezone.now()
        sub.save(update_fields=["confirmed_at", "last_alert_at"])
    return render(request, "watch/message.html", {
        "title": "You're subscribed",
        "text": "You'll get an email when a harvest area in your states closes or reopens, when a recall is "
                "issued, and a summary each week.",
    })


@csrf_exempt   # mail clients' one-click unsubscribe posts without a CSRF token (RFC 8058)
def unsubscribe(request, token):
    sub = get_object_or_404(Subscriber, token=token)
    if request.method == "POST":
        if not sub.unsubscribed_at:
            sub.unsubscribed_at = timezone.now()
            sub.save(update_fields=["unsubscribed_at"])
        if request.POST.get("List-Unsubscribe") == "One-Click":
            return HttpResponse("Unsubscribed.")
        return render(request, "watch/message.html", {
            "title": "Unsubscribed", "text": f"{sub.email} will get no more closure alerts.",
        })
    return render(request, "watch/unsubscribe.html", {"sub": sub})
