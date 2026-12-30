# Anki-Alpen — Projekt-Instructions

## Zweck

Anki-Lern-Deck zur alpinen Geographie für Segelflieger. Drei Teildecks:
- **Übersicht** — gesamter Alpenraum (Haupttäler, Einzugsgebiete, Großgliederung)
- **Ostalpen** — Täler, Seen, Gipfel, Pässe, Gebirgsgruppen (AVE84), Einzugsgebiete
- **Westalpen** — gleiche Kartentypen (Boulaz/Höhne-Einteilung)

## Sprache

- Code, Kommentare, Commit-Messages, Antworten: **Deutsch**
- Variablennamen und Funktionsnamen: **Englisch** (Python-Konvention), aber fachliche Bezeichnungen (Täler, Seen, Pässe) bleiben deutsch
- YAML-Keys: deutsch (`name`, `geschlecht`, `geometrie_quelle`, `hoehe`, `azimut`)

## Build-Pipeline

Drei unabhängige Stufen, jede idempotent:

```
python -m src.acquire    # 1. Geodaten herunterladen (DEM, OSM, HydroBASINS)
python -m src.render     # 2. Karten-Layer rendern (Basemap, Kontext, Einteilung, Overlays)
python -m src.build      # 3. Anki-Deck (.apkg) zusammenbauen
```

Tests: `python -m pytest tests/ -x -q`

## Architektur

| Modul | Verantwortung |
|-------|---------------|
| `src/regions.py` | Region-Definitionen, BBox, `load_regions()` |
| `src/acquire.py` | Download DEM (Copernicus GLO-30), OSM-Overpass, Polygone |
| `src/render.py` | Orchestrierung: rendert alle Layer pro Region |
| `src/layers.py` | Standard-Layer: Basemap (Hillshade + Gewässer), Kontext, Einteilung |
| `src/cards.py` | Kartentyp-Overlays: Tal-Umrisslinien, Ringe, Pfeile, Fragezeichen |
| `src/build.py` | Deck-Assemblierung: HTML-Templates, Notes, `.apkg`-Export |

## Content-Struktur

```
content/
├── regions.yaml              # Regionen mit bbox, kartentypen
├── staedte.yaml              # Städte für Kontext-Layer
├── taeler.yaml               # Alle Täler: name, geschlecht, geometrie_quelle, fluss, laenge_km, trennt, bemerkung, quelle_url, …
├── talsysteme_baum.yaml      # Entwässerungshierarchie (Verschachtelung = mündet in)
├── {region}/
│   ├── taeler.yaml           # Namensliste → referenziert content/taeler.yaml
│   ├── seen.yaml             # name, geschlecht, lat, lon
│   ├── gipfel.yaml           # name, geschlecht, lat, lon, hoehe, gebirgsgruppe, [quelle], [wiki_langs], [schartenhoehe], [relationen]
│   ├── paesse.yaml           # name, geschlecht, lat, lon, hoehe, azimut, taeler
│   ├── gebirgsgruppen.yaml   # name, nr, osm_relation_id, grossgliederung, geschlecht, nachbarn
│   └── einzugsgebiete.yaml   # name, geschlecht, lat, lon
```

- Geometrien werden über den **Namen** mit GeoJSON in `data/osm/` verknüpft — keine hardcodierten Koordinaten im YAML
- Täler ohne OSM-Feature (`natural=valley`) nutzen Fluss-Fallback über `_RIVER_VALLEYS` in `cards.py`

## Daten-Trennung

| Verzeichnis | Versioniert | Inhalt |
|-------------|:-----------:|--------|
| `content/` | ✅ | YAML-Definitionen (Source of Truth) |
| `src/` | ✅ | Python-Code |
| `tests/` | ✅ | pytest-Tests |
| `data/` | ❌ | Heruntergeladene Geodaten (via `acquire`) |
| `output/` | ❌ | Generierte Bilder + `.apkg` |
| `_*.py` | ✅ | Analyse-/Debug-Skripte (nicht Teil der Pipeline) |

## Code-Konventionen

- **Pfade**: immer `pathlib.Path`, nie String-Pfade
- **Type-Hints**: auf allen öffentlichen Funktionen
- **Docstrings**: Modul-Level + nicht-triviale Funktionen
- **Bilder**: AVIF-Format, max 3840×2160 px, `cos(mid_lat)`-Aspektkorrektur
- **Projektion**: EPSG:4326 (Plate Carrée) mit Breitengrad-Korrektur
- **Koordinaten**: `[west, south, east, north]` für BBox, WGS84 Dezimalgrad

## Test-Strategie

| Ebene | Prüft |
|-------|-------|
| Content-Validierung | YAML-Syntax, Pflichtfelder, Koordinaten-Plausibilität |
| Render-Tests | Bildgröße, Format, Layer-Konsistenz |
| Build-Tests | Note-Anzahl pro Kartentyp, HTML-Struktur, Deck-Aufbau |
| Integration | Gesamtzahl Notes, `.apkg`-Struktur |

Bei jeder Inhaltsänderung (neues Tal, See, etc.) müssen die **Zähler-Assertions** in `test_build.py` und `test_integration.py` angepasst werden.

## Spezifikation

`README.md` auf Branch `clean` ist die alleinige Quelle der Wahrheit. Bei Widersprüchen zwischen Code und README: melden, nicht stillschweigend ändern.
