"""Stufe 2: Bilder generieren.

Rendert für jede Region die Standardlayer (Basemap, Kontext, Einteilung)
und speichert sie als AVIF in output/images/<region>/.

Usage:
    python -m src.render              # alle Regionen
    python -m src.render ostalpen     # nur Ostalpen
"""

import argparse
import logging

import pillow_avif  # noqa: F401 — registriert AVIF-Codec bei Pillow
from PIL import Image

from src.layers import render_basemap, render_einteilung, render_kontext
from src.regions import OUTPUT_DIR, Region, load_regions

logger = logging.getLogger(__name__)


def save_avif(img: Image.Image, path, quality: int = 80) -> None:
    """PIL Image als AVIF speichern."""
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(path), format="AVIF", quality=quality)
    logger.info("Gespeichert: %s (%d×%d)", path, img.width, img.height)


def render_region(region: Region) -> None:
    """Alle Standardlayer für eine Region rendern und speichern."""
    out_dir = OUTPUT_DIR / "images" / region.key

    # Basemap (normal, 315°)
    logger.info("Rendere Basemap %s (315°) …", region.key)
    basemap = render_basemap(region, azimuth=315.0)
    save_avif(basemap, out_dir / "basemap.avif")

    # Basemap (rotiert, 135°)
    if region.basemap_rotation:
        logger.info("Rendere Basemap %s (135°) …", region.key)
        basemap_rot = render_basemap(region, azimuth=135.0)
        save_avif(basemap_rot, out_dir / "basemap_rot.avif")

    # Kontext-Layer
    logger.info("Rendere Kontext %s …", region.key)
    kontext = render_kontext(region)
    save_avif(kontext, out_dir / "kontext.avif")

    # Einteilungs-Layer
    einteilung = render_einteilung(region)
    if einteilung:
        logger.info("Rendere Einteilung %s …", region.key)
        save_avif(einteilung, out_dir / "einteilung.avif")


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
