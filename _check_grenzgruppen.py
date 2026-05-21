"""Zeigt Westalpen-Gruppen und prüft Grenzgruppen zu Ostalpen."""
import yaml

with open("content/westalpen/gebirgsgruppen.yaml", encoding="utf-8") as f:
    west = yaml.safe_load(f)

with open("content/ostalpen/gebirgsgruppen.yaml", encoding="utf-8") as f:
    ost = yaml.safe_load(f)

ost_names = {g["name"] for g in ost}
west_names = {g["name"] for g in west}

print(f"=== Westalpen: {len(west)} Gruppen ===")
for g in west:
    nachbarn = g.get("nachbarn", [])
    # Prüfe ob Nachbarn in den Ostalpen vorkommen
    ost_nachbarn = [n for n in nachbarn if n in ost_names]
    marker = f"  ← grenzt an Ostalpen: {ost_nachbarn}" if ost_nachbarn else ""
    print(f"  {g['name']}{marker}")

print(f"\n=== Ostalpen-Gruppen die an Westalpen grenzen ===")
for g in ost:
    nachbarn = g.get("nachbarn", [])
    west_nachbarn = [n for n in nachbarn if n in west_names]
    if west_nachbarn:
        print(f"  {g['name']} → {west_nachbarn}")
