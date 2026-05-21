"""Prüft Konsistenz der Tal-Referenzen in Pässen vs. taeler.yaml."""
import yaml
from pathlib import Path

# Kanonische Namen aus taeler.yaml
with open("content/taeler.yaml", encoding="utf-8") as f:
    all_taeler = yaml.safe_load(f)
canonical = {t["name"] for t in all_taeler}

# Alle Tal-Referenzen aus Pässen sammeln
refs = set()
for p in ["content/ostalpen/paesse.yaml", "content/westalpen/paesse.yaml"]:
    with open(p, encoding="utf-8") as f:
        items = yaml.safe_load(f)
    for item in items:
        for t in item.get("taeler", []):
            refs.add(t)

print("=== Tal-Referenzen in Pässen, die NICHT in taeler.yaml existieren ===")
missing = sorted(refs - canonical)
for m in missing:
    # Suche ähnliche
    similar = [c for c in canonical if m.lower().replace("ô", "o") in c.lower().replace("ô", "o") or c.lower().replace("ô", "o") in m.lower().replace("ô", "o")]
    print(f"  {m}  -->  ähnlich: {similar}")

print()
print("=== Alle Tal-Referenzen in Pässen ===")
for r in sorted(refs):
    match = r in canonical
    print(f"  {'OK' if match else '??'} {r}")
