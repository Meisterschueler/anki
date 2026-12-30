"""Kartentyp-spezifische Overlay-Layer.

Rendert die Markierungen für jeden Kartentyp als transparentes RGBA-Overlay:

- Täler: rote Umrisslinie (gebufferter Korridor)
- Seen/Gipfel: roter Ring
- Pässe: roter Ring (Vorderseite) + ][‑Symbol (Rückseite)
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
    abbreviate,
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
COLOR_NEIGHBOR = (0, 40, 160, 255)    # dunkelblau für Nachbar-Gebirgsgruppen
COLOR_RIVER_OVERLAY = (30, 100, 200, 255)  # blau für Flusslinie im Overlay
RIVER_OVERLAY_WIDTH = 8                # Flusslinie im Einzugsgebiet-Overlay
EINZUG_OUTLINE_WIDTH = 6               # Umriss Einzugsgebiet
RING_RADIUS = 72                       # äußerer Radius des Rings
RING_WIDTH = 6                         # Strichstärke Ring
VALLEY_LINE_WIDTH = 6                  # Strichstärke Tallinie
VALLEY_BUFFER_PX = 20                  # Puffer um Tallinie → Korridor-Umriss
VALLEY_CLUSTER_THRESHOLD = 0.15        # max. Lücke (°) für räumliches Clustering
VALLEY_DEDUP_RATIO = 0.8              # Überlappungs-Anteil für Duplikat-Erkennung
PASS_SYMBOL_SIZE = 56                  # Gesamthöhe des ][‑Pass-Symbols
PASS_STROKE_WIDTH = 5                  # Strichstärke Pass-Symbol
PASS_OUTLINE_WIDTH = 4                 # weiße Outline um Pass-Symbol
PASS_OUTLINE_EXTRA = 5                 # Outline-Aufschlag (Breite)
PASS_SERIF_LEN = 10                    # Länge der Serifen
PASS_GAP = 6                           # Abstand ][
SYMBOL_SIZE = 10                       # Halbgröße der Punkt-Symbole
COLOR_LAKE = (30, 100, 200, 255)       # blau für See-Symbol
COLOR_VORFLUTER = (230, 140, 0, 200)   # orange für Vorfluter-Korridor
VALLEY_LINE_WIDTH_MAIN = 8             # Strichstärke Haupttal (breiter)
COLOR_NEIGHBOR_PEAK = (0, 80, 180, 255)  # blau für Nachbar-Gipfel
NEIGHBOR_ARROW_WIDTH = 4               # Strichstärke Nachbar-Pfeil
NEIGHBOR_FONT_SIZE = 28                # Schriftgröße Entfernungslabel
NEIGHBOR_RING_RADIUS = 36              # Ring-Radius Nachbar-Gipfel
NEIGHBOR_RING_WIDTH = 4                # Ring-Strichstärke Nachbar

# ==============================================================
# Talsysteme-Parser (Entwässerungsbaum)
# ==============================================================

_DRAINAGE_CACHE: dict[str, list[str]] | None = None


def _load_drainage_tree() -> dict[str, list[str]]:
    """Parst talsysteme_baum.yaml und gibt ein Dict {tal: [vorfluter1, vorfluter2, ...]} zurück.

    Die Liste enthält die Kette flussabwärts bis zur Wurzel (Alpenrand).
    Täler an der Wurzel haben eine leere Liste.
    """
    global _DRAINAGE_CACHE
    if _DRAINAGE_CACHE is not None:
        return _DRAINAGE_CACHE

    path = CONTENT_DIR / "talsysteme_baum.yaml"
    with open(path, encoding="utf-8") as f:
        tree = yaml.safe_load(f)

    result: dict[str, list[str]] = {}

    def _walk(nodes: list, ancestors: list[str]) -> None:
        for node in nodes:
            if isinstance(node, str):
                # Blattknoten
                result[node] = list(ancestors)
            elif isinstance(node, dict):
                for parent, children in node.items():
                    result[parent] = list(ancestors)
                    if children:
                        _walk(children, ancestors + [parent])

    _walk(tree, [])
    _DRAINAGE_CACHE = result
    return result


def get_drainage_chain(tal_name: str) -> list[str]:
    """Gibt die Vorfluter-Kette eines Tals zurück (ohne das Tal selbst).

    Reihenfolge: direkter Vorfluter → ... → Wurzeltal am Alpenrand.
    Beispiel: Stubaital → ['Wipptal', 'Unterinntal', 'Inntal']
    """
    tree = _load_drainage_tree()
    return list(reversed(tree.get(tal_name, [])))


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


# ==============================================================
# Pass-Symbol ][ (Rückseite)
# ==============================================================

def draw_pass_symbol(
    img: Image.Image,
    cx: float, cy: float,
    azimuth_deg: float,
    color: tuple = COLOR_MARKER,
    outline_color: tuple = (255, 255, 255, 255),
    size: int = PASS_SYMBOL_SIZE,
    stroke: int = PASS_STROKE_WIDTH,
    outline: int = PASS_OUTLINE_WIDTH,
    outline_extra: int = PASS_OUTLINE_EXTRA,
    serif_len: int = PASS_SERIF_LEN,
    gap: int = PASS_GAP,
) -> None:
    """Rendert ein ][‑Pass-Symbol (eckige Klammern), rotiert nach Azimut.

    Das Symbol wird auf ein temporäres Bild gezeichnet, rotiert und
    auf das Ziel-Image gepastedt.
    """
    pad = 20
    tmp_size = size + pad * 2
    tmp = Image.new("RGBA", (tmp_size, tmp_size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(tmp)

    mid = tmp_size // 2
    half = size // 2

    # Erst weiße Outline (dicker), dann rotes Symbol drüber
    for fc, lw in [(outline_color, stroke + outline_extra), (color, stroke)]:
        # Linke Klammer ]
        draw.line([(mid - gap, mid - half), (mid - gap, mid + half)], fill=fc, width=lw)
        draw.line([(mid - gap - serif_len, mid - half), (mid - gap, mid - half)], fill=fc, width=lw)
        draw.line([(mid - gap - serif_len, mid + half), (mid - gap, mid + half)], fill=fc, width=lw)
        # Rechte Klammer [
        draw.line([(mid + gap, mid - half), (mid + gap, mid + half)], fill=fc, width=lw)
        draw.line([(mid + gap + serif_len, mid - half), (mid + gap, mid - half)], fill=fc, width=lw)
        draw.line([(mid + gap + serif_len, mid + half), (mid + gap, mid + half)], fill=fc, width=lw)

    # Rotation: Symbol ist vertikal → bei Azimut 0 (N-S) keine Drehung
    rotation = -azimuth_deg
    rotated = tmp.rotate(rotation, resample=Image.BICUBIC, expand=False)

    paste_x = int(cx - tmp_size // 2)
    paste_y = int(cy - tmp_size // 2)
    img.paste(rotated, (paste_x, paste_y), rotated)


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

def _draw_valley_corridor(
    draw: ImageDraw.Draw, lines: list, bbox: BBox, w: int, h: int,
    color: tuple, line_width: int,
) -> None:
    """Zeichnet gebufferte Tal-Korridore."""
    from shapely.geometry import LineString as ShapelyLine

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
            draw.line(outline, fill=color, width=line_width, joint="curve")


def _load_and_clean_valley(region_key: str, tal_name: str) -> list | None:
    """Lädt und bereinigt Tal-Geometrien. Gibt Liste von Shapely-Lines zurück."""
    from shapely.geometry import shape as shapely_shape

    geojson = _load_valley_geojson(region_key, tal_name)
    if not geojson:
        return None

    all_lines = []
    for feature in geojson:
        geom = shapely_shape(feature["geometry"])
        if geom.geom_type == "LineString":
            all_lines.append(geom)
        elif geom.geom_type == "MultiLineString":
            all_lines.extend(geom.geoms)

    if not all_lines:
        return None

    return _clean_valley_lines(all_lines)


def render_tal_overlay(
    region: Region, tal_name: str,
) -> Image.Image | None:
    """Tal-Overlay: gebufferte rote Umrisslinie entlang des Talverlaufs."""
    w, h = region.image_size()
    bbox = region.bbox
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    lines = _load_and_clean_valley(region.key, tal_name)
    if not lines:
        logger.warning("Keine Geometrie für Tal '%s' in Region '%s'", tal_name, region.key)
        return None

    _draw_valley_corridor(draw, lines, bbox, w, h,
                          COLOR_MARKER, VALLEY_LINE_WIDTH_MAIN)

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
    relationen: list[dict] | None = None,
    gipfel_lookup: dict[str, dict] | None = None,
) -> Image.Image:
    """Gipfel-Rückseite: Ring + Bergsymbol + optionale Relationen.

    Args:
        relationen: Liste von {name, richtung, distanz_km} Dicts
        gipfel_lookup: Dict name → {lat, lon, ...} für alle Gipfel der Region
    """
    w, h = region.image_size()
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    cx, cy = geo_to_pixel(lon, lat, region.bbox, w, h)

    # Relationen einzeichnen (Pfeile + Ringe + Entfernung)
    if relationen and gipfel_lookup:
        _draw_neighbor_peaks(img, draw, region, cx, cy, relationen, gipfel_lookup)

    draw_ring(draw, cx, cy, radius=NEIGHBOR_RING_RADIUS, width=NEIGHBOR_RING_WIDTH)
    _draw_mountain_symbol(draw, cx, cy)
    return img


def _draw_neighbor_peaks(
    img: Image.Image, draw: ImageDraw.Draw,
    region: Region,
    cx: float, cy: float,
    relationen: list[dict],
    gipfel_lookup: dict[str, dict],
) -> None:
    """Zeichnet Relationen mit Pfeilen und Entfernungslabels."""
    font = _load_font(NEIGHBOR_FONT_SIZE)
    bbox = region.bbox
    w, h = img.size

    for nb in relationen:
        nb_name = nb["name"]
        nb_data = gipfel_lookup.get(nb_name)
        if not nb_data:
            continue
        dist_km = nb["distanz_km"]

        nx, ny = geo_to_pixel(nb_data["lon"], nb_data["lat"], bbox, w, h)

        # Doppelpfeil zwischen den Kreisrändern
        _draw_arrow(draw, cx, cy, nx, ny,
                     color=COLOR_NEIGHBOR_PEAK, width=NEIGHBOR_ARROW_WIDTH,
                 start_offset=NEIGHBOR_RING_RADIUS,
                 end_offset=NEIGHBOR_RING_RADIUS,
                 both_ends=True)

        # Entfernungslabel an der Pfeilmitte
        mid_x = (cx + nx) / 2
        mid_y = (cy + ny) / 2
        label = f"{dist_km} km"
        _draw_label(draw, mid_x, mid_y, label, font,
                     color=COLOR_NEIGHBOR_PEAK, bg=(255, 255, 255, 220))

        # Ring + Bergsymbol am Nachbarn
        draw_ring(draw, nx, ny,
                  radius=NEIGHBOR_RING_RADIUS,
                  width=NEIGHBOR_RING_WIDTH,
                  color=COLOR_NEIGHBOR_PEAK)
        _draw_mountain_symbol(draw, nx, ny,
                               size=SYMBOL_SIZE - 2,
                               color=COLOR_MARKER)


def _draw_arrow(
    draw: ImageDraw.Draw,
    x1: float, y1: float, x2: float, y2: float,
    color: tuple, width: int,
    start_offset: int = 0, end_offset: int = 0,
    head_length: int = 16, head_angle: float = 25.0,
    both_ends: bool = False,
) -> None:
    """Zeichnet einen Pfeil von (x1,y1) nach (x2,y2) mit einer oder zwei Spitzen.

    start_offset/end_offset: Abstand vom Start/Endpunkt (um Ringe nicht zu überzeichnen).
    """
    dx = x2 - x1
    dy = y2 - y1
    length = math.hypot(dx, dy)
    if length < 1:
        return

    # Einheitsvektor
    ux, uy = dx / length, dy / length

    # Offset-Punkte
    ax = x1 + ux * start_offset
    ay = y1 + uy * start_offset
    bx = x2 - ux * end_offset
    by = y2 - uy * end_offset

    # Linie
    draw.line([(ax, ay), (bx, by)], fill=color, width=width)

    angle = math.radians(head_angle)

    def _draw_head(px: float, py: float, vx: float, vy: float) -> None:
        for sign in (-1, 1):
            hx = px - head_length * (vx * math.cos(angle) - sign * vy * math.sin(angle))
            hy = py - head_length * (vy * math.cos(angle) + sign * vx * math.sin(angle))
            draw.line([(px, py), (hx, hy)], fill=color, width=width)

    # Pfeilspitze am Endpunkt
    _draw_head(bx, by, ux, uy)

    if both_ends:
        _draw_head(ax, ay, -ux, -uy)


def _draw_label(
    draw: ImageDraw.Draw,
    cx: float, cy: float,
    text: str,
    font: ImageFont.FreeTypeFont,
    color: tuple = (0, 0, 0, 255),
    bg: tuple = (255, 255, 255, 200),
    padding: int = 4,
) -> None:
    """Zeichnet einen Text mit Hintergrund-Rechteck, zentriert auf (cx, cy)."""
    bb = draw.textbbox((0, 0), text, font=font)
    tw = bb[2] - bb[0]
    th = bb[3] - bb[1]
    rx = cx - tw / 2 - padding
    ry = cy - th / 2 - padding
    draw.rectangle([rx, ry, rx + tw + 2 * padding, ry + th + 2 * padding],
                    fill=bg, outline=color, width=1)
    draw.text((cx - tw / 2 - bb[0], cy - th / 2 - bb[1]),
              text, fill=color, font=font)


def render_pass_back_overlay(
    region: Region, lat: float, lon: float, azimut: float,
) -> Image.Image:
    """Pass-Rückseite: roter Ring + ][‑Symbol mit weißem Rand."""
    w, h = region.image_size()
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    cx, cy = geo_to_pixel(lon, lat, region.bbox, w, h)
    draw_ring(draw, cx, cy)
    draw_pass_symbol(img, cx, cy, azimut)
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
    neighbor_features: list[dict] | None = None,
    cross_neighbor_features: list[dict] | None = None,
) -> Image.Image | None:
    """Gebirgsgruppen-Rückseite: roter Umriss + blaue Nachbarn mit Labels.

    neighbor_features: Nachbarn aus demselben System (durchgezogener Umriss)
    cross_neighbor_features: Nachbarn aus dem anderen System (gestrichelter Umriss)
    """
    w, h = region.image_size()
    bbox = region.bbox
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Nachbar-Gebirgsgruppen: halbtransparente Füllung + Umriss + Label
    all_neighbors = []
    if neighbor_features:
        all_neighbors += [(feat, False) for feat in neighbor_features]
    if cross_neighbor_features:
        all_neighbors += [(feat, True) for feat in cross_neighbor_features]

    if all_neighbors:
        try:
            label_font = ImageFont.truetype("arial.ttf", 42)
        except OSError:
            label_font = ImageFont.load_default()

        neighbor_fill = (COLOR_NEIGHBOR[0], COLOR_NEIGHBOR[1], COLOR_NEIGHBOR[2], 50)
        for feat, is_cross in all_neighbors:
            geom_n = feat.get("geometry", feat)
            draw_polygon_pil(draw, geom_n, bbox, w, h, fill=neighbor_fill, outline=None)
            if is_cross:
                _draw_polygon_outline_dashed(draw, geom_n, bbox, w, h, COLOR_NEIGHBOR, RING_WIDTH)
            else:
                _draw_polygon_outline(draw, geom_n, bbox, w, h, COLOR_NEIGHBOR, RING_WIDTH)

            # Label an Centroid / representative_point
            shp = shape(geom_n)
            pt = shp.centroid
            if not shp.contains(pt):
                pt = shp.representative_point()
            px, py = geo_to_pixel(pt.x, pt.y, bbox, w, h)

            # Nur Label zeichnen wenn innerhalb des Bildes
            if 0 <= px <= w and 0 <= py <= h:
                name_n = feat.get("properties", {}).get("name", "")
                abbr = abbreviate(name_n)
                text_bb = draw.textbbox((0, 0), abbr, font=label_font)
                tw = text_bb[2] - text_bb[0]
                th = text_bb[3] - text_bb[1]
                draw.text(
                    (px - tw / 2, py - th / 2),
                    abbr,
                    fill=(255, 255, 255, 255),
                    font=label_font,
                )

    # Ziel-Gebirgsgruppe: halbtransparente rote Füllung + Umriss
    geom = polygon_geojson.get("geometry", polygon_geojson)
    target_fill = (COLOR_MARKER[0], COLOR_MARKER[1], COLOR_MARKER[2], 45)
    draw_polygon_pil(draw, geom, bbox, w, h, fill=target_fill, outline=None)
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


def _draw_dashed_line(
    draw: ImageDraw.Draw, points: list[tuple[float, float]],
    color: tuple, width: int, dash: int = 18, gap: int = 12,
) -> None:
    """Zeichnet eine gestrichelte Polylinie aus Einzelsegmenten."""
    if len(points) < 2:
        return
    # Gesamtstrecke in Segmente aufteilen
    drawing = True
    remaining = dash
    i = 0
    cx, cy = points[0]
    while i < len(points) - 1:
        nx, ny = points[i + 1]
        dx, dy = nx - cx, ny - cy
        seg_len = math.hypot(dx, dy)
        if seg_len < 1e-6:
            i += 1
            cx, cy = nx, ny
            continue
        ux, uy = dx / seg_len, dy / seg_len
        consumed = 0.0
        while consumed < seg_len:
            step = min(remaining, seg_len - consumed)
            ex, ey = cx + ux * step, cy + uy * step
            if drawing:
                draw.line([(cx, cy), (ex, ey)], fill=color, width=width)
            consumed += step
            remaining -= step
            cx, cy = ex, ey
            if remaining <= 0:
                drawing = not drawing
                remaining = gap if not drawing else dash
        i += 1


def _draw_polygon_outline_dashed(
    draw: ImageDraw.Draw, geom: dict, bbox: BBox, w: int, h: int,
    color: tuple, width: int,
) -> None:
    """Zeichnet gestrichelten Umriss eines Polygons/MultiPolygons."""
    if geom["type"] == "Polygon":
        for ring in geom["coordinates"]:
            px = geo_coords_to_pixels(ring, bbox, w, h)
            if len(px) >= 3:
                _draw_dashed_line(draw, px + [px[0]], color, width)
    elif geom["type"] == "MultiPolygon":
        for polygon in geom["coordinates"]:
            for ring in polygon:
                px = geo_coords_to_pixels(ring, bbox, w, h)
                if len(px) >= 3:
                    _draw_dashed_line(draw, px + [px[0]], color, width)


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
    "rhônetal": ["rhonetal", "vallée du rhône", "goms"],
    "murtal": [
        "oberes murtal", "oberstes murtal", "mittleres murtal",
    ],
    "mürztal": ["oberes mürztal"],
    "mauriennetal": ["vallée de la maurienne"],
    "gailtal": ["tiroler gailtal", "unteres gailtal", "oberes gailtal"],
    "engadin": ["engiadina"],
    "susatal": ["val di susa"],
    "pustertal": ["hochpustertal - alta pusteria", "pustertal - val pusteria"],
    "vinschgau": ["vinschgau - val venosta"],
    "misox": ["val mesolcina", "mesolcina"],
    "maggiatal": ["valle maggia"],
    "münstertal": ["val müstair"],
    "gadertal": ["val badia"],
}

# Explizit ausgeschlossene OSM-Features (z.B. südfranzösisches Rhônetal).
# Matching: exakter Name (case-insensitive) + max_lat < Schwelle.
_VALLEY_EXCLUDES: list[tuple[str, float]] = [
    ("vallée du rhône", 46.0),  # südfranzösisches Rhônetal (max_lat 45.73)
]

# Täler, deren Geometrie aus Flussdaten statt natural=valley stammt.
# Name (lowercase) → (Flussname in OSM, BBox [west,south,east,north] für Clip)
_RIVER_VALLEYS: dict[str, tuple[str, tuple[float, float, float, float]]] = {
    "aostatal": ("Dora Baltea", (6.9, 45.55, 7.85, 45.85)),
    "veltlintal": ("Adda", (9.3, 46.1, 10.42, 46.5)),
    "vorderrheintal": ("Vorderrhein", (8.6, 46.6, 9.45, 46.9)),
    "hinterrheintal": ("Hinterrhein", (9.0, 46.45, 9.5, 46.85)),
    "val camonica": ("Oglio", (10.05, 45.85, 10.55, 46.35)),
    "eschental": ("Toce / Tosa", (8.05, 45.95, 8.45, 46.35)),
    "grésivaudan": ("Isère", (5.7, 45.2, 6.4, 45.7)),
    "romanche-tal": ("La Romanche", (5.85, 44.95, 6.45, 45.15)),
    "ubaye-tal": ("L'Ubaye", (6.35, 44.3, 6.95, 44.55)),
    "paltental": ("Palten", (14.25, 47.42, 14.55, 47.55)),
    "liesingtal": ("Liesing", (14.4, 47.2, 14.85, 47.45)),
    "rosental": ("Drau", (13.95, 46.45, 14.5, 46.6)),
    "prättigau": ("Landquart", (9.55, 46.78, 9.98, 46.98)),
    "arvetal": ("L'Arve", (6.12, 45.89, 6.86, 46.05)),
    "durancetal": ("La Durance", (5.7, 44.3, 6.72, 44.93)),
    "lauterbrunnental": ("Weisse Lütschine", (7.88, 46.52, 7.93, 46.63)),
    "reusstal": ("Reuss", (8.22, 46.64, 8.67, 47.0)),
    "val d'anniviers": ("La Navisence", (7.54, 46.08, 7.64, 46.28)),
    "val d'hérens": ("La Borgne", (7.38, 46.07, 7.51, 46.24)),
    "unterengadin": ("Inn", (10.0, 46.65, 10.5, 46.9)),
    "oberinntal": ("Inn", (10.47, 46.85, 11.27, 47.35)),
    "passeiertal": ("Passer - Passirio", (11.10, 46.63, 11.28, 46.95)),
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

    # Fluss-basierte Täler haben Vorrang (z.B. Aostatal → Dora Baltea),
    # da gleichnamige OSM-Valley-Features falsch verortet sein können.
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

    return None
