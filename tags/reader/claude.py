"""Reading one tag photo with Claude.

One request per photo: the image and a short instruction go in, JSON constrained to the tag
schema comes out. `read_tag` is the only entry point; the views and the accuracy test both use it.
"""

import base64
import json
import time
from dataclasses import dataclass, field

import anthropic
from django.conf import settings

from . import images
from .fields import FIELD_KEYS, FIELDS, TAG_TYPES
from .normalize import clean_reading

FALLBACK_BETA = "server-side-fallback-2026-07-01"

SYSTEM_PROMPT = """\
You read shellfish identification tags for a seafood dealer's receiving records.

In the United States every container of oysters, clams, mussels or scallops in the shell carries \
a tag: a harvester tag written by whoever harvested it, or a dealer tag printed or written by a \
certified dealer. The dealer who receives the container copies the tag into a receiving record, \
and during a recall or an illness investigation regulators trace product by those records. A \
wrong harvest date, harvest area or certification number sends a traceback to the wrong place, \
so an honest blank is worth more here than a confident guess.

You are given one photo of one tag. Transcribe what is written on it into the fields.

- Copy values as written. Do not correct spelling, expand abbreviations or fill a field from \
what is usual for that dealer or area.
- Tags are often wet, smudged, creased, handwritten or photographed at an angle. When a field \
has something written but you cannot read it with confidence, give your best reading and add \
the field's name to uncertain_fields. When a character could be one of two (1 or 7, 0 or 6, \
5 or S), that field is uncertain.
- When a field is not on the tag, or its box was left empty, return an empty string for it. \
Never carry a value from one field into another to fill a gap.
- Dates: return YYYY-MM-DD. US tags write the month first. When a date is written without a \
year but another date on the same tag gives it (a wet-storage period "08/OCT-10/OCT" on a tag \
harvested 10/08/2026), use that year. If the year cannot be found anywhere on the tag, or the \
date is ambiguous, return what is written in other_text, leave the date empty and mark it uncertain.
- tag_type is "harvester" for a harvester's tag, "dealer" for a certified dealer's tag, and \
"unknown" when the photo does not show which.
- If the photo is not a shellfish tag at all, return tag_type "unknown" with every field empty \
and say what the photo shows in other_text.

How tags are laid out, which matters for putting each value in the right field:

- Certificates. dealer_cert is the certificate of the business that issued this tag (the one \
named in its heading), wherever on the tag that number is printed, including on a line \
labelled "Original Shipper's Certificate" or "Reshipper #". original_shipper_cert is only for \
a different certificate number naming an earlier shipper or harvester; if the tag repeats the \
dealer's own number there, leave original_shipper_cert empty. A certificate that appears only \
in a ship-to address belongs to the buyer and goes in neither field.
- Harvest dates. When a tag shows two harvest dates (for example "Original Harvest Date" and \
"Final Harvest Date", or "Primary Harvest" and "Harvest Date"), the earlier is harvest_date and \
the later is final_harvest_date. When a tag prints a final harvest date, copy it even if it \
equals the original. When shellfish were wet-stored and the tag gives the end of wet storage \
("wet stored to", "To:", or the second date of a range after a wet-storage number such as \
"WSPE4213SS 08/OCT-10/OCT") but no date labelled final, that end date is final_harvest_date. Some \
tags print a harvest date as a day of the year ("Orig Harvest Day 271", "26-225"): convert it to \
a calendar date, taking the year from the other dates on the tag, and note the printed form in \
other_text.
- Harvest areas. Washington growing-area codes are letters followed by digits (TI133, OB203, \
SB071, EI701, HD315; sometimes a single letter, I7). In these codes the letters I and O are \
often printed so they look like the digits 1 and 0: "TI133" is not "11133". These codes always \
start with a letter, usually the initials of the area name written before them (Eld Inlet - \
EI701, Oakland Bay - OB203, Stony Point - SP143), so after "Eld Inlet" read "E1701" as "EI701" \
and after "Oakland Bay" read "08203" as "OB203". The wet-storage code (WS10.213870) is not the \
harvest area; it belongs in wet_storage.
- Prince Edward Island areas are "PE", a digit and a letter (PE 3I, PE 5T, PE 2K): the last \
character is a letter, so "PE 31" is "PE 3I".
- Harvest state. A line such as "Harvested In: Washington State" gives harvest_state (WA). \
Federal-waters areas ("FED 526") have no state: leave harvest_state empty for them rather than \
using the dealer's state.
- Lot numbers. Only a value labelled lot or batch. Do not use a purchase-order, receiving \
("Rec#"), lease, item or barcode number, or an unlabelled code, as the lot.
"""

# Bump when SYSTEM_PROMPT changes, so accuracy results can say which version they measured.
PROMPT_VERSION = "2026-11-22.3"

USER_PROMPT = "Read this shellfish tag."


def _schema():
    # Plain strings, empty when absent. Structured outputs allow at most 16 nullable
    # (union-typed) parameters, and the tag has more fields than that.
    properties = {"tag_type": {"type": "string", "enum": list(TAG_TYPES)}}
    for f in FIELDS:
        properties[f.key] = {"type": "string", "description": f.describe}
    properties["uncertain_fields"] = {
        "type": "array",
        "items": {"type": "string", "enum": list(FIELD_KEYS)},
        "description": "Names of fields whose value was hard to read.",
    }
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


TAG_SCHEMA = _schema()


class ReaderError(Exception):
    """The tag could not be read. `str(exc)` is safe to show to the person who uploaded it."""

    def __init__(self, message, *, retryable=False):
        super().__init__(message)
        self.retryable = retryable


@dataclass
class Reading:
    tag_type: str
    fields: dict
    uncertain: list
    raw: dict = field(default_factory=dict)
    model: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    seconds: float = 0.0


def _client():
    # Credentials come from the environment (ANTHROPIC_API_KEY in .env or on the host).
    return anthropic.Anthropic()


def _supports_server_fallback(model):
    # Claude Haiku 5.5 has no server-side fallback; a `fallbacks` entry would not help there.
    return not model.startswith("claude-haiku")


def _send(client, model, effort, jpeg):
    request = dict(
        model=model,
        max_tokens=16000,
        # The instructions (and the answer format) are the same on every request, so they are
        # cached: a cache read costs a twentieth of normal input on Opus 5.5. Keep anything that
        # varies out of SYSTEM_PROMPT, or every request misses the cache.
        system=[{"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}],
        messages=[{
            "role": "user",
            "content": [
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": "image/jpeg",
                        "data": base64.standard_b64encode(jpeg).decode("ascii"),
                    },
                },
                {"type": "text", "text": USER_PROMPT},
            ],
        }],
        output_config={
            "effort": effort,
            "format": {"type": "json_schema", "schema": TAG_SCHEMA},
        },
    )
    if _supports_server_fallback(model):
        # If a safety classifier declines the request, the API retries it on the model Anthropic
        # recommends instead of handing back a refusal.
        return client.beta.messages.create(betas=[FALLBACK_BETA], fallbacks="default", **request)
    return client.messages.create(**request)


def read_tag(photo, *, model=None, effort=None, client=None):
    """Read one tag photo (raw upload bytes). Returns a Reading or raises ReaderError."""
    model = model or settings.TAG_READER_MODEL
    effort = effort or settings.TAG_READER_EFFORT
    try:
        jpeg, _, _ = images.prepare(photo)
    except images.NotAnImage as exc:
        raise ReaderError(str(exc)) from exc

    started = time.monotonic()
    try:
        response = _send(client or _client(), model, effort, jpeg)
    except anthropic.AuthenticationError as exc:
        raise ReaderError("The tag reader is not set up: the API key was rejected.") from exc
    except anthropic.PermissionDeniedError as exc:
        raise ReaderError("The tag reader's API key is not allowed to use this model.") from exc
    except anthropic.NotFoundError as exc:
        raise ReaderError(f"The tag reader is set to a model that does not exist ({model}).") from exc
    except anthropic.RateLimitError as exc:
        raise ReaderError("The tag reader is busy. Try again in a minute.", retryable=True) from exc
    except anthropic.BadRequestError as exc:
        raise ReaderError(f"The tag reader rejected the photo: {exc.message}") from exc
    except anthropic.APIStatusError as exc:
        raise ReaderError(
            "The tag reader had a problem on its side. Try again.", retryable=exc.status_code >= 500
        ) from exc
    except anthropic.APIConnectionError as exc:
        raise ReaderError("The tag reader could not be reached. Check the connection and try again.",
                          retryable=True) from exc
    except anthropic.AnthropicError as exc:
        # Raised before any request is sent, for example when no credentials are configured.
        raise ReaderError("The tag reader is not set up: no API key was found.") from exc
    seconds = time.monotonic() - started

    if response.stop_reason == "refusal":
        raise ReaderError("The tag reader declined to read this photo.")
    if response.stop_reason == "max_tokens":
        raise ReaderError("The tag reader ran out of room before finishing. Try again.", retryable=True)
    text = next((b.text for b in response.content if b.type == "text"), "")
    try:
        raw = json.loads(text)
    except (TypeError, ValueError) as exc:
        raise ReaderError("The tag reader's answer could not be understood. Try again.",
                          retryable=True) from exc

    cleaned = clean_reading(raw)
    return Reading(
        tag_type=cleaned["tag_type"],
        fields=cleaned["fields"],
        uncertain=cleaned["uncertain"],
        raw=raw if isinstance(raw, dict) else {},
        model=response.model,
        input_tokens=response.usage.input_tokens,
        output_tokens=response.usage.output_tokens,
        cache_read_tokens=getattr(response.usage, "cache_read_input_tokens", 0) or 0,
        cache_write_tokens=getattr(response.usage, "cache_creation_input_tokens", 0) or 0,
        seconds=round(seconds, 2),
    )
