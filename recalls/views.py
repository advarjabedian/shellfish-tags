import csv

from django.http import HttpResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.views.decorators.http import require_GET

from accounts.views import company_required
from tags.views import _csv_cell

from . import matching
from .models import Recall


def active_hits(company):
    """[(recall, hits)] for every active recall that covers at least one of this company's tags."""
    out = []
    for recall in Recall.objects.filter(active=True):
        hits = matching.matches(recall, company)
        if hits:
            out.append((recall, hits))
    return out


@company_required
@require_GET
def recall_list(request):
    rows = []
    for recall in Recall.objects.all()[:200]:
        hits = matching.matches(recall, request.company)
        rows.append({
            "recall": recall,
            "matches": sum(h.strength == matching.MATCH for h in hits),
            "possible": sum(h.strength == matching.POSSIBLE for h in hits),
        })
    return render(request, "recalls/list.html", {"rows": rows})


@company_required
@require_GET
def recall_detail(request, pk):
    recall = get_object_or_404(Recall, pk=pk)
    hits = matching.matches(recall, request.company)
    if request.GET.get("format") == "csv":
        return _traceback_csv(recall, hits)
    return render(request, "recalls/detail.html", {
        "recall": recall,
        "hits": hits,
        "match_count": sum(h.strength == matching.MATCH for h in hits),
        "possible_count": sum(h.strength == matching.POSSIBLE for h in hits),
    })


def _traceback_csv(recall, hits):
    """One row per container and destination: what an inspector asks for in a traceback."""
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = (
        f'attachment; filename="recall-{recall.pk}-traceback-{timezone.localdate():%Y-%m-%d}.csv"'
    )
    response.write("﻿")
    writer = csv.writer(response)
    writer.writerow([
        "Recall", "Match", "Why", "Received", "Bought from", "Invoice or PO", "Shellfish", "Quantity",
        "Harvest date", "Harvest state", "Harvest area", "Harvester number", "Dealer name",
        "Dealer certificate number", "Original shipper's certificate number", "Lot number",
        "Container emptied", "Went to", "Date out", "What", "Quantity out", "Invoice or order",
    ])
    for hit in hits:
        s = hit.scan
        base = [
            recall.title, hit.strength, "; ".join(hit.reasons), s.received_on.isoformat(), s.supplier,
            s.invoice_ref, s.species, s.quantity, s.harvest_date.isoformat() if s.harvest_date else "",
            s.harvest_state, s.harvest_area, s.harvester_id, s.dealer_name, s.dealer_cert,
            s.original_shipper_cert, s.lot_number, s.emptied_on.isoformat() if s.emptied_on else "",
        ]
        movements = list(s.movements.all()) or [None]
        for m in movements:
            tail = ["", "", "", "", ""] if m is None else [
                m.customer, m.moved_on.isoformat(), m.get_kind_display(), m.quantity, m.reference,
            ]
            writer.writerow([_csv_cell(v) for v in base + tail])
    return response
