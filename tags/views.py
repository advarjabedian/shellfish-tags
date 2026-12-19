import csv
import hashlib
import uuid
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.core.files.base import ContentFile
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_POST

from accounts import plans
from accounts.views import company_required

from . import jobs
from .forms import MovementForm, ScanForm, UploadForm
from .models import Movement, TagScan
from .reader import fields as tag_fields
from .reader.images import NotAnImage, prepare
from .reader.normalize import parse_date

# A read that has been "waiting" this long was lost (the server restarted mid-read, say).
STUCK_AFTER = timedelta(minutes=3)


def _scans(request):
    return TagScan.objects.filter(company=request.company)


def _scan(request, pk):
    return get_object_or_404(_scans(request), pk=pk)


@company_required
def dashboard(request):
    scans = _scans(request)
    today = timezone.localdate()
    cutoff = today - timedelta(days=settings.TAG_RETENTION_DAYS)
    to_check = scans.filter(status__in=[TagScan.READ, TagScan.FAILED, TagScan.WAITING]).order_by("-id")
    confirmed = scans.filter(status=TagScan.CONFIRMED)
    from recalls.views import active_hits

    return render(request, "tags/dashboard.html", {
        "recall_hits": active_hits(request.company),
        "to_check": to_check[:25],
        "to_check_count": to_check.count(),
        "held_count": confirmed.filter(emptied_on__isnull=True).count(),
        "discardable_count": confirmed.filter(emptied_on__lt=cutoff).count(),
        "total_count": scans.count(),
        "recent": confirmed.order_by("-confirmed_at")[:10],
    })


@company_required
def upload(request):
    form = UploadForm(request.POST or None, request.FILES or None)
    # Staff (the founder, giving demos) have no monthly limit.
    unlimited = request.user.is_staff
    allowance = len(request.FILES.getlist("photos")) if unlimited else plans.remaining(request.company)
    if request.method == "POST" and form.is_valid():
        created, skipped = [], []
        batch = uuid.uuid4().hex
        photos = form.cleaned_data["photos"]
        if len(photos) > allowance:
            over = len(photos) - allowance
            messages.warning(
                request,
                f"{over} photo{'s' if over != 1 else ''} not read: no more tags can be read this month "
                f"({plans.limit(request.company):,} at most on this plan"
                + (" during the free trial" if request.company.subscription_status == "trialing" else "") + "). "
                + "Move to a larger plan under Plan and billing.",
            )
            photos = photos[:allowance]
        for photo in photos:
            data = photo.read()
            digest = hashlib.sha256(data).hexdigest()
            # Staff may read the same photo again (demos); customers are kept from logging a tag twice.
            if not unlimited and _scans(request).filter(photo_sha256=digest).exists():
                skipped.append((photo.name, "this photo was already uploaded"))
                continue
            try:
                jpeg, _, _ = prepare(data)
            except NotAnImage as exc:
                skipped.append((photo.name, str(exc)))
                continue
            scan = TagScan(
                company=request.company, uploaded_by=request.user, photo_sha256=digest, batch=batch,
                original_name=photo.name[:255], received_on=form.cleaned_data["received_on"],
                received_time=form.cleaned_data["received_time"],
                receiving_temp_f=form.cleaned_data["receiving_temp_f"],
                supplier=form.cleaned_data["supplier"], invoice_ref=form.cleaned_data["invoice_ref"],
            )
            scan.photo.save("tag.jpg", ContentFile(jpeg), save=True)
            created.append(scan)
        for scan in created:
            jobs.run(jobs.read_scan, scan.pk)
        for name, reason in skipped:
            messages.warning(request, f"{name}: {reason}.")
        if len(created) == 1:
            return redirect("tags:scan", pk=created[0].pk)
        if created:
            return redirect("tags:batch", batch=batch)
    plan = plans.plan_for(request.company)
    return render(request, "tags/upload.html", {
        "form": form,
        "allowance": allowance,
        "unlimited": unlimited,
        "included_left": plans.included_left(request.company),
        "plan": plan,
        "next_plan": plans.next_plan(plan),
    })


@company_required
def batch_detail(request, batch):
    scans = list(_scans(request).filter(batch=batch).order_by("id"))
    if not scans:
        raise Http404("No such batch.")
    counts = {status: sum(s.status == status for s in scans) for status, _ in TagScan.STATUSES}
    counts["auto"] = sum(s.auto_confirmed for s in scans if s.status == TagScan.CONFIRMED)
    counts["by_person"] = counts[TagScan.CONFIRMED] - counts["auto"]
    first_to_check = next((s for s in scans if s.status == TagScan.READ), None)
    return render(request, "tags/batch.html", {
        "batch": batch, "scans": scans, "counts": counts, "first_to_check": first_to_check,
        "waiting": counts[TagScan.WAITING] > 0,
    })


# Each "Read again" is a paid read; customers get this many per tag.
MAX_REREADS = 3


@company_required
def scan_detail(request, pk):
    scan = _scan(request, pk)
    if request.method == "POST":
        action = request.POST.get("action", "save")
        if action == "delete":
            scan.photo.delete(save=False)
            scan.delete()
            messages.success(request, "The tag was deleted.")
            return redirect("tags:log")
        if action == "reread":
            if scan.rereads >= MAX_REREADS and not request.user.is_staff:
                messages.warning(request, f"This tag has already been read again {MAX_REREADS} times. "
                                          "Type in anything the reader missed.")
                return redirect("tags:scan", pk=scan.pk)
            scan.status, scan.error, scan.auto_confirmed = TagScan.WAITING, "", False
            scan.rereads += 1
            scan.save(update_fields=["status", "error", "auto_confirmed", "rereads"])
            jobs.run(jobs.read_scan, scan.pk)
            return redirect("tags:scan", pk=scan.pk)
        form = ScanForm(request.POST, instance=scan)
        if form.is_valid():
            scan = form.save(commit=False)
            if action == "confirm":
                scan.status, scan.auto_confirmed = TagScan.CONFIRMED, False
                scan.confirmed_by, scan.confirmed_at = request.user, timezone.now()
            elif scan.status in (TagScan.FAILED, TagScan.WAITING):
                # Typed in by hand after a failed read: it now needs checking like any other.
                scan.status, scan.error = TagScan.READ, ""
            scan.save()
            if action == "confirm":
                if scan.missing_fields:
                    messages.warning(
                        request,
                        "Confirmed, but the tag is missing: " + ", ".join(scan.missing_fields) + ".",
                    )
                else:
                    messages.success(request, "Confirmed and added to the receiving log.")
                # Next tag to check: from the same batch first, then any other.
                to_check = _scans(request).filter(status=TagScan.READ).exclude(pk=scan.pk).order_by("id")
                nxt = (to_check.filter(batch=scan.batch).first() if scan.batch else None) or to_check.first()
                if nxt:
                    return redirect("tags:scan", pk=nxt.pk)
                if scan.batch:
                    return redirect("tags:batch", batch=scan.batch)
                return redirect("tags:log")
            messages.success(request, "Saved.")
            return redirect("tags:scan", pk=scan.pk)
    else:
        form = ScanForm(instance=scan)

    waiting = scan.status == TagScan.WAITING
    from recalls.matching import check
    from recalls.models import Recall

    return render(request, "tags/scan.html", {
        "scan": scan,
        "recall_hits": [(r, h) for r in Recall.objects.filter(active=True) if (h := check(r, scan))],
        "form": form,
        "waiting": waiting,
        "stuck": waiting and timezone.now() - scan.created_at > STUCK_AFTER,
        "uncertain": set(scan.uncertain_fields or []),
        "required": set(tag_fields.required_keys(scan.tag_type)),
        "tag_field_keys": tag_fields.FIELD_KEYS,
        "movement_form": MovementForm(),
        "movements": scan.movements.all(),
    })


@company_required
@require_GET
def scan_status(request, pk):
    scan = _scan(request, pk)
    return JsonResponse({"status": scan.status})


@company_required
@require_GET
def scan_photo(request, pk):
    scan = _scan(request, pk)
    try:
        return FileResponse(scan.photo.open("rb"), content_type="image/jpeg")
    except FileNotFoundError as exc:
        raise Http404("The photo for this tag is missing.") from exc


@company_required
@require_POST
def movement_add(request, pk):
    scan = _scan(request, pk)
    form = MovementForm(request.POST)
    if form.is_valid():
        movement = form.save(commit=False)
        movement.scan, movement.created_by = scan, request.user
        movement.save()
    else:
        messages.error(request, "That entry could not be saved: " + "; ".join(
            f"{field}: {', '.join(errors)}" for field, errors in form.errors.items()
        ))
    return redirect("tags:scan", pk=scan.pk)


@company_required
@require_POST
def movement_delete(request, pk, movement_pk):
    scan = _scan(request, pk)
    get_object_or_404(Movement, pk=movement_pk, scan=scan).delete()
    return redirect("tags:scan", pk=scan.pk)


# --- the receiving log --------------------------------------------------------------------

SEARCH_COLUMNS = (
    "species", "harvest_area", "harvest_state", "dealer_name", "dealer_cert", "original_shipper_cert",
    "harvester_id", "harvester_name", "lot_number", "supplier", "invoice_ref", "other_text", "notes",
)


def _filtered(request):
    scans = _scans(request)
    q = request.GET.get("q", "").strip()
    if q:
        match = Q()
        for column in SEARCH_COLUMNS:
            match |= Q(**{f"{column}__icontains": q})
        scans = scans.filter(match)
    batch = request.GET.get("batch", "").strip()
    if batch:
        scans = scans.filter(batch=batch)
    status = request.GET.get("status", "")
    if status in dict(TagScan.STATUSES):
        scans = scans.filter(status=status)
    if request.GET.get("held"):
        scans = scans.filter(emptied_on__isnull=True)
    for param, lookup in (
        ("received_from", "received_on__gte"), ("received_to", "received_on__lte"),
        ("harvest_from", "harvest_date__gte"), ("harvest_to", "harvest_date__lte"),
    ):
        value = parse_date(request.GET.get(param))
        if value:
            scans = scans.filter(**{lookup: value})
    return scans


def _csv_cell(value):
    """Text for a spreadsheet cell. A leading =, +, - or @ would be run as a formula by Excel,
    and tag text comes from photos and outside parties, so such cells get a leading apostrophe."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _csv(scans):
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = (
        f'attachment; filename="receiving-log-{timezone.localdate():%Y-%m-%d}.csv"'
    )
    response.write("﻿")  # so Excel opens it as UTF-8
    writer = csv.writer(response)
    labels = [tag_fields.BY_KEY[k].label for k in tag_fields.FIELD_KEYS]
    writer.writerow([
        "Received", "Time received", "Temperature at receipt (F)", "Bought from", "Invoice or PO", "Tag type", *labels,
        "Container emptied", "Keep tag until", "Status", "Confirmed by", "Confirmed at",
        "Where it went", "Notes",
    ])
    for scan in scans.select_related("confirmed_by").prefetch_related("movements"):
        values = scan.field_values()
        went = "; ".join(
            " ".join(filter(None, [m.moved_on.isoformat(), m.get_kind_display(), m.quantity, m.customer, m.reference]))
            for m in scan.movements.all()
        )
        row = [
            scan.received_on.isoformat(), scan.received_time.strftime("%H:%M") if scan.received_time else "",
            "" if scan.receiving_temp_f is None else f"{scan.receiving_temp_f:g}",
            scan.supplier, scan.invoice_ref, scan.get_tag_type_display(),
            *[values[k] for k in tag_fields.FIELD_KEYS],
            scan.emptied_on.isoformat() if scan.emptied_on else "",
            scan.retain_until.isoformat() if scan.retain_until else "",
            scan.get_status_display(),
            scan.confirmed_by.get_username() if scan.confirmed_by else "",
            timezone.localtime(scan.confirmed_at).strftime("%Y-%m-%d %H:%M") if scan.confirmed_at else "",
            went, scan.notes,
        ]
        writer.writerow([_csv_cell(v) for v in row])
    return response


@company_required
@require_GET
def log(request):
    scans = _filtered(request)
    if request.GET.get("format") == "csv":
        return _csv(scans)
    page = Paginator(scans, 50).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    return render(request, "tags/log.html", {
        "page": page,
        "count": page.paginator.count,
        "statuses": TagScan.STATUSES,
        "querystring": params.urlencode(),
        "filters": request.GET,
    })


@company_required
@require_POST
def mark_emptied(request, pk):
    """One tap from the log: the container was emptied today."""
    scan = _scan(request, pk)
    if not scan.emptied_on:
        scan.emptied_on = max(timezone.localdate(), scan.received_on)
        scan.save(update_fields=["emptied_on"])
    nxt = request.POST.get("next", "")
    if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}):
        return redirect(nxt)
    return redirect("tags:log")
