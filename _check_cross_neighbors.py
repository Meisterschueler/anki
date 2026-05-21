"""Prüft geometrische Nachbarschaft zwischen Ost- und Westalpen-Gruppen."""
import json
import yaml
from shapely.geometry import shape

# GeoJSON laden
GEOJSON_DIR = "data/gebirgsgruppen"

with open(f"{GEOJSON_DIR}/ave84.geojson", encoding="utf-8") as f:
    ost_geojson = json.load(f)
with open(f"{GEOJSON_DIR}/alpenkarte_trackfex.geojson", encoding="utf-8") as f:
    west_geojson = json.load(f)

# YAML-definierte Gruppen (nur diese zählen)
with open("content/ostalpen/gebirgsgruppen.yaml", encoding="utf-8") as f:
    ost_yaml = {item["name"] for item in yaml.safe_load(f)}
with open("content/westalpen/gebirgsgruppen.yaml", encoding="utf-8") as f:
    west_yaml = {item["name"] for item in yaml.safe_load(f)}

# Features mit Geometrien — nur YAML-definierte Gruppen
ost_groups = []
for feat in ost_geojson["features"]:
    name = feat["properties"]["name"]
    if name not in ost_yaml:
        continue
    try:
        geom = shape(feat["geometry"])
        if geom.is_valid:
            ost_groups.append((name, geom))
    except Exception:
        pass

west_groups = []
for feat in west_geojson["features"]:
    name = feat["properties"]["name"]
    if name not in west_yaml:
        continue
    try:
        geom = shape(feat["geometry"])
        if geom.is_valid:
            west_groups.append((name, geom))
    except Exception:
        pass

print(f"Ostalpen: {len(ost_groups)} Gruppen (YAML-gefiltert)")
print(f"Westalpen: {len(west_groups)} Gruppen (YAML-gefiltert)")
print()

# Prüfe Nachbarschaft: Polygone die sich berühren oder < 5km Abstand haben
# (5km ≈ 0.045° bei ~47°N)
BUFFER_DEG = 0.045

print("=== Systemübergreifende Nachbarpaare ===\n")
pairs = []
for o_name, o_geom in ost_groups:
    for w_name, w_geom in west_groups:
        # Direkt berühren oder überlappen?
        if o_geom.intersects(w_geom) or o_geom.touches(w_geom):
            dist = 0.0
            pairs.append((o_name, w_name, dist, "berühren"))
        else:
            dist = o_geom.distance(w_geom)
            if dist < BUFFER_DEG:
                pairs.append((o_name, w_name, dist, f"Abstand {dist:.4f}°"))

# Sortieren nach Abstand
pairs.sort(key=lambda x: x[2])

for o_name, w_name, dist, info in pairs:
    print(f"  {o_name:30s} ↔ {w_name:25s}  ({info})")

print(f"\n=== {len(pairs)} Paare gefunden ===")
