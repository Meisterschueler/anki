"""Regionsdefinitionen und Extent-Berechnung.

Lädt die Regionskonfiguration aus content/regions.yaml und stellt
Bounding Boxes und Bildabmessungen bereit.
"""

from pathlib import Path
from typing import NamedTuple

import yaml

CONTENT_DIR = Path(__file__).parent.parent / "content"
DATA_DIR = Path(__file__).parent.parent / "data"
OUTPUT_DIR = Path(__file__).parent.parent / "output"

# Bildformat für alle generierten Bilder.
# Unterstützte Werte: "webp", "png", "avif"
# WebP ist der Standard, weil Anki's QtWebEngine kein AVIF unterstützt.
IMG_EXT = "webp"

MAX_LONG = 3840
MAX_SHORT = 2160


class BBox(NamedTuple):
    """Bounding Box als (west, south, east, north) in EPSG:4326."""
    west: float
    south: float
    east: float
    north: float

    @property
    def width_deg(self) -> float:
        return self.east - self.west

    @property
    def height_deg(self) -> float:
        return self.north - self.south

    @property
    def is_landscape(self) -> bool:
        return self.width_deg >= self.height_deg

    def overpass_str(self) -> str:
        """Bounding Box im Overpass-Format: south,west,north,east."""
        return f"{self.south},{self.west},{self.north},{self.east}"


class Region:
    """Eine Kartenregion mit Konfiguration und abgeleiteten Eigenschaften."""

    def __init__(self, key: str, config: dict):
        self.key = key
        self.name: str = config["name"]
        self.bbox = BBox(*config["bbox"])
        self.basemap_rotation: bool = config.get("basemap_rotation", False)
        self.einteilung: str | None = config.get("einteilung")
        self.kartentypen: list[str] = config.get("kartentypen", [])

    def image_size(self) -> tuple[int, int]:
        """Bildgröße in Pixeln (width, height) unter Einhaltung der Maxima."""
        ratio = self.bbox.width_deg / self.bbox.height_deg
        if self.bbox.is_landscape:
            w = MAX_LONG
            h = min(int(w / ratio), MAX_SHORT)
        else:
            h = MAX_LONG
            w = min(int(h * ratio), MAX_SHORT)
        return w, h

    def __repr__(self) -> str:
        return f"Region({self.key!r}, bbox={self.bbox})"


def load_regions() -> dict[str, Region]:
    """Lädt alle Regionen aus content/regions.yaml."""
    path = CONTENT_DIR / "regions.yaml"
    with open(path, encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    return {key: Region(key, cfg) for key, cfg in raw.items()}


def get_alpen_bbox() -> BBox:
    """Gibt die Bounding Box zurück, die alle Regionen umfasst.

    Wird für den Datendownload verwendet.
    """
    regions = load_regions()
    west = min(r.bbox.west for r in regions.values())
    south = min(r.bbox.south for r in regions.values())
    east = max(r.bbox.east for r in regions.values())
    north = max(r.bbox.north for r in regions.values())
    return BBox(west, south, east, north)
