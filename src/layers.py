"""Layer-Rendering: Basemap, Kontext, Einteilung.

Rendert die Standardlayer als PIL Images (RGBA).

- Basemap: Hillshade (aus Copernicus GLO-30 DEM) + Meer + Flüsse + Seen + Nordpfeil
- Kontext: Ländergrenzen + Städte (transparentes Overlay)
- Einteilung: Gebirgsgruppen-Polygone (halbtransparentes Overlay)
"""

import json
import logging
import math
from pathlib import Path

import aggdraw
import numpy as np
import yaml
from PIL import Image, ImageDraw, ImageFont

from src.regions import BBox, Region, CONTENT_DIR, DATA_DIR

logger = logging.getLogger(__name__)

# ============================================================
# Farben (RGBA)
# ============================================================

COLOR_SEA = (187, 210, 230, 255)
COLOR_WATER = (147, 190, 220, 255)
COLOR_RIVER = (100, 160, 210, 255)
COLOR_BORDER = (204, 0, 0, 200)       # feine rote Linie (#cc0000)
COLOR_CITY_DOT = (50, 50, 50, 255)
COLOR_CITY_TEXT = (30, 30, 30, 255)

# Einteilung: Großgliederungs-Kürzel → Farbe (halbtransparent)
COLOR_EINTEILUNG = {
    # Ostalpen
    "N": (0, 200, 200, 100),      # türkis — Nördliche Ostalpen
    "Z": (240, 160, 0, 100),      # orange — Zentrale Ostalpen
    "S": (0, 180, 0, 100),        # grün — Südliche Ostalpen
    "W": (160, 50, 200, 100),     # violett — Westliche Ostalpen
    # Westalpen
    "O": (50, 100, 220, 100),     # blau — Östliche Westalpen
    "SW": (220, 70, 130, 100),    # rosa — Südwestliche Westalpen
}

RIVER_WIDTH_PX = 1
BORDER_WIDTH_PX = 2
CITY_DOT_RADIUS = 5
NORTH_ARROW_SIZE = 100


# ============================================================
# Koordinatentransformation
# ============================================================

def geo_to_pixel(
    lon: float, lat: float, bbox: BBox, w: int, h: int,
) -> tuple[float, float]:
    """Geographische Koordinaten → Pixel-Koordinaten."""
    x = (lon - bbox.west) / bbox.width_deg * w
    y = (bbox.north - lat) / bbox.height_deg * h
    return x, y


def geo_coords_to_pixels(
    coords: list, bbox: BBox, w: int, h: int,
) -> list[tuple[float, float]]:
    """Liste von [lon, lat] Paaren → Liste von (px_x, px_y)."""
    return [geo_to_pixel(c[0], c[1], bbox, w, h) for c in coords]


# ============================================================
# DEM laden
# ============================================================

def load_dem(region: Region) -> tuple[np.ndarray, float, float]:
    """Copernicus-GLO-30-Tiles für eine Region laden und zusammenführen.

    Zwei-Schritt-Verfahren, um Naht-Artefakte an Tile-Grenzen zu vermeiden:
    1. Merge auf 2× Zielauflösung mit Bilinear-Resampling,
       danach lineare Interpolation über ±3 px entlang jeder Tile-Naht
       (GLO-30-Tiles haben inkonsistente Höhenwerte an ihren Grenzen)
    2. Bicubic-Resize auf finale Bildgröße

    Returns:
        (elevation, cellsize_x_m, cellsize_y_m)
        elevation: float32 Array, NaN für Nodata/Meer.
        cellsize_x_m, cellsize_y_m: ungefähre Pixelgröße in Metern.
    """
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.merge import merge

    dem_dir = DATA_DIR / "dem"
    tile_paths = sorted(dem_dir.glob("Copernicus_DSM_*.tif"))

    if not tile_paths:
        raise FileNotFoundError(
            f"Keine GLO-30-Tiles in {dem_dir}. "
            "Bitte zuerst 'python -m src.acquire --dem' ausführen."
        )

    bbox = region.bbox
    datasets = []
    for tp in tile_paths:
        ds = rasterio.open(tp)
        b = ds.bounds
        if b.right > bbox.west and b.left < bbox.east and b.top > bbox.south and b.bottom < bbox.north:
            datasets.append(ds)
        else:
            ds.close()

    if not datasets:
        raise FileNotFoundError(
            f"Keine GLO-30-Tiles überlappen Region {region.key} ({bbox})."
        )

    logger.info("Lade %d GLO-30-Tile(s) für %s", len(datasets), region.key)

    # Schritt 1: Merge auf 2× Zielauflösung mit Bilinear-Resampling.
    # Bilinear interpoliert zwischen Nachbarpixeln und glättet so die
    # 1-Pixel-Nähte an GLO-30-Tile-Grenzen besser als Average oder Cubic.
    w_img, h_img = region.image_size()
    intermediate_res_x = bbox.width_deg / (w_img * 2)
    intermediate_res_y = bbox.height_deg / (h_img * 2)

    mosaic, mosaic_transform = merge(
        datasets,
        bounds=(bbox.west, bbox.south, bbox.east, bbox.north),
        res=(intermediate_res_x, intermediate_res_y),
        resampling=Resampling.bilinear,
    )

    for ds in datasets:
        ds.close()

    intermediate = mosaic[0].astype(np.float32)
    intermediate[intermediate < -1000] = np.nan  # GLO-30 nodata → NaN
    # Meer: GLO-30 hat für Ozeanflächen keine explizite Nodata, sondern
    # Höhe ≈ 0.  Im Alpenkontext ist jedes Land > 0 m, daher sicher.
    intermediate[intermediate <= 0] = np.nan

    # Schritt 1b: Tile-Nähte glätten.
    # GLO-30-Tiles grenzen an ganzzahligen Grad-Grenzen nahtlos aneinander,
    # haben aber dort inkonsistente Höhenwerte (verschiedene Orbits/Runs).
    # Lineare Interpolation über ±BLEND Pixel entlang jeder Naht.
    int_h, int_w = intermediate.shape
    BLEND = 3  # Pixel auf jeder Seite der Naht

    seam_lats = [lat for lat in range(
        math.ceil(bbox.south), math.floor(bbox.north) + 1
    ) if bbox.south < lat < bbox.north]
    seam_lons = [lon for lon in range(
        math.ceil(bbox.west), math.floor(bbox.east) + 1
    ) if bbox.west < lon < bbox.east]

    for seam_lat in seam_lats:
        row = int(round((bbox.north - seam_lat) / bbox.height_deg * int_h))
        if BLEND < row < int_h - BLEND:
            top = intermediate[row - BLEND]
            bot = intermediate[row + BLEND]
            valid = ~np.isnan(top) & ~np.isnan(bot)
            for i in range(-BLEND + 1, BLEND):
                alpha = (i + BLEND) / (2 * BLEND)
                r = row + i
                intermediate[r, valid] = top[valid] * (1 - alpha) + bot[valid] * alpha

    for seam_lon in seam_lons:
        col = int(round((seam_lon - bbox.west) / bbox.width_deg * int_w))
        if BLEND < col < int_w - BLEND:
            left = intermediate[:, col - BLEND]
            right = intermediate[:, col + BLEND]
            valid = ~np.isnan(left) & ~np.isnan(right)
            for i in range(-BLEND + 1, BLEND):
                alpha = (i + BLEND) / (2 * BLEND)
                c = col + i
                intermediate[valid, c] = left[valid] * (1 - alpha) + right[valid] * alpha

    # Schritt 2: Bicubic-Resize auf finale Bildgröße
    logger.info("DEM Zwischenstufe: %d×%d → Ziel: %d×%d", int_w, int_h, w_img, h_img)

    sea_mask_int = np.isnan(intermediate)
    int_clean = np.where(sea_mask_int, 0.0, intermediate)
    pil_int = Image.fromarray(int_clean, mode="F")
    pil_resized = pil_int.resize((w_img, h_img), Image.Resampling.BICUBIC)
    elevation = np.array(pil_resized, dtype=np.float32)

    # Meer-Maske resizen (Nearest-Neighbour, damit Küsten scharf bleiben)
    sea_pil = Image.fromarray(sea_mask_int.astype(np.uint8) * 255, mode="L")
    sea_resized = sea_pil.resize((w_img, h_img), Image.Resampling.NEAREST)
    sea_mask = np.array(sea_resized) > 128
    elevation[sea_mask] = np.nan

    # Pixelgröße in Metern (Näherung am Breitengrad-Mittelpunkt)
    center_lat = (bbox.north + bbox.south) / 2
    lat_m = 111_000.0
    lon_m = 111_000.0 * math.cos(math.radians(center_lat))
    rows, cols = elevation.shape
    cellsize_x = bbox.width_deg / cols * lon_m
    cellsize_y = bbox.height_deg / rows * lat_m

    logger.info("DEM geladen: %d×%d, Zellgröße %.0f×%.0f m", cols, rows, cellsize_x, cellsize_y)
    return elevation, cellsize_x, cellsize_y


# ============================================================
# Hillshade
# ============================================================

def compute_hillshade(
    elevation: np.ndarray,
    cellsize_x: float = 1.0,
    cellsize_y: float = 1.0,
    azimuth: float = 315.0,
    altitude: float = 30.0,
    vert_exag: float = 2.0,
) -> np.ndarray:
    """Hillshade aus Höhenraster berechnen.

    Parameters:
        elevation: 2D float-Array (NaN = nodata/Meer)
        cellsize_x, cellsize_y: Pixelgröße in Metern
        azimuth: Lichtrichtung in Grad (0=N, 90=O, 315=NW)
        altitude: Lichthöhe über Horizont in Grad
        vert_exag: Vertikale Überhöhung (> 1 betont Relief)

    Returns:
        2D uint8 Array (0–255) mit Hillshade.
    """
    elev = np.where(np.isnan(elevation), 0.0, elevation)
    if vert_exag != 1.0:
        elev = elev * vert_exag

    # Gradienten in Metern
    # np.gradient axis=0 geht von oben nach unten im Array, das entspricht
    # S-Richtung (abnehmender Breitengrad). Für die Hillshade-Formel brauchen
    # wir dy positiv nach Norden → Vorzeichen umkehren.
    dy, dx = np.gradient(elev, cellsize_y, cellsize_x)
    dy = -dy  # Array-Y zeigt nach Süden, geographisch nach Norden invertieren

    # Winkel in Radians
    az_rad = math.radians(360.0 - azimuth + 90.0)
    alt_rad = math.radians(altitude)

    slope = np.arctan(np.sqrt(dx**2 + dy**2))
    aspect = np.arctan2(-dy, -dx)

    hs = (
        np.cos(alt_rad) * np.cos(slope)
        + np.sin(alt_rad) * np.sin(slope) * np.cos(az_rad - aspect)
    )

    hs = np.clip(hs, 0.0, 1.0)
    return (hs * 255).astype(np.uint8)


# ============================================================
# GeoJSON laden
# ============================================================

def load_geojson(path: Path) -> dict | None:
    """GeoJSON laden. Gibt None zurück wenn Datei fehlt."""
    if not path.exists():
        logger.warning("GeoJSON nicht gefunden: %s", path)
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# ============================================================
# Basemap
# Hypsometrische Farbpalette — XCSoar "Mountainous" (Ramp 1)
# Quelle: XCSoar/src/Terrain/TerrainRenderer.cpp (GPL-2.0-or-later)
# 13 Stützstellen, lineare Interpolation.  Bewährt in der Segelflug-
# Navigation: mintgrün (Täler) → gelb → braun → lavendel/blau (Gipfel).
# Jeder Eintrag: (max_höhe_m, (R, G, B))
_PALETTE_XCSOAR = [
    (0,    (0x70, 0xc0, 0xa7)),  # Mintgrün (Tiefland)
    (500,  (0xca, 0xe7, 0xb9)),  # helles Grün
    (1000, (0xf4, 0xea, 0xaf)),  # Gelb
    (1500, (0xdc, 0xb2, 0x82)),  # Warmbraun
    (2000, (0xca, 0x8e, 0x72)),  # Braun
    (2500, (0xde, 0xc8, 0xbd)),  # helles Graubraun
    (3000, (0xe3, 0xe4, 0xe9)),  # Hellgrau
    (3500, (0xdb, 0xd9, 0xef)),  # Lavendel
    (4000, (0xce, 0xcd, 0xf5)),  # helles Blaulila
    (4500, (0xc2, 0xc1, 0xfa)),  # Blaulila
    (5000, (0xb7, 0xb9, 0xff)),  # kühl Blaulila (Hochgipfel)
    (6000, (0xb7, 0xb9, 0xff)),  # Plateau
    (7000, (0xb7, 0xb9, 0xff)),  # Plateau
]

# Extrahiert aus WeGlide/glidercheck.com Terrain-Tiles (April 2026).
# 100m-Auflösung, gefiltert auf beleuchtete NW-Hänge + Flachstellen.
# Quelle: _extract_palette.py → maptiles.glidercheck.com/hypsometric/
_PALETTE_WEGLIDE = [
    (0,    (0xd3, 0xdd, 0xa1)),  # Olivgrün (Tiefland)
    (300,  (0xd3, 0xdd, 0xa1)),
    (400,  (0xe1, 0xeb, 0xac)),
    (500,  (0xec, 0xee, 0xad)),
    (600,  (0xef, 0xe7, 0xa9)),
    (700,  (0xef, 0xe4, 0xa4)),
    (800,  (0xf2, 0xe3, 0xa1)),
    (900,  (0xed, 0xda, 0x98)),
    (1000, (0xf3, 0xd9, 0x96)),
    (1100, (0xf2, 0xd7, 0x95)),
    (1200, (0xef, 0xd3, 0x95)),
    (1300, (0xef, 0xd2, 0x97)),
    (1400, (0xea, 0xcc, 0x96)),
    (1500, (0xe6, 0xc8, 0x96)),
    (1600, (0xe2, 0xc4, 0x95)),
    (1700, (0xdc, 0xbe, 0x93)),
    (1800, (0xdc, 0xbc, 0x97)),
    (1900, (0xdd, 0xbc, 0x9b)),
    (2000, (0xdf, 0xbd, 0xa2)),
    (2100, (0xe1, 0xbe, 0xa8)),
    (2200, (0xe3, 0xbf, 0xae)),
    (2300, (0xe2, 0xbd, 0xb0)),
    (2400, (0xe3, 0xc2, 0xb8)),
    (2500, (0xe4, 0xc8, 0xbf)),
    (2600, (0xdf, 0xca, 0xc3)),
    (2700, (0xe1, 0xd0, 0xc9)),
    (2800, (0xde, 0xd3, 0xcd)),
    (2900, (0xdd, 0xd9, 0xd3)),
    (3000, (0xda, 0xdc, 0xd6)),
    (3100, (0xdb, 0xe1, 0xdb)),
    (3200, (0xe0, 0xe6, 0xe0)),
    (3300, (0xe4, 0xe8, 0xe6)),
    (3400, (0xe5, 0xea, 0xe4)),
    (4000, (0xf0, 0xf2, 0xf0)),  # Schnee/Eis
    (5000, (0xf0, 0xf2, 0xf0)),  # Plateau
]

# ── Aktive Palette umschalten ──────────────────────────
# Zum Zurückwechseln: HYPSOMETRIC_PALETTE = _PALETTE_XCSOAR
HYPSOMETRIC_PALETTE = _PALETTE_WEGLIDE


def _elevation_to_color(elevation: np.ndarray) -> np.ndarray:
    """Ordnet jeder Höhe eine RGB-Farbe zu (lineare Interpolation zwischen Stufen).

    Args:
        elevation: 2D float32 Array (NaN = Meer/Nodata)

    Returns:
        3D uint8 Array (H, W, 3) mit RGB-Werten
    """
    h, w = elevation.shape
    rgb = np.zeros((h, w, 3), dtype=np.float32)

    # Geklammerte Höhe für Interpolation
    elev = np.nan_to_num(elevation, nan=0.0)
    elev = np.clip(elev, 0.0, HYPSOMETRIC_PALETTE[-1][0])

    # Stufenweise lineare Interpolation
    prev_h, prev_c = HYPSOMETRIC_PALETTE[0]
    for max_h, color in HYPSOMETRIC_PALETTE[1:]:
        mask = (elev > prev_h) & (elev <= max_h)
        if mask.any():
            t = (elev[mask] - prev_h) / max(max_h - prev_h, 1)
            for ch in range(3):
                rgb[mask, ch] = prev_c[ch] + t * (color[ch] - prev_c[ch])
        prev_h, prev_c = max_h, color

    # Alles <= erste Stufe
    below = elev <= HYPSOMETRIC_PALETTE[0][0]
    for ch in range(3):
        rgb[below, ch] = HYPSOMETRIC_PALETTE[0][1][ch]

    return rgb.astype(np.uint8)


# ============================================================

def render_basemap(region: Region, azimuth: float = 315.0) -> Image.Image:
    """Basemap rendern: Hypsometrische Farben + Hillshade + Meer + Gewässer [+ Nordpfeil].

    Returns RGBA PIL Image in region.image_size().
    """
    w, h = region.image_size()
    bbox = region.bbox

    # 1. DEM laden (1× Bildgröße)
    elevation, cx, cy = load_dem(region)
    sea_mask = np.isnan(elevation)

    # 2. Hillshade berechnen
    hs = compute_hillshade(elevation, cx, cy, azimuth=azimuth)

    # 3. Hypsometrische Farben
    hyp_rgb = _elevation_to_color(elevation)

    # 4. Hillshade mit Farben kombinieren (Multiply-Blending)
    hs_factor = hs.astype(np.float32) / 255.0
    hs_factor = 0.2 + 0.8 * hs_factor
    combined = hyp_rgb.astype(np.float32) * hs_factor[..., np.newaxis]
    combined = np.clip(combined, 0, 255).astype(np.uint8)

    # Meer einfärben
    combined[sea_mask] = COLOR_SEA[:3]

    alpha = np.full(hs.shape, 255, dtype=np.uint8)
    rgba = np.concatenate([combined, alpha[..., np.newaxis]], axis=-1)

    img = Image.fromarray(rgba, "RGBA")

    # 5. Gewässer direkt auf finaler Bildgröße zeichnen
    #    (aggdraw liefert natives Anti-Aliasing)
    ctx = aggdraw.Draw(img)
    _draw_rivers(ctx, bbox, w, h)
    _draw_lakes(ctx, bbox, w, h)
    ctx.flush()

    return img


# ============================================================
# Gewässer auf Basemap
# ============================================================

def _draw_rivers(ctx: aggdraw.Draw, bbox: BBox, w: int, h: int) -> None:
    geojson = load_geojson(DATA_DIR / "osm" / "alpen_rivers.geojson")
    if not geojson:
        return
    pen = aggdraw.Pen(COLOR_RIVER[:3], width=RIVER_WIDTH_PX)
    for feature in geojson["features"]:
        name = feature.get("properties", {}).get("name", "")
        if not name:
            continue
        geom = feature["geometry"]
        _draw_linestring_geom(ctx, geom, bbox, w, h, pen)


def _draw_lakes(ctx: aggdraw.Draw, bbox: BBox, w: int, h: int) -> None:
    from shapely.geometry import shape as shapely_shape, mapping
    from shapely.ops import linemerge, polygonize

    geojson = load_geojson(DATA_DIR / "osm" / "alpen_lakes.geojson")
    if not geojson:
        return
    brush = aggdraw.Brush(COLOR_WATER[:3])
    for feature in geojson["features"]:
        geom = feature["geometry"]
        gtype = geom["type"]
        if gtype in ("Polygon", "MultiPolygon"):
            _draw_polygon_geom(ctx, geom, bbox, w, h, brush)
        elif gtype in ("LineString", "MultiLineString"):
            shp = shapely_shape(geom)
            if gtype == "MultiLineString":
                merged = linemerge(shp)
            else:
                merged = shp
            for poly in polygonize(merged):
                poly_geojson = mapping(poly)
                _draw_polygon_geom(ctx, poly_geojson, bbox, w, h, brush)


# ============================================================
# Generische Geometrie-Zeichner (aggdraw — anti-aliased)
# ============================================================

def _draw_linestring_geom(
    ctx: aggdraw.Draw, geom: dict, bbox: BBox, w: int, h: int,
    pen: aggdraw.Pen,
) -> None:
    """LineString oder MultiLineString zeichnen (aggdraw, anti-aliased)."""
    if geom["type"] == "LineString":
        px = geo_coords_to_pixels(geom["coordinates"], bbox, w, h)
        if len(px) >= 2:
            flat = [c for pt in px for c in pt]
            ctx.line(flat, pen)
    elif geom["type"] == "MultiLineString":
        for line in geom["coordinates"]:
            px = geo_coords_to_pixels(line, bbox, w, h)
            if len(px) >= 2:
                flat = [c for pt in px for c in pt]
                ctx.line(flat, pen)


def _draw_polygon_geom(
    ctx: aggdraw.Draw, geom: dict, bbox: BBox, w: int, h: int,
    brush: aggdraw.Brush,
) -> None:
    """Polygon oder MultiPolygon zeichnen (aggdraw, anti-aliased)."""
    if geom["type"] == "Polygon":
        for ring in geom["coordinates"]:
            px = geo_coords_to_pixels(ring, bbox, w, h)
            if len(px) >= 3:
                flat = [c for pt in px for c in pt]
                ctx.polygon(flat, brush)
    elif geom["type"] == "MultiPolygon":
        for polygon in geom["coordinates"]:
            for ring in polygon:
                px = geo_coords_to_pixels(ring, bbox, w, h)
                if len(px) >= 3:
                    flat = [c for pt in px for c in pt]
                    ctx.polygon(flat, brush)


# ============================================================
# Pillow-basierte Geometrie-Zeichner (für Karten-Overlays in cards.py)
# ============================================================

def draw_linestring_pil(
    draw: ImageDraw.Draw, geom: dict, bbox: BBox, w: int, h: int,
    color: tuple, width: int,
) -> None:
    """LineString oder MultiLineString zeichnen (Pillow)."""
    if geom["type"] == "LineString":
        px = geo_coords_to_pixels(geom["coordinates"], bbox, w, h)
        if len(px) >= 2:
            draw.line(px, fill=color, width=width)
    elif geom["type"] == "MultiLineString":
        for line in geom["coordinates"]:
            px = geo_coords_to_pixels(line, bbox, w, h)
            if len(px) >= 2:
                draw.line(px, fill=color, width=width)


def draw_polygon_pil(
    draw: ImageDraw.Draw, geom: dict, bbox: BBox, w: int, h: int,
    fill: tuple | None, outline: tuple | None,
) -> None:
    """Polygon oder MultiPolygon zeichnen (Pillow)."""
    if geom["type"] == "Polygon":
        for ring in geom["coordinates"]:
            px = geo_coords_to_pixels(ring, bbox, w, h)
            if len(px) >= 3:
                draw.polygon(px, fill=fill, outline=outline)
    elif geom["type"] == "MultiPolygon":
        for polygon in geom["coordinates"]:
            for ring in polygon:
                px = geo_coords_to_pixels(ring, bbox, w, h)
                if len(px) >= 3:
                    draw.polygon(px, fill=fill, outline=outline)


# ============================================================
# Nordpfeil
# ============================================================

def draw_north_arrow(img: Image.Image, rotated: bool = False) -> None:
    """Nordpfeil in die obere rechte Ecke zeichnen (aggdraw + Pillow).

    Args:
        rotated: True für Süd-oben-Karte — Pfeil zeigt nach unten.
    """
    margin = 30
    size = NORTH_ARROW_SIZE
    cx = img.width - margin - size // 2
    cy = margin + size // 2

    ctx = aggdraw.Draw(img)
    brush = aggdraw.Brush((0, 0, 0), opacity=200)

    if rotated:
        # Pfeil-Dreieck (Spitze nach unten = Norden auf Süd-oben-Karte)
        tip_x, tip_y = cx, cy + size // 2
        left_x, left_y = cx - size // 4, cy - size // 4
        right_x, right_y = cx + size // 4, cy - size // 4
        ctx.polygon(
            [tip_x, tip_y, right_x, right_y, cx, cy, left_x, left_y],
            brush,
        )
        ctx.flush()

        # "N" über dem Pfeil
        draw = ImageDraw.Draw(img)
        try:
            font = ImageFont.truetype("arial.ttf", max(10, size // 3))
        except OSError:
            font = ImageFont.load_default()
        text_bb = draw.textbbox((0, 0), "N", font=font)
        tw = text_bb[2] - text_bb[0]
        th = text_bb[3] - text_bb[1]
        draw.text(
            (cx - tw // 2, cy - size // 4 - th - 4),
            "N",
            fill=(0, 0, 0, 200),
            font=font,
        )
    else:
        # Pfeil-Dreieck (Spitze nach oben = Norden auf Normalansicht)
        tip_x, tip_y = cx, cy - size // 2
        left_x, left_y = cx - size // 4, cy + size // 4
        right_x, right_y = cx + size // 4, cy + size // 4
        ctx.polygon(
            [tip_x, tip_y, left_x, left_y, cx, cy, right_x, right_y],
            brush,
        )
        ctx.flush()

        # "N" unter dem Pfeil
        draw = ImageDraw.Draw(img)
        try:
            font = ImageFont.truetype("arial.ttf", max(10, size // 3))
        except OSError:
            font = ImageFont.load_default()
        text_bb = draw.textbbox((0, 0), "N", font=font)
        tw = text_bb[2] - text_bb[0]
        draw.text(
            (cx - tw // 2, cy + size // 4 + 4),
            "N",
            fill=(0, 0, 0, 200),
            font=font,
        )


# ============================================================
# Kontext-Layer
# ============================================================

def render_kontext(region: Region) -> Image.Image:
    """Kontext-Layer: Ländergrenzen + Städte (transparentes Overlay)."""
    w, h = region.image_size()
    bbox = region.bbox
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))

    # Grenzen mit aggdraw (anti-aliased)
    ctx = aggdraw.Draw(img)
    _draw_borders(ctx, bbox, w, h)
    ctx.flush()

    # Städte mit Pillow (Font-Support)
    draw = ImageDraw.Draw(img)
    _draw_cities(draw, bbox, w, h)

    return img


def _draw_borders(ctx: aggdraw.Draw, bbox: BBox, w: int, h: int) -> None:
    geojson = load_geojson(DATA_DIR / "osm" / "alpen_borders.geojson")
    if not geojson:
        return
    pen = aggdraw.Pen(COLOR_BORDER[:3], width=BORDER_WIDTH_PX, opacity=COLOR_BORDER[3])
    for feature in geojson["features"]:
        geom = feature["geometry"]
        _draw_linestring_geom(ctx, geom, bbox, w, h, pen)


def _draw_cities(draw: ImageDraw.Draw, bbox: BBox, w: int, h: int) -> None:
    cities_path = CONTENT_DIR / "staedte.yaml"
    with open(cities_path, encoding="utf-8") as f:
        data = yaml.safe_load(f)

    all_cities = list(data.get("basis", []))
    all_cities.extend(data.get("zusaetzlich", []))

    try:
        font = ImageFont.truetype("arial.ttf", 22)
    except OSError:
        font = ImageFont.load_default()

    for city in all_cities:
        lat, lon = city["lat"], city["lon"]
        if not (bbox.west <= lon <= bbox.east and bbox.south <= lat <= bbox.north):
            continue

        x, y = geo_to_pixel(lon, lat, bbox, w, h)

        r = CITY_DOT_RADIUS
        draw.ellipse([x - r, y - r, x + r, y + r], fill=COLOR_CITY_DOT)
        draw.text((x + r + 4, y - 10), city["name"], fill=COLOR_CITY_TEXT, font=font)


# ============================================================
# Einteilungs-Layer
# ============================================================

def render_einteilung(region: Region) -> Image.Image | None:
    """Einteilungs-Layer: halbtransparente Klassifikations-Polygone.

    Gibt None zurück wenn keine Einteilung definiert oder Daten fehlen.
    """
    if not region.einteilung:
        return None

    w, h = region.image_size()
    bbox = region.bbox
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    _draw_einteilung_polygons(draw, img, bbox, w, h, region.einteilung)

    return img


# ────────────────────────────────────────────────────────────
# Abkürzungen automatisch generieren
# ────────────────────────────────────────────────────────────

def abbreviate(name: str) -> str:
    """Erzeugt aus einem Gebirgsgruppen-Namen eine kompakte Abkürzung.

    Regeln:
      - Klammerinhalt wird extrahiert und wie normale Wörter behandelt
      - Bindestriche trennen Wörter
      - "und" → "u" (klein)
      - Andere Wörter → erster Buchstabe (Case wird beibehalten)

    Beispiele:
      "Wettersteingebirge und Mieminger Kette" → "WuMK"
      "Brandenberger Alpen (Rofangebirge)"     → "BAR"
      "Rottenmanner und Wölzer Tauern"         → "RuWT"
      "Randgebirge östlich der Mur"            → "RödM"
      "Nördliche Ostalpen"                     → "NO"
    """
    import re as _re

    # Klammerinhalt extrahieren und Klammern entfernen
    text = _re.sub(r"[()]", " ", name)
    # Bindestriche als Worttrenner
    text = text.replace("-", " ")
    # Überflüssige Leerzeichen normalisieren
    words = text.split()

    abbr = []
    for word in words:
        if word.lower() == "und":
            abbr.append("u")
        else:
            abbr.append(word[0])
    return "".join(abbr)


EINTEILUNG_GAP_PX = 2  # Halbe Lückenbreite (jedes Polygon wird um diesen Betrag geschrumpft)


def _geo_ring_to_pixel_coords(ring, bbox: BBox, w: int, h: int) -> list[tuple[float, float]]:
    """Konvertiert einen GeoJSON-Ring in Pixelkoordinaten."""
    return [geo_to_pixel(lon, lat, bbox, w, h) for lon, lat in ring]


def _draw_einteilung_polygons(
    draw: ImageDraw.Draw, img: Image.Image,
    bbox: BBox, w: int, h: int, einteilung: str,
) -> None:
    """Gebirgsgruppen halbtransparent nach Großgliederung einfärben.

    Zeichnet:
    1. Gefüllte Polygone, jeweils um EINTEILUNG_GAP_PX Pixel geschrumpft
       (Option D: buffer(-n) im Pixelraum → überall gleichmäßige Lücke)
    2. Abkürzungen im Schwerpunkt jedes Polygons (weiß mit schwarzem Rand)
    """
    from shapely.geometry import shape as shapely_shape, Polygon as ShapelyPolygon, MultiPolygon

    geojson = load_geojson(DATA_DIR / "gebirgsgruppen" / f"{einteilung}.geojson")
    if not geojson:
        return

    # 1) Polygone füllen — jeweils im Pixelraum geschrumpft
    for feature in geojson["features"]:
        props = feature["properties"]
        gg = props.get("grossgliederung", "")
        color = COLOR_EINTEILUNG.get(gg, (150, 150, 150, 80))

        geom = feature["geometry"]
        shp = shapely_shape(geom)

        # In Pixelkoordinaten konvertieren
        pixel_polys = _shapely_to_pixel(shp, bbox, w, h)
        if pixel_polys is None:
            continue

        # Schrumpfen
        shrunk = pixel_polys.buffer(-EINTEILUNG_GAP_PX)
        if shrunk.is_empty:
            continue

        # Zeichnen
        _draw_shapely_polygon(draw, shrunk, fill=color, outline=None)

    # 2) Abkürzungen als Labels im Polygon-Schwerpunkt
    try:
        label_font = ImageFont.truetype("arial.ttf", 42)
    except OSError:
        label_font = ImageFont.load_default()

    for feature in geojson["features"]:
        name = feature["properties"].get("name", "")
        abbr = abbreviate(name)
        geom = feature["geometry"]
        shp = shapely_shape(geom)
        pt = shp.centroid
        if not shp.contains(pt):
            pt = shp.representative_point()
        px, py = geo_to_pixel(pt.x, pt.y, bbox, w, h)

        text_bb = draw.textbbox((0, 0), abbr, font=label_font)
        tw = text_bb[2] - text_bb[0]
        th = text_bb[3] - text_bb[1]

        # Weiße Schrift mit schwarzem Rand
        draw.text(
            (px - tw / 2, py - th / 2),
            abbr,
            fill=(255, 255, 255, 200),
            font=label_font,
            stroke_width=2,
            stroke_fill=(0, 0, 0, 160),
        )


def _shapely_to_pixel(
    shp, bbox: BBox, w: int, h: int,
):
    """Konvertiert eine Shapely-Geometrie (Polygon/MultiPolygon) in Pixelkoordinaten."""
    from shapely.geometry import Polygon as ShapelyPolygon, MultiPolygon

    def _convert_ring(ring_coords):
        return [geo_to_pixel(x, y, bbox, w, h) for x, y in ring_coords]

    if shp.geom_type == "Polygon":
        ext = _convert_ring(shp.exterior.coords)
        holes = [_convert_ring(h.coords) for h in shp.interiors]
        return ShapelyPolygon(ext, holes)
    elif shp.geom_type == "MultiPolygon":
        parts = []
        for poly in shp.geoms:
            ext = _convert_ring(poly.exterior.coords)
            holes = [_convert_ring(h.coords) for h in poly.interiors]
            parts.append(ShapelyPolygon(ext, holes))
        return MultiPolygon(parts)
    return None


def _draw_shapely_polygon(
    draw: ImageDraw.Draw, shp, fill, outline,
) -> None:
    """Zeichnet eine Shapely-Geometrie (Polygon/MultiPolygon) direkt aus Pixelkoordinaten."""
    if shp.is_empty:
        return

    if shp.geom_type == "Polygon":
        coords = list(shp.exterior.coords)
        if len(coords) >= 3:
            draw.polygon(coords, fill=fill, outline=outline)
    elif shp.geom_type == "MultiPolygon":
        for poly in shp.geoms:
            coords = list(poly.exterior.coords)
            if len(coords) >= 3:
                draw.polygon(coords, fill=fill, outline=outline)
