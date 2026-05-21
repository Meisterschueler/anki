"""Vorschau: roter Ring mit doppeltem Radius bei Seen und Pässen."""
from PIL import Image, ImageDraw
import sys, os
sys.path.insert(0, os.path.dirname(__file__))

from src.cards import (
    RING_RADIUS, RING_WIDTH, COLOR_MARKER, COLOR_LAKE, SYMBOL_SIZE,
    PASS_SYMBOL_SIZE, PASS_STROKE_WIDTH, PASS_OUTLINE_WIDTH,
    PASS_OUTLINE_EXTRA, PASS_SERIF_LEN, PASS_GAP,
    draw_ring, _draw_lake_symbol, draw_pass_symbol,
)

# Vorschau-Bildgröße
W, H = 400, 200
MARGIN = 100


def draw_preview():
    img = Image.new("RGBA", (W, H), (240, 240, 235, 255))
    draw = ImageDraw.Draw(img)

    # --- Links: See (alt vs. neu) ---
    cx_old, cy = MARGIN, H // 2

    # Alt: Ring mit RING_RADIUS=18
    draw_ring(draw, cx_old - 50, cy, radius=RING_RADIUS, color=(180, 180, 180, 255))
    _draw_lake_symbol(draw, cx_old - 50, cy)
    draw.text((cx_old - 70, cy + 30), "See alt", fill=(100, 100, 100))

    # Neu: Ring mit Radius 72
    new_radius = 72
    draw_ring(draw, cx_old + 50, cy, radius=new_radius)
    _draw_lake_symbol(draw, cx_old + 50, cy)
    draw.text((cx_old + 25, cy + 50), "See neu", fill=(204, 0, 0))

    # --- Rechts: Pass (alt vs. neu) ---
    cx_pass = W - MARGIN

    # Alt: nur ][-Symbol, kein Ring
    draw_pass_symbol(img, cx_pass - 50, cy, azimuth_deg=45)
    draw.text((cx_pass - 75, cy + 40), "Pass alt", fill=(100, 100, 100))

    # Neu: Ring + ][-Symbol
    draw_ring(draw, cx_pass + 50, cy, radius=new_radius)
    draw_pass_symbol(img, cx_pass + 50, cy, azimuth_deg=45)
    draw.text((cx_pass + 25, cy + 50), "Pass neu", fill=(204, 0, 0))

    out = os.path.join(os.path.dirname(__file__), "output", "_preview_ring.png")
    img.save(out)
    print(f"Vorschau gespeichert: {out}")


if __name__ == "__main__":
    draw_preview()
