"""Stufe 2: Bilder generieren.

Rendert für jede Region:
- Standardlayer (Basemap, Kontext, Einteilung)
- Kartentyp-spezifische Overlays (Tal-Linien, Ringe, Polygone)

Alle Dateien werden als AVIF in output/images/<region>/ gespeichert.
Dateinamen beginnen mit dem Region-Key als Präfix, damit es im
Anki-Mediaordner keine Namenskollisionen gibt.

Usage:
    python -m src.render              # alle Regionen
    python -m src.render ostalpen     # nur Ostalpen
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
    render_pass_back_overlay,
    render_gebirgsgruppe_front,
    render_gebirgsgruppe_back,
    render_polygon_overlay,
)
from src.layers import render_basemap, render_einteilung, render_kontext
from src.regions import CONTENT_DIR, DATA_DIR, OUTPUT_DIR, Region, load_regions

logger = logging.getLogger(__name__)


def save_avif(img: Image.Image, path, quality: int = 80) -> None:
    """PIL Image als AVIF speichern."""
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(path), format="AVIF", quality=quality)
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


def render_region(region: Region) -> None:
    """Alle Layer für eine Region rendern und speichern."""
    out_dir = OUTPUT_DIR / "images" / region.key
    prefix = region.key

    # === Standardlayer ===

    # Basemap (normal, 315°)
    logger.info("Rendere Basemap %s (315°) …", region.key)
    basemap = render_basemap(region, azimuth=315.0)
    save_avif(basemap, out_dir / f"{prefix}_basemap.avif")

    # Basemap (rotiert, 135°)
    if region.basemap_rotation:
        logger.info("Rendere Basemap %s (135°) …", region.key)
        basemap_rot = render_basemap(region, azimuth=135.0)
        save_avif(basemap_rot, out_dir / f"{prefix}_basemap_rot.avif")

    # Kontext-Layer
    logger.info("Rendere Kontext %s …", region.key)
    kontext = render_kontext(region)
    save_avif(kontext, out_dir / f"{prefix}_kontext.avif")

    # Einteilungs-Layer
    einteilung = render_einteilung(region)
    if einteilung:
        logger.info("Rendere Einteilung %s …", region.key)
        save_avif(einteilung, out_dir / f"{prefix}_einteilung.avif")

    # === Kartentyp-Overlays ===

    for kartentyp in region.kartentypen:
        if kartentyp in ("haupttaeler", "taeler"):
            _render_taeler(region, out_dir, prefix, kartentyp)
        elif kartentyp == "seen":
            _render_punkt_gruppe(region, out_dir, prefix, "seen", "see")
        elif kartentyp == "gipfel":
            _render_punkt_gruppe(region, out_dir, prefix, "gipfel", "gipfel")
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
    region: Region, out_dir: Path, prefix: str, yaml_key: str,
) -> None:
    """Rendert Tal-Overlays (rote gestrichelte Linien)."""
    subdir = "uebersicht" if region.key == "uebersicht" else region.key
    path = CONTENT_DIR / subdir / f"{yaml_key}.yaml"
    items = _load_yaml(path)

    for item in items:
        name = item["name"]
        fname = f"{prefix}_tal_{_safe_filename(name)}.avif"
        target = out_dir / fname
        if target.exists():
            continue
        img = render_tal_overlay(region, name)
        if img:
            save_avif(img, target)
        else:
            logger.warning("Kein Overlay für Tal '%s'", name)


def _render_punkt_gruppe(
    region: Region, out_dir: Path, prefix: str,
    yaml_name: str, file_prefix: str,
) -> None:
    """Rendert Punkt-Overlays (roter Ring) für Seen oder Gipfel."""
    path = CONTENT_DIR / region.key / f"{yaml_name}.yaml"
    items = _load_yaml(path)

    for item in items:
        name = item["name"]
        fname = f"{prefix}_{file_prefix}_{_safe_filename(name)}.avif"
        target = out_dir / fname
        if target.exists():
            continue
        img = render_punkt_overlay(region, item["lat"], item["lon"])
        save_avif(img, target)


def _render_paesse(region: Region, out_dir: Path, prefix: str) -> None:
    """Rendert Pass-Overlays (Ring + Doppelpfeil)."""
    path = CONTENT_DIR / region.key / "paesse.yaml"
    items = _load_yaml(path)

    for item in items:
        name = item["name"]
        safe = _safe_filename(name)

        # Vorderseite: nur Ring
        front = out_dir / f"{prefix}_pass_{safe}_front.avif"
        if not front.exists():
            img = render_punkt_overlay(region, item["lat"], item["lon"])
            save_avif(img, front)

        # Rückseite: Ring + Doppelpfeil
        back = out_dir / f"{prefix}_pass_{safe}_back.avif"
        if not back.exists():
            img = render_pass_back_overlay(
                region, item["lat"], item["lon"], item["azimut"],
            )
            save_avif(img, back)


def _render_gebirgsgruppen(
    region: Region, out_dir: Path, prefix: str,
) -> None:
    """Rendert Gebirgsgruppen-Overlays (Fragezeichen VS, Polygon RS)."""
    ave84_path = DATA_DIR / "gebirgsgruppen" / "ave84.geojson"
    if not ave84_path.exists():
        logger.warning("AVE84-GeoJSON nicht vorhanden: %s", ave84_path)
        return
    with open(ave84_path, encoding="utf-8") as f:
        geojson = json.load(f)

    for feature in geojson["features"]:
        name = feature["properties"]["name"]
        safe = _safe_filename(name)

        front_path = out_dir / f"{prefix}_gebirgsgruppe_{safe}_front.avif"
        if not front_path.exists():
            img = render_gebirgsgruppe_front(region, feature)
            if img:
                save_avif(img, front_path)
            else:
                logger.warning("Kein Front-Overlay für Gebirgsgruppe '%s'", name)

        back_path = out_dir / f"{prefix}_gebirgsgruppe_{safe}_back.avif"
        if not back_path.exists():
            img = render_gebirgsgruppe_back(region, feature)
            if img:
                save_avif(img, back_path)
            else:
                logger.warning("Kein Back-Overlay für Gebirgsgruppe '%s'", name)


def _render_einzugsgebiete(
    region: Region, out_dir: Path, prefix: str,
) -> None:
    """Rendert Einzugsgebiets-Polygone (HydroBASINS).

    TODO: HydroBASINS-Daten nach Einzugsgebiet filtern.
    Vorerst wird ein Platzhalter-Log ausgegeben.
    """
    logger.info("Einzugsgebiets-Overlays übersprungen (HydroBASINS-Filterung noch nicht implementiert)")


def _render_grossgliederung(
    region: Region, out_dir: Path, prefix: str,
) -> None:
    """Rendert Großgliederungs-Polygone (aggregierte AVE84-Bereiche).

    TODO: Polygone aus AVE84-GeoJSON nach Großgliederung aggregieren.
    Vorerst wird ein Platzhalter-Log ausgegeben.
    """
    logger.info("Großgliederungs-Overlays übersprungen (Polygon-Aggregierung noch nicht implementiert)")


def main() -> None:
    parser = argparse.ArgumentParser(description="Bilder generieren (Stufe 2).")
    parser.add_argument(
        "regions", nargs="*",
        help="Region(en) rendern (leer = alle)",
    )
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    all_regions = load_regions()

    targets = args.regions if args.regions else list(all_regions.keys())
    for key in targets:
        if key not in all_regions:
            logger.error("Unbekannte Region: %s (verfügbar: %s)", key, ", ".join(all_regions))
            continue
        render_region(all_regions[key])

    logger.info("Rendering abgeschlossen.")


if __name__ == "__main__":
    main()
