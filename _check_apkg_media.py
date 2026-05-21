"""Analysiert die Media-Dateien im .apkg und prüft auf fehlende/unbenutzte."""
import zipfile
import json
import sqlite3
import tempfile
import os
import re

apkg_path = "output/anki_alpen.apkg"

with zipfile.ZipFile(apkg_path) as apkg:
    media_map = json.loads(apkg.read("media"))
    media_files = set(media_map.values())
    print(f"=== Media-Dateien im .apkg: {len(media_files)} ===")

    # DB-Datei finden
    db_names = [n for n in apkg.namelist() if n.startswith("collection")]
    print(f"DB-Dateien: {db_names}")
    db_name = db_names[0] if db_names else None

    # SQLite-DB extrahieren
    db_data = apkg.read(db_name)
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".db")
    tmp.write(db_data)
    tmp.close()

    conn = sqlite3.connect(tmp.name)
    cur = conn.cursor()

    # Alle <img src="..."> aus Notes extrahieren
    cur.execute("SELECT flds FROM notes")
    referenced = set()
    img_pattern = re.compile(r'<img src="([^"]+)"')
    for (flds,) in cur.fetchall():
        for m in img_pattern.finditer(flds):
            referenced.add(m.group(1))

    conn.close()
    os.unlink(tmp.name)

print(f"\n=== Von Notes referenzierte Bilder: {len(referenced)} ===")

# In .apkg aber nicht referenziert
in_apkg_not_ref = media_files - referenced
print(f"\n=== Im .apkg aber NICHT referenziert: {len(in_apkg_not_ref)} ===")
for f in sorted(in_apkg_not_ref):
    print(f"  {f}")

# Referenziert aber nicht im .apkg
ref_not_in_apkg = referenced - media_files
print(f"\n=== Referenziert aber NICHT im .apkg: {len(ref_not_in_apkg)} ===")
for f in sorted(ref_not_in_apkg):
    print(f"  {f}")
