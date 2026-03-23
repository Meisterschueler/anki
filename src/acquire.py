"""Stufe 1: Quelldaten herunterladen.

Downloads:
- SRTM 90m DEM-Tiles von CGIAR-CSI
- OSM-Features (Flüsse, Seen, Grenzen, Täler) via Overpass API
- AVE84 Gebirgsgruppen (Hinweis: erfordert manuelle Vorbereitung)
- HydroBASINS (Hinweis: erfordert manuellen Download)

Usage:
    python -m src.acquire           # alles herunterladen
    python -m src.acquire --dem     # nur DEM
    python -m src.acquire --osm     # nur OSM
"""

import argparse
import io
import logging
import time
import zipfile
from pathlib import Path

import requests

from src.regions import DATA_DIR, BBox, get_alpen_bbox

logger = logging.getLogger(__name__)

SRTM_BASE_URL = "https://srtm.csi.cgiar.org/wp-content/uploads/files/srtm_5x5/TIFF"
OVERPASS_URL = "https://overpass-api.de/api/interpreter"
OVERPASS_PAUSE = 10  # Sekunden Pause zwischen Queries, um Rate Limits zu vermeiden


# ---------------------------------------------------------------------------
# SRTM DEM
# ---------------------------------------------------------------------------

def srtm_tiles_for_bbox(bbox: BBox) -> list[tuple[int, int]]:
    """Berechnet die CGIAR-CSI SRTM-Tile-Koordinaten für eine Bounding Box.

    Rückgabe: Liste von (col, row) Tupeln.
    CGIAR-Tiles sind 5°×5°, col zählt ab -180° nach Osten, row ab 60°N nach Süden.
    """
    tiles = []
    col_min = int((bbox.west + 180) / 5) + 1
    col_max = int((bbox.east + 180) / 5) + 1
    row_min = int((60 - bbox.north) / 5) + 1
    row_max = int((60 - bbox.south) / 5) + 1
    for col in range(col_min, col_max + 1):
        for row in range(row_min, row_max + 1):
            tiles.append((col, row))
    return tiles


def download_srtm_tile(col: int, row: int, dest_dir: Path) -> Path | None:
    """Lädt ein SRTM-Tile herunter und entpackt das GeoTIFF."""
    tile_name = f"srtm_{col:02d}_{row:02d}"
    tif_path = dest_dir / f"{tile_name}.tif"

    if tif_path.exists():
        logger.info("SRTM-Tile %s bereits vorhanden, überspringe.", tile_name)
        return tif_path

    url = f"{SRTM_BASE_URL}/{tile_name}.zip"
    logger.info("Lade SRTM-Tile %s von %s ...", tile_name, url)

    response = requests.get(url, timeout=120)
    if response.status_code == 404:
        logger.warning("SRTM-Tile %s nicht verfügbar (404), vermutlich Meer.", tile_name)
        return None
    response.raise_for_status()

    with zipfile.ZipFile(io.BytesIO(response.content)) as zf:
        tif_names = [n for n in zf.namelist() if n.endswith(".tif")]
        if not tif_names:
            logger.warning("Kein .tif in %s.zip gefunden.", tile_name)
            return None
        zf.extract(tif_names[0], dest_dir)
        extracted = dest_dir / tif_names[0]
        if extracted != tif_path:
            extracted.rename(tif_path)

    logger.info("SRTM-Tile %s gespeichert: %s", tile_name, tif_path)
    return tif_path


def acquire_dem() -> None:
    """Lädt alle benötigten SRTM-Tiles für den Alpenraum."""
    dem_dir = DATA_DIR / "dem"
    dem_dir.mkdir(parents=True, exist_ok=True)

    bbox = get_alpen_bbox()
    tiles = srtm_tiles_for_bbox(bbox)
    logger.info("Benötigte SRTM-Tiles für BBox %s: %d Tiles", bbox, len(tiles))

    downloaded = []
    for col, row in tiles:
        path = download_srtm_tile(col, row, dem_dir)
        if path:
            downloaded.append(path)

    logger.info("DEM-Download abgeschlossen: %d Tiles.", len(downloaded))


# ---------------------------------------------------------------------------
# OSM via Overpass API
# ---------------------------------------------------------------------------

OVERPASS_QUERIES = {
    "rivers": """
[out:json][timeout:300][bbox:{bbox}];
(
  way["waterway"="river"];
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
        timeout=360,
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
    import json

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

def acquire_ave84() -> None:
    """Prüft ob AVE84-Daten vorhanden sind und gibt Hinweise."""
    ave84_path = DATA_DIR / "gebirgsgruppen" / "ave84.geojson"

    if ave84_path.exists():
        logger.info("AVE84-Daten vorhanden: %s", ave84_path)
        return

    (DATA_DIR / "gebirgsgruppen").mkdir(parents=True, exist_ok=True)
    logger.warning(
        "AVE84-Daten fehlen: %s\n"
        "  Die Gebirgsgruppen-Polygone nach AVE84 müssen manuell bereitgestellt werden.\n"
        "  Erwartetes Format: GeoJSON FeatureCollection mit Properties:\n"
        "    - name: Name der Gebirgsgruppe\n"
        "    - grossgliederung: 'N' | 'Z' | 'S' | 'W' (Nördliche/Zentrale/Südliche/Westliche)",
        ave84_path,
    )


# ---------------------------------------------------------------------------
# HydroBASINS
# ---------------------------------------------------------------------------

def acquire_hydrobasins() -> None:
    """Prüft ob HydroBASINS-Daten vorhanden sind und gibt Hinweise."""
    hydrobasins_path = DATA_DIR / "hydrobasins" / "hybas_eu_lev08_v1c.shp"

    if hydrobasins_path.exists():
        logger.info("HydroBASINS-Daten vorhanden: %s", hydrobasins_path)
        return

    (DATA_DIR / "hydrobasins").mkdir(parents=True, exist_ok=True)
    logger.warning(
        "HydroBASINS-Daten fehlen: %s\n"
        "  Download von: https://www.hydrosheds.org/products/hydrobasins\n"
        "  Benötigt: HydroBASINS Level 08, Region Europe\n"
        "  Die .shp-Datei (+ .shx, .dbf, .prj) nach %s entpacken.",
        hydrobasins_path,
        hydrobasins_path.parent,
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="Quelldaten herunterladen.")
    parser.add_argument("--dem", action="store_true", help="Nur DEM herunterladen")
    parser.add_argument("--osm", action="store_true", help="Nur OSM herunterladen")
    parser.add_argument("--check", action="store_true", help="Nur prüfen was fehlt")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    run_all = not (args.dem or args.osm or args.check)

    if args.check or run_all:
        acquire_ave84()
        acquire_hydrobasins()

    if args.dem or run_all:
        acquire_dem()

    if args.osm or run_all:
        acquire_osm()

    if not args.check:
        # Immer prüfen ob manuelle Daten da sind
        acquire_ave84()
        acquire_hydrobasins()


if __name__ == "__main__":
    main()
