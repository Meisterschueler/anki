"""Erzeugt ein Übersichtsbild der Gipfel einer Region mit Relationen aus gipfel.yaml.

Aufruf:
    python _preview_all_peaks.py westalpen
    python _preview_all_peaks.py ostalpen
    python _preview_all_peaks.py westalpen --farbe schartenhoehe

Bidirektionale Relationen (beide Seiten in YAML) → grün, 2px.
Unidirektionale Relationen (nur eine Seite) → rot, 1px.
"""
import argparse
import math
import yaml
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont


def load_font(size: int) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype("arialbd.ttf", size)
    except OSError:
        return ImageFont.load_default()


def haversine(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    R = 6371
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (math.sin(dlat / 2) ** 2
         + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2))
         * math.sin(dlon / 2) ** 2)
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


# ── Farbschemata ──

def color_wiki_langs(peak: dict) -> tuple[tuple[int, ...], str]:
    """Farbcodierung nach wiki_langs. Gibt (farbe, label) zurück."""
    wl = peak.get("wiki_langs", 0) or 0
    if wl >= 50:
        return (0, 160, 0, 255), f"WL {wl}"
    elif wl >= 20:
        return (200, 180, 0, 255), f"WL {wl}"
    elif wl >= 1:
        return (204, 0, 0, 255), f"WL {wl}"
    else:
        return (140, 140, 140, 255), f"WL {wl}"


def color_schartenhoehe(peak: dict) -> tuple[tuple[int, ...], str]:
    """Farbcodierung nach Schartenhöhe."""
    sh = peak.get("schartenhoehe")
    if sh and sh >= 1000:
        return (0, 160, 0, 255), f"SH {sh}m"
    elif sh and sh >= 800:
        return (200, 180, 0, 255), f"SH {sh}m"
    elif sh and sh >= 500:
        return (204, 0, 0, 255), f"SH {sh}m"
    else:
        return (140, 140, 140, 255), f"SH {sh}m" if sh else "SH —"


FARB_SCHEMATA = {
    "wiki_langs": (color_wiki_langs, [
        ("wiki_langs ≥ 50", (0, 160, 0, 255)),
        ("wiki_langs ≥ 20", (200, 180, 0, 255)),
        ("wiki_langs ≥ 1", (204, 0, 0, 255)),
        ("wiki_langs 0/keine", (140, 140, 140, 255)),
    ]),
    "schartenhoehe": (color_schartenhoehe, [
        ("SH ≥ 1000m", (0, 160, 0, 255)),
        ("SH ≥ 800m", (200, 180, 0, 255)),
        ("SH ≥ 500m", (204, 0, 0, 255)),
        ("SH < 500m / keine", (140, 140, 140, 255)),
    ]),
}


def extract_edges(peaks: list[dict]) -> list[tuple[str, str, bool]]:
    """Extrahiert Kanten aus den relationen-Feldern in gipfel.yaml.

    Bidirektional = beide Gipfel listen einander in ihren Relationen.
    """
    # Sammle alle gerichteten Kanten
    directed: set[tuple[str, str]] = set()
    for p in peaks:
        for rel in p.get("relationen", []):
            directed.add((p["name"], rel["name"]))

    # Dedupliziere zu ungerichteten Kanten mit bidi-Flag
    seen: set[tuple[str, str]] = set()
    edges: list[tuple[str, str, bool]] = []
    for a, b in directed:
        edge = tuple(sorted([a, b]))
        if edge in seen:
            continue
        seen.add(edge)
        bidi = (a, b) in directed and (b, a) in directed
        edges.append((a, b, bidi))

    return edges


def main():
    parser = argparse.ArgumentParser(description="Gipfel-Übersichtsbild mit Relationen")
    parser.add_argument("region", choices=["westalpen", "ostalpen"],
                        help="Region (westalpen oder ostalpen)")
    parser.add_argument("--farbe", choices=list(FARB_SCHEMATA.keys()),
                        default="wiki_langs", help="Farbschema für Gipfel-Punkte")
    args = parser.parse_args()

    region = args.region
    color_fn, legend_items = FARB_SCHEMATA[args.farbe]

    # Daten laden
    with open("content/regions.yaml", encoding="utf-8") as f:
        regions = yaml.safe_load(f)
    bbox_west, bbox_south, bbox_east, bbox_north = regions[region]["bbox"]

    gipfel_path = Path(f"content/{region}/gipfel.yaml")
    with open(gipfel_path, encoding="utf-8") as f:
        peaks = yaml.safe_load(f)

    lookup = {p["name"]: p for p in peaks}

    # Basemap
    basemap_path = f"output/images/{region}/{region}_basemap.avif"
    basemap = Image.open(basemap_path).copy()
    w, h = basemap.size
    bbox_w = bbox_east - bbox_west
    bbox_h = bbox_north - bbox_south

    def geo_to_px(lon: float, lat: float) -> tuple[float, float]:
        x = (lon - bbox_west) / bbox_w * w
        y = (bbox_north - lat) / bbox_h * h
        return x, y

    # Overlay
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    name_font = load_font(13)
    dist_font = load_font(14)

    COLOR_BIDI = (0, 160, 0, 220)
    COLOR_UNI = (204, 0, 0, 220)

    # 1) Relationen zeichnen
    edges = extract_edges(peaks)
    for a_name, b_name, bidi in edges:
        a = lookup.get(a_name)
        b = lookup.get(b_name)
        if not a or not b:
            continue

        ax, ay = geo_to_px(a["lon"], a["lat"])
        bx, by = geo_to_px(b["lon"], b["lat"])
        line_color = COLOR_BIDI if bidi else COLOR_UNI
        line_width = 2 if bidi else 1
        draw.line([(ax, ay), (bx, by)], fill=line_color, width=line_width)

        # Distanz-Label
        dist = round(haversine(a["lat"], a["lon"], b["lat"], b["lon"]))
        mid_x, mid_y = (ax + bx) / 2, (ay + by) / 2
        label = f"{dist}"
        bb = draw.textbbox((0, 0), label, font=dist_font)
        tw, th = bb[2] - bb[0], bb[3] - bb[1]
        pad = 3
        draw.rectangle([mid_x - tw/2 - pad, mid_y - th/2 - pad,
                         mid_x + tw/2 + pad, mid_y + th/2 + pad],
                        fill=(255, 255, 255, 210), outline=line_color, width=1)
        draw.text((mid_x - tw/2 - bb[0], mid_y - th/2 - bb[1]),
                  label, fill=line_color, font=dist_font)

    # 2) Gipfel-Punkte + Labels
    for p in peaks:
        cx, cy = geo_to_px(p["lon"], p["lat"])
        color, extra = color_fn(p)
        r = 10
        draw.ellipse([cx - r, cy - r, cx + r, cy + r],
                      fill=color, outline=(0, 0, 0, 200), width=1)
        label = f"{p['name']}  {p['hoehe']}m  {extra}"
        draw.text((cx + 14, cy - 10), label, fill=(0, 0, 0, 255), font=name_font,
                  stroke_width=2, stroke_fill=(255, 255, 255, 255))

    # 3) Legende
    legend_font = load_font(16)
    lx, ly = 30, 30
    for label_text, color in legend_items:
        draw.ellipse([lx, ly, lx + 16, ly + 16], fill=color)
        draw.text((lx + 24, ly - 2), label_text, fill=(0, 0, 0, 255), font=legend_font,
                  stroke_width=2, stroke_fill=(255, 255, 255, 255))
        ly += 28

    # Zusammenfügen
    basemap.paste(overlay, (0, 0), overlay)
    out_path = f"output/images/{region}/_uebersicht_gipfel_relationen.png"
    basemap.save(out_path)
    print(f"Gespeichert: {out_path} ({w}x{h})")
    print(f"{len(edges)} Kanten gezeichnet ({sum(1 for _,_,b in edges if b)} bidi, "
          f"{sum(1 for _,_,b in edges if not b)} uni)")


if __name__ == "__main__":
    main()
