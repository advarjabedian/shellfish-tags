from datetime import timedelta

from django import forms
from django.contrib import messages
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from config.client import client_address
from recalls.models import Recall

from tags import jobs

from . import emails, maps
from .models import Area, FetchRun, StatusChange, Subscriber
from .sources import SOURCES, STATE_CHOICES


class SubscribeForm(forms.Form):
    email = forms.EmailField(label="Your email")
    states = forms.MultipleChoiceField(label="States", choices=STATE_CHOICES, widget=forms.CheckboxSelectMultiple)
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


# Sign-ups accepted from one network address an hour (each can send an email).
SIGNUPS_PER_ADDRESS_PER_HOUR = 5


def _signups_from(request):
    """Count this sign-up against the visitor's address and return the count for the hour."""
    key = f"alert-signup:{client_address(request)}"
    cache.add(key, 0, 3600)
    try:
        return cache.incr(key)
    except ValueError:
        cache.set(key, 1, 3600)
        return 1


def index(request):
    form = SubscribeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if form.cleaned_data["website"]:
            return redirect("watch:index")
        if _signups_from(request) <= SIGNUPS_PER_ADDRESS_PER_HOUR:
            email = form.cleaned_data["email"].strip().lower()
            sub, _ = Subscriber.objects.get_or_create(email=email, defaults={"states": ""})
            sub.pending_states = ",".join(form.cleaned_data["states"])
            now = timezone.now()
            send = not sub.confirmation_sent_at or now - sub.confirmation_sent_at > timedelta(hours=24)
            if send:
                sub.confirmation_sent_at = now
            sub.save(update_fields=["pending_states", "confirmation_sent_at"])
            if send:
                emails.send_confirmation(sub)
        # The same answer whatever happened, so the form says nothing about who is signed up.
        messages.success(request, "Check your email for a link to confirm. Nothing is sent until you do.")
        return redirect("watch:index")
    return render(request, "watch/index.html", {
        "form": form,
        "states": [_state_summary(s) for s in SOURCES],
        "recent": StatusChange.objects.select_related("area")[:15],
        "recalls": Recall.objects.filter(active=True)[:10],
    })


def _state(code):
    code = code.upper()
    if code not in SOURCES:
        raise Http404("That state is not covered yet.")
    return code


def state_detail(request, state):
    state = _state(state)
    return render(request, "watch/state.html", {
        **_state_summary(state),
        "mapbox_token": settings.MAPBOX_TOKEN,
        "closed_areas": Area.objects.filter(state=state, status=Area.CLOSED).order_by("name"),
        "recent": StatusChange.objects.filter(area__state=state).select_related("area")[:50],
    })


def confirm(request, token):
    sub = get_object_or_404(Subscriber, token=token)
    if sub.pending_states:
        sub.states, sub.pending_states, sub.unsubscribed_at = sub.pending_states, "", None
    if not sub.confirmed_at:
        sub.confirmed_at = sub.last_alert_at = timezone.now()
    sub.save(update_fields=["states", "pending_states", "unsubscribed_at", "confirmed_at", "last_alert_at"])
    return render(request, "watch/message.html", {
        "title": "You're subscribed",
        "text": "You'll get an email when a harvest area in your states closes or reopens, and a summary "
                "each week.",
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


def state_map_svg(request, state):
    svg = maps.thumbnail(_state(state))
    if not svg:
        raise Http404("No map yet.")
    response = HttpResponse(svg, content_type="image/svg+xml")
    response["Cache-Control"] = "public, max-age=900"
    return response


def state_geojson(request, state):
    response = JsonResponse(maps.feature_collection(_state(state)))
    response["Cache-Control"] = "public, max-age=300"
    return response


REFRESH_GAP = timedelta(minutes=10)


def _refresh_all():
    from .updates import update_state

    for code in SOURCES:
        update_state(code)
    emails.send_alerts()


@login_required
@require_POST
def refresh(request):
    """Check every state now. Signed-in users only, and not more than once every ten minutes."""
    latest = FetchRun.objects.order_by("-started_at").first()
    if latest and timezone.now() - latest.started_at < REFRESH_GAP:
        minutes = max(1, int((timezone.now() - latest.started_at).total_seconds() // 60))
        messages.info(request, f"Checked {minutes} minute{'s' if minutes != 1 else ''} ago; "
                               "try again in a few minutes.")
    else:
        jobs.run(_refresh_all)
        messages.success(request, "Checking every state now. It takes about a minute; reload to see the result.")
    nxt = request.POST.get("next", "")
    if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}):
        return redirect(nxt)
    return redirect("watch:index")
