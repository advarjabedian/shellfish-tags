"""Cleaning what the model returns, and comparing two readings of the same field.

`clean_reading` turns the model's JSON into values safe to store. `same` decides whether two
values agree for the accuracy test: it forgives case, spacing and punctuation, and nothing else,
so a wrong digit in a certificate number is always a miss.
"""

import re
import unicodedata
from datetime import date, datetime

from . import checks
from .fields import BY_KEY, CERT, DATE, FIELD_KEYS, FIELDS, QUANTITY, STATE, TAG_TYPES, UNKNOWN

_DATE_FORMATS = ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%m-%d-%Y", "%m-%d-%y", "%m.%d.%Y", "%m.%d.%y")

US_STATES = {
    "alabama": "AL", "alaska": "AK", "california": "CA", "connecticut": "CT", "delaware": "DE",
    "florida": "FL", "georgia": "GA", "hawaii": "HI", "louisiana": "LA", "maine": "ME",
    "maryland": "MD", "massachusetts": "MA", "mississippi": "MS", "new hampshire": "NH",
    "new jersey": "NJ", "new york": "NY", "north carolina": "NC", "oregon": "OR",
    "rhode island": "RI", "south carolina": "SC", "texas": "TX", "virginia": "VA",
    "washington": "WA",
}
_STATE_CODES = set(US_STATES.values())


def parse_date(value):
    """A date from ISO or US month-first text, or None. Never guesses a missing year."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in _DATE_FORMATS:
        try:
            parsed = datetime.strptime(text, fmt).date()
        except ValueError:
            continue
        if 2000 <= parsed.year <= 2100:
            return parsed
    return None


def clean_state(value):
    """Two-letter code when the text is a US state; otherwise the text as given (a country, say)."""
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if not text:
        return ""
    if text.upper() in _STATE_CODES:
        return text.upper()
    return US_STATES.get(text.lower().rstrip("."), text)


def clean_text(value, max_length):
    text = re.sub(r"[ \t]+", " ", str(value or "")).strip()
    return text[:max_length]


def clean_reading(raw):
    """The model's JSON -> {'tag_type', 'fields': {key: str}, 'uncertain': [keys]}.

    Dates that cannot be parsed are kept out of the date field and reported as uncertain, with
    the unparsed text moved to `other_text` so nothing the model saw is silently dropped.
    """
    raw = raw if isinstance(raw, dict) else {}
    tag_type = raw.get("tag_type") if raw.get("tag_type") in TAG_TYPES else UNKNOWN
    uncertain = [k for k in (raw.get("uncertain_fields") or []) if k in FIELD_KEYS]
    values, leftovers = {}, []
    for f in FIELDS:
        value = raw.get(f.key)
        if f.kind == DATE:
            parsed = parse_date(value)
            values[f.key] = parsed.isoformat() if parsed else ""
            if value and not parsed:
                leftovers.append(f"{f.label}: {value}")
                if f.key not in uncertain:
                    uncertain.append(f.key)
        elif f.kind == STATE:
            values[f.key] = clean_state(value)[: f.max_length]
        else:
            values[f.key] = clean_text(value, f.max_length)
    leftovers += checks.apply(values, uncertain)
    if leftovers:
        joined = "; ".join(filter(None, [values["other_text"], *leftovers]))
        values["other_text"] = joined[: BY_KEY["other_text"].max_length]
    return {"tag_type": tag_type, "fields": values, "uncertain": uncertain}


def _plain(text):
    """Lower case with accents removed, so MÉXICO and MEXICO compare equal."""
    decomposed = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()


def _squash(text):
    return re.sub(r"[^a-z0-9]+", "", _plain(text))


def comparable(key, value):
    """The form of a value used for comparison in the accuracy test."""
    kind = BY_KEY[key].kind
    if kind == DATE:
        parsed = parse_date(value)
        return parsed.isoformat() if parsed else _squash(value)
    if kind == STATE:
        return _squash(clean_state(value))
    if kind == CERT:
        return cert_key(value)
    return _squash(value)


_CERT_LABELS = re.compile(r"\b(certificate|certification|cert|no|number|num|shipper|dealer|reshipper)\b\.?|#", re.I)


def cert_key(value):
    """A certificate number with label words removed: "WA CERT. #1342SS" and "WA 1342SS" agree."""
    return _squash(_CERT_LABELS.sub(" ", _plain(value)))


def _words(text):
    return re.findall(r"[a-z0-9]+", _plain(text))


def _contains_words(longer, shorter):
    n = len(shorter)
    return n > 0 and any(longer[i:i + n] == shorter for i in range(len(longer) - n + 1))


def same(key, a, b):
    """Whether two readings of a field agree.

    Harvest areas are often printed with extra words around them ("WILD CAUGHT N,Y SS-7",
    "Laguna de Guerrero Negro, B.C. Mexico"), so an area agrees when one reading contains the
    other as whole words ("SS-7" matches, "Area 3" does not match "Area 30"). Everything else
    must agree exactly, apart from case, spacing and punctuation.
    """
    if comparable(key, a) == comparable(key, b):
        return True
    if key == "harvest_area":
        wa, wb = _words(a), _words(b)
        if wa and wb:
            return _contains_words(wa, wb) or _contains_words(wb, wa)
    return False
