"""Temporär: Alle Modell-Templates + Stichprobe Notes inspizieren."""
import zipfile, json, sqlite3, tempfile, os

with zipfile.ZipFile("output/anki_alpen.apkg") as z:
    data = z.read("collection.anki2")
    tmp = tempfile.mktemp(suffix=".db")
    with open(tmp, "wb") as f:
        f.write(data)
    conn = sqlite3.connect(tmp)
    c = conn.cursor()

    col = c.execute("SELECT models FROM col").fetchone()[0]
    models = json.loads(col)

    for mid, m in models.items():
        name = m["name"]
        fields = [f["name"] for f in m["flds"]]
        print(f"=== {name} ===")
        print(f"  Fields: {fields}")
        for t in m["tmpls"]:
            print(f"  --- qfmt ---")
            print(t["qfmt"])
            print(f"  --- afmt ---")
            print(t["afmt"])
        print()

    # Stichprobe: Eine Note pro Modell
    print("=== NOTES (Stichprobe) ===")
    rows = c.execute("SELECT mid, flds FROM notes").fetchall()
    seen_models = set()
    for mid, flds in rows:
        if mid in seen_models:
            continue
        seen_models.add(mid)
        model_name = models.get(str(mid), {}).get("name", "?")
        fields = flds.split("\x1f")
        print(f"\n{model_name} (mid={mid}):")
        for i, field in enumerate(fields):
            preview = field[:120] + "..." if len(field) > 120 else field
            print(f"  {i}: {preview}")

    conn.close()
    os.remove(tmp)
