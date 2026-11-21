"""Which of a company's tags a recall may cover.

A recall names product by harvest state, harvest area, harvest dates and certificate numbers;
a tag carries the same facts. A miss here is far worse than a false alarm (a recalled sack stays
on the shelf), so anything that cannot be ruled out is shown as a possible match for a person to
look at, and only a tag that agrees on every point the recall names is called a match.

Rules, in order:

1. Identity: the tag must share a harvest area or a certificate number with the recall. A
   recall that names neither is matched on state alone.
2. State: if the recall names states and the tag has a different state, it is out. A blank state
   on the tag does not rule it out.
3. Dates: if the recall has a harvest date range and the tag's harvest date is outside it, it is
   out. A blank harvest date does not rule it out.

A tag that passes is a "match" when it carries every fact the recall names, and "possible"
when one of them is blank on the tag.
"""

import re
from dataclasses import dataclass

from tags.models import TagScan
from tags.reader.normalize import cert_key, clean_state

MATCH, POSSIBLE = "match", "possible"


def _words(text):
    return re.findall(r"[a-z0-9]+", str(text or "").lower())


def _squash(text):
    return "".join(_words(text))


def area_matches(recall_area, tag_area):
    """True when the recall's area name appears in the tag's area as whole words.

    "Area 3" matches "LA Area 3, Calcasieu" but not "Area 30"; "Hammersley Inlet" matches
    "Hammersley Inlet, WA".
    """
    want, have = _words(recall_area), _words(tag_area)
    if not want or not have:
        return False
    n = len(want)
    return any(have[i:i + n] == want for i in range(len(have) - n + 1))


def cert_matches(recall_cert, tag_cert):
    a, b = cert_key(recall_cert), cert_key(tag_cert)
    return bool(a and b and a == b)


@dataclass
class Hit:
    scan: TagScan
    strength: str
    reasons: list


def check(recall, scan):
    """A Hit, or None when the recall cannot cover this tag."""
    reasons, blanks = [], []

    areas, certs = recall.area_list, recall.cert_list
    if areas or certs:
        area_hit = next((a for a in areas if area_matches(a, scan.harvest_area)), None)
        tag_certs = [c for c in (scan.dealer_cert, scan.original_shipper_cert) if c]
        cert_hit = next((c for c in certs for t in tag_certs if cert_matches(c, t)), None)
        if area_hit:
            reasons.append(f"harvest area {scan.harvest_area}")
        if cert_hit:
            reasons.append(f"certificate {cert_hit}")
        if not (area_hit or cert_hit):
            return None

    states = {clean_state(s).upper() for s in recall.state_list}
    if states:
        tag_state = clean_state(scan.harvest_state).upper()
        if not tag_state:
            blanks.append("harvest state")
        elif tag_state not in states:
            return None
        else:
            reasons.append(f"harvested in {scan.harvest_state}")

    if recall.harvest_from or recall.harvest_to:
        if not scan.harvest_date:
            blanks.append("harvest date")
        elif (recall.harvest_from and scan.harvest_date < recall.harvest_from) or (
            recall.harvest_to and scan.harvest_date > recall.harvest_to
        ):
            return None
        else:
            reasons.append(f"harvested {scan.harvest_date:%m/%d/%Y}")

    if blanks:
        reasons.append("no " + " or ".join(blanks) + " on the tag, so it cannot be ruled out")
        return Hit(scan, POSSIBLE, reasons)
    return Hit(scan, MATCH, reasons)


def matches(recall, company):
    """Every tag of this company that the recall may cover, matches first."""
    scans = TagScan.objects.filter(company=company).exclude(status=TagScan.FAILED)
    if recall.harvest_from:
        scans = scans.exclude(harvest_date__lt=recall.harvest_from)
    if recall.harvest_to:
        scans = scans.exclude(harvest_date__gt=recall.harvest_to)
    hits = [h for h in (check(recall, s) for s in scans.prefetch_related("movements")) if h]
    hits.sort(key=lambda h: (h.strength != MATCH, -(h.scan.received_on.toordinal())))
    return hits
