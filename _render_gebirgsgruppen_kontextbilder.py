"""Erzeugt pro Gebirgsgruppe ein kombiniertes Kontextbild.

Inhalt je Bild:
1. Ziel-Gebirgsgruppe + Nachbarn wie auf Gebirgsgruppen-RS
   - eigene Nachbarn: durchgezogen blau
   - systemfremde Nachbarn: gestrichelt blau
   - Zielgruppe: rot
2. Alle Taeler, die Zielgruppe schneiden/beruehren
   - Stil wie Tal-RS
3. Alle Gipfel, die in/auf der Zielgruppe liegen
   - Stil wie Gipfel-RS (Ring + Bergsymbol)
4. Alle Paesse, die in/auf der Zielgruppe liegen
   - Stil wie Pass-RS (Ring + ][-Symbol)

Output:
    output/gebirgsgruppen_kontext/<region>/<region>_gebirgsgruppe_<name>.avif

Usage:
    python _render_gebirgsgruppen_kontextbilder.py
    python _render_gebirgsgruppen_kontextbilder.py --region ostalpen
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import re
from dataclasses import dataclass
from pathlib import Path

import yaml
from PIL import Image, ImageDraw
from shapely.geometry import Point, box, shape
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from src.cards import (
    COLOR_MARKER,
    VALLEY_LINE_WIDTH_MAIN,
    _draw_mountain_symbol,
    _draw_dashed_line,
    _draw_polygon_outline,
    _draw_polygon_outline_dashed,
    _load_and_clean_valley,
    draw_pass_symbol,
)
from src.layers import draw_polygon_pil
from src.regions import BBox, CONTENT_DIR, DATA_DIR, IMG_EXT, OUTPUT_DIR, Region, load_regions

logger = logging.getLogger(__name__)


@dataclass
class ViewRegion:
    """Minimale Region-Ansicht fuer eine zugeschnittene Bounding Box."""

    key: str
    bbox: BBox
    _size: tuple[int, int]

    def image_size(self) -> tuple[int, int]:
        return self._size


def _load_yaml(path: Path):
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def _safe_filename(name: str) -> str:
    safe = name.lower()
    safe = safe.replace("ae", "ae").replace("oe", "oe").replace("ue", "ue")
    safe = safe.replace("ae", "ae")
    safe = (
        safe.replace("ä", "ae")
        .replace("ö", "oe")
        .replace("ü", "ue")
        .replace("ß", "ss")
        .replace(" ", "_")
    )
    safe = re.sub(r"[^a-z0-9_\-]", "", safe)
    return safe


def _draw_group_base(
    img: Image.Image,
    view_region: ViewRegion,
    target_feature: dict,
    neighbor_features: list[dict],
    cross_neighbor_features: list[dict],
) -> None:
    """Zeichnet Zielgruppe + Nachbarn mit schwarzen Konturen auf transparentem Grund."""
    draw = ImageDraw.Draw(img)
    w, h = img.size

    # Nachbarn: blaue halbtransparente Flaeche, schwarze gestrichelte Kontur.
    neighbor_fill = (0, 40, 160, 50)
    for feat in neighbor_features + cross_neighbor_features:
        geom_n = feat.get("geometry", feat)
        draw_polygon_pil(draw, geom_n, view_region.bbox, w, h, fill=neighbor_fill, outline=None)
        _draw_polygon_outline_dashed(draw, geom_n, view_region.bbox, w, h, (0, 0, 0, 255), 6)

    # Zielgruppe: rote halbtransparente Flaeche, schwarze Kontur.
    geom_t = target_feature.get("geometry", target_feature)
    target_fill = (COLOR_MARKER[0], COLOR_MARKER[1], COLOR_MARKER[2], 45)
    draw_polygon_pil(draw, geom_t, view_region.bbox, w, h, fill=target_fill, outline=None)
    _draw_polygon_outline(draw, geom_t, view_region.bbox, w, h, (0, 0, 0, 255), 6)


def _draw_valley_corridor_filled(
    img: Image.Image,
    view_region: ViewRegion,
    lines: list,
) -> None:
    """Tal-Korridor mit gruener Fuellung und roter Kontur."""
    from shapely.geometry import LineString as ShapelyLine
    from src.layers import geo_coords_to_pixels

    draw = ImageDraw.Draw(img)
    w, h = img.size
    fill_green = (40, 160, 60, 80)

    for line in lines:
        px_coords = geo_coords_to_pixels(list(line.coords), view_region.bbox, w, h)
        if len(px_coords) < 2:
            continue

        px_line = ShapelyLine(px_coords)
        corridor = px_line.buffer(20, cap_style="round", join_style="round")
        if corridor.is_empty:
            continue

        polys = [corridor] if corridor.geom_type == "Polygon" else list(corridor.geoms)
        for poly in polys:
            outline = list(poly.exterior.coords)
            draw.polygon(outline, fill=fill_green)
            draw.line(outline, fill=COLOR_MARKER, width=VALLEY_LINE_WIDTH_MAIN, joint="curve")


def _size_for_bbox(bbox: BBox, max_long: int = 2600, max_short: int = 1600) -> tuple[int, int]:
    """Berechnet Bildgroesse mit gleicher Logik wie Region.image_size()."""
    mid_lat = math.radians((bbox.south + bbox.north) / 2)
    ratio = (bbox.width_deg * math.cos(mid_lat)) / bbox.height_deg

    if ratio >= 1:
        w = max_long
        h = int(w / ratio)
    else:
        h = max_long
        w = int(h * ratio)

    if min(w, h) > max_short:
        scale = max_short / min(w, h)
        w = int(w * scale)
        h = int(h * scale)

    return max(w, 200), max(h, 200)


def _build_feature_lookup(current_geojson: dict, current_name: str) -> dict[str, dict]:
    """Baut Name->Feature Lookup ueber alle Gebirgsgruppen-GeoJSONs."""
    lookup: dict[str, dict] = {
        feat["properties"]["name"]: feat for feat in current_geojson["features"]
    }

    gg_dir = DATA_DIR / "gebirgsgruppen"
    for gj_path in gg_dir.glob("*.geojson"):
        if gj_path.name == current_name:
            continue
        with open(gj_path, encoding="utf-8") as f:
            other = json.load(f)
        for feat in other.get("features", []):
            name = feat.get("properties", {}).get("name")
            if name and name not in lookup:
                lookup[name] = feat

    return lookup


def _clip_bbox_for_target(
    region: Region,
    target_geom: BaseGeometry,
    neighbor_geoms: list[BaseGeometry],
) -> BBox:
    """Erzeugt einen engen Ausschnitt mit kompletter Zielgruppe und etwas Nachbarn."""
    minx, miny, maxx, maxy = target_geom.bounds
    target_w = maxx - minx
    target_h = maxy - miny

    # Kleiner Puffer um Zielgruppe fuer Nachbar-Sichtbarkeit.
    pad = max(target_w, target_h) * 0.20
    near_zone = target_geom.buffer(pad)

    parts: list[BaseGeometry] = [target_geom]
    for ng in neighbor_geoms:
        clipped = ng.intersection(near_zone)
        if not clipped.is_empty:
            parts.append(clipped)

    combined = unary_union(parts)
    cx0, cy0, cx1, cy1 = combined.bounds

    # Sicherheitspuffer fuer Strichstaerken/Ringe.
    extra_x = (cx1 - cx0) * 0.05 + 0.04
    extra_y = (cy1 - cy0) * 0.05 + 0.04

    west = max(region.bbox.west, cx0 - extra_x)
    south = max(region.bbox.south, cy0 - extra_y)
    east = min(region.bbox.east, cx1 + extra_x)
    north = min(region.bbox.north, cy1 + extra_y)

    # Fallback falls Clamping zu eng wurde.
    if east <= west or north <= south:
        west, south, east, north = region.bbox

    return BBox(west, south, east, north)


def _load_geojson(path: Path) -> dict | None:
    if not path.exists():
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _draw_valleys(
    img: Image.Image,
    view_region: ViewRegion,
    region: Region,
    target_geom: BaseGeometry,
    valley_names: list[str],
) -> int:
    count = 0

    for tal_name in valley_names:
        lines = _load_and_clean_valley(region.key, tal_name)
        if not lines:
            continue

        hit_lines = [ln for ln in lines if ln.intersects(target_geom)]
        if not hit_lines:
            continue

        _draw_valley_corridor_filled(img, view_region, hit_lines)
        count += 1

    return count


def _draw_peaks(
    img: Image.Image,
    view_region: ViewRegion,
    target_geom: BaseGeometry,
    peaks: list[dict],
) -> int:
    from src.layers import geo_to_pixel

    draw = ImageDraw.Draw(img)
    w, h = img.size
    count = 0

    for item in peaks:
        p = Point(float(item["lon"]), float(item["lat"]))
        if not target_geom.intersects(p):
            continue

        cx, cy = geo_to_pixel(p.x, p.y, view_region.bbox, w, h)
        _draw_mountain_symbol(draw, cx, cy)
        count += 1

    return count


def _draw_passes(
    img: Image.Image,
    view_region: ViewRegion,
    target_geom: BaseGeometry,
    passes: list[dict],
) -> int:
    from src.layers import geo_to_pixel

    draw = ImageDraw.Draw(img)
    w, h = img.size
    count = 0

    for item in passes:
        p = Point(float(item["lon"]), float(item["lat"]))
        if not target_geom.intersects(p):
            continue

        cx, cy = geo_to_pixel(p.x, p.y, view_region.bbox, w, h)
        draw_pass_symbol(img, cx, cy, float(item["azimut"]))
        count += 1

    return count


def _render_region(region: Region, out_root: Path) -> None:
    if not region.einteilung:
        logger.info("%s: keine Einteilung, uebersprungen", region.key)
        return

    gg_geojson_path = DATA_DIR / "gebirgsgruppen" / f"{region.einteilung}.geojson"
    gg_geojson = _load_geojson(gg_geojson_path)
    if not gg_geojson:
        logger.warning("%s: GeoJSON fehlt: %s", region.key, gg_geojson_path)
        return

    gg_yaml_path = CONTENT_DIR / region.key / "gebirgsgruppen.yaml"
    if not gg_yaml_path.exists():
        logger.warning("%s: YAML fehlt: %s", region.key, gg_yaml_path)
        return

    gg_items = _load_yaml(gg_yaml_path)
    nachbarn_by_name = {item["name"]: item.get("nachbarn", []) for item in gg_items}
    own_names = set(nachbarn_by_name)

    all_feat_by_name = _build_feature_lookup(gg_geojson, gg_geojson_path.name)

    features_by_name = {
        feat.get("properties", {}).get("name"): feat
        for feat in gg_geojson.get("features", [])
        if feat.get("properties", {}).get("name")
    }

    valley_names = _load_yaml(CONTENT_DIR / region.key / "taeler.yaml")
    peaks = _load_yaml(CONTENT_DIR / region.key / "gipfel.yaml")
    passes = _load_yaml(CONTENT_DIR / region.key / "paesse.yaml")

    out_dir = out_root / region.key
    out_dir.mkdir(parents=True, exist_ok=True)

    rendered = 0
    skipped = 0

    for group_name in sorted(own_names):
        target_feature = features_by_name.get(group_name)
        if not target_feature:
            logger.warning("%s/%s: kein Polygon gefunden, uebersprungen", region.key, group_name)
            skipped += 1
            continue

        neighbor_features: list[dict] = []
        cross_neighbor_features: list[dict] = []
        neighbor_geoms: list[BaseGeometry] = []

        for nb_name in nachbarn_by_name.get(group_name, []):
            feat = all_feat_by_name.get(nb_name)
            if not feat:
                continue
            geom = shape(feat.get("geometry", feat))
            neighbor_geoms.append(geom)
            if nb_name in own_names:
                neighbor_features.append(feat)
            else:
                cross_neighbor_features.append(feat)

        target_geom = shape(target_feature.get("geometry", target_feature))
        view_bbox = _clip_bbox_for_target(region, target_geom, neighbor_geoms)
        view_size = _size_for_bbox(view_bbox)
        view_region = ViewRegion(key=region.key, bbox=view_bbox, _size=view_size)

        base = Image.new("RGBA", view_size, (0, 0, 0, 0))
        _draw_group_base(
            base,
            view_region,
            target_feature,
            neighbor_features,
            cross_neighbor_features,
        )

        valley_count = _draw_valleys(base, view_region, region, target_geom, valley_names)
        peak_count = _draw_peaks(base, view_region, target_geom, peaks)
        pass_count = _draw_passes(base, view_region, target_geom, passes)

        out_file = out_dir / f"{region.key}_gebirgsgruppe_{_safe_filename(group_name)}.{IMG_EXT}"
        base.save(out_file, format=IMG_EXT.upper(), quality=80)

        logger.info(
            "%s/%s -> %s | taeler=%d gipfel=%d paesse=%d",
            region.key,
            group_name,
            out_file.name,
            valley_count,
            peak_count,
            pass_count,
        )
        rendered += 1

    logger.info("%s: fertig, gerendert=%d, uebersprungen=%d", region.key, rendered, skipped)


def main() -> None:
    parser = argparse.ArgumentParser(description="Gebirgsgruppen-Kontextbilder rendern")
    parser.add_argument(
        "--region",
        choices=["ostalpen", "westalpen"],
        help="Optional nur eine Region rendern",
    )
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    regions = load_regions()
    target_keys = [args.region] if args.region else ["ostalpen", "westalpen"]

    out_root = OUTPUT_DIR / "gebirgsgruppen_kontext"
    out_root.mkdir(parents=True, exist_ok=True)

    for key in target_keys:
        region = regions.get(key)
        if not region:
            logger.warning("Region nicht gefunden: %s", key)
            continue
        _render_region(region, out_root)


if __name__ == "__main__":
    main()
