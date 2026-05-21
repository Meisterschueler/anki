"""Prüft die Geometrie-Quellen der fehlenden Talbilder."""
import yaml

with open("content/taeler.yaml", encoding="utf-8") as f:
    taeler = yaml.safe_load(f)
lookup = {t["name"]: t for t in taeler}

names = ["Prättigau", "Arvetal", "Durancetal", "Lauterbrunnental",
         "Reusstal", "Val d'Anniviers", "Val d'Hérens"]
for name in names:
    t = lookup.get(name, {})
    print(f"{name}: quelle={t.get('geometrie_quelle','?')}, fluss={t.get('fluss','?')}")
