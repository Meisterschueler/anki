"""Kartentyp-spezifische Overlay-Layer.

Rendert die Markierungen für jeden Kartentyp als transparentes RGBA-Overlay:

- Täler: rote Umrisslinie (gebufferter Korridor)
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
from shapely import maximum_inscribed_circle

from src.layers import (
    geo_to_pixel,
    geo_coords_to_pixels,
    load_geojson,
    draw_polygon_pil,
    draw_linestring_pil,
)
from src.regions import BBox, Region, CONTENT_DIR, DATA_DIR

logger = logging.getLogger(__name__)

# ==============================================================
# Farben & Konstanten
# ==============================================================

COLOR_MARKER = (204, 0, 0, 255)       # #cc0000, wie altes Projekt
COLOR_MARKER_FILL = (204, 0, 0, 0)    # transparent (nur Outline)
COLOR_POLY = (204, 0, 0, 140)         # rotes Polygon (halbtransparent)
COLOR_RIVER_OVERLAY = (30, 100, 200, 255)  # blau für Flusslinie im Overlay
RIVER_OVERLAY_WIDTH = 8                # Flusslinie im Einzugsgebiet-Overlay
EINZUG_OUTLINE_WIDTH = 3               # Umriss Einzugsgebiet
RING_RADIUS = 18                       # äußerer Radius des Rings
RING_WIDTH = 4                         # Strichstärke Ring
VALLEY_LINE_WIDTH = 6                  # Strichstärke Tallinie
VALLEY_BUFFER_PX = 20                  # Puffer um Tallinie → Korridor-Umriss
VALLEY_CLUSTER_THRESHOLD = 0.15        # max. Lücke (°) für räumliches Clustering
VALLEY_DEDUP_RATIO = 0.8              # Überlappungs-Anteil für Duplikat-Erkennung
ARROW_LENGTH = 60                      # Doppelpfeil Gesamtlänge
ARROW_HEAD = 14                        # Pfeilspitzenlänge
ARROW_WIDTH = 4                        # Schaftbreite
SYMBOL_SIZE = 10                       # Halbgröße der Punkt-Symbole
COLOR_LAKE = (30, 100, 200, 255)       # blau für See-Symbol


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
# Punkt-Symbole (Recall-Rückseite)
# ==============================================================

def _draw_lake_symbol(
    draw: ImageDraw.Draw, cx: float, cy: float,
    size: int = SYMBOL_SIZE, color: tuple = COLOR_LAKE,
) -> None:
    """Zeichnet ein See-Symbol (gefüllter Kreis, blau) im Ring-Zentrum."""
    draw.ellipse(
        [cx - size, cy - size, cx + size, cy + size],
        fill=color,
    )


def _draw_mountain_symbol(
    draw: ImageDraw.Draw, cx: float, cy: float,
    size: int = SYMBOL_SIZE, color: tuple = COLOR_MARKER,
) -> None:
    """Zeichnet ein Berg-Symbol (gefülltes Dreieck) im Ring-Zentrum."""
    # Gleichseitiges Dreieck, Spitze oben
    top = (cx, cy - size)
    left = (cx - size, cy + size * 0.7)
    right = (cx + size, cy + size * 0.7)
    draw.polygon([top, left, right], fill=color)


def _draw_pass_symbol(
    draw: ImageDraw.Draw, cx: float, cy: float,
    size: int = SYMBOL_SIZE, color: tuple = COLOR_MARKER,
) -> None:
    """Zeichnet ein Pass-Symbol (V-Form / Sattel) im Ring-Zentrum."""
    draw.line(
        [(cx - size, cy - size * 0.6), (cx, cy + size * 0.3),
         (cx + size, cy - size * 0.6)],
        fill=color, width=max(1, size // 3),
    )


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

    Nutzt shapely.maximum_inscribed_circle() für präzise Ergebnisse.
    Bei belegten Kreisen wird das Polygon vorab ausgestanzt.

    Args:
        polygon: Shapely Polygon
        occupied: Liste von (cx, cy, r) bereits belegten Kreisen

    Returns:
        (cx, cy, radius) des größten Kreises
    """
    from shapely.geometry import Point

    work_poly = polygon
    if occupied:
        for ox, oy, orad in occupied:
            hole = Point(ox, oy).buffer(orad)
            work_poly = work_poly.difference(hole)
        # Nach Differenz kann MultiPolygon entstehen — größtes nehmen
        if work_poly.is_empty:
            return polygon.centroid.x, polygon.centroid.y, 0.0
        if isinstance(work_poly, MultiPolygon):
            work_poly = max(work_poly.geoms, key=lambda p: p.area)
        if not isinstance(work_poly, ShapelyPolygon) or work_poly.is_empty:
            return polygon.centroid.x, polygon.centroid.y, 0.0

    result = maximum_inscribed_circle(work_poly, tolerance=0.0001)
    # result ist eine LineString: Startpunkt = Zentrum, Endpunkt = nächster Rand
    center_x, center_y = result.coords[0]
    radius = result.length

    return center_x, center_y, radius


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


def _load_font(size: int) -> ImageFont.FreeTypeFont:
    """Lädt Arial Bold in der gewünschten Größe."""
    try:
        return ImageFont.truetype("arialbd.ttf", size)
    except OSError:
        try:
            return ImageFont.truetype("Arial Bold.ttf", size)
        except OSError:
            return ImageFont.load_default()


def draw_question_marks(
    draw: ImageDraw.Draw,
    marks_px: list[tuple[float, float, float]],
    color: tuple = COLOR_MARKER,
    fill_ratio: float = 0.85,
) -> None:
    """Zeichnet Fragezeichen an berechneten Positionen (Pixelkoordinaten)."""
    for cx, cy, radius in marks_px:
        target_h = 2 * radius * fill_ratio
        # Erste Schätzung, dann anhand tatsächlicher Glyphenhöhe korrigieren
        font_size = max(12, int(target_h))
        font = _load_font(font_size)
        bb = draw.textbbox((0, 0), "?", font=font)
        actual_h = bb[3] - bb[1]
        if actual_h > 0 and font_size > 12:
            font_size = max(12, int(font_size * target_h / actual_h))
            font = _load_font(font_size)

        text_bb = draw.textbbox((0, 0), "?", font=font)
        # Zentrierung anhand der tatsächlichen Glyphen-BBox, nicht nur der Höhe.
        # textbbox gibt (x0, y0, x1, y1) relativ zum Ankerpunkt zurück;
        # der Mittelpunkt der Glyphe ist ((x0+x1)/2, (y0+y1)/2).
        draw.text(
            (cx - (text_bb[0] + text_bb[2]) / 2,
             cy - (text_bb[1] + text_bb[3]) / 2),
            "?",
            fill=color,
            font=font,
            stroke_width=2,
            stroke_fill=(255, 255, 255, 255),
        )


# ==============================================================
# Tal-Geometrie: Bereinigung fragmentierter OSM-Daten
# ==============================================================

def _clean_valley_lines(
    all_lines: list,
) -> list:
    """Bereinigt fragmentierte Tal-Linien aus OSM-Daten.

    1. Räumliches Clustering: nur nahegelegene Fragmente behalten
    2. Deduplizierung: Linien entfernen, die von längeren überdeckt werden
    3. Lücken überbrücken: nahe Endpunkte mit kurzen Verbindungslinien schließen
    4. linemerge zu durchgehenden Linien
    """
    from shapely.geometry import LineString as ShapelyLine
    from shapely.ops import linemerge

    if len(all_lines) <= 1:
        return all_lines

    # --- 1) Räumliches Clustering (Connected Components) ---
    n = len(all_lines)
    adj: dict[int, set[int]] = {i: set() for i in range(n)}
    for i in range(n):
        for j in range(i + 1, n):
            if all_lines[i].distance(all_lines[j]) < VALLEY_CLUSTER_THRESHOLD:
                adj[i].add(j)
                adj[j].add(i)

    visited: set[int] = set()
    components: list[list[int]] = []
    for start in range(n):
        if start in visited:
            continue
        comp: list[int] = []
        queue = [start]
        while queue:
            node = queue.pop()
            if node in visited:
                continue
            visited.add(node)
            comp.append(node)
            queue.extend(adj[node] - visited)
        components.append(comp)

    best = max(components, key=lambda c: sum(all_lines[i].length for i in c))
    cluster = [all_lines[i] for i in best]

    if len(cluster) != len(all_lines):
        logger.debug("Cluster-Filter: %d von %d Linien entfernt",
                      len(all_lines) - len(cluster), len(all_lines))

    # --- 2) Deduplizierung (überdeckte Linien entfernen) ---
    cluster.sort(key=lambda l: l.length, reverse=True)
    keep: list = []
    for line in cluster:
        is_dup = False
        for kept in keep:
            buf = kept.buffer(0.001)  # ~110m Toleranz
            covered = line.intersection(buf).length
            if covered >= VALLEY_DEDUP_RATIO * line.length:
                is_dup = True
                break
        if not is_dup:
            keep.append(line)

    if len(keep) != len(cluster):
        logger.debug("Deduplizierung: %d Duplikate entfernt",
                      len(cluster) - len(keep))

    # --- 3) Lücken überbrücken ---
    # Versuche Segment-Endpunkte zu verbinden, indem alle Brücken
    # < CLUSTER_THRESHOLD auf einmal eingefügt werden, dann einmal linemerge.
    merged = linemerge(keep)
    if merged.geom_type == "LineString":
        segments = [merged]
    else:
        segments = list(merged.geoms)

    if len(segments) > 1:
        # Endpunkte aller Segmente sammeln
        endpoints = []  # (segment_idx, coord, is_start)
        for i, seg in enumerate(segments):
            endpoints.append((i, seg.coords[0]))
            endpoints.append((i, seg.coords[-1]))

        # Alle Paar-Distanzen berechnen, Brücken < Schwelle finden
        bridges = []
        connected = set()  # Paare (i,j) die schon verbunden sind
        # Sortiere alle möglichen Brücken nach Distanz
        candidates = []
        for a in range(len(endpoints)):
            for b in range(a + 1, len(endpoints)):
                if endpoints[a][0] == endpoints[b][0]:
                    continue  # Selbes Segment
                pa, pb = endpoints[a][1], endpoints[b][1]
                d = math.hypot(pa[0] - pb[0], pa[1] - pb[1])
                if d < VALLEY_CLUSTER_THRESHOLD:
                    candidates.append((d, pa, pb, endpoints[a][0], endpoints[b][0]))

        candidates.sort()

        # Greedy: kürzeste Brücke zuerst, Union-Find für Zusammenhang
        parent = list(range(len(segments)))

        def find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for d, pa, pb, si, sj in candidates:
            ri, rj = find(si), find(sj)
            if ri == rj:
                continue  # Schon verbunden
            bridges.append(ShapelyLine([pa, pb]))
            parent[ri] = rj

        if bridges:
            all_parts = list(segments) + bridges
            merged = linemerge(all_parts)
            if merged.geom_type == "LineString":
                segments = [merged]
            else:
                segments = list(merged.geoms)

    # Falls nach dem Bridging noch Fragmente übrig sind:
    # nur die längste Linie behalten (Nebenarme/Stubs verwerfen)
    if len(segments) > 1:
        segments.sort(key=lambda l: l.length, reverse=True)
        total = sum(l.length for l in segments)
        main = segments[0]
        if main.length > 0.5 * total:
            segments = [main]

    return segments


# ==============================================================
# Kartentyp-Renderer
# ==============================================================

def render_tal_overlay(
    region: Region, tal_name: str,
) -> Image.Image | None:
    """Tal-Overlay: gebufferte rote Umrisslinie entlang des Talverlaufs."""
    from shapely.geometry import shape as shapely_shape, LineString as ShapelyLine

    w, h = region.image_size()
    bbox = region.bbox
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Geometrie aus OSM-Extrakt laden
    geojson = _load_valley_geojson(region.key, tal_name)
    if not geojson:
        logger.warning("Keine Geometrie für Tal '%s' in Region '%s'", tal_name, region.key)
        return None

    # Alle Linien sammeln
    all_lines = []
    for feature in geojson:
        geom = shapely_shape(feature["geometry"])
        if geom.geom_type == "LineString":
            all_lines.append(geom)
        elif geom.geom_type == "MultiLineString":
            all_lines.extend(geom.geoms)

    if not all_lines:
        return None

    # Bereinigung: Clustering, Deduplizierung, Snap+Merge
    lines = _clean_valley_lines(all_lines)

    # Geo-Linien → Pixel → buffern → Umriss des Korridors zeichnen
    for line in lines:
        px_coords = geo_coords_to_pixels(list(line.coords), bbox, w, h)
        if len(px_coords) < 2:
            continue
        px_line = ShapelyLine(px_coords)
        corridor = px_line.buffer(VALLEY_BUFFER_PX, cap_style="round", join_style="round")
        if corridor.is_empty:
            continue
        polys = [corridor] if corridor.geom_type == "Polygon" else list(corridor.geoms)
        for poly in polys:
            outline = list(poly.exterior.coords)
            draw.line(outline, fill=COLOR_MARKER, width=VALLEY_LINE_WIDTH, joint="curve")

    return img


def render_punkt_overlay(
    region: Region, lat: float, lon: float,
) -> Image.Image:
    """Punkt-Overlay: roter Ring (für Gebirgsgruppen-Fragezeichen etc.)."""
    w, h = region.image_size()
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    cx, cy = geo_to_pixel(lon, lat, region.bbox, w, h)
    draw_ring(draw, cx, cy)
    return img


def render_see_back_overlay(
    region: Region, lat: float, lon: float,
) -> Image.Image:
    """See-Rückseite: Ring + Seesymbol."""
    w, h = region.image_size()
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    cx, cy = geo_to_pixel(lon, lat, region.bbox, w, h)
    draw_ring(draw, cx, cy)
    _draw_lake_symbol(draw, cx, cy)
    return img


def render_gipfel_back_overlay(
    region: Region, lat: float, lon: float,
    gebirgsgruppe_geojson: dict | None = None,
) -> Image.Image:
    """Gipfel-Rückseite: Ring + Bergsymbol + optionaler Gebirgsgruppen-Umriss."""
    w, h = region.image_size()
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Gebirgsgruppe als roten Umriss (unter dem Ring)
    if gebirgsgruppe_geojson:
        geom = gebirgsgruppe_geojson.get("geometry", gebirgsgruppe_geojson)
        _draw_polygon_outline(draw, geom, region.bbox, w, h, COLOR_MARKER, RING_WIDTH)

    cx, cy = geo_to_pixel(lon, lat, region.bbox, w, h)
    draw_ring(draw, cx, cy)
    _draw_mountain_symbol(draw, cx, cy)
    return img


def render_pass_back_overlay(
    region: Region, lat: float, lon: float, azimut: float,
) -> Image.Image:
    """Pass-Rückseite: Ring + Passsymbol + Doppelpfeil."""
    w, h = region.image_size()
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    cx, cy = geo_to_pixel(lon, lat, region.bbox, w, h)
    draw_ring(draw, cx, cy)
    _draw_pass_symbol(draw, cx, cy)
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
    """Polygon-Overlay für Großgliederung (nur Rückseite)."""
    w, h = region.image_size()
    bbox = region.bbox
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    geom = polygon_geojson.get("geometry", polygon_geojson)
    draw_polygon_pil(draw, geom, bbox, w, h, fill=COLOR_POLY, outline=COLOR_MARKER)

    return img


def render_einzugsgebiet_overlay(
    region: Region, catchment_geojson: dict,
    river_features: list[dict] | None = None,
) -> Image.Image | None:
    """Einzugsgebiet-Overlay: rote Outline + blaue Flusslinie (nur RS)."""
    w, h = region.image_size()
    bbox = region.bbox
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # 1) Einzugsgebiet-Umriss (rote durchgehende Linie, nicht gefüllt)
    geom = catchment_geojson.get("geometry", catchment_geojson)
    _draw_polygon_outline(draw, geom, bbox, w, h, COLOR_MARKER, EINZUG_OUTLINE_WIDTH)

    # 2) Flusslinie (fette blaue Linie)
    if river_features:
        for feat in river_features:
            river_geom = feat.get("geometry", feat)
            draw_linestring_pil(
                draw, river_geom, bbox, w, h,
                COLOR_RIVER_OVERLAY, RIVER_OVERLAY_WIDTH,
            )

    return img


# ==============================================================
# Hilfsfunktionen
# ==============================================================

# Zusätzliche OSM-Namen für Täler, die per Wort-Grenze-Matching nicht
# gefunden werden (Komposita, Akzentvarianten, Teilstrecken).
_VALLEY_ALIASES: dict[str, list[str]] = {
    "inntal": ["oberinntal", "unterinntal"],
    "rheintal": ["alpenrheintal"],
    "rhônetal": ["rhonetal", "vallée du rhône"],
    "murtal": [
        "oberes murtal", "oberstes murtal", "mittleres murtal",
    ],
    "mürztal": ["oberes mürztal"],
    "mauriennetal": ["vallée de la maurienne"],
    "gailtal": ["tiroler gailtal", "unteres gailtal", "oberes gailtal"],
    "engadin": ["engiadina"],
    "aostatal": ["valle d'aosta"],
    "susatal": ["val di susa"],
    "pustertal": ["hochpustertal - alta pusteria", "pustertal - val pusteria"],
    "vinschgau": ["vinschgau - val venosta"],
}

# Explizit ausgeschlossene OSM-Features (z.B. südfranzösisches Rhônetal).
# Matching: exakter Name (case-insensitive) + max_lat < Schwelle.
_VALLEY_EXCLUDES: list[tuple[str, float]] = [
    ("vallée du rhône", 46.0),  # südfranzösisches Rhônetal (max_lat 45.73)
]

# Täler, deren Geometrie aus Flussdaten statt natural=valley stammt.
# Name (lowercase) → (Flussname in OSM, BBox [west,south,east,north] für Clip)
_RIVER_VALLEYS: dict[str, tuple[str, tuple[float, float, float, float]]] = {
    "veltlintal": ("Adda", (9.3, 46.1, 10.42, 46.5)),
    "vorderrheintal": ("Vorderrhein", (8.6, 46.6, 9.45, 46.9)),
    "hinterrheintal": ("Hinterrhein", (9.0, 46.45, 9.5, 46.85)),
}


def _load_valley_geojson(region_key: str, valley_name: str) -> list[dict] | None:
    """Sucht Features mit passendem Namen im Tal-GeoJSON.

    Sucht in: data/osm/alpen_valleys.geojson
    Fallback regionsspezifisch: data/osm/<region_key>_valleys.geojson

    Matching-Regeln:
    1. Exaktes Match (case-insensitive)
    2. Wort-Grenze-Suffix: " Etschtal", " - Etschtal", "-Etschtal"
    3. Alias-Dict: Komposita wie "Oberinntal" für "Inntal"
    """
    search_lower = valley_name.lower()
    # Klammerzusatz entfernen: "Vorderrheintal (Surselva)" → "vorderrheintal"
    base_lower = search_lower.split("(")[0].strip()
    aliases = {a for a in _VALLEY_ALIASES.get(search_lower, [])}

    for candidate in [
        DATA_DIR / "osm" / "alpen_valleys.geojson",
        DATA_DIR / "osm" / f"{region_key}_valleys.geojson",
    ]:
        geojson = load_geojson(candidate)
        if not geojson:
            continue
        matches = []
        for f in geojson["features"]:
            osm_name = f.get("properties", {}).get("name", "")
            osm_lower = osm_name.lower()
            # 1) Exakt
            if osm_lower == search_lower:
                matches.append(f)
            # 2) Suffix: " eisacktal", "-eisacktal", "- eisacktal"
            elif (osm_lower.endswith(f" {search_lower}")
                    or osm_lower.endswith(f"-{search_lower}")
                    or osm_lower.endswith(f"- {search_lower}")):
                matches.append(f)
            # 3) Prefix: "eisacktal - ...", "eisacktal/..."
            elif (osm_lower.startswith(f"{search_lower} ")
                    or osm_lower.startswith(f"{search_lower}/")):
                matches.append(f)
            # 4) Alias-Lookup
            elif osm_lower in aliases:
                matches.append(f)
        # Gezielt ausgeschlossene Features filtern
        if matches:
            filtered = []
            for f in matches:
                osm_lower = f.get("properties", {}).get("name", "").lower()
                excluded = False
                for excl_name, excl_max_lat in _VALLEY_EXCLUDES:
                    if osm_lower == excl_name:
                        geom = shape(f["geometry"])
                        if geom.bounds[3] < excl_max_lat:
                            excluded = True
                            break
                if not excluded:
                    filtered.append(f)
            return filtered or None

    # Fallback: Flusslinie verwenden (z.B. Veltlintal → Adda)
    river_info = _RIVER_VALLEYS.get(base_lower)
    if river_info:
        river_name, clip_bbox = river_info
        from shapely.geometry import box as shapely_box
        clip_box = shapely_box(*clip_bbox)
        river_geojson = load_geojson(DATA_DIR / "osm" / "alpen_rivers.geojson")
        if river_geojson:
            for f in river_geojson["features"]:
                if f.get("properties", {}).get("name", "") == river_name:
                    geom = shape(f["geometry"])
                    clipped = geom.intersection(clip_box)
                    if not clipped.is_empty:
                        return [{"geometry": clipped.__geo_interface__, "properties": f["properties"]}]

    return None
