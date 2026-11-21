"""Slow work that should not hold a web request open: reading a tag photo.

A read takes a few seconds, so it runs in a thread and the page polls for the result. With
settings.RUN_JOBS_INLINE (tests) the work runs before `run` returns.
"""

import logging
import threading

from django.conf import settings
from django.db import close_old_connections
from django.utils import timezone

from . import reader
from .models import TagScan

logger = logging.getLogger(__name__)


def run(fn, *args):
    if settings.RUN_JOBS_INLINE:
        fn(*args)
        return

    def work():
        try:
            fn(*args)
        finally:
            close_old_connections()

    threading.Thread(target=work, daemon=True).start()


def read_scan(scan_id):
    """Read one scan's photo and store the result. Never raises: a failure is saved on the scan."""
    try:
        scan = TagScan.objects.get(pk=scan_id)
    except TagScan.DoesNotExist:
        return
    try:
        with scan.photo.open("rb") as handle:
            reading = reader.read(handle.read())
        scan.apply_reading(reading)
        if scan.company.auto_confirm and not scan.doubts():
            scan.status, scan.auto_confirmed = TagScan.CONFIRMED, True
            scan.confirmed_at, scan.confirmed_by = timezone.now(), None
    except reader.ReaderError as exc:
        scan.status, scan.error = TagScan.FAILED, str(exc)
    except Exception:
        logger.exception("Reading tag scan %s failed", scan_id)
        scan.status = TagScan.FAILED
        scan.error = "Something went wrong while reading this photo. Try 'Read again'."
    scan.save()
