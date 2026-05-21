"""Ermittelt BBoxen für fehlende Talgeometrien."""
import json

with open("data/osm/alpen_rivers.geojson", encoding="utf-8") as f:
    data = json.load(f)

targets = ["Landquart", "Arve", "Durance", "Weisse Lütschine",
           "Weiße Lütschine", "Reuss", "Navizence", "Borgne",
           "La Borgne", "La Navizence", "Navisence"]

for feat in data["features"]:
    name = feat.get("properties", {}).get("name", "")
    if any(t.lower() == name.lower() for t in targets) or "naviz" in name.lower() or "navis" in name.lower():
        coords = feat["geometry"]["coordinates"]
        if feat["geometry"]["type"] == "MultiLineString":
            all_c = [c for seg in coords for c in seg]
        else:
            all_c = coords
        lons = [c[0] for c in all_c]
        lats = [c[1] for c in all_c]
        print(f"{name}: [{min(lons):.2f}, {min(lats):.2f}, {max(lons):.2f}, {max(lats):.2f}]")
