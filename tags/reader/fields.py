"""The fields read off a shellfish tag, and which of them each kind of tag must carry.

One list drives everything: the schema the model fills in, the review form, the receiving log,
the CSV export and the accuracy test. Add a field here and it appears in all of them.

Required fields follow the NSSP Model Ordinance (2023 revision), Chapter VIII (harvester tag)
and Chapter X .05 (dealer tag).
"""

import re
from dataclasses import dataclass

TEXT, DATE, STATE, CERT, QUANTITY = "text", "date", "state", "cert", "quantity"

HARVESTER, DEALER, UNKNOWN = "harvester", "dealer", "unknown"
TAG_TYPES = (HARVESTER, DEALER, UNKNOWN)


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    kind: str = TEXT
    help: str = ""
    # What the model is told about the field.
    describe: str = ""
    required_on: tuple = ()
    max_length: int = 200


FIELDS = (
    Field(
        "species", "Shellfish", describe=(
            "The type of shellfish as written, including any size grade or brand "
            '(for example "Oysters", "Hard clams, littleneck", "Blue mussels").'
        ),
        required_on=(HARVESTER, DEALER),
    ),
    Field(
        "quantity", "Quantity", QUANTITY, describe=(
            'The quantity with its unit, as written (for example "100 count", "1 bushel", "60 lb").'
        ),
        required_on=(HARVESTER, DEALER), max_length=80,
    ),
    Field(
        "harvest_date", "Harvest date", DATE, describe=(
            "The date of harvest as YYYY-MM-DD. US tags write month first (03/04/2026 is March 4). "
            "When the tag shows an original and a final harvest date, this is the original one."
        ),
        required_on=(HARVESTER, DEALER),
    ),
    Field(
        "final_harvest_date", "Final harvest date", DATE, describe=(
            "For shellfish that were wet-stored or relayed, the final harvest date (the date taken "
            "out of wet storage) as YYYY-MM-DD, when the tag shows one separately."
        ),
    ),
    Field(
        "harvest_time", "Harvest time", describe=(
            "The time of harvest or of icing/refrigeration if one is written, as written."
        ),
        max_length=80,
    ),
    Field(
        "harvest_state", "Harvest state", STATE, describe=(
            "The US state (two-letter code) or country where the shellfish was harvested."
        ),
        required_on=(HARVESTER, DEALER), max_length=40,
    ),
    Field(
        "harvest_area", "Harvest area", describe=(
            "The harvest location as written: growing area name or number, bay, lease or site ID."
        ),
        required_on=(HARVESTER, DEALER),
    ),
    Field(
        "harvester_id", "Harvester number", describe=(
            "The harvester's licence, permit or identification number."
        ),
        required_on=(HARVESTER,), max_length=80,
    ),
    Field("harvester_name", "Harvester name", describe="The harvester's or farm's name, if written."),
    Field(
        "dealer_name", "Dealer name", describe="The certified dealer's business name.",
        required_on=(DEALER,),
    ),
    Field(
        "dealer_address", "Dealer address", describe="The dealer's address as written.",
        required_on=(DEALER,), max_length=300,
    ),
    Field(
        "dealer_cert", "Dealer certificate number", CERT, describe=(
            'The dealer\'s certification number exactly as written, including state and type '
            'letters (for example "WA-1234-SS", "MA 5678 SP").'
        ),
        required_on=(DEALER,), max_length=80,
    ),
    Field(
        "original_shipper_cert", "Original shipper's certificate number", CERT, describe=(
            "The original shipper's certification number, when the tag gives one that differs "
            "from the dealer's."
        ),
        max_length=80,
    ),
    Field("ship_date", "Ship date", DATE, describe="The date shipped or reshipped as YYYY-MM-DD, if written."),
    Field(
        "wet_storage", "Wet storage", describe=(
            "Anything written about wet storage (location, dates, lot), as written."
        ),
    ),
    Field("lot_number", "Lot number", describe="A lot, batch or tag serial number, if written.", max_length=80),
    Field(
        "other_text", "Other writing", describe=(
            "Any other handwritten or stamped information that is not one of the fields above "
            "(not the printed boilerplate such as the 90-day retention statement)."
        ),
        max_length=1000,
    ),
)

FIELD_KEYS = tuple(f.key for f in FIELDS)
BY_KEY = {f.key: f for f in FIELDS}
DATE_KEYS = tuple(f.key for f in FIELDS if f.kind == DATE)

# The fields a recall or a traceback is matched on: what was harvested, when, where, by whom and
# through which certified shipper. Doubt about one of these sends a tag to a person; doubt about
# the rest (lot, address, quantity, other writing) is shown but does not hold the tag up.
TRACE_KEYS = (
    "species", "harvest_date", "final_harvest_date", "harvest_state", "harvest_area",
    "harvester_id", "dealer_cert", "original_shipper_cert",
)
# A shellfish name that was hard to read (usually a product name cut off at the label's edge)
# does not hold a tag up: the person receiving the box can see what is in it.
UNSURE_HOLDS_KEYS = tuple(k for k in TRACE_KEYS if k != "species")

# Federal-waters areas ("FED 526", a statistical area offshore) have no harvest state.
FEDERAL_AREA = re.compile(r"^\s*(FED|federal waters)\b", re.I)


def required_keys(tag_type):
    """Keys the rule requires on this kind of tag. An unknown tag is held to the common core."""
    if tag_type == UNKNOWN or tag_type not in TAG_TYPES:
        return tuple(f.key for f in FIELDS if HARVESTER in f.required_on and DEALER in f.required_on)
    return tuple(f.key for f in FIELDS if tag_type in f.required_on)


def missing_keys(tag_type, values):
    """Required fields that are blank. `values` maps key -> value (strings or dates)."""
    return [k for k in required_keys(tag_type) if not str(values.get(k) or "").strip()]
