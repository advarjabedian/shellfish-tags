"""Maps of a state's harvest areas: GeoJSON for the Mapbox map, and a small SVG drawn here.

The SVG thumbnail needs no map service: it projects the stored outlines onto a small canvas
(equirectangular, corrected for latitude), closed areas in red and open ones in a light colour.
"""

import json
import math
from pathlib import Path

from django.core.cache import cache

from .models import Area, FetchRun

CLOSED_FILL, OPEN_FILL, OUTLINE = "#c0392b", "#9cc9d6", "#ffffff"


def _polygons(geometry):
    if not geometry:
        return []
    if geometry.get("type") == "Polygon":
        return [geometry.get("coordinates") or []]
    if geometry.get("type") == "MultiPolygon":
        return geometry.get("coordinates") or []
    return []


def feature_collection(state):
    features = []
    for area in Area.objects.filter(state=state).exclude(geometry=None):
        features.append({
            "type": "Feature",
            "geometry": area.geometry,
            "properties": {
                "name": area.name, "kind": area.kind, "status": area.status, "detail": area.detail,
                "since": area.status_since.date().isoformat(),
            },
        })
    return {"type": "FeatureCollection", "features": features}


_OUTLINES = None


def state_outline(state):
    """The state's land outline (US Census cartographic boundary, simplified), or None."""
    global _OUTLINES
    if _OUTLINES is None:
        path = Path(__file__).resolve().parent / "data" / "state_outlines.json"
        _OUTLINES = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    return _OUTLINES.get(state)


def _svg(state, width, height):
    areas = list(Area.objects.filter(state=state).exclude(geometry=None).only("status", "geometry"))
    rings = []
    for area in areas:
        for polygon in _polygons(area.geometry):
            for ring in polygon:
                if len(ring) >= 3:
                    rings.append((area.status, ring))
    land = [ring for polygon in _polygons(state_outline(state)) for ring in polygon if len(ring) >= 3]
    if not rings and not land:
        return None
    # Frame the areas (with room around them for the coastline); the whole state when there are none.
    frame = [pt for _, ring in rings for pt in ring] or [pt for ring in land for pt in ring]
    lons, lats = [pt[0] for pt in frame], [pt[1] for pt in frame]
    min_lon, max_lon, min_lat, max_lat = min(lons), max(lons), min(lats), max(lats)
    grow_x, grow_y = max((max_lon - min_lon) * 0.15, 0.05), max((max_lat - min_lat) * 0.15, 0.05)
    min_lon, max_lon, min_lat, max_lat = min_lon - grow_x, max_lon + grow_x, min_lat - grow_y, max_lat + grow_y
    kx = math.cos(math.radians((min_lat + max_lat) / 2))
    span_x, span_y = (max_lon - min_lon) * kx, max_lat - min_lat
    scale = min(width / span_x, height / span_y)
    off_x = (width - span_x * scale) / 2
    off_y = (height - span_y * scale) / 2

    def xy(pt):
        return (round(off_x + (pt[0] - min_lon) * kx * scale, 1), round(off_y + (max_lat - pt[1]) * scale, 1))

    def path(ring):
        out, last = [], None
        for pt in ring:
            x, y = xy(pt)
            if last and abs(x - last[0]) < 0.6 and abs(y - last[1]) < 0.6:
                continue
            out.append(f"{x},{y}")
            last = (x, y)
        return "M" + "L".join(out) + "Z" if len(out) >= 3 else ""

    shapes = []
    land_d = "".join(path(ring) for ring in land)
    if land_d:
        shapes.append(f'<path d="{land_d}" fill="#dde5e9" stroke="#c3cfd5" stroke-width="0.6"/>')
    # Open areas first so closed ones are drawn on top; an area too small to see becomes a dot.
    for status in (Area.OPEN, Area.CLOSED):
        fill = CLOSED_FILL if status == Area.CLOSED else OPEN_FILL
        big, dots = [], []
        for st, ring in rings:
            if st != status:
                continue
            pts = [xy(pt) for pt in ring]
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            if max(xs) - min(xs) < 3 and max(ys) - min(ys) < 3:
                dots.append(((max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2))
            else:
                big.append(path(ring))
        if big:
            shapes.append(f'<path d="{"".join(big)}" fill="{fill}" fill-rule="evenodd" stroke="{OUTLINE}" stroke-width="0.4"/>')
        shapes.extend(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="2.6" fill="{fill}" stroke="{OUTLINE}" stroke-width="0.5"/>'
                      for x, y in dots)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" '
            f'height="{height}" role="img"><rect width="100%" height="100%" fill="#f4f8fa"/>{"".join(shapes)}</svg>')


def thumbnail(state, width=320, height=200):
    """The SVG as text, cached until the state's data is fetched again; None without outlines."""
    run = FetchRun.objects.filter(state=state, ok=True).only("id").first()
    key = f"watch-thumb:{state}:{run.id if run else 0}:{width}x{height}"
    svg = cache.get(key)
    if svg is None:
        svg = _svg(state, width, height) or ""
        cache.set(key, svg, 60 * 60 * 6)
    return svg or None
