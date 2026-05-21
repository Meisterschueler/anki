"""Analysiert, welche Täler Gebirgsgruppen voneinander trennen.

Methode: Für jedes Nachbar-Paar von Gebirgsgruppen wird geprüft,
ob ein Tal geometrisch zwischen den beiden Polygonen liegt
(d.h. das Tal-Feature berührt/schneidet die Grenze beider Gruppen).
"""
import yaml
import json
from pathlib import Path
from shapely.geometry import shape, LineString, MultiLineString
from shapely.ops import unary_union

DATA_DIR = Path("data")
CONTENT_DIR = Path("content")


def load_geojson(path):
    if not path.exists():
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_gg_polygons(geojson_path):
    """Lädt Gebirgsgruppen-Polygone als {name: shapely_geom}."""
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


def load_valleys():
    """Lädt alle Tal-Geometrien (OSM valleys + rivers)."""
    valleys = {}

    # OSM valleys
    gj = load_geojson(DATA_DIR / "osm" / "alpen_valleys.geojson")
    if gj:
        for feat in gj["features"]:
            name = feat["properties"].get("name", "")
            if name:
                geom = shape(feat["geometry"])
                valleys[name.lower()] = geom

    # Rivers
    gj = load_geojson(DATA_DIR / "osm" / "alpen_rivers.geojson")
    if gj:
        for feat in gj["features"]:
            name = feat["properties"].get("name", "")
            if name:
                geom = shape(feat["geometry"])
                valleys[f"river:{name.lower()}"] = geom

    return valleys


def find_separating_valleys():
    """Findet Täler, die zwischen Gebirgsgruppen-Paaren liegen."""
    # Taeler laden
    with open(CONTENT_DIR / "taeler.yaml", encoding="utf-8") as f:
        taeler = yaml.safe_load(f)
    tal_lookup = {t["name"]: t for t in taeler}

    results = []

    for region, geojson_file in [
        ("ostalpen", "ave84.geojson"),
        ("westalpen", "westalpen_soiusa_sz.geojson"),
    ]:
        gg_path = DATA_DIR / "gebirgsgruppen" / geojson_file
        gg_polys = load_gg_polygons(gg_path)

        if not gg_polys:
            print(f"Keine Polygone für {region}")
            continue

        # Nachbar-Paare aus YAML
        with open(CONTENT_DIR / region / "gebirgsgruppen.yaml", encoding="utf-8") as f:
            gg_list = yaml.safe_load(f)

        pairs = set()
        for gg in gg_list:
            for n in gg.get("nachbarn", []):
                pair = tuple(sorted([gg["name"], n]))
                pairs.add(pair)

        # Für jedes Paar: Grenze berechnen und prüfen welche Täler diese kreuzen
        for gg1_name, gg2_name in sorted(pairs):
            poly1 = gg_polys.get(gg1_name)
            poly2 = gg_polys.get(gg2_name)
            if poly1 is None or poly2 is None:
                continue

            # Gemeinsame Grenze (buffered intersection)
            border = poly1.buffer(0.02).intersection(poly2.buffer(0.02))
            if border.is_empty:
                continue

            # Prüfe welche unserer Projekt-Täler in dieser Grenzzone liegen
            for tal in taeler:
                tal_name = tal["name"]
                fluss = tal.get("fluss", "")

                # Versuche Tal-Geometrie zu finden
                tal_geom = None

                # Direkt in valleys
                valleys_gj = load_geojson(DATA_DIR / "osm" / "alpen_valleys.geojson")
                if valleys_gj:
                    for feat in valleys_gj["features"]:
                        fname = feat["properties"].get("name", "")
                        if fname.lower() == tal_name.lower():
                            tal_geom = shape(feat["geometry"])
                            break

                # Fluss-Fallback
                if tal_geom is None and fluss:
                    rivers_gj = load_geojson(DATA_DIR / "osm" / "alpen_rivers.geojson")
                    if rivers_gj:
                        for feat in rivers_gj["features"]:
                            fname = feat["properties"].get("name", "")
                            if fname.lower() == fluss.lower() or fname == fluss:
                                tal_geom = shape(feat["geometry"])
                                break

                if tal_geom is None:
                    continue

                # Prüfe ob Tal die Grenzzone kreuzt
                intersection = tal_geom.intersection(border)
                if not intersection.is_empty and intersection.length > 0.01:
                    results.append({
                        "region": region,
                        "tal": tal_name,
                        "gg1": gg1_name,
                        "gg2": gg2_name,
                        "overlap_len": intersection.length,
                    })

    return results


if __name__ == "__main__":
    print("Analyse: Welche Täler trennen Gebirgsgruppen?")
    print("=" * 70)
    print()

    results = find_separating_valleys()

    # Deduplizieren: gleiches Tal kann mehrere Paare trennen
    by_tal = {}
    for r in results:
        key = r["tal"]
        if key not in by_tal:
            by_tal[key] = []
        by_tal[key].append(r)

    print(f"{'Tal':<30} {'trennt':<60}")
    print("-" * 90)
    for tal, entries in sorted(by_tal.items()):
        pairs = set()
        for e in entries:
            pairs.add((e["gg1"], e["gg2"]))
        for gg1, gg2 in sorted(pairs):
            print(f"{tal:<30} {gg1} | {gg2}")
    print()
    print(f"Gesamt: {len(by_tal)} Täler trennen Gebirgsgruppen")
