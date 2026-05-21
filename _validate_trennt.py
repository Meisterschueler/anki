"""Validiert alle trennt-Attribute gegen AVE84- und Westalpen-Nachbarn."""
import yaml
from pathlib import Path

# Lade Gebirgsgruppen (beide Systeme)
with open("content/ostalpen/gebirgsgruppen.yaml", encoding="utf-8") as f:
    gg_ost = yaml.safe_load(f)
with open("content/westalpen/gebirgsgruppen.yaml", encoding="utf-8") as f:
    gg_west = yaml.safe_load(f)

# Baue Nachbar-Map (kombiniert)
nachbarn = {}
for g in gg_ost + gg_west:
    nachbarn[g["name"]] = set(g.get("nachbarn", []))

# Lade Täler
with open("content/taeler.yaml", encoding="utf-8") as f:
    taeler = yaml.safe_load(f)

# Prüfe jedes trennt-Paar
print("=== Validierung trennt-Attribute ===\n")
fehler = 0
ok = 0
for t in taeler:
    trennt = t.get("trennt")
    if not trennt:
        continue
    a, b = trennt
    # Prüfe ob beide Gruppen existieren
    a_exists = a in nachbarn
    b_exists = b in nachbarn
    if not a_exists or not b_exists:
        missing = []
        if not a_exists:
            missing.append(a)
        if not b_exists:
            missing.append(b)
        print(f'FEHLER [{t["name"]}]: Gruppe(n) nicht gefunden: {missing}')
        fehler += 1
        continue
    # Prüfe ob sie Nachbarn sind
    if b not in nachbarn[a]:
        print(f'FEHLER [{t["name"]}]: {a} und {b} sind KEINE Nachbarn!')
        print(f'       {a} Nachbarn: {sorted(nachbarn[a])}')
        print(f'       {b} Nachbarn: {sorted(nachbarn[b])}')
        print()
        fehler += 1
    else:
        ok += 1

print(f"\n=== {ok} OK, {fehler} Fehler ===")
