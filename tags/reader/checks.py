"""Checks run on every reading after the model answers, using how tags are known to be laid out.

They do two things, both learned from the checked answer sheets (data/eval/truth*.csv):

- Put back letters that print like digits in harvest-area codes. Every "Name - code" code on the
  answer sheets starts with a letter (Totten Inlet - I7, Eld Inlet - EI701), and every Prince
  Edward Island area ends in one (PE 3I), yet the model sometimes reads that I as a 1.
- Check the harvest date against a lot number that encodes it. On 114 of 114 checked tags with
  such a lot (6306008.WS10.213870 is 2026, day 306; W-1-168-6 is day 168 of 2026) the encoded day
  was the harvest date. Agreement clears a doubt about the date; disagreement raises one.
"""

import re
from datetime import date, timedelta

_DIGIT_AS_LETTER = {"1": "I", "0": "O"}

# "Totten Inlet - I7", "Eld Inlet - EI701", "Oakland Bay - OB203"
_DASH_CODE = re.compile(r"^(?P<name>.*?[A-Za-z].*?)\s+-\s+(?P<code>[A-Z0-9]{2,6})$")
_WATER_NAME = re.compile(r"\b(inlet|bay|passage|lagoon|canal|point|island|river|harbou?r|sound|cove)\b", re.I)
# "PE 31" for PE 3I: a Prince Edward Island area is PE, a digit, then a letter.
_PEI = re.compile(r"^(?P<head>PE\s?\d\s?)1$", re.I)


# Digits a printed capital is mistaken for.
_LOOKS_LIKE = {"I": "1", "T": "1", "L": "1", "O": "0", "D": "0", "Q": "0", "B": "8", "S": "5", "G": "6", "Z": "2"}


def _could_be(ch, letter):
    return ch == letter or _LOOKS_LIKE.get(letter) == ch


def fix_area_code(area):
    """(harvest area with letters put back where a code's letter was read as a digit, still doubtful?)"""
    area = (area or "").strip()
    pei = _PEI.match(area)
    if pei:
        return pei["head"] + "I", False
    m = _DASH_CODE.match(area)
    if not m or not _WATER_NAME.search(m["name"]):
        return area, False
    name, code = m["name"], m["code"]
    initials = "".join(w[0] for w in re.findall(r"[A-Za-z]+", name)).upper()
    if (len(initials) >= 2 and code[:2] != initials[:2] and code[2:].isdigit()
            and _could_be(code[0], initials[0]) and _could_be(code[1], initials[1])):
        code = initials[:2] + code[2:]                     # E1701 under Eld Inlet -> EI701, 08203 -> OB203
    elif re.fullmatch(r"[10]\d{1,2}", code):
        code = _DIGIT_AS_LETTER[code[0]] + code[1:]        # 17 under Totten Inlet -> I7
    # These codes start with a letter; one that still starts with a digit was misread somewhere.
    return f"{name} - {code}", code[0].isdigit()


_LOT_DATE_FORMS = (
    re.compile(r"^(?P<y>\d)(?P<doy>\d{3})\d{3}\s*\.?\s*WS", re.I),   # 6306008.WS10.213870
    re.compile(r"\bW-\d+-(?P<doy>\d{3})-(?P<y>\d)$", re.I),          # W-1-168-6, 299-LOT-W-1-299-6
)


def lot_harvest_date(lot, near):
    """The harvest date a lot number encodes, in the decade of `near` (a date), or None."""
    if not lot or not near:
        return None
    for form in _LOT_DATE_FORMS:
        m = form.search(lot.strip())
        if not m:
            continue
        doy = int(m["doy"])
        if not 1 <= doy <= 366:
            return None
        year = near.year - near.year % 10 + int(m["y"])
        year = min((year - 10, year, year + 10), key=lambda y: abs(y - near.year))
        found = date(year, 1, 1) + timedelta(days=doy - 1)
        return found if found.year == year else None
    return None


_RECEIVING_NUMBER = re.compile(r"^\s*rec(eiving)?\s*(#|no\.?|number)\s*:?", re.I)


def apply(values, uncertain):
    """Adjust cleaned values and the uncertain list in place; returns notes for other_text."""
    from .normalize import parse_date

    notes = []
    if _RECEIVING_NUMBER.match(values.get("lot_number") or ""):
        notes.append(values["lot_number"])                 # a receiving number, not a lot
        values["lot_number"] = ""
    values["harvest_area"], doubtful = fix_area_code(values.get("harvest_area"))
    if doubtful and "harvest_area" not in uncertain:
        uncertain.append("harvest_area")
    harvest = parse_date(values.get("harvest_date"))
    encoded = lot_harvest_date(values.get("lot_number"), harvest)
    if harvest and encoded:
        if encoded == harvest:
            if "harvest_date" in uncertain:
                uncertain.remove("harvest_date")
        else:
            if "harvest_date" not in uncertain:
                uncertain.append("harvest_date")
            notes.append(f"The lot number points to a harvest date of {encoded:%m/%d/%Y}.")
    return notes
