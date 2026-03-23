"""Tests für src/cards.py — Kartentyp-spezifische Overlay-Logik."""

import math
import numpy as np
import pytest
from PIL import Image, ImageDraw
from shapely.geometry import Polygon as ShapelyPolygon

from src.regions import BBox, Region
from src.cards import (
    draw_ring,
    draw_dashed_line,
    draw_double_arrow,
    compute_question_marks,
    draw_question_marks,
    render_punkt_overlay,
    render_pass_back_overlay,
    render_gebirgsgruppe_front,
    render_gebirgsgruppe_back,
    render_polygon_overlay,
)


def _make_region(key="test", bbox_vals=(9.5, 45.5, 17.5, 48.5), **kwargs):
    config = {
        "name": "Test",
        "bbox": list(bbox_vals),
        "basemap_rotation": kwargs.get("basemap_rotation", False),
        "kartentypen": kwargs.get("kartentypen", []),
    }
    if "einteilung" in kwargs:
        config["einteilung"] = kwargs["einteilung"]
    return Region(key, config)


# ==============================================================
# Ring
# ==============================================================

class TestDrawRing:
    def test_ring_draws_pixels(self):
        img = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        draw_ring(draw, 100, 100)
        alpha = np.array(img)[:, :, 3]
        assert alpha.sum() > 0, "Ring hat keine Pixel gezeichnet"

    def test_ring_at_center(self):
        img = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        draw_ring(draw, 100, 100, radius=20)
        alpha = np.array(img)[:, :, 3]
        # Überprüfe dass Pixel im Ring-Bereich liegen
        ring_area = alpha[80:120, 80:120]
        assert ring_area.sum() > 0

    def test_center_is_transparent(self):
        img = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        draw_ring(draw, 100, 100, radius=30, width=3)
        alpha = np.array(img)[:, :, 3]
        # Zentrum soll transparent sein
        assert alpha[100, 100] == 0


# ==============================================================
# Gestrichelte Linie
# ==============================================================

class TestDashedLine:
    def test_draws_pixels(self):
        img = Image.new("RGBA", (400, 100), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        points = [(10, 50), (390, 50)]
        draw_dashed_line(draw, points)
        alpha = np.array(img)[:, :, 3]
        assert alpha.sum() > 0

    def test_has_gaps(self):
        """Gestrichelte Linie muss Lücken haben."""
        img = Image.new("RGBA", (800, 20), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        draw_dashed_line(draw, [(0, 10), (800, 10)], width=2, dash=30, gap=20)
        alpha = np.array(img)[:, :, 3]
        row = alpha[10, :]
        # Es muss sowohl gefüllte als auch leere Bereiche geben
        assert np.any(row > 0), "Keine Striche"
        assert np.any(row == 0), "Keine Lücken"

    def test_single_point_no_crash(self):
        img = Image.new("RGBA", (100, 100), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        draw_dashed_line(draw, [(50, 50)])  # Kein Fehler


# ==============================================================
# Doppelpfeil
# ==============================================================

class TestDoubleArrow:
    def test_draws_pixels(self):
        img = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        draw_double_arrow(draw, 100, 100, azimuth_deg=0)
        alpha = np.array(img)[:, :, 3]
        assert alpha.sum() > 0

    def test_different_azimuths_differ(self):
        images = []
        for az in [0, 90, 45]:
            img = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
            draw = ImageDraw.Draw(img)
            draw_double_arrow(draw, 100, 100, azimuth_deg=az)
            images.append(np.array(img))
        # 0° und 90° sollen sich unterscheiden
        assert not np.array_equal(images[0], images[1])


# ==============================================================
# Fragezeichen-Algorithmus
# ==============================================================

class TestQuestionMarks:
    def test_simple_square(self):
        """Quadrat ergibt mindestens ein Fragezeichen."""
        poly = ShapelyPolygon([(0, 0), (10, 0), (10, 10), (0, 10)])
        marks = compute_question_marks(poly)
        assert len(marks) >= 1
        cx, cy, r = marks[0]
        assert r > 0

    def test_center_inside_polygon(self):
        poly = ShapelyPolygon([(0, 0), (10, 0), (10, 10), (0, 10)])
        marks = compute_question_marks(poly)
        from shapely.geometry import Point
        for cx, cy, r in marks:
            assert poly.contains(Point(cx, cy))

    def test_first_is_largest(self):
        """Der erste Kreis ist der größte."""
        poly = ShapelyPolygon([(0, 0), (20, 0), (20, 5), (0, 5)])
        marks = compute_question_marks(poly)
        if len(marks) > 1:
            assert marks[0][2] >= marks[1][2]

    def test_empty_polygon(self):
        poly = ShapelyPolygon()
        marks = compute_question_marks(poly)
        assert marks == []

    def test_min_ratio_limits_count(self):
        """Kleine Kreise werden nicht platziert (< 1/3 des ersten)."""
        poly = ShapelyPolygon([(0, 0), (10, 0), (10, 10), (0, 10)])
        marks = compute_question_marks(poly, min_ratio=1 / 3)
        for _, _, r in marks:
            assert r >= marks[0][2] * (1 / 3) - 0.1  # kleine Toleranz


class TestDrawQuestionMarks:
    def test_draws_text(self):
        img = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        draw_question_marks(draw, [(100, 100, 30)])
        alpha = np.array(img)[:, :, 3]
        assert alpha.sum() > 0


# ==============================================================
# Overlay-Renderer
# ==============================================================

class TestPunktOverlay:
    def test_returns_rgba(self):
        region = _make_region()
        img = render_punkt_overlay(region, 47.0, 12.0)
        assert img.mode == "RGBA"

    def test_correct_size(self):
        region = _make_region()
        img = render_punkt_overlay(region, 47.0, 12.0)
        assert img.size == region.image_size()

    def test_has_markers(self):
        region = _make_region()
        img = render_punkt_overlay(region, 47.0, 12.0)
        alpha = np.array(img)[:, :, 3]
        assert alpha.sum() > 0


class TestPassBackOverlay:
    def test_returns_rgba(self):
        region = _make_region()
        img = render_pass_back_overlay(region, 47.0, 12.0, 170)
        assert img.mode == "RGBA"

    def test_more_pixels_than_ring_alone(self):
        """Rückseite mit Doppelpfeil hat mehr Pixel als nur Ring."""
        region = _make_region()
        ring = render_punkt_overlay(region, 47.0, 12.0)
        back = render_pass_back_overlay(region, 47.0, 12.0, 170)
        ring_alpha = np.array(ring)[:, :, 3].sum()
        back_alpha = np.array(back)[:, :, 3].sum()
        assert back_alpha > ring_alpha


class TestGebirgsgruppe:
    def _make_polygon_feature(self):
        return {
            "type": "Feature",
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[11.0, 46.5], [12.0, 46.5], [12.0, 47.5],
                                  [11.0, 47.5], [11.0, 46.5]]],
            },
            "properties": {"name": "Testgruppe"},
        }

    def test_front_has_question_marks(self):
        region = _make_region()
        feature = self._make_polygon_feature()
        img = render_gebirgsgruppe_front(region, feature)
        assert img is not None
        alpha = np.array(img)[:, :, 3]
        assert alpha.sum() > 0

    def test_back_has_polygon(self):
        region = _make_region()
        feature = self._make_polygon_feature()
        img = render_gebirgsgruppe_back(region, feature)
        assert img is not None
        alpha = np.array(img)[:, :, 3]
        assert alpha.sum() > 0


class TestPolygonOverlay:
    def test_renders(self):
        region = _make_region()
        geojson = {
            "type": "Polygon",
            "coordinates": [[[10.0, 46.0], [14.0, 46.0], [14.0, 48.0],
                              [10.0, 48.0], [10.0, 46.0]]],
        }
        img = render_polygon_overlay(region, geojson)
        assert img is not None
        alpha = np.array(img)[:, :, 3]
        assert alpha.sum() > 0
