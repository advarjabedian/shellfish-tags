"""The front page and its free scans: read one tag photo for someone not signed in.

Nothing is stored except a count (DemoScan) that keeps the free scans from running up the
reading bill: three per browser, a dozen a day per network, and a daily ceiling for everyone.
The photo is read, shown back with what was read, and dropped.
"""

import base64
import hashlib
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from django.conf import settings
from django.shortcuts import redirect, render
from django.utils import timezone

from . import reader
from .models import DemoScan, TagScan
from .reader import fields as tag_fields
from .reader.images import NotAnImage, prepare

logger = logging.getLogger(__name__)

SESSION_KEY = "demo_scans"


def home(request):
    if request.user.is_authenticated:
        return redirect("tags:dashboard")
    return render(request, "home.html", {"left": _left(request), "busy": _busy(request),
                                         "trial_days": settings.TRIAL_DAYS})


def _network(request):
    # Render puts the visitor's address first in X-Forwarded-For. Only a hash is kept.
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    address = forwarded.split(",")[0].strip() or request.META.get("REMOTE_ADDR", "")
    return hashlib.sha256(f"{settings.SECRET_KEY}:{address}".encode()).hexdigest()


def _unlimited(request):
    return request.user.is_authenticated and request.user.is_staff


def _left(request):
    if _unlimited(request):
        return settings.DEMO_SCANS_PER_BROWSER
    return max(0, settings.DEMO_SCANS_PER_BROWSER - request.session.get(SESSION_KEY, 0))


def _busy(request):
    """A reason the free scans are paused for this visitor, or ''."""
    if _unlimited(request):
        return ""
    since = timezone.now() - timedelta(days=1)
    recent = DemoScan.objects.filter(created_at__gte=since)
    if recent.count() >= settings.DEMO_SCANS_PER_DAY:
        return "The free scans are used up for today."
    if recent.filter(network=_network(request)).count() >= settings.DEMO_SCANS_PER_NETWORK_PER_DAY:
        return "The free scans from this network are used up for today."
    return ""


def _result(reading, jpeg):
    """What the page shows: each field read, flagged when hard to read or missing, and the verdict."""
    # No receiving date: a free scan is often an old tag, and judging its harvest date against
    # today would raise doubts ("more than 60 days before receiving") that mean nothing here.
    scan = TagScan(received_on=None)
    scan.apply_reading(reading)
    values, uncertain = scan.field_values(), set(scan.uncertain_fields or [])
    missing = set(tag_fields.missing_keys(scan.tag_type, values))
    rows = []
    for f in tag_fields.FIELDS:
        value = getattr(scan, f.key)
        if f.key == "other_text" or not (value or f.key in missing):
            continue
        rows.append({"label": f.label, "value": value.strftime("%m/%d/%Y") if hasattr(value, "strftime") else value,
                     "uncertain": f.key in uncertain, "missing": f.key in missing and not value})
    return {
        "rows": rows,
        "tag_type": scan.get_tag_type_display(),
        "doubts": scan.doubts(),
        "other_text": values.get("other_text") or "",
        "photo": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode(),
    }


# At most this many photos are read from one "Choose photos" pick; they are read side by side.
MAX_PHOTOS_AT_ONCE = 10


def _read_one(item):
    try:
        item["reading"] = reader.read(item["data"])
    except reader.ReaderError as exc:
        item["error"] = str(exc)
    except Exception:
        logger.exception("Free scan failed")
        item["error"] = "Something went wrong while reading this photo. Try another."


def try_scan(request):
    context = {"left": _left(request), "busy": _busy(request), "trial_days": settings.TRIAL_DAYS}
    if request.method != "POST":
        return render(request, "try.html", context)

    # The page has a camera input and a choose-photos input; only the one used carries files.
    photos = [f for f in request.FILES.getlist("photo") if f and f.size]
    if context["left"] <= 0 or context["busy"]:
        return render(request, "try.html", context)
    if not photos:
        context["error"] = "Take or choose a photo of a tag first."
        return render(request, "try.html", context)
    allowed = MAX_PHOTOS_AT_ONCE if _unlimited(request) else min(MAX_PHOTOS_AT_ONCE, context["left"])
    if len(photos) > allowed:
        context["note"] = f"Only the first {allowed} photos were read."
        photos = photos[:allowed]

    items = []
    for photo in photos:
        item = {"name": photo.name}
        items.append(item)
        if photo.size > settings.MAX_TAG_PHOTO_BYTES:
            item["error"] = "That photo is too large (over 25 MB)."
            continue
        data = photo.read()
        try:
            item["jpeg"], _w, _h = prepare(data)
        except NotAnImage as exc:
            item["error"] = str(exc)
            continue
        item["data"] = data

    to_read = [i for i in items if "data" in i]
    # Staff demos are not counted, so they never use up the scans of the network they are on.
    if not _unlimited(request):
        for item in to_read:
            item["record"] = DemoScan.objects.create(network=_network(request))
        request.session[SESSION_KEY] = request.session.get(SESSION_KEY, 0) + len(to_read)
    if len(to_read) == 1:
        _read_one(to_read[0])
    elif to_read:
        with ThreadPoolExecutor(max_workers=len(to_read)) as pool:
            list(pool.map(_read_one, to_read))

    results = []
    for item in items:
        if "reading" in item:
            if item.get("record"):
                item["record"].read_ok = True
                item["record"].save(update_fields=["read_ok"])
            results.append({**_result(item["reading"], item["jpeg"]), "name": item["name"]})
        else:
            results.append({"name": item["name"], "error": item.get("error", "")})
    if len(results) == 1 and results[0].get("error"):
        context["error"] = results[0]["error"]
    else:
        context["results"] = results
    context["left"] = _left(request)
    return render(request, "try.html", context)
