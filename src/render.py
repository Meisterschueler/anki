"""Stufe 2: Bilder generieren.

Rendert für jede Region:
- Standardlayer (Basemap, Kontext, Einteilung)
- Kartentyp-spezifische Overlays (Tal-Linien, Ringe, Polygone)

Alle Dateien werden in output/images/<region>/ gespeichert.
Das Bildformat wird durch IMG_EXT in src/regions.py gesteuert.
Dateinamen beginnen mit dem Region-Key als Präfix, damit es im
Anki-Mediaordner keine Namenskollisionen gibt.

Usage:
    python -m src.render                          # alle Regionen
    python -m src.render ostalpen                 # nur Ostalpen
    python -m src.render --clean taeler           # Tal-Bilder löschen + neu rendern
    python -m src.render --clean gebirgsgruppen ostalpen  # nur Ostalpen
"""

import argparse
import json
import logging
import re
from pathlib import Path

import yaml
from PIL import Image

from src.cards import (
    render_tal_overlay,
    render_punkt_overlay,
    render_see_back_overlay,
    render_gipfel_back_overlay,
    render_pass_back_overlay,
    render_gebirgsgruppe_back,
    render_einzugsgebiet_overlay,
    render_polygon_overlay,
)
from src.layers import draw_north_arrow, render_basemap, render_einteilung, render_kontext
from src.regions import CONTENT_DIR, DATA_DIR, IMG_EXT, OUTPUT_DIR, Region, load_regions

logger = logging.getLogger(__name__)


def save_image(img: Image.Image, path, quality: int = 80) -> None:
    """PIL Image im konfigurierten Format speichern (siehe IMG_EXT)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    pil_format = IMG_EXT.upper()
    img.save(str(path), format=pil_format, quality=quality)
    logger.info("Gespeichert: %s (%d×%d)", path, img.width, img.height)


def _safe_filename(name: str) -> str:
    """Erzeugt einen sicheren Dateinamen aus einem Namen (identisch zu build.py)."""
    safe = name.lower()
    safe = safe.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
    safe = safe.replace("ß", "ss").replace(" ", "_")
    safe = re.sub(r"[^a-z0-9_\-]", "", safe)
    return safe


def _load_yaml(path: Path) -> list | dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def _ensure_grossgliederung_geojson() -> None:
    """Erzeugt data/gebirgsgruppen/grossgliederung.geojson aus AVE84 + Westalpen.

    Aggregiert die Gebirgsgruppen-Polygone nach Großgliederung (N/Z/S/W/O/SW)
    zu je einem zusammengeführten Feature.
    """
    from shapely.geometry import shape as shapely_shape, mapping
    from shapely.ops import unary_union

    out_path = DATA_DIR / "gebirgsgruppen" / "grossgliederung.geojson"
    if out_path.exists():
        return

    SOURCES = {
        # Großgliederungs-Code → (GeoJSON-Datei, Filter-Key, Filter-Wert, Label)
        "N": ("ave84.geojson", "grossgliederung", "N", "Nördliche Ostalpen"),
        "Z": ("ave84.geojson", "grossgliederung", "Z", "Zentrale Ostalpen"),
        "S": ("ave84.geojson", "grossgliederung", "S", "Südliche Ostalpen"),
        "W": ("ave84.geojson", "grossgliederung", "W", "Westliche Ostalpen"),
        "O": ("alpenkarte_trackfex.geojson", "grossgliederung", "O", "Östliche Westalpen"),
        "SW": ("alpenkarte_trackfex.geojson", "grossgliederung", "SW", "Südwestliche Westalpen"),
    }

    base = DATA_DIR / "gebirgsgruppen"
    cache: dict[str, list] = {}
    features = []

    for code, (filename, key, value, name) in SOURCES.items():
        if filename not in cache:
            path = base / filename
            if not path.exists():
                logger.warning("Datei nicht gefunden: %s", path)
                continue
            with open(path, encoding="utf-8") as f:
                cache[filename] = json.load(f)["features"]

        polys = [
            shapely_shape(feat["geometry"])
            for feat in cache[filename]
            if feat["properties"].get(key) == value
        ]
        if not polys:
            logger.warning("Keine Polygone für %s (%s=%s)", name, key, value)
            continue

        merged = unary_union(polys)
        features.append({
            "type": "Feature",
            "properties": {"name": name, "grossgliederung": code},
            "geometry": mapping(merged),
        })

    geojson = {"type": "FeatureCollection", "features": features}
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(geojson, f, ensure_ascii=False)
    logger.info("Erzeugt: %s (%d Features)", out_path, len(features))


def render_region(region: Region) -> None:
    """Alle Layer für eine Region rendern und speichern."""
    out_dir = OUTPUT_DIR / "images" / region.key
    prefix = region.key

    # Grossgliederung-GeoJSON erzeugen (falls nötig)
    if region.einteilung == "grossgliederung":
        _ensure_grossgliederung_geojson()

    # === Standardlayer ===

    # Basemap (315° — Beleuchtung von NW, Karte Nord-oben)
    basemap_path = out_dir / f"{prefix}_basemap.{IMG_EXT}"
    if not basemap_path.exists():
        logger.info("Rendere Basemap %s …", region.key)
        basemap = render_basemap(region, azimuth=315.0)
        if region.basemap_rotation:
            draw_north_arrow(basemap)
        save_image(basemap, basemap_path)

    # Rotierte Basemap (135° Beleuchtung, dann 180° drehen → Süd-oben,
    # Licht weiterhin von links-oben).  Nur für Regionen mit Rotation.
    if region.basemap_rotation:
        basemap_rot_path = out_dir / f"{prefix}_basemap_rot.{IMG_EXT}"
        if not basemap_rot_path.exists():
            logger.info("Rendere Basemap (rotiert) %s …", region.key)
            basemap_rot = render_basemap(region, azimuth=135.0)
            basemap_rot = basemap_rot.rotate(180)
            draw_north_arrow(basemap_rot, rotated=True)
            save_image(basemap_rot, basemap_rot_path)

    # Kontext-Layer
    kontext_path = out_dir / f"{prefix}_kontext.{IMG_EXT}"
    if not kontext_path.exists():
        logger.info("Rendere Kontext %s …", region.key)
        kontext = render_kontext(region)
        save_image(kontext, kontext_path)

    # Einteilungs-Layer
    einteilung_path = out_dir / f"{prefix}_einteilung.{IMG_EXT}"
    if not einteilung_path.exists():
        einteilung = render_einteilung(region)
        if einteilung:
            logger.info("Rendere Einteilung %s …", region.key)
            save_image(einteilung, einteilung_path)

    # === Kartentyp-Overlays ===

    for kartentyp in region.kartentypen:
        if kartentyp == "taeler":
            _render_taeler(region, out_dir, prefix)
        elif kartentyp == "seen":
            _render_seen(region, out_dir, prefix)
        elif kartentyp == "gipfel":
            _render_gipfel(region, out_dir, prefix)
        elif kartentyp == "paesse":
            _render_paesse(region, out_dir, prefix)
        elif kartentyp == "einzugsgebiete":
            _render_einzugsgebiete(region, out_dir, prefix)
        elif kartentyp == "grossgliederung":
            _render_grossgliederung(region, out_dir, prefix)
        elif kartentyp == "gebirgsgruppen":
            _render_gebirgsgruppen(region, out_dir, prefix)


# ==============================================================
# Kartentyp-spezifisches Rendering
# ==============================================================

def _render_taeler(
    region: Region, out_dir: Path, prefix: str,
) -> None:
    """Rendert Tal-Overlays (rote Umrisslinien)."""
    subdir = "uebersicht" if region.key == "uebersicht" else region.key
    names = _load_yaml(CONTENT_DIR / subdir / "taeler.yaml")
    all_items = _load_yaml(CONTENT_DIR / "taeler.yaml")
    lookup = {t["name"]: t for t in all_items}
    items = [lookup[n] for n in names]

    for item in items:
        name = item["name"]
        fname = f"{prefix}_tal_{_safe_filename(name)}.{IMG_EXT}"
        target = out_dir / fname
        if target.exists():
            continue
        img = render_tal_overlay(region, name)
        if img:
            save_image(img, target)
        else:
            logger.warning("Kein Overlay für Tal '%s'", name)


def _render_seen(
    region: Region, out_dir: Path, prefix: str,
) -> None:
    """Rendert See-Overlays (Ring + Seesymbol, nur Rückseite)."""
    path = CONTENT_DIR / region.key / "seen.yaml"
    items = _load_yaml(path)

    for item in items:
        name = item["name"]
        fname = f"{prefix}_see_{_safe_filename(name)}.{IMG_EXT}"
        target = out_dir / fname
        if target.exists():
            continue
        img = render_see_back_overlay(region, item["lat"], item["lon"])
        save_image(img, target)


def _render_gipfel(
    region: Region, out_dir: Path, prefix: str,
) -> None:
    """Rendert Gipfel-Overlays nur für Gipfel mit Relationen."""
    path = CONTENT_DIR / region.key / "gipfel.yaml"
    items = [item for item in _load_yaml(path) if item.get("relationen")]

    for old_overlay in out_dir.glob(f"{prefix}_gipfel_*.{IMG_EXT}"):
        old_overlay.unlink()

    # Gebirgsgruppen-Polygone laden (für den roten Umriss auf der RS)
    gg_features = {}
    if region.einteilung:
        geojson_path = DATA_DIR / "gebirgsgruppen" / f"{region.einteilung}.geojson"
        if geojson_path.exists():
            with open(geojson_path, encoding="utf-8") as f:
                gg_data = json.load(f)
            for feat in gg_data["features"]:
                gg_features[feat["properties"]["name"]] = feat

    # Gipfel-Lookup für Nachbar-Koordinaten
    gipfel_lookup = {item["name"]: item for item in items}

    for item in items:
        name = item["name"]
        fname = f"{prefix}_gipfel_{_safe_filename(name)}.{IMG_EXT}"
        target = out_dir / fname
        gg_name = item.get("gebirgsgruppe", "")
        gg_feat = gg_features.get(gg_name)
        relationen = item.get("relationen")
        img = render_gipfel_back_overlay(
            region, item["lat"], item["lon"],
            gebirgsgruppe_geojson=gg_feat,
            relationen=relationen,
            gipfel_lookup=gipfel_lookup,
        )
        save_image(img, target)


def _render_paesse(region: Region, out_dir: Path, prefix: str) -> None:
    """Rendert Pass-Overlays (Ring + Passsymbol + Doppelpfeil, nur Rückseite)."""
    path = CONTENT_DIR / region.key / "paesse.yaml"
    items = _load_yaml(path)

    for item in items:
        name = item["name"]
        safe = _safe_filename(name)

        target = out_dir / f"{prefix}_pass_{safe}.{IMG_EXT}"
        if not target.exists():
            img = render_pass_back_overlay(
                region, item["lat"], item["lon"], item["azimut"],
            )
            save_image(img, target)


def _render_gebirgsgruppen(
    region: Region, out_dir: Path, prefix: str,
) -> None:
    """Rendert Gebirgsgruppen-Overlays (nur RS: roter Umriss + blaue Nachbarn)."""
    if not region.einteilung:
        logger.warning("Keine Einteilung für %s — Gebirgsgruppen übersprungen", region.key)
        return
    geojson_path = DATA_DIR / "gebirgsgruppen" / f"{region.einteilung}.geojson"
    if not geojson_path.exists():
        logger.warning("Gebirgsgruppen-GeoJSON nicht vorhanden: %s", geojson_path)
        return
    with open(geojson_path, encoding="utf-8") as f:
        geojson = json.load(f)

    # Feature-Lookup: alle GeoJSON-Dateien zusammenführen
    all_feat_by_name: dict[str, dict] = {
        feat["properties"]["name"]: feat for feat in geojson["features"]
    }
    gg_dir = DATA_DIR / "gebirgsgruppen"
    for gj_path in gg_dir.glob("*.geojson"):
        if gj_path.name == f"{region.einteilung}.geojson":
            continue
        with open(gj_path, encoding="utf-8") as f:
            other = json.load(f)
        for feat in other["features"]:
            n = feat["properties"]["name"]
            if n not in all_feat_by_name:
                all_feat_by_name[n] = feat

    # Nachbarn aus YAML laden
    yaml_path = CONTENT_DIR / region.key / "gebirgsgruppen.yaml"
    yaml_items = _load_yaml(yaml_path) if yaml_path.exists() else []
    nachbarn_by_name: dict[str, list[str]] = {
        item["name"]: item.get("nachbarn", []) for item in yaml_items
    }
    # Eigene Gruppen = im YAML definiert → durchgezogen; Rest → gestrichelt
    own_names = set(nachbarn_by_name.keys())

    for feature in geojson["features"]:
        name = feature["properties"]["name"]
        # Nur Features rendern, die im YAML der Region definiert sind
        if nachbarn_by_name and name not in nachbarn_by_name:
            continue
        safe = _safe_filename(name)

        back_path = out_dir / f"{prefix}_gebirgsgruppe_{safe}.{IMG_EXT}"
        if not back_path.exists():
            # Nachbar-Features: eigene Region (durchgezogen) vs. andere (gestrichelt)
            neighbor_names = nachbarn_by_name.get(name, [])
            neighbor_features = []
            cross_neighbor_features = []
            for n in neighbor_names:
                feat = all_feat_by_name.get(n)
                if feat is None:
                    continue
                if n in own_names:
                    neighbor_features.append(feat)
                else:
                    cross_neighbor_features.append(feat)
            img = render_gebirgsgruppe_back(
                region, feature,
                neighbor_features=neighbor_features,
                cross_neighbor_features=cross_neighbor_features,
            )
            if img:
                save_image(img, back_path)
            else:
                logger.warning("Kein Overlay für Gebirgsgruppe '%s'", name)


def _render_einzugsgebiete(
    region: Region, out_dir: Path, prefix: str,
) -> None:
    """Rendert Einzugsgebiets-Polygone aus HydroBASINS Level 08.

    Übersicht: Haupteinzugsgebiete via MAIN_BAS-ID.
    Subdecks: Sub-Einzugsgebiete via River-Crossing + Upstream-Traversierung.
    """
    import geopandas as gpd
    from shapely.geometry import box, mapping, shape as shapely_shape
    from shapely.ops import unary_union

    # MAIN_BAS-IDs der 5 alpinen Haupteinzugsgebiete (nur für Übersicht)
    RIVER_MAIN_BAS = {
        "Rhein":  2080023010,
        "Donau":  2080008490,
        "Rhône":  2080016510,
        "Po":     2080013010,
        "Etsch":  2080012980,
    }

    # YAML laden und prüfen, ob überhaupt Overlays fehlen
    yaml_path = CONTENT_DIR / region.key / "einzugsgebiete.yaml"
    if not yaml_path.exists():
        logger.warning("Keine einzugsgebiete.yaml für %s", region.key)
        return
    items = _load_yaml(yaml_path)

    missing = [
        item for item in items
        if not (out_dir / f"{prefix}_einzugsgebiet_{_safe_filename(item['name'])}.{IMG_EXT}").exists()
    ]
    if not missing:
        return

    shp_path = DATA_DIR / "hydrobasins" / "hybas_eu_lev08_v1c.shp"
    if not shp_path.exists():
        logger.warning("HydroBASINS nicht vorhanden: %s", shp_path)
        return

    logger.info("Lade HydroBASINS …")
    shp = gpd.read_file(shp_path)

    # Auf erweiterten Alpenraum clippen (Performance)
    alps_box = box(region.bbox.west - 2, region.bbox.south - 2,
                   region.bbox.east + 2, region.bbox.north + 2)
    shp = shp[shp.intersects(alps_box)]

    # Flussdaten für River-Crossing laden (nur einmal)
    from src.layers import load_geojson
    rivers_gj = load_geojson(DATA_DIR / "osm" / "alpen_rivers.geojson")

    # Region-BBox als Clip-Polygon (für Sub-Einzugsgebiete)
    region_box = box(region.bbox.west, region.bbox.south,
                     region.bbox.east, region.bbox.north)

    for item in missing:
        name = item["name"]
        safe = _safe_filename(name)
        fname = f"{prefix}_einzugsgebiet_{safe}.{IMG_EXT}"
        target = out_dir / fname

        # Methode 1: MAIN_BAS-Lookup (Übersicht / Hauptflüsse)
        main_bas_id = RIVER_MAIN_BAS.get(name)
        if main_bas_id is not None:
            basins = shp[shp["MAIN_BAS"] == main_bas_id]
            if basins.empty:
                logger.warning("Keine HydroBASINS-Polygone für '%s'", name)
                continue
            merged = unary_union(basins.geometry)
        else:
            # Methode 2: River-Crossing + Upstream (Subdecks)
            osm_river = item.get("osm_river", name)
            merged = _resolve_catchment_by_river(
                shp, rivers_gj, osm_river, region_box,
            )
            if merged is None:
                logger.warning("Kein Einzugsgebiet für '%s' (Fluss: %s)", name, osm_river)
                continue

        geojson_geom = mapping(merged)

        # Flusslinie aus OSM-Daten laden und räumlich auf Einzugsgebiet clippen
        # (filtert gleichnamige Flüsse in anderen Regionen, z.B. L'Arc/Provence)
        osm_river = item.get("osm_river", name)
        river_features = _find_river_features(name, osm_river)
        river_features = _clip_river_to_catchment(river_features, merged)

        img = render_einzugsgebiet_overlay(region, geojson_geom, river_features)
        if img:
            save_image(img, target)
        else:
            logger.warning("Kein Overlay für Einzugsgebiet '%s'", name)


def _resolve_catchment_by_river(
    shp, rivers_gj: dict | None, osm_river_name: str, clip_box,
):
    """Ermittelt Einzugsgebiet via River-Crossing + Upstream-Traversierung.

    1. OSM-Flusslinie finden
    2. Buffer um Flusslinie → gekreuzte HydroBASINS finden
    3. Upstream-Traversierung über NEXT_DOWN
    4. Clip auf Region-BBox
    """
    from shapely.geometry import shape as shapely_shape
    from shapely.ops import unary_union

    if not rivers_gj:
        return None

    # Flusslinie finden
    feats = [f for f in rivers_gj["features"]
             if f.get("properties", {}).get("name") == osm_river_name]
    if not feats:
        logger.warning("OSM-Fluss '%s' nicht gefunden", osm_river_name)
        return None

    lines = [shapely_shape(f["geometry"]) for f in feats]
    river_geom = unary_union(lines)

    # Buffer ≈ 1km um Flusslinie
    river_buf = river_geom.buffer(0.01)

    # Gekreuzte Basins
    crossed = shp[shp.intersects(river_buf)]
    if crossed.empty:
        return None

    # Spine-Algorithmus: NEXT_DOWN-Kette durch ALLE Basins verfolgen
    # (nicht nur gekreuzte), um Lücken bei engen Tälern zu überbrücken.
    crossed_ids = set(crossed["HYBAS_ID"])
    crossed_map = {row["HYBAS_ID"]: row for _, row in crossed.iterrows()}

    # NEXT_DOWN- und UP_AREA-Lookup für ALLE Basins im Shapefile
    all_nextdown = dict(zip(shp["HYBAS_ID"], shp["NEXT_DOWN"]))
    all_up_area = dict(zip(shp["HYBAS_ID"], shp["UP_AREA"]))

    # Best-Spine: gekreuztes Basin finden, dessen NEXT_DOWN-Kette die
    # meisten anderen gekreuzten Basins durchläuft.
    # Spine stoppt wenn UP_AREA sprunghaft ansteigt (Eintritt in größeres
    # Flusssystem, z.B. Mur → Drau, Durance → Rhône). Schwelle: 2× des
    # bisherigen Maximums, erst aktiv nach ≥2 gekreuzten Basins auf der Spine.
    best_spine = None
    best_count = 0
    for candidate in crossed_ids:
        sp = []
        cur = candidate
        vis = set()
        max_crossed_up = 0.0
        n_crossed = 0
        for _ in range(500):
            if cur in vis or cur == 0:
                break
            up = all_up_area.get(cur, 0)
            if n_crossed >= 2 and up > max_crossed_up * 2:
                break
            sp.append(cur)
            vis.add(cur)
            if cur in crossed_ids:
                n_crossed += 1
                max_crossed_up = max(max_crossed_up, up)
            cur = all_nextdown.get(cur, 0)
        count = sum(1 for s in sp if s in crossed_ids)
        if count > best_count:
            best_count = count
            best_spine = sp
    spine = best_spine or [next(iter(crossed_ids))]

    # Letzte gekreuzte Basin-Position auf der Spine finden
    last_crossed_idx = -1
    for i, sid in enumerate(spine):
        if sid in crossed_ids:
            last_crossed_idx = i

    # Spine-Basins vom Anfang bis zum letzten gekreuzten behalten
    if last_crossed_idx >= 0:
        chain_ids = set(spine[:last_crossed_idx + 1])
    else:
        chain_ids = set(spine[:1])

    # Gekreuzte Basins einschließen, die in die Kette münden (Zuflüsse)
    changed = True
    while changed:
        changed = False
        for cid, row in crossed_map.items():
            if cid not in chain_ids and row["NEXT_DOWN"] in chain_ids:
                chain_ids.add(cid)
                changed = True

    # Upstream-Traversierung ab ALLEN Ketten-Basins
    all_ids = set(chain_ids)
    frontier = set(chain_ids)
    for _ in range(20):
        upstream = shp[shp["NEXT_DOWN"].isin(frontier) & ~shp["HYBAS_ID"].isin(all_ids)]
        if upstream.empty:
            break
        new_ids = set(upstream["HYBAS_ID"])
        all_ids.update(new_ids)
        frontier = new_ids

    # Alle Basins zusammenführen und auf Region-BBox clippen
    total = shp[shp["HYBAS_ID"].isin(all_ids)]
    merged = unary_union(total.geometry)
    clipped = merged.intersection(clip_box)

    if clipped.is_empty:
        return None
    return clipped


# Mapping: Einzugsgebiet-Name → OSM-Name(n) im Fluss-GeoJSON
_RIVER_OSM_NAMES: dict[str, list[str]] = {
    "Rhein": ["Rhein"],
    "Donau": ["Donau", "Danube"],
    "Rhône": ["Le Rhône"],
    "Po": ["Po", "Fiume Po"],
    "Etsch": ["Etsch", "Adige", "Etsch - Adige", "Adige - Etsch", "Fiume Adige"],
}


def _clip_river_to_catchment(
    river_features: list[dict], catchment_geom,
) -> list[dict]:
    """Behält nur Fluss-Features, die das Einzugsgebiet-Polygon schneiden."""
    if not river_features or catchment_geom is None:
        return river_features
    from shapely.geometry import shape as shapely_shape, mapping
    result = []
    for feat in river_features:
        river_geom = shapely_shape(feat["geometry"])
        if river_geom.intersects(catchment_geom):
            result.append(feat)
    return result


def _find_river_features(einzugsgebiet_name: str, osm_river: str | None = None) -> list[dict]:
    """Findet OSM-Fluss-Features passend zum Einzugsgebiet-Namen."""
    from src.layers import load_geojson

    geojson = load_geojson(DATA_DIR / "osm" / "alpen_rivers.geojson")
    if not geojson:
        return []

    # 1. Erst _RIVER_OSM_NAMES probieren (Übersicht-Kompatibilität)
    osm_names = _RIVER_OSM_NAMES.get(einzugsgebiet_name)
    if osm_names is None and osm_river:
        osm_names = [osm_river]
    if osm_names is None:
        osm_names = [einzugsgebiet_name]

    matches = []
    for feat in geojson["features"]:
        name = feat.get("properties", {}).get("name", "")
        if name in osm_names:
            matches.append(feat)

    if not matches:
        logger.warning("Keine OSM-Flusslinie für '%s' (gesucht: %s)", einzugsgebiet_name, osm_names)

    return matches


def _render_grossgliederung(
    region: Region, out_dir: Path, prefix: str,
) -> None:
    """Rendert Großgliederungs-Polygone.

    Ostalpen: aggregierte AVE84-Bereiche nach grossgliederung-Code (N/Z/S/W).
    Westalpen: aggregierte SOIUSA SZ nach SR-Feld (Settore/Sektor).
    """
    from shapely.geometry import shape as shapely_shape, mapping
    from shapely.ops import unary_union

    # Ostalpen: Name → AVE84-grossgliederung-Code
    OSTALPEN_CODE = {
        "Nördliche Ostalpen": "N",
        "Zentrale Ostalpen": "Z",
        "Südliche Ostalpen": "S",
        "Westliche Ostalpen": "W",
    }

    # Westalpen: Name → SOIUSA SR-Feld
    WESTALPEN_SR = {
        "Östliche Westalpen": "Alpi Nord-occidentali",
        "Südwestliche Westalpen": "Alpi Sud-occidentali",
    }

    # Daten laden
    ave84_path = DATA_DIR / "gebirgsgruppen" / "ave84.geojson"
    soiusa_path = DATA_DIR / "gebirgsgruppen" / "westalpen_soiusa_sz.geojson"

    ave84_features = []
    if ave84_path.exists():
        with open(ave84_path, encoding="utf-8") as f:
            ave84_features = json.load(f)["features"]

    soiusa_features = []
    if soiusa_path.exists():
        with open(soiusa_path, encoding="utf-8") as f:
            soiusa_features = json.load(f)["features"]

    path = CONTENT_DIR / "uebersicht" / "grossgliederung.yaml"
    data = _load_yaml(path)

    for section_key in ("ostalpen", "westalpen"):
        section = data.get(section_key, [])
        for item in section:
            name = item["name"]
            safe = _safe_filename(name)
            fname = f"{prefix}_grossgliederung_{safe}.{IMG_EXT}"
            target = out_dir / fname
            if target.exists():
                continue

            polys = []

            if name in OSTALPEN_CODE:
                code = OSTALPEN_CODE[name]
                for feature in ave84_features:
                    if feature["properties"].get("grossgliederung") == code:
                        polys.append(shapely_shape(feature["geometry"]))
            elif name in WESTALPEN_SR:
                sr = WESTALPEN_SR[name]
                for feature in soiusa_features:
                    if feature["properties"].get("SR") == sr:
                        polys.append(shapely_shape(feature["geometry"]))
            else:
                logger.warning("Kein Mapping für Grossgliederung '%s'", name)
                continue

            if not polys:
                logger.warning("Keine Polygone für Grossgliederung '%s'", name)
                continue

            merged = unary_union(polys)
            geojson_geom = mapping(merged)

            img = render_polygon_overlay(region, geojson_geom)
            if img:
                save_image(img, target)
            else:
                logger.warning("Kein Overlay für Grossgliederung '%s'", name)


# Mapping Kartentyp → Dateinamens-Glob (Singular-Präfix in Dateinamen)
_CLEAN_GLOBS: dict[str, str] = {
    "taeler":          "*_tal_*",
    "seen":            "*_see_*",
    "gipfel":          "*_gipfel_*",
    "paesse":          "*_pass_*",
    "gebirgsgruppen":  "*_gebirgsgruppe_*",
    "einzugsgebiete":  "*_einzugsgebiet_*",
    "grossgliederung": "*_grossgliederung_*",
    "basemap":         "*_basemap*",
    "kontext":         "*_kontext.*",
    "einteilung":      "*_einteilung.*",
}


def _clean_kartentypen(typen: list[str], regions: list[str]) -> None:
    """Löscht generierte Bilder für die angegebenen Kartentypen."""
    for typ in typen:
        if typ not in _CLEAN_GLOBS:
            logger.error(
                "Unbekannter Kartentyp: %s (gültig: %s)",
                typ, ", ".join(sorted(_CLEAN_GLOBS)),
            )
            continue
        pattern = _CLEAN_GLOBS[typ]
        for region_key in regions:
            img_dir = OUTPUT_DIR / "images" / region_key
            if not img_dir.exists():
                continue
            deleted = 0
            for f in img_dir.glob(pattern):
                f.unlink()
                deleted += 1
            if deleted:
                logger.info("%d %s-Bilder gelöscht in %s", deleted, typ, region_key)


def main() -> None:
    parser = argparse.ArgumentParser(description="Bilder generieren (Stufe 2).")
    parser.add_argument(
        "regions", nargs="*",
        help="Region(en) rendern (leer = alle)",
    )
    parser.add_argument(
        "--clean", nargs="+", metavar="TYP",
        help="Generierte Bilder für diese Kartentypen löschen vor dem Rendern. "
             "Gültige Typen: taeler, seen, gipfel, paesse, gebirgsgruppen, "
             "einzugsgebiete, grossgliederung, basemap, kontext, einteilung",
    )
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    all_regions = load_regions()

    targets = args.regions if args.regions else list(all_regions.keys())

    if args.clean:
        _clean_kartentypen(args.clean, targets)

    for key in targets:
        if key not in all_regions:
            logger.error("Unbekannte Region: %s (verfügbar: %s)", key, ", ".join(all_regions))
            continue
        render_region(all_regions[key])

    logger.info("Rendering abgeschlossen.")


if __name__ == "__main__":
    main()
