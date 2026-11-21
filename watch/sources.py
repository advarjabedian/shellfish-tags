"""Where each state publishes shellfish harvest status, and how to read it.

Every source is a public ArcGIS service (no key). Verified live on 21 Nov 2026:

- Florida (FDACS) lists every harvest area with Status "Open" or "Closed". The best source found.
- Washington (DOH) lists 206 biotoxin closure zones; a zone is closed when it names species.
- Virginia (VDH) lists every condemnation area; we follow the 125 "Conditionally Approved" ones,
  whose status changes with rainfall and season. Its map has been edited less often than daily.
- Maine (DMR) lists emergency and biotoxin closures only while they are in force; an area that
  drops off the list has reopened. Both lists can be empty (they were in November 2026).

A source returns Readings. A "roster" source lists every area each time, so a missing area means
the fetch went wrong; a "list" source lists only closures, so a missing area means it reopened.
"""

import json
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone

USER_AGENT = "shellfish-tags-closure-watch/1.0"
PAGE = 1000


@dataclass(frozen=True)
class Reading:
    key: str
    name: str
    kind: str
    status: str          # "open" or "closed"
    detail: str = ""


@dataclass
class Result:
    readings: list = field(default_factory=list)
    source_updated_at: datetime = None


class SourceError(Exception):
    pass


def _get_json(url, params=None):
    if params:
        url = f"{url}?{urllib.parse.urlencode(params)}"
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=40) as response:
            data = json.load(response)
    except (OSError, ValueError) as exc:
        raise SourceError(f"{url}: {exc}") from exc
    if isinstance(data, dict) and data.get("error"):
        raise SourceError(f"{url}: {data['error']}")
    return data


def query(layer_url, where="1=1", fields="*"):
    """Every feature's attributes, paging past the service's record limit.

    Hosted feature services page with resultOffset; older map services (Maine's) reject those
    parameters, so they are asked once, and a response cut short there is an error, not a list.
    """
    params = {"where": where, "outFields": fields, "returnGeometry": "false", "f": "json"}
    if "/MapServer/" in layer_url:
        data = _get_json(f"{layer_url}/query", params)
        if data.get("exceededTransferLimit"):
            raise SourceError(f"{layer_url}: more features than the service returns at once")
        return [f.get("attributes", {}) for f in data.get("features", [])]
    rows, offset = [], 0
    while True:
        data = _get_json(f"{layer_url}/query", {
            **params, "resultOffset": offset, "resultRecordCount": PAGE, "orderByFields": "OBJECTID",
        })
        batch = [f.get("attributes", {}) for f in data.get("features", [])]
        rows.extend(batch)
        if not data.get("exceededTransferLimit") or not batch:
            return rows
        offset += len(batch)


def last_edit(layer_url):
    """The agency's own last-edit time for a layer, if the service reports one."""
    try:
        info = _get_json(layer_url, {"f": "json"})
    except SourceError:
        return None
    millis = (info.get("editingInfo") or {}).get("lastEditDate")
    return datetime.fromtimestamp(millis / 1000, tz=timezone.utc) if millis else None


def _text(value):
    return " ".join(str(value).split()) if value not in (None, "") else ""


# --- the four states ------------------------------------------------------------------------

FL_LAYER = "https://services1.arcgis.com/T0NPfOCJr9tmBN93/ArcGIS/rest/services/TemporaryClosures/FeatureServer/0"
WA_LAYER = "https://services8.arcgis.com/rGGrs6HCnw87OFOT/ArcGIS/rest/services/Biotoxin_Closure_Zones/FeatureServer/0"
VA_LAYER = "https://services5.arcgis.com/8CMfd3uYk8d4J22E/arcgis/rest/services/VDH_DSSWH_Shellfish_Web_Map_WFL1/FeatureServer/1"
ME_SERVICE = "https://gis.maine.gov/mapservices/rest/services/dmr/DMR_Public_Health_Current_Shellfish_Closures/MapServer"


def florida():
    rows = query(FL_LAYER, fields="Name,CLASS_NO,Status")
    readings = [
        Reading(key=_text(r.get("CLASS_NO")) or _text(r.get("Name")), name=_text(r.get("Name")),
                kind="Harvest area", status="closed" if _text(r.get("Status")).lower() == "closed" else "open")
        for r in rows if r.get("Name") or r.get("CLASS_NO")
    ]
    return Result(readings, last_edit(FL_LAYER))


def washington():
    rows = query(WA_LAYER, fields="ZONEID,C_ZNAME,SPECIEDESCRIPTION")
    readings = []
    for r in rows:
        species = _text(r.get("SPECIEDESCRIPTION"))
        closed = bool(species) and species.lower() != "none"
        readings.append(Reading(
            key=_text(r.get("ZONEID")) or _text(r.get("C_ZNAME")), name=_text(r.get("C_ZNAME")),
            kind="Biotoxin closure zone", status="closed" if closed else "open",
            detail=f"Closed for: {species}" if closed else "",
        ))
    return Result(readings, last_edit(WA_LAYER))


def virginia():
    rows = query(VA_LAYER, where="COND_TYPE='Conditionally Approved'",
                 fields="COND_NUM,SECT,GA_NAME,TRIB_NAME,CA_Status,CLOSED_PARAMETER")
    readings = []
    for r in rows:
        status_text = _text(r.get("CA_Status"))
        name = " - ".join(filter(None, [_text(r.get("GA_NAME")), _text(r.get("TRIB_NAME"))]))
        section = _text(r.get("SECT"))
        readings.append(Reading(
            key=f"{_text(r.get('COND_NUM'))}/{section}", name=f"{name} ({_text(r.get('COND_NUM'))} {section})".strip(),
            kind="Conditional area", status="closed" if "closed" in status_text.lower() else "open",
            detail="; ".join(filter(None, [status_text, _text(r.get("CLOSED_PARAMETER"))])),
        ))
    return Result(readings, last_edit(VA_LAYER))


ME_LAYERS = [
    # (layer id, kind, where clause). Only layers that list closures in force. The "Bacterial
    # Closures" layer (7) is a classification map (it includes areas marked "No restrictions" and
    # standing rules such as "closes 14 days after 1 inch of rain"), so it is not followed.
    (0, "Emergency closure", "1=1"),
    (9, "Biotoxin closure (clams)", "1=1"),
    (10, "Biotoxin closure (mussels, razor and surf clams, snails)", "1=1"),
    (11, "Biotoxin closure (all shellfish)", "1=1"),
    (12, "Biotoxin closure (American oyster)", "1=1"),
]


def maine():
    # Keyed by the area itself (growing-area section, or area name and town), never by the map's
    # row ID, which can change when the map is edited. Several polygons of one area become one.
    found, newest = {}, None
    for layer, kind, where in ME_LAYERS:
        url = f"{ME_SERVICE}/{layer}"
        for r in query(url, where=where):
            section = " ".join(filter(None, [_text(r.get("GA")), _text(r.get("GA_SECTION"))]))
            area_name = _text(r.get("AreaName")) or _text(r.get("AREA_NAME")) or _text(r.get("NAME"))
            town = _text(r.get("Town"))
            name = area_name or section or town or "Unnamed closure"
            if town and town not in name:
                name = f"{name}, {town}"
            ident = section or f"{area_name}|{town}"
            detail = (_text(r.get("CA_DETAIL")) or _text(r.get("ClosureDetails")) or _text(r.get("COMMENT_PUBLIC")))[:480]
            key = f"{layer}:{ident}"[:120]
            if key not in found:
                found[key] = Reading(key=key, name=name, kind=kind, status="closed", detail=detail)
        edited = last_edit(url)
        if edited and (newest is None or edited > newest):
            newest = edited
    return Result(list(found.values()), newest)


@dataclass(frozen=True)
class Source:
    state: str
    name: str
    agency: str
    page: str           # the agency's own page, for people
    fetch: object
    roster: bool        # True: every area listed each time; False: only closures listed


SOURCES = {
    "FL": Source("FL", "Florida", "Florida Department of Agriculture and Consumer Services",
                 "https://shellfish.fdacs.gov", florida, roster=True),
    "WA": Source("WA", "Washington", "Washington State Department of Health",
                 "https://fortress.wa.gov/doh/eh/portal/odw/si/GrowingAreaClosures.aspx", washington, roster=True),
    "VA": Source("VA", "Virginia", "Virginia Department of Health, Division of Shellfish Safety",
                 "https://www.vdh.virginia.gov/environmental-health/environmental-health-services/shellfish-safety/conditional-shellfish-harvesting-status/",
                 virginia, roster=True),
    "ME": Source("ME", "Maine", "Maine Department of Marine Resources", "https://www.maine.gov/dmr", maine, roster=False),
}
STATE_CHOICES = [(s.state, s.name) for s in SOURCES.values()]
