"""Fetch a state's data and record what changed.

Safety rules, because a wrong "reopened" is worse than a missed update:

- A fetch that fails changes nothing; the run is recorded as failed.
- The first successful fetch of a state is a baseline: areas are recorded, no changes are raised.
- For a roster source, a fetch that returns fewer than half the areas seen before is treated as a
  broken fetch, not as mass reopening, and changes nothing.
- For a list source, an area that drops off the list is recorded as reopened.
"""

import logging

from django.db import transaction
from django.utils import timezone

from .models import Area, FetchRun, StatusChange
from .sources import SOURCES, SourceError

logger = logging.getLogger(__name__)


def update_state(state, fetch=None):
    """Fetch one state and apply the result. Returns the FetchRun."""
    source = SOURCES[state]
    run = FetchRun.objects.create(state=state, started_at=timezone.now())
    try:
        result = (fetch or source.fetch)()
    except SourceError as exc:
        run.error = str(exc)[:2000]
        run.finished_at = timezone.now()
        run.save()
        logger.warning("Fetching %s failed: %s", state, exc)
        return run

    readings = {r.key: r for r in result.readings if r.key}
    existing = {a.key: a for a in Area.objects.filter(state=state)}
    # The baseline is the first successful fetch, not "no areas stored yet": a list source such
    # as Maine stores nothing while no closure is in force, and its first closure must alert.
    baseline = not FetchRun.objects.filter(state=state, ok=True).exclude(pk=run.pk).exists()
    if source.roster and existing and len(readings) < len(existing) / 2:
        run.error = (f"Only {len(readings)} areas returned where {len(existing)} were known; "
                     "treated as a broken fetch, nothing changed.")
        run.finished_at = timezone.now()
        run.save()
        return run

    now = timezone.now()
    changes = 0
    with transaction.atomic():
        for key, reading in readings.items():
            area = existing.get(key)
            if area is None:
                Area.objects.create(state=state, key=key, name=reading.name[:300], kind=reading.kind[:80],
                                    status=reading.status, detail=reading.detail[:500],
                                    status_since=now, last_seen=now, geometry=reading.geometry)
                if not baseline and reading.status == Area.CLOSED:
                    # A new closure on a list source, or a new area already closed.
                    area = Area.objects.get(state=state, key=key)
                    StatusChange.objects.create(area=area, old_status=Area.OPEN, new_status=Area.CLOSED,
                                                new_detail=reading.detail[:500], detected_at=now)
                    changes += 1
                continue
            changed = area.status != reading.status or (
                reading.status == Area.CLOSED and area.detail != reading.detail[:500]
            )
            if changed:
                StatusChange.objects.create(area=area, old_status=area.status, new_status=reading.status,
                                            old_detail=area.detail, new_detail=reading.detail[:500], detected_at=now)
                area.status_since = now if area.status != reading.status else area.status_since
                changes += 1
            area.name, area.kind = reading.name[:300], reading.kind[:80]
            area.status, area.detail, area.last_seen = reading.status, reading.detail[:500], now
            if reading.geometry:
                area.geometry = reading.geometry
            area.save()

        if not source.roster:
            # Areas that dropped off a list of closures have reopened.
            for key, area in existing.items():
                if key not in readings and area.status == Area.CLOSED:
                    StatusChange.objects.create(area=area, old_status=Area.CLOSED, new_status=Area.OPEN,
                                                old_detail=area.detail, new_detail="No longer listed as closed",
                                                detected_at=now)
                    area.status, area.detail, area.status_since = Area.OPEN, "No longer listed as closed", now
                    area.save()
                    changes += 1

    run.ok = True
    run.areas = Area.objects.filter(state=state).count()
    run.closed = Area.objects.filter(state=state, status=Area.CLOSED).count()
    run.changes = changes
    run.source_updated_at = result.source_updated_at
    run.finished_at = timezone.now()
    run.save()
    return run
