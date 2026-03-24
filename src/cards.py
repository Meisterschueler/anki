"""Kartentyp-spezifische Overlay-Layer.

Rendert die Markierungen für jeden Kartentyp als transparentes RGBA-Overlay:

- Täler: rote, dicke, gestrichelte Linie
- Seen/Gipfel: roter Ring
- Pässe: roter Ring (Vorderseite) + Doppelpfeil (Rückseite)
- Gebirgsgruppen: Fragezeichen (VS) / Polygon (RS)
- Einzugsgebiete, Großgliederung: rotes Polygon (nur RS)
"""

import json
import logging
import math
from pathlib import Path

import numpy as np
import yaml
from PIL import Image, ImageDraw, ImageFont
from shapely.geometry import Polygon as ShapelyPolygon, MultiPolygon, shape

from src.layers import (
    geo_to_pixel,
    geo_coords_to_pixels,
    load_geojson,
    _draw_polygon_geom,
    _draw_linestring_geom,
)
from src.regions import BBox, Region, CONTENT_DIR, DATA_DIR

logger = logging.getLogger(__name__)

# ==============================================================
# Farben & Konstanten
# ==============================================================

COLOR_MARKER = (204, 0, 0, 255)       # #cc0000, wie altes Projekt
COLOR_MARKER_FILL = (204, 0, 0, 0)    # transparent (nur Outline)
COLOR_POLY = (204, 0, 0, 140)         # rotes Polygon (halbtransparent)
RING_RADIUS = 18                       # äußerer Radius des Rings
RING_WIDTH = 4                         # Strichstärke Ring
VALLEY_LINE_WIDTH = 6                  # dicke gestrichelte Linie
VALLEY_DASH_LEN = 20                   # Striche
VALLEY_GAP_LEN = 12                    # Lücken
ARROW_LENGTH = 60                      # Doppelpfeil Gesamtlänge
ARROW_HEAD = 14                        # Pfeilspitzenlänge
ARROW_WIDTH = 4                        # Schaftbreite


# ==============================================================
# Ring-Markierung (Seen, Gipfel, Pässe)
# ==============================================================

def draw_ring(
    draw: ImageDraw.Draw,
    cx: float, cy: float,
    radius: int = RING_RADIUS,
    width: int = RING_WIDTH,
    color: tuple = COLOR_MARKER,
) -> None:
    """Zeichnet einen Ring (Kreis ohne Füllung) um (cx, cy)."""
    draw.ellipse(
        [cx - radius, cy - radius, cx + radius, cy + radius],
        outline=color,
        width=width,
    )


# ==============================================================
# Gestrichelte Linie (Täler)
# ==============================================================

def draw_dashed_line(
    draw: ImageDraw.Draw,
    points: list[tuple[float, float]],
    color: tuple = COLOR_MARKER,
    width: int = VALLEY_LINE_WIDTH,
    dash: int = VALLEY_DASH_LEN,
    gap: int = VALLEY_GAP_LEN,
) -> None:
    """Zeichnet eine gestrichelte Linie entlang einer Punktliste."""
    if len(points) < 2:
        return

    # Segmentlängen und kumulative Distanz berechnen
    segments = []
    for i in range(len(points) - 1):
        dx = points[i + 1][0] - points[i][0]
        dy = points[i + 1][1] - points[i][1]
        length = math.hypot(dx, dy)
        segments.append((points[i], points[i + 1], length))

    # Linie abschreiten und Striche zeichnen
    pattern_len = dash + gap
    dist = 0.0
    drawing = True  # True = Strich, False = Lücke

    for p0, p1, seg_len in segments:
        if seg_len < 1e-6:
            continue
        dx = (p1[0] - p0[0]) / seg_len
        dy = (p1[1] - p0[1]) / seg_len

        seg_start = 0.0
        while seg_start < seg_len:
            # Verbleibende Muster-Distanz
            if drawing:
                remaining = dash - (dist % pattern_len)
            else:
                remaining = gap - ((dist % pattern_len) - dash)

            chunk = min(remaining, seg_len - seg_start)
            if drawing and chunk > 1:
                x0 = p0[0] + dx * seg_start
                y0 = p0[1] + dy * seg_start
                x1 = p0[0] + dx * (seg_start + chunk)
                y1 = p0[1] + dy * (seg_start + chunk)
                draw.line([(x0, y0), (x1, y1)], fill=color, width=width)

            dist += chunk
            seg_start += chunk

            # Musterwechsel
            if dist % pattern_len < 1e-6 or abs(dist % pattern_len - dash) < 1e-6:
                drawing = not drawing


# ==============================================================
# Doppelpfeil (Pässe, nur Rückseite)
# ==============================================================

def draw_double_arrow(
    draw: ImageDraw.Draw,
    cx: float, cy: float,
    azimuth_deg: float,
    length: int = ARROW_LENGTH,
    head: int = ARROW_HEAD,
    width: int = ARROW_WIDTH,
    color: tuple = COLOR_MARKER,
) -> None:
    """Doppelpfeil entlang einer Achse (Azimut in Grad, 0=N, 90=O)."""
    # Azimut → mathematischer Winkel (0=Ost, gegen UZS)
    angle = math.radians(90 - azimuth_deg)
    half = length / 2
    dx = math.cos(angle) * half
    dy = -math.sin(angle) * half  # Y-Achse invertiert (Pixel)

    # Schaft
    p1 = (cx - dx, cy + dy)
    p2 = (cx + dx, cy - dy)
    draw.line([p1, p2], fill=color, width=width)

    # Pfeilspitzen
    for tip, base_dir in [(p2, -1), (p1, 1)]:
        # base = Punkt am Schaftende, Spitze zeigt nach außen
        bx = math.cos(angle) * head * base_dir
        by = -math.sin(angle) * head * base_dir

        # Seitenwinkel ±25°
        for sign in (-1, 1):
            perp = math.radians(90 - azimuth_deg + sign * 150)
            sx = tip[0] + math.cos(perp) * head * 0.5
            sy = tip[1] - math.sin(perp) * head * 0.5
            draw.line([tip, (sx, sy)], fill=color, width=max(2, width - 1))


# ==============================================================
# Fragezeichen in Polygon (Gebirgsgruppen, Vorderseite)
# ==============================================================

def _largest_inscribed_circle(polygon: ShapelyPolygon, occupied: list[tuple] | None = None) -> tuple[float, float, float]:
    """Findet den größten einbeschriebenen Kreis in einem Polygon.

    Args:
        polygon: Shapely Polygon
        occupied: Liste von (cx, cy, r) bereits belegten Kreisen

    Returns:
        (cx, cy, radius) des größten Kreises
    """
    bounds = polygon.bounds  # (minx, miny, maxx, maxy)
    resolution = max(bounds[2] - bounds[0], bounds[3] - bounds[1]) / 50

    best_x, best_y, best_d = bounds[0], bounds[1], 0.0

    x = bounds[0]
    while x <= bounds[2]:
        y = bounds[1]
        while y <= bounds[3]:
            from shapely.geometry import Point
            pt = Point(x, y)
            if polygon.contains(pt):
                d = polygon.exterior.distance(pt)
                # Innere Ringe berücksichtigen
                for interior in polygon.interiors:
                    d = min(d, interior.distance(pt))

                # Bereits belegte Kreise berücksichtigen
                if occupied:
                    for ox, oy, orad in occupied:
                        dist_to_occ = math.hypot(x - ox, y - oy) - orad
                        d = min(d, dist_to_occ)

                if d > best_d:
                    best_d = d
                    best_x = x
                    best_y = y
            y += resolution
        x += resolution

    return best_x, best_y, best_d


def compute_question_marks(
    polygon: ShapelyPolygon,
    min_ratio: float = 1 / 3,
) -> list[tuple[float, float, float]]:
    """Berechnet Positionen und Größen von Fragezeichen im Polygon.

    Algorithmus gemäß README:
    1. Größten einbeschriebenen Kreis finden
    2. Fragezeichen platzieren
    3. Nächstgrößten Kreis finden (ohne belegte Fläche)
    4. Abbrechen wenn < 1/3 des ersten

    Returns:
        Liste von (cx, cy, radius) in Polygon-Koordinaten
    """
    if polygon.is_empty:
        return []

    first_cx, first_cy, first_r = _largest_inscribed_circle(polygon)
    if first_r <= 0:
        return []

    marks = [(first_cx, first_cy, first_r)]
    occupied = [(first_cx, first_cy, first_r)]

    for _ in range(20):  # Sicherheitslimit
        cx, cy, r = _largest_inscribed_circle(polygon, occupied)
        if r < first_r * min_ratio:
            break
        marks.append((cx, cy, r))
        occupied.append((cx, cy, r))

    return marks


def draw_question_marks(
    draw: ImageDraw.Draw,
    marks_px: list[tuple[float, float, float]],
    color: tuple = COLOR_MARKER,
) -> None:
    """Zeichnet Fragezeichen an berechneten Positionen (Pixelkoordinaten)."""
    for cx, cy, radius in marks_px:
        font_size = max(12, int(radius * 1.6))
        try:
            font = ImageFont.truetype("arialbd.ttf", font_size)
        except OSError:
            try:
                font = ImageFont.truetype("Arial Bold.ttf", font_size)
            except OSError:
                font = ImageFont.load_default()

        text_bb = draw.textbbox((0, 0), "?", font=font)
        tw = text_bb[2] - text_bb[0]
        th = text_bb[3] - text_bb[1]
        draw.text(
            (cx - tw / 2, cy - th / 2),
            "?",
            fill=color,
            font=font,
            stroke_width=max(1, font_size // 14),
            stroke_fill=(255, 255, 255, 200),
        )


# ==============================================================
# Kartentyp-Renderer
# ==============================================================

def render_tal_overlay(
    region: Region, tal_name: str,
) -> Image.Image | None:
    """Tal-Overlay: rote gestrichelte Linie (Vorder- und Rückseite identisch)."""
    w, h = region.image_size()
    bbox = region.bbox
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Geometrie aus OSM-Extrakt laden
    geojson = _load_valley_geojson(region.key, tal_name)
    if not geojson:
        logger.warning("Keine Geometrie für Tal '%s' in Region '%s'", tal_name, region.key)
        return None

    for feature in geojson:
        geom = feature["geometry"]
        if geom["type"] == "LineString":
            px = geo_coords_to_pixels(geom["coordinates"], bbox, w, h)
            draw_dashed_line(draw, px)
        elif geom["type"] == "MultiLineString":
            for line in geom["coordinates"]:
                px = geo_coords_to_pixels(line, bbox, w, h)
                draw_dashed_line(draw, px)

    return img


def render_punkt_overlay(
    region: Region, lat: float, lon: float,
) -> Image.Image:
    """Punkt-Overlay: roter Ring (für Seen, Gipfel, Pässe Vorderseite)."""
    w, h = region.image_size()
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    cx, cy = geo_to_pixel(lon, lat, region.bbox, w, h)
    draw_ring(draw, cx, cy)
    return img


def render_pass_back_overlay(
    region: Region, lat: float, lon: float, azimut: float,
) -> Image.Image:
    """Pass-Rückseite: Ring + Doppelpfeil."""
    w, h = region.image_size()
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    cx, cy = geo_to_pixel(lon, lat, region.bbox, w, h)
    draw_ring(draw, cx, cy)
    draw_double_arrow(draw, cx, cy, azimut)
    return img


def render_gebirgsgruppe_front(
    region: Region, polygon_geojson: dict,
) -> Image.Image | None:
    """Gebirgsgruppen-Vorderseite: Fragezeichen statt Polygon.

    Args:
        polygon_geojson: GeoJSON Feature (Polygon/MultiPolygon) der Gruppe
    """
    w, h = region.image_size()
    bbox = region.bbox
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    geom = polygon_geojson.get("geometry", polygon_geojson)
    shapely_geom = shape(geom)

    if isinstance(shapely_geom, MultiPolygon):
        polygons = list(shapely_geom.geoms)
    elif isinstance(shapely_geom, ShapelyPolygon):
        polygons = [shapely_geom]
    else:
        return None

    for poly in polygons:
        marks = compute_question_marks(poly)
        # Geo → Pixel
        marks_px = []
        for cx, cy, r in marks:
            px_x, px_y = geo_to_pixel(cx, cy, bbox, w, h)
            # Radius in Grad → Pixel (ungefähr, nehme X-Richtung)
            r_px = r / bbox.width_deg * w
            marks_px.append((px_x, px_y, r_px))

        draw_question_marks(draw, marks_px)

    return img


def render_gebirgsgruppe_back(
    region: Region, polygon_geojson: dict,
) -> Image.Image | None:
    """Gebirgsgruppen-Rückseite: roter Umriss (ohne Füllung)."""
    w, h = region.image_size()
    bbox = region.bbox
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    geom = polygon_geojson.get("geometry", polygon_geojson)
    _draw_polygon_outline(draw, geom, bbox, w, h, COLOR_MARKER, RING_WIDTH)

    return img


def _draw_polygon_outline(
    draw: ImageDraw.Draw, geom: dict, bbox: BBox, w: int, h: int,
    color: tuple, width: int,
) -> None:
    """Zeichnet nur den Umriss eines Polygons/MultiPolygons als dicke Linie."""
    if geom["type"] == "Polygon":
        for ring in geom["coordinates"]:
            px = geo_coords_to_pixels(ring, bbox, w, h)
            if len(px) >= 3:
                draw.line(px + [px[0]], fill=color, width=width, joint="curve")
    elif geom["type"] == "MultiPolygon":
        for polygon in geom["coordinates"]:
            for ring in polygon:
                px = geo_coords_to_pixels(ring, bbox, w, h)
                if len(px) >= 3:
                    draw.line(px + [px[0]], fill=color, width=width, joint="curve")


def render_polygon_overlay(
    region: Region, polygon_geojson: dict,
) -> Image.Image | None:
    """Polygon-Overlay für Einzugsgebiete / Großgliederung (nur Rückseite)."""
    w, h = region.image_size()
    bbox = region.bbox
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    geom = polygon_geojson.get("geometry", polygon_geojson)
    _draw_polygon_geom(draw, geom, bbox, w, h, fill=COLOR_POLY, outline=COLOR_MARKER)

    return img


# ==============================================================
# Hilfsfunktionen
# ==============================================================

def _load_valley_geojson(region_key: str, valley_name: str) -> list[dict] | None:
    """Sucht Features mit passendem Namen im Tal-GeoJSON.

    Sucht in: data/osm/alpen_valleys.geojson
    Fallback regionsspezifisch: data/osm/<region_key>_valleys.geojson
    """
    for candidate in [
        DATA_DIR / "osm" / "alpen_valleys.geojson",
        DATA_DIR / "osm" / f"{region_key}_valleys.geojson",
    ]:
        geojson = load_geojson(candidate)
        if not geojson:
            continue
        matches = [
            f for f in geojson["features"]
            if valley_name.lower() in f.get("properties", {}).get("name", "").lower()
        ]
        if matches:
            return matches

    return None
