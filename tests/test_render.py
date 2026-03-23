"""Tests für src/layers.py und src/render.py.

Keine echten DEM-/OSM-Daten nötig — Tests arbeiten mit synthetischen Daten.
"""

import math
import numpy as np
import pytest
from PIL import Image

from src.regions import BBox, Region
from src.layers import (
    geo_to_pixel,
    geo_coords_to_pixels,
    compute_hillshade,
    render_kontext,
    render_einteilung,
)


# ============================================================
# Hilfsfunktionen
# ============================================================

def _make_region(key="test", bbox_vals=(9.5, 45.5, 17.5, 48.5), **kwargs):
    """Erzeugt eine Test-Region."""
    config = {
        "name": "Test",
        "bbox": list(bbox_vals),
        "basemap_rotation": kwargs.get("basemap_rotation", False),
        "kartentypen": kwargs.get("kartentypen", []),
    }
    if "einteilung" in kwargs:
        config["einteilung"] = kwargs["einteilung"]
    return Region(key, config)


# ============================================================
# Koordinatentransformation
# ============================================================

class TestGeoToPixel:
    def test_top_left(self):
        """NW-Ecke → Pixel (0, 0)."""
        bbox = BBox(10.0, 45.0, 12.0, 47.0)
        x, y = geo_to_pixel(10.0, 47.0, bbox, 1000, 500)
        assert x == pytest.approx(0.0)
        assert y == pytest.approx(0.0)

    def test_bottom_right(self):
        """SE-Ecke → Pixel (w, h)."""
        bbox = BBox(10.0, 45.0, 12.0, 47.0)
        x, y = geo_to_pixel(12.0, 45.0, bbox, 1000, 500)
        assert x == pytest.approx(1000.0)
        assert y == pytest.approx(500.0)

    def test_center(self):
        bbox = BBox(10.0, 45.0, 12.0, 47.0)
        x, y = geo_to_pixel(11.0, 46.0, bbox, 1000, 500)
        assert x == pytest.approx(500.0)
        assert y == pytest.approx(250.0)


class TestGeoCoords:
    def test_list_conversion(self):
        bbox = BBox(0.0, 0.0, 10.0, 10.0)
        coords = [[0, 10], [10, 0]]
        result = geo_coords_to_pixels(coords, bbox, 100, 100)
        assert len(result) == 2
        assert result[0] == pytest.approx((0, 0))
        assert result[1] == pytest.approx((100, 100))


# ============================================================
# Hillshade
# ============================================================

class TestHillshade:
    def test_flat_terrain(self):
        """Flaches Terrain → gleichmäßige Beleuchtung."""
        flat = np.full((100, 100), 500.0, dtype=np.float32)
        hs = compute_hillshade(flat, cellsize_x=90, cellsize_y=90)
        assert hs.shape == (100, 100)
        assert hs.dtype == np.uint8
        # Flach → alle Werte ähnlich (cos(altitude))
        unique = np.unique(hs)
        assert len(unique) <= 3  # kleine Float-Rundung erlaubt

    def test_hilly_terrain_creates_variation(self):
        """Hügeliges Terrain → Helligkeitsvariation."""
        rows, cols = 200, 200
        x = np.linspace(0, 4 * np.pi, cols)
        y = np.linspace(0, 4 * np.pi, rows)
        xv, yv = np.meshgrid(x, y)
        dem = (np.sin(xv) * np.cos(yv) * 1500 + 2000).astype(np.float32)
        hs = compute_hillshade(dem, cellsize_x=90, cellsize_y=90)
        assert hs.std() > 5.0, "Zu wenig Variation bei hügeligem Terrain"

    def test_nan_handled(self):
        """NaN-Pixel (Meer) verursachen keinen Fehler."""
        dem = np.full((50, 50), 500.0, dtype=np.float32)
        dem[:10, :] = np.nan
        hs = compute_hillshade(dem, cellsize_x=90, cellsize_y=90)
        assert not np.any(np.isnan(hs))
        assert hs.shape == (50, 50)

    def test_output_range(self):
        """Ausgabewerte immer im Bereich 0–255."""
        rng = np.random.default_rng(42)
        dem = rng.uniform(0, 4000, (200, 200)).astype(np.float32)
        hs = compute_hillshade(dem, cellsize_x=90, cellsize_y=90)
        assert hs.min() >= 0
        assert hs.max() <= 255

    def test_different_azimuths(self):
        """315° und 135° erzeugen unterschiedliche Bilder."""
        rng = np.random.default_rng(42)
        dem = rng.uniform(0, 3000, (100, 100)).astype(np.float32)
        hs_315 = compute_hillshade(dem, 90, 90, azimuth=315)
        hs_135 = compute_hillshade(dem, 90, 90, azimuth=135)
        assert not np.array_equal(hs_315, hs_135)


# ============================================================
# Kontext-Layer
# ============================================================

class TestKontext:
    def test_produces_rgba_image(self):
        region = _make_region()
        img = render_kontext(region)
        assert img.mode == "RGBA"

    def test_correct_dimensions(self):
        region = _make_region()
        img = render_kontext(region)
        w, h = region.image_size()
        assert img.size == (w, h)

    def test_mostly_transparent(self):
        """Kontext-Layer sollte überwiegend transparent sein."""
        region = _make_region()
        img = render_kontext(region)
        alpha = np.array(img)[:, :, 3]
        transparent_ratio = np.mean(alpha == 0)
        # Ohne OSM-Daten: fast alles transparent (nur Städte-Punkte)
        assert transparent_ratio > 0.9


# ============================================================
# Einteilungs-Layer
# ============================================================

class TestEinteilung:
    def test_none_without_einteilung(self):
        """Regionen ohne Einteilung liefern None."""
        region = _make_region()
        assert render_einteilung(region) is None

    def test_returns_image_with_einteilung(self):
        """Region mit Einteilung liefert ein Image (auch ohne Polygondaten)."""
        region = _make_region(einteilung="ave84")
        img = render_einteilung(region)
        assert isinstance(img, Image.Image)
        assert img.mode == "RGBA"
