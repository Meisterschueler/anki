"""Stufe 1: Quelldaten herunterladen.

Downloads:
- Copernicus GLO-30 DEM (1 arc-second, ~30 m) von AWS Open Data
- OSM-Features (Flüsse, Seen, Grenzen, Täler) via Overpass API
- Gebirgsgruppen-Polygone via Overpass API (je Region)
- Alpenkarte-Gebirgsgruppen (106 Gruppen, Pechristener) von trackfex.de
- HydroBASINS Level 08 Europe von hydrosheds.org

Usage:
    python -m src.acquire                   # alles herunterladen
    python -m src.acquire --dem             # nur DEM
    python -m src.acquire --osm             # nur OSM
    python -m src.acquire --gebirgsgruppen  # nur Gebirgsgruppen
    python -m src.acquire --alpenkarte      # nur Alpenkarte (106 Gruppen)
"""

import argparse
import io
import json
import logging
import time
import zipfile
from pathlib import Path

import yaml
import requests

from src.regions import CONTENT_DIR, DATA_DIR, BBox, get_alpen_bbox, load_regions

logger = logging.getLogger(__name__)

GLO30_BASE_URL = (
    "https://copernicus-dem-30m.s3.eu-central-1.amazonaws.com"
)
OVERPASS_URL = "https://overpass-api.de/api/interpreter"
OVERPASS_PAUSE = 10  # Sekunden Pause zwischen Queries, um Rate Limits zu vermeiden
HYDROBASINS_URL = "https://data.hydrosheds.org/file/HydroBASINS/standard/hybas_eu_lev08_v1c.zip"
HYDROBASINS_FILE = "hybas_eu_lev08_v1c.shp"

ALPENKARTE_URL = "https://www.trackfex.de/gpx/alpenkarte4.geojson"
ALPENKARTE_FILE = "alpenkarte_trackfex.geojson"

# Namenskorrekturen: Trackfex popup_text → projektinterne Schreibweise.
# Ostalpen: AVE84-Konvention, Westalpen: Boulaz/Höhne, Fallback: Wikipedia.
# Maßgeblich sind die Namen in content/{ostalpen,westalpen}/gebirgsgruppen.yaml.
_ALPENKARTE_NAME_CORRECTIONS: dict[str, str] = {
    # Tippfehler in der Quelle
    "Chablis-Alpen": "Chablais-Alpen",
    "Tuner Alpen": "Tuxer Alpen",
    "Loserer und Leoganger Steinberge": "Loferer und Leoganger Steinberge",
    "Kitzbühler Alpen": "Kitzbüheler Alpen",
    # AVE84-Schreibweise (Ostalpen)
    "Bergamasker-Alpen": "Bergamasker Alpen",
    "Bregenzerwald-Gebirge": "Bregenzerwaldgebirge",
    "Gardasee-Berge": "Gardaseeberge",
    "Plessuralpen": "Plessur-Alpen",
    "Platta-Gruppe": "Plattagruppe",
    "Samnaun-Gruppe": "Samnaungruppe",
    "Sesvenna-Gruppe": "Sesvennagruppe",
    "Sobretta-Gavia-Gebirge": "Sobretta-Gavia-Gruppe",
    "Rax-Schneeberggruppe": "Rax-Schneeberg-Gruppe",
    "Wetterstein und Mieminger Gebirge": "Wettersteingebirge und Mieminger Kette",
    "Brandenberger Alpen": "Brandenberger Alpen (Rofangebirge)",
    # Boulaz/Höhne-Schreibweise (Westalpen)
    "Tambo-Gruppe": "Tambogruppe",
    "Vanoise-Massiv": "Vanoise",
    "Pelvoux-Gruppe": "Pelvoux",
}


# ---------------------------------------------------------------------------
# Copernicus GLO-30 DEM (1 arc-second, ~30 m)
# ---------------------------------------------------------------------------

def _glo30_tile_name(lat: int, lon: int) -> str:
    """Erzeugt den Copernicus-GLO-30-Tile-Namen für eine 1°×1°-Zelle.

    Args:
        lat: Ganzzahliger Breitengrad (Süd-West-Ecke der Zelle).
        lon: Ganzzahliger Längengrad (Süd-West-Ecke der Zelle).
    """
    ns = "N" if lat >= 0 else "S"
    ew = "E" if lon >= 0 else "W"
    return f"Copernicus_DSM_COG_10_{ns}{abs(lat):02d}_00_{ew}{abs(lon):03d}_00_DEM"


def glo30_tiles_for_bbox(bbox: BBox) -> list[tuple[int, int]]:
    """Berechnet die GLO-30-Tile-Koordinaten (lat, lon) für eine Bounding Box.

    Jedes Tile deckt 1°×1° ab.  Die Koordinaten bezeichnen die SW-Ecke.
    """
    import math
    lat_min = int(math.floor(bbox.south))
    lat_max = int(math.floor(bbox.north))
    lon_min = int(math.floor(bbox.west))
    lon_max = int(math.floor(bbox.east))
    return [
        (lat, lon)
        for lat in range(lat_min, lat_max + 1)
        for lon in range(lon_min, lon_max + 1)
    ]


def download_glo30_tile(lat: int, lon: int, dest_dir: Path) -> Path | None:
    """Lädt ein Copernicus-GLO-30-Tile (1°×1°, ~30 m) von AWS Open Data."""
    tile_name = _glo30_tile_name(lat, lon)
    tif_path = dest_dir / f"{tile_name}.tif"

    if tif_path.exists():
        logger.info("GLO-30 Tile %s bereits vorhanden, überspringe.", tile_name)
        return tif_path

    url = f"{GLO30_BASE_URL}/{tile_name}/{tile_name}.tif"
    logger.info("Lade GLO-30 Tile %s ...", tile_name)

    response = requests.get(url, timeout=120, stream=True)
    if response.status_code == 404:
        logger.warning("GLO-30 Tile %s nicht verfügbar (404), vermutlich Meer.", tile_name)
        return None
    response.raise_for_status()

    # Streaming-Download, da GLO-30-Tiles bis zu ~25 MB groß sein können
    with open(tif_path, "wb") as f:
        for chunk in response.iter_content(chunk_size=1024 * 1024):
            f.write(chunk)

    size_mb = tif_path.stat().st_size / (1024 * 1024)
    logger.info("GLO-30 Tile %s gespeichert: %.1f MB", tile_name, size_mb)
    return tif_path


def acquire_dem() -> None:
    """Lädt alle benötigten Copernicus-GLO-30-Tiles für den Alpenraum."""
    dem_dir = DATA_DIR / "dem"
    dem_dir.mkdir(parents=True, exist_ok=True)

    bbox = get_alpen_bbox()
    tiles = glo30_tiles_for_bbox(bbox)
    logger.info("Benötigte GLO-30-Tiles für BBox %s: %d Tiles", bbox, len(tiles))

    downloaded = []
    for lat, lon in tiles:
        path = download_glo30_tile(lat, lon, dem_dir)
        if path:
            downloaded.append(path)

    logger.info("DEM-Download abgeschlossen: %d GLO-30-Tiles.", len(downloaded))


# ---------------------------------------------------------------------------
# OSM via Overpass API
# ---------------------------------------------------------------------------

OVERPASS_QUERIES = {
    "rivers": """
[out:json][timeout:600][bbox:{bbox}];
(
  relation["waterway"="river"];
);
out geom;
""",
    "lakes": """
[out:json][timeout:300][bbox:{bbox}];
(
  way["natural"="water"]["water"="lake"];
  relation["natural"="water"]["water"="lake"];
  way["natural"="water"]["water"="reservoir"];
  relation["natural"="water"]["water"="reservoir"];
);
out geom;
""",
    "borders": """
[out:json][timeout:300][bbox:{bbox}];
relation["admin_level"="2"]["boundary"="administrative"];
out geom;
""",
    "valleys": """
[out:json][timeout:300][bbox:{bbox}];
(
  relation["natural"="valley"];
  way["natural"="valley"];
);
out geom;
""",
}


def query_overpass(query: str) -> dict:
    """Führt eine Overpass-Abfrage aus und gibt die JSON-Antwort zurück."""
    logger.debug("Overpass-Query: %s", query[:100])
    response = requests.post(
        OVERPASS_URL,
        data={"data": query},
        timeout=660,
    )
    response.raise_for_status()
    return response.json()


def overpass_to_geojson(data: dict) -> dict:
    """Konvertiert Overpass-JSON (out geom) in GeoJSON FeatureCollection.

    Unterstützt Nodes (Point), Ways (LineString) und Relations (MultiLineString/MultiPolygon).
    """
    features = []
    for element in data.get("elements", []):
        props = dict(element.get("tags", {}))
        props["osm_id"] = element["id"]
        props["osm_type"] = element["type"]

        geom = None
        if element["type"] == "node":
            geom = {
                "type": "Point",
                "coordinates": [element["lon"], element["lat"]],
            }
        elif element["type"] == "way" and "geometry" in element:
            coords = [[p["lon"], p["lat"]] for p in element["geometry"]]
            geom = {"type": "LineString", "coordinates": coords}
        elif element["type"] == "relation" and "members" in element:
            lines = []
            for member in element["members"]:
                if member.get("type") == "way" and "geometry" in member:
                    coords = [[p["lon"], p["lat"]] for p in member["geometry"]]
                    if len(coords) >= 2:
                        lines.append(coords)
            if lines:
                geom = {"type": "MultiLineString", "coordinates": lines}

        if geom:
            features.append({
                "type": "Feature",
                "properties": props,
                "geometry": geom,
            })

    return {"type": "FeatureCollection", "features": features}


def acquire_osm() -> None:
    """Lädt OSM-Daten via Overpass API als GeoJSON."""
    osm_dir = DATA_DIR / "osm"
    osm_dir.mkdir(parents=True, exist_ok=True)

    bbox = get_alpen_bbox()
    bbox_str = bbox.overpass_str()

    for name, query_template in OVERPASS_QUERIES.items():
        output_path = osm_dir / f"alpen_{name}.geojson"

        if output_path.exists():
            logger.info("OSM %s bereits vorhanden, überspringe.", name)
            continue

        query = query_template.strip().replace("{bbox}", bbox_str)
        logger.info("Lade OSM %s via Overpass ...", name)

        raw = query_overpass(query)
        geojson = overpass_to_geojson(raw)

        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(geojson, f, ensure_ascii=False)

        feature_count = len(geojson["features"])
        logger.info("OSM %s: %d Features → %s", name, feature_count, output_path)

        # Pause zwischen Queries
        time.sleep(OVERPASS_PAUSE)

    logger.info("OSM-Download abgeschlossen.")


# ---------------------------------------------------------------------------
# AVE84 Gebirgsgruppen
# ---------------------------------------------------------------------------

def load_gebirgsgruppen_yaml(region_key: str = "ostalpen") -> list[dict]:
    """Lädt die Gebirgsgruppen-Definition aus content/<region>/gebirgsgruppen.yaml.

    Normalisiert osm_relation_id (Einzelwert) und osm_relation_ids (Liste)
    zu einem einheitlichen Key 'osm_relation_ids' (immer Liste).

    Returns: Liste von Dicts mit keys: name, osm_relation_ids, grossgliederung.
    """
    path = CONTENT_DIR / region_key / "gebirgsgruppen.yaml"
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f)
    for g in data:
        if "osm_relation_ids" in g:
            pass  # bereits Liste
        elif "osm_relation_id" in g:
            g["osm_relation_ids"] = [g.pop("osm_relation_id")]
        else:
            g["osm_relation_ids"] = []
    return data


def _build_ave84_query(relation_ids: list[int]) -> str:
    """Erzeugt eine Overpass-Query, die alle Relationen auf einmal abfragt."""
    id_filter = ",".join(str(rid) for rid in relation_ids)
    return (
        "[out:json][timeout:600];\n"
        f"(\n  relation(id:{id_filter});\n);\n"
        "out geom;\n"
    )


def _assemble_rings(ways: list[list[list[float]]]) -> list[list[list[float]]]:
    """Setzt eine Liste von Way-Koordinaten zu geschlossenen Ringen zusammen.

    Jeder Way ist eine Liste von [lon, lat]. Aufeinanderfolgende Ways werden
    am passenden Endpunkt verbunden, bis ein geschlossener Ring entsteht.

    Returns: Liste geschlossener Ringe (jeder Ring = Liste von [lon, lat]).
    """
    if not ways:
        return []

    # Kopien anlegen, damit wir sie verbrauchen können
    remaining = [list(w) for w in ways]
    rings = []

    while remaining:
        ring = remaining.pop(0)
        changed = True
        while changed and (ring[0] != ring[-1] or len(ring) < 4):
            changed = False
            end = ring[-1]
            for i, way in enumerate(remaining):
                if way[0] == end:
                    ring.extend(way[1:])
                    remaining.pop(i)
                    changed = True
                    break
                elif way[-1] == end:
                    ring.extend(reversed(way[:-1]))
                    remaining.pop(i)
                    changed = True
                    break
            if not changed:
                start = ring[0]
                for i, way in enumerate(remaining):
                    if way[-1] == start:
                        ring = way[:-1] + ring
                        remaining.pop(i)
                        changed = True
                        break
                    elif way[0] == start:
                        ring = list(reversed(way[1:])) + ring
                        remaining.pop(i)
                        changed = True
                        break

        # Ring schließen falls nötig
        if ring[0] != ring[-1]:
            ring.append(ring[0])
        if len(ring) >= 4:
            rings.append(ring)

    return rings


def _relation_to_polygon(element: dict) -> dict | None:
    """Konvertiert ein Overpass-Relations-Element in ein GeoJSON-Polygon/MultiPolygon.

    Extrahiert 'outer'-Ringe und assembliert sie zu Polygonen.
    """
    members = element.get("members", [])

    outer_ways = []
    for member in members:
        role = member.get("role", "")
        if member.get("type") == "way" and role in ("outer", ""):
            if "geometry" in member:
                coords = [[p["lon"], p["lat"]] for p in member["geometry"]]
                if len(coords) >= 2:
                    outer_ways.append(coords)

    if not outer_ways:
        return None

    rings = _assemble_rings(outer_ways)
    if not rings:
        return None

    if len(rings) == 1:
        return {"type": "Polygon", "coordinates": rings}
    else:
        return {"type": "MultiPolygon", "coordinates": [[r] for r in rings]}


def _merge_polygons(geom_a: dict, geom_b: dict) -> dict:
    """Zwei Polygon/MultiPolygon-Geometrien zusammenführen (mit unary_union)."""
    from shapely.geometry import shape as shapely_shape, mapping
    from shapely.ops import unary_union
    merged = unary_union([shapely_shape(geom_a), shapely_shape(geom_b)])
    return mapping(merged)


def overpass_to_ave84_geojson(
    data: dict,
    gruppen: list[dict],
) -> dict:
    """Konvertiert Overpass-Relations-Daten in ein AVE84-GeoJSON.

    Unterstützt Gruppen mit mehreren OSM-Relationen (osm_relation_ids).
    Jedes Feature bekommt Properties: name, grossgliederung.
    """
    # Mapping: OSM-ID → Liste von Gruppen-Infos (eine ID kann nur zu einer Gruppe gehören)
    id_to_info = {}
    for g in gruppen:
        for rid in g["osm_relation_ids"]:
            id_to_info[rid] = g

    # Polygone pro Relation extrahieren
    relation_polygons: dict[int, dict] = {}
    for element in data.get("elements", []):
        if element["type"] != "relation":
            continue
        osm_id = element["id"]
        if osm_id not in id_to_info:
            continue
        geom = _relation_to_polygon(element)
        if geom:
            relation_polygons[osm_id] = geom

    # Pro Gruppe: alle Relationen zusammenführen
    features = []
    for g in gruppen:
        polys = [relation_polygons[rid] for rid in g["osm_relation_ids"]
                 if rid in relation_polygons]
        if not polys:
            for rid in g["osm_relation_ids"]:
                if rid not in relation_polygons:
                    logger.warning(
                        "Keine Polygon-Geometrie für %s (OSM %d)",
                        g["name"], rid,
                    )
            continue

        geom = polys[0]
        for p in polys[1:]:
            geom = _merge_polygons(geom, p)

        features.append({
            "type": "Feature",
            "properties": {
                "name": g["name"],
                "grossgliederung": g["grossgliederung"],
            },
            "geometry": geom,
        })

    return {"type": "FeatureCollection", "features": features}


def acquire_gebirgsgruppen(region_key: str) -> None:
    """Lädt Gebirgsgruppen-Polygone für eine Region via Overpass API.

    Das Ausgabe-GeoJSON wird nach dem Einteilungs-System der Region benannt
    (z.B. ave84.geojson).
    """
    regions = load_regions()
    region = regions.get(region_key)
    if not region or not region.einteilung:
        return

    out_dir = DATA_DIR / "gebirgsgruppen"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{region.einteilung}.geojson"

    if out_path.exists():
        logger.info("Gebirgsgruppen-Daten vorhanden: %s", out_path)
        return

    gruppen = load_gebirgsgruppen_yaml(region_key)
    relation_ids = [rid for g in gruppen for rid in g["osm_relation_ids"]]
    if not relation_ids:
        logger.warning("Keine OSM-Relations für %s", region_key)
        return

    logger.info(
        "Lade %d Gebirgsgruppen für %s (%d Relationen) via Overpass ...",
        len(gruppen), region_key, len(relation_ids),
    )

    query = _build_ave84_query(relation_ids)
    raw = query_overpass(query)
    geojson = overpass_to_ave84_geojson(raw, gruppen)

    n_features = len(geojson["features"])
    n_expected = len(gruppen)
    if n_features < n_expected:
        received_names = {f["properties"]["name"] for f in geojson["features"]}
        for g in gruppen:
            if g["name"] not in received_names:
                ids = g["osm_relation_ids"]
                logger.warning("Kein Polygon erhalten: %s (OSM %s)", g["name"], ids)

    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(geojson, f, ensure_ascii=False)

    logger.info(
        "%s: %d/%d Gebirgsgruppen → %s",
        region_key, n_features, n_expected, out_path,
    )


def acquire_all_gebirgsgruppen() -> None:
    """Lädt Gebirgsgruppen-Polygone für alle Regionen mit Einteilung."""
    for key, region in load_regions().items():
        if region.einteilung:
            acquire_gebirgsgruppen(key)


# ---------------------------------------------------------------------------
# Alpenkarte Trackfex (106 Gebirgsgruppen, alle Alpen)
# ---------------------------------------------------------------------------


def _clean_alpenkarte(raw_geojson: dict) -> dict:
    """Bereinigt die Trackfex-GeoJSON: popup_text → name, Style-Properties entfernen,
    Namenskorrekturen anwenden (Wikipedia-kanonische Schreibweise),
    grossgliederung aus den YAML-Definitionen ergänzen.
    """
    # Grossgliederung aus content/{ostalpen,westalpen}/gebirgsgruppen.yaml laden
    grossgliederung_map: dict[str, str] = {}
    for region_key in ("ostalpen", "westalpen"):
        yaml_path = CONTENT_DIR / region_key / "gebirgsgruppen.yaml"
        if yaml_path.exists():
            with open(yaml_path, encoding="utf-8") as f:
                for g in yaml.safe_load(f):
                    grossgliederung_map[g["name"]] = g["grossgliederung"]

    features = []
    for ft in raw_geojson["features"]:
        raw_name = ft["properties"]["popup_text"]
        name = _ALPENKARTE_NAME_CORRECTIONS.get(raw_name, raw_name)
        props: dict[str, str] = {"name": name}
        gl = grossgliederung_map.get(name)
        if gl:
            props["grossgliederung"] = gl
        features.append({
            "type": "Feature",
            "properties": props,
            "geometry": ft["geometry"],
        })
    return {"type": "FeatureCollection", "features": features}


def acquire_alpenkarte() -> None:
    """Lädt die Alpenkarte (106 Gebirgsgruppen) von trackfex.de
    und bereinigt Namen nach Wikipedia-Schreibweise.
    """
    out_dir = DATA_DIR / "gebirgsgruppen"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / ALPENKARTE_FILE

    if out_path.exists():
        logger.info("Alpenkarte bereits vorhanden: %s", out_path)
        return

    logger.info("Lade Alpenkarte (106 Gebirgsgruppen) von trackfex.de ...")
    resp = requests.get(ALPENKARTE_URL, timeout=60)
    resp.raise_for_status()

    raw = resp.json()
    cleaned = _clean_alpenkarte(raw)

    n = len(cleaned["features"])
    if n != 106:
        logger.warning("Alpenkarte: %d Features erwartet 106", n)

    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(cleaned, f, ensure_ascii=False)

    logger.info("Alpenkarte: %d Gebirgsgruppen → %s", n, out_path)


# ---------------------------------------------------------------------------
# HydroBASINS
# ---------------------------------------------------------------------------

def acquire_hydrobasins() -> None:
    """Lädt HydroBASINS Level 08 Europe herunter, falls nicht vorhanden."""
    hydrobasins_dir = DATA_DIR / "hydrobasins"
    hydrobasins_path = hydrobasins_dir / HYDROBASINS_FILE

    if hydrobasins_path.exists():
        logger.info("HydroBASINS-Daten vorhanden: %s", hydrobasins_path)
        return

    hydrobasins_dir.mkdir(parents=True, exist_ok=True)
    logger.info("Lade HydroBASINS Level 08 Europe (ca. 32 MB) ...")
    resp = requests.get(HYDROBASINS_URL, timeout=120)
    resp.raise_for_status()

    with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
        # Nur die Shapefile-Komponenten extrahieren (shp, shx, dbf, prj, cpg)
        shapefile_exts = {".shp", ".shx", ".dbf", ".prj", ".cpg"}
        extracted = []
        for member in zf.namelist():
            if Path(member).suffix.lower() in shapefile_exts:
                # Flach extrahieren (ohne Unterverzeichnisse)
                filename = Path(member).name
                target = hydrobasins_dir / filename
                target.write_bytes(zf.read(member))
                extracted.append(filename)

    logger.info("HydroBASINS: %d Dateien → %s", len(extracted), hydrobasins_dir)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="Quelldaten herunterladen.")
    parser.add_argument("--dem", action="store_true", help="Nur DEM herunterladen")
    parser.add_argument("--osm", action="store_true", help="Nur OSM herunterladen")
    parser.add_argument("--gebirgsgruppen", action="store_true", help="Nur Gebirgsgruppen herunterladen")
    parser.add_argument("--alpenkarte", action="store_true", help="Nur Alpenkarte (106 Gruppen) herunterladen")
    parser.add_argument("--check", action="store_true", help="Nur prüfen was fehlt")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    run_all = not (args.dem or args.osm or args.gebirgsgruppen or args.alpenkarte or args.check)

    if args.check:
        acquire_hydrobasins()
        return

    if args.dem or run_all:
        acquire_dem()

    if args.osm or run_all:
        acquire_osm()

    if args.gebirgsgruppen or run_all:
        acquire_all_gebirgsgruppen()

    if args.alpenkarte or run_all:
        acquire_alpenkarte()

    # Immer prüfen ob manuelle Daten da sind
    acquire_hydrobasins()


if __name__ == "__main__":
    main()
