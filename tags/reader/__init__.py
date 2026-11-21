"""The tag reader: a photo of a shellfish tag in, its fields out.

`read(photo_bytes)` picks the backend from settings.TAG_READER_BACKEND:

- "claude" (default) sends the photo to the Claude API.
- "fake" returns a fixed reading without any network call, for tests and for trying the screens
  before an API key is in place. Its output is obviously made up so it cannot be mistaken for a
  real reading.
"""

from django.conf import settings

from .claude import Reading, ReaderError, read_tag
from .fields import DEALER
from .images import NotAnImage, prepare
from .normalize import clean_reading

__all__ = ["Reading", "ReaderError", "read", "read_tag"]

FAKE_READING = {
    "tag_type": DEALER,
    "species": "SAMPLE Oysters (not a real reading)",
    "quantity": "100 count",
    "harvest_date": "2026-11-18",
    "final_harvest_date": None,
    "harvest_time": None,
    "harvest_state": "WA",
    "harvest_area": "Sample Bay, Area 1",
    "harvester_id": None,
    "harvester_name": None,
    "dealer_name": "Sample Shellfish Co.",
    "dealer_address": "1 Dock St, Sampletown, WA",
    "dealer_cert": "WA-0000-SS",
    "original_shipper_cert": None,
    "ship_date": "2026-11-19",
    "wet_storage": None,
    "lot_number": None,
    "other_text": None,
    "uncertain_fields": ["harvest_area"],
}


def _fake(photo):
    try:
        prepare(photo)
    except NotAnImage as exc:
        raise ReaderError(str(exc)) from exc
    cleaned = clean_reading(FAKE_READING)
    return Reading(
        tag_type=cleaned["tag_type"], fields=cleaned["fields"], uncertain=cleaned["uncertain"],
        raw=dict(FAKE_READING), model="fake",
    )


def read(photo, **kwargs):
    if settings.TAG_READER_BACKEND == "fake":
        return _fake(photo)
    return read_tag(photo, **kwargs)
