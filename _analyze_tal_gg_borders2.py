"""Effiziente Analyse: Welche Täler trennen Gebirgsgruppen?

Strategie: Lade alle Geometrien EINMAL, dann prüfe für jedes
Nachbar-Paar, ob ein Tal-Feature die Grenzzone kreuzt.
"""
import yaml
import json
from pathlib import Path
from shapely.geometry import shape
from shapely.ops import unary_union

DATA_DIR = Path("data")
CONTENT_DIR = Path("content")


def load_geojson(path):
    if not path.exists():
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_gg_polygons(geojson_path):
    gj = load_geojson(geojson_path)
    if not gj:
        return {}
    result = {}
    for feat in gj["features"]:
        name = feat["properties"]["name"]
        geom = shape(feat["geometry"])
        if name in result:
            result[name] = unary_union([result[name], geom])
        else:
            result[name] = geom
    return result


def load_tal_geometries(taeler):
    """Lädt Tal-Geometrien (einmal) — valleys + rivers."""
    # Valleys aus OSM
    valley_by_name = {}
    gj = load_geojson(DATA_DIR / "osm" / "alpen_valleys.geojson")
    if gj:
        for feat in gj["features"]:
            name = feat["properties"].get("name", "")
            if name:
                valley_by_name[name.lower()] = shape(feat["geometry"])

    # Rivers aus OSM
    river_by_name = {}
    gj = load_geojson(DATA_DIR / "osm" / "alpen_rivers.geojson")
    if gj:
        for feat in gj["features"]:
            name = feat["properties"].get("name", "")
            if name:
                river_by_name[name.lower()] = shape(feat["geometry"])

    # Für jedes Tal die beste Geometrie zuordnen
    tal_geoms = {}
    for tal in taeler:
        name = tal["name"]
        fluss = tal.get("fluss", "").split("(")[0].split("/")[0].strip()

        # Valley-Match
        geom = valley_by_name.get(name.lower())
        if geom is None and fluss:
            geom = river_by_name.get(fluss.lower())
        if geom is not None:
            tal_geoms[name] = geom

    return tal_geoms


def analyze(region, geojson_file):
    """Analysiert eine Region."""
    gg_polys = load_gg_polygons(DATA_DIR / "gebirgsgruppen" / geojson_file)
    if not gg_polys:
        return []

    with open(CONTENT_DIR / region / "gebirgsgruppen.yaml", encoding="utf-8") as f:
        gg_list = yaml.safe_load(f)

    # Nachbar-Paare
    pairs = set()
    for gg in gg_list:
        for n in gg.get("nachbarn", []):
            pair = tuple(sorted([gg["name"], n]))
            pairs.add(pair)

    # Grenzzone für jedes Paar vorberechnen
    borders = {}
    for gg1, gg2 in pairs:
        p1 = gg_polys.get(gg1)
        p2 = gg_polys.get(gg2)
        if p1 is None or p2 is None:
            continue
        border = p1.buffer(0.02).intersection(p2.buffer(0.02))
        if not border.is_empty:
            borders[(gg1, gg2)] = border

    return borders


if __name__ == "__main__":
    print("Lade Tal-Geometrien...")
    with open(CONTENT_DIR / "taeler.yaml", encoding="utf-8") as f:
        taeler = yaml.safe_load(f)
    tal_geoms = load_tal_geometries(taeler)
    print(f"  {len(tal_geoms)} Täler mit Geometrie geladen")

    results = []

    for region, geojson_file in [
        ("ostalpen", "ave84.geojson"),
        ("westalpen", "westalpen_soiusa_sz.geojson"),
    ]:
        print(f"\nAnalysiere {region}...")
        borders = analyze(region, geojson_file)
        print(f"  {len(borders)} Grenzpaare")

        for (gg1, gg2), border_zone in borders.items():
            # Prepared geometry für schnellen Test
            for tal_name, tal_geom in tal_geoms.items():
                try:
                    intersection = tal_geom.intersection(border_zone)
                    if not intersection.is_empty and intersection.length > 0.02:
                        results.append((tal_name, gg1, gg2, intersection.length))
                except Exception:
                    pass

    # Ausgabe: nach Tal gruppiert
    by_tal = {}
    for tal, gg1, gg2, length in results:
        if tal not in by_tal:
            by_tal[tal] = []
        by_tal[tal].append((gg1, gg2, length))

    print("\n")
    print(f"{'Tal':<35} {'trennt (links)':<35} {'von (rechts)':<35}")
    print("=" * 105)
    for tal in sorted(by_tal.keys()):
        entries = sorted(by_tal[tal], key=lambda x: -x[2])
        for gg1, gg2, length in entries:
            print(f"{tal:<35} {gg1:<35} {gg2:<35}")

    print(f"\nGesamt: {len(by_tal)} Täler trennen Gebirgsgruppen")
