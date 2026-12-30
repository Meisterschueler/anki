"""Schreibt manuell definierte Relationen in gipfel.yaml.

Aufruf:
    python _compute_relationen.py westalpen
    python _compute_relationen.py ostalpen

Berechnet richtung und distanz_km aus den Koordinaten.
"""
import argparse
import math
import yaml
from pathlib import Path

# 16-Punkt-Kompassrose
COMPASS_POINTS = [
    "N", "NNO", "NO", "ONO", "O", "OSO", "SO", "SSO",
    "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW",
]

# Manuell definierte Relationen pro Region: (A, B, bidirektional?)
MANUAL_RELATIONS: dict[str, list[tuple[str, str, bool]]] = {
    "westalpen": [
        ("Glandasse", "Mont Ventoux", True),
        ("Glandasse", "Pic de Bure", True),
        ("Glandasse", "Barre des Écrins", True),
        ("Barre des Écrins", "Monte Viso", True),
        ("Jungfrau", "Mont Blanc", True),
        ("Mont Blanc", "Gran Paradiso", True),
        ("Grivola", "Gran Paradiso", False),
        ("Grandes Jorasses", "Mont Blanc", False),
        ("La Meije", "Barre des Écrins", False),
        ("Mönch", "Jungfrau", False),
        ("Eiger", "Jungfrau", False),
        ("Mont Blanc", "Grande Casse", True),
        ("Gran Paradiso", "Grande Casse", True),
        ("Grande Casse", "Dent Parrachée", False),
        ("Dent Parrachée", "Barre des Écrins", True),
        ("Pic de Rochebrune", "Monte Viso", False),
        ("Pic de Bure", "Mont Guillaume", True),
        ("Mont Guillaume", "Grand Bérard", True),
        ("Mont Ventoux", "Montagne de Lure", True),
        ("Mont Guillaume", "Monte Viso", True),
        ("Monte Viso", "Grand Bérard", False),
        ("Sommet de Bluye", "Mont Ventoux", False),
        ("Pic du Comte", "Mont Ventoux", False),
        ("Grand Combin", "Mont Blanc", False),
        ("Grand Combin", "Matterhorn", False),
        ("Mont Blanc", "Matterhorn", True),
        ("Matterhorn", "Jungfrau", True),
        ("Oberrothorn", "Matterhorn", False),
        ("Gornergrat", "Matterhorn", False),
        ("Dom", "Matterhorn", False),
        ("Matterhorn", "Gran Paradiso", True),
        ("Barre des Écrins", "Pic de Bure", True),
        ("Barre des Écrins", "Mont Guillaume", True),
        ("Merlu", "Glandasse", False),
        ("Merlu", "Mont Ventoux", False),
        ("Saint-Apôtre", "Pic de Bure", False),
        ("Saint-Apôtre", "Glandasse", False),
        ("Arambre", "Pic de Bure", False),
        ("Montagne de Saint-Genis", "Pic de Bure", False),
        ("Montagne de Saint-Genis", "Montagne de Lure", False),
        ("Montagne de Chabre", "Montagne de Lure", False),
        ("Grand Bérard", "Les Trois Évêchés", True),
        ("Les Trois Évêchés", "Carton", True),
        ("Montagne de Gache", "Montagne de Lure", False),
        ("Montagne de Lure", "Vachière", True),
        ("Vachière", "Cheval Blanc", False),
        ("Cheval Blanc", "Serre de Montdenier", True),
    ],
    "ostalpen": [
        ("Piz Bernina", "Ortler", True),
        ("Ortler", "Wildspitze", True),
        ("Ortler", "Marmolada", True),
        ("Marmolada", "Großvenediger", True),
        ("Marmolada", "Triglav", True),
        ("Großglockner", "Großvenediger", True),
        ("Großglockner", "Hochkönig", True),
        ("Wilder Kaiser", "Hochkönig", True),
        ("Wilder Kaiser", "Hafelekarspitze", True),
        ("Hafelekarspitze", "Zugspitze", True),
        ("Triglav", "Dobratsch", True),
        ("Dobratsch", "Großglockner", True),
        ("Hochkönig", "Dachstein", True),
        ("Dachstein", "Grimming", True),
        ("Wildspitze", "Zugspitze", True),
    ],
}


def haversine(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    R = 6371
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (math.sin(dlat / 2) ** 2
         + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2))
         * math.sin(dlon / 2) ** 2)
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def azimuth(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    dlon = math.radians(lon2 - lon1)
    lat1r = math.radians(lat1)
    lat2r = math.radians(lat2)
    x = math.sin(dlon) * math.cos(lat2r)
    y = (math.cos(lat1r) * math.sin(lat2r)
         - math.sin(lat1r) * math.cos(lat2r) * math.cos(dlon))
    bearing = math.degrees(math.atan2(x, y))
    return bearing % 360


def compass_direction(bearing: float) -> str:
    idx = round(bearing / 22.5) % 16
    return COMPASS_POINTS[idx]


def build_relationen(peaks: list[dict], relations: list[tuple[str, str, bool]]) -> dict[str, list[dict]]:
    """Baut Relationen-Dict aus manueller Liste."""
    lookup = {p["name"]: p for p in peaks}
    result: dict[str, list[dict]] = {p["name"]: [] for p in peaks}

    for a_name, b_name, bidi in relations:
        a = lookup.get(a_name)
        b = lookup.get(b_name)
        if not a or not b:
            print(f"WARNUNG: '{a_name}' oder '{b_name}' nicht gefunden!")
            continue

        dist = round(haversine(a["lat"], a["lon"], b["lat"], b["lon"]))
        dir_ab = compass_direction(azimuth(a["lat"], a["lon"], b["lat"], b["lon"]))
        dir_ba = compass_direction(azimuth(b["lat"], b["lon"], a["lat"], a["lon"]))

        # A → B
        result[a_name].append({"name": b_name, "richtung": dir_ab, "distanz_km": dist})

        # B → A (nur bei bidirektional)
        if bidi:
            result[b_name].append({"name": a_name, "richtung": dir_ba, "distanz_km": dist})

    # Sortieren nach Distanz
    for name in result:
        result[name].sort(key=lambda r: r["distanz_km"])

    return result


def write_yaml(peaks: list[dict], relationen: dict[str, list[dict]], gipfel_path: Path) -> None:
    """Schreibt gipfel.yaml mit Relationen, Kommentare erhalten."""
    lines: list[str] = []

    # Kommentarblock am Dateianfang
    with open(gipfel_path, encoding="utf-8") as f:
        raw = f.read()

    # Kommentare vor dem ersten Eintrag extrahieren
    header_lines = []
    for line in raw.splitlines():
        if line.startswith("#") or line.strip() == "":
            header_lines.append(line)
        else:
            break
    lines.extend(header_lines)

    # Zwischenkommentare (z.B. "# ── Peak Soaring ──") finden
    # Wir merken uns für jeden Peak-Index den Kommentarblock davor
    peak_comments: dict[int, list[str]] = {}
    current_comments: list[str] = []
    peak_idx = -1
    in_header = True
    for line in raw.splitlines():
        if in_header:
            if line.startswith("#") or line.strip() == "":
                continue
            in_header = False
        if line.startswith("- name:"):
            peak_idx += 1
            if current_comments:
                peak_comments[peak_idx] = current_comments
                current_comments = []
        elif line.startswith("#") or (line.strip() == "" and peak_idx >= 0):
            # Kommentar oder Leerzeile zwischen Peaks
            # Nur wenn wir nicht innerhalb eines Peak-Blocks sind
            # Heuristik: Kommentare stehen vor dem nächsten "- name:"
            if not line.startswith("  "):
                current_comments.append(line)

    # Peaks ausgeben
    FIELD_ORDER = ["name", "geschlecht", "lat", "lon", "hoehe",
                   "gebirgsgruppe", "quelle", "wiki_langs", "schartenhoehe"]

    for idx, peak in enumerate(peaks):
        # Kommentarblock vor diesem Peak?
        if idx in peak_comments:
            for c in peak_comments[idx]:
                lines.append(c)

        # Peak-Felder in definierter Reihenfolge
        first = True
        for key in FIELD_ORDER:
            if key not in peak:
                continue
            val = peak[key]
            prefix = "- " if first else "  "
            first = False
            if isinstance(val, str):
                lines.append(f'{prefix}{key}: "{val}"')
            else:
                lines.append(f"{prefix}{key}: {val}")

        # Relationen
        rels = relationen.get(peak["name"], [])
        if rels:
            lines.append("  relationen:")
            for r in rels:
                lines.append(f'    - name: "{r["name"]}"')
                lines.append(f'      richtung: "{r["richtung"]}"')
                lines.append(f'      distanz_km: {r["distanz_km"]}')

        # Leerzeile zwischen Peaks (außer letzter)
        if idx < len(peaks) - 1 and idx + 1 not in peak_comments:
            lines.append("")

    # Schreiben
    output = "\n".join(lines) + "\n"
    with open(gipfel_path, "w", encoding="utf-8") as f:
        f.write(output)
    print(f"Geschrieben: {gipfel_path} ({len(lines)} Zeilen)")


def main():
    parser = argparse.ArgumentParser(description="Relationen in gipfel.yaml schreiben")
    parser.add_argument("region", choices=list(MANUAL_RELATIONS.keys()),
                        help="Region (westalpen oder ostalpen)")
    args = parser.parse_args()

    region = args.region
    gipfel_path = Path(f"content/{region}/gipfel.yaml")
    relations = MANUAL_RELATIONS[region]

    with open(gipfel_path, encoding="utf-8") as f:
        peaks = yaml.safe_load(f)

    relationen = build_relationen(peaks, relations)

    # Statistik
    total = sum(len(v) for v in relationen.values())
    has_rel = sum(1 for v in relationen.values() if v)
    print(f"{len(peaks)} Gipfel, {has_rel} mit Relationen, {total} Einträge gesamt")
    print()
    for name, rels in relationen.items():
        if rels:
            print(f"{name}:")
            for r in rels:
                print(f"  {r['richtung']:>3} → {r['name']} ({r['distanz_km']} km)")
            print()

    # YAML aktualisieren
    write_yaml(peaks, relationen, gipfel_path)


if __name__ == "__main__":
    main()
