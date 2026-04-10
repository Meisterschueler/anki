# Entwicklerdokumentation

Diese Dokumentation beschreibt die technische Architektur des Anki-Alpen-Projekts. Die fachliche Spezifikation (Was wird generiert?) steht in der [README.md](README.md).

## Begriffe

| Begriff | Bedeutung | Verzeichnis | Versioniert? |
|---------|-----------|-------------|--------------|
| **Inhalte** | Manuell kuratierte Lehrinhalte: welche Täler, Gipfel, Seen etc. ins Deck kommen, inkl. Metadaten | `content/` | Ja |
| **Quelldaten** | Heruntergeladene externe Geodaten: DEM-Tiles, OSM-Extrakte, Gebirgsgruppen-Polygone | `data/` | Nein |
| **Code** | Python-Module der Build-Pipeline | `src/` | Ja |
| **Artefakte** | Generierte Dateien: Bilder, .apkg-Deck | `output/` | Nein |

Diese vier Kategorien sind **strikt getrennt** — sowohl im Dateisystem als auch konzeptionell. Inhalte beschreiben *was* gelehrt wird, Quelldaten liefern das *Rohmaterial*, Code definiert *wie* generiert wird, und Artefakte sind das *Ergebnis*.

## Architekturprinzipien

### Trennung von Inhalt, Daten und Code

- **Inhalte** sind deklarativ (YAML/GeoJSON) und enthalten keine Logik
- **Quelldaten** werden nie manuell editiert sondern nur heruntergeladen
- **Code** referenziert Inhalte und Quelldaten nur über definierte Pfade
- Keine hartkodierten Lehrinhalte im Code (z.B. keine Gipfelliste in einem Python-Skript)

### Modularisierung

- Jede Pipeline-Stufe ist ein eigenständiges Modul mit klarer Ein-/Ausgabe
- Module kommunizieren über das Dateisystem (Quelldaten → Zwischenergebnisse → Artefakte)
- Gemeinsame Hilfsfunktionen liegen in einem eigenen Modul

### Idempotenz

- Jede Pipeline-Stufe kann beliebig oft ausgeführt werden und liefert dasselbe Ergebnis
- Bereits vorhandene Artefakte werden nur dann neu generiert, wenn sich Eingaben geändert haben (Dependency-Tracking über `.deps.json`-Dateien)

### Testbarkeit

- Module haben keine globalen Seiteneffekte
- Funktionen nehmen Pfade und Parameter als Argumente entgegen — kein implizites Lesen von globalen Variablen
- Tests prüfen sowohl die Pipeline-Logik (Unit) als auch die generierten Artefakte (Integration)

## Verzeichnisstruktur

```
anki/
├── README.md                   # Produktspezifikation
├── ENTWICKLUNG.md              # Diese Datei
├── requirements.txt
│
├── content/                    # INHALTE (manuell kuratiert)
│   ├── regions.yaml            # Regionsdefinitionen (Extents, Basemap-Parameter)
│   ├── staedte.yaml            # Städte für den Kontext-Layer
│   ├── taeler.yaml             # Zentrale Tal-Attribute: name, geschlecht, fluss, …
│   ├── talsysteme_baum.yaml    # Entwässerungshierarchie
│   ├── uebersicht/
│   │   ├── taeler.yaml         # Namensliste → referenziert content/taeler.yaml
│   │   ├── einzugsgebiete.yaml
│   │   └── grossgliederung.yaml
│   ├── ostalpen/
│   │   ├── taeler.yaml         # Namensliste → referenziert content/taeler.yaml
│   │   ├── gebirgsgruppen.yaml
│   │   ├── seen.yaml
│   │   ├── gipfel.yaml
│   │   └── paesse.yaml
│   └── westalpen/
│       ├── taeler.yaml         # Namensliste → referenziert content/taeler.yaml
│       ├── gebirgsgruppen.yaml
│       ├── seen.yaml
│       ├── gipfel.yaml
│       └── paesse.yaml
│
├── data/                       # QUELLDATEN (heruntergeladen, .gitignore)
│   ├── dem/                    # SRTM 90m Tiles
│   ├── osm/                    # OpenStreetMap-Extrakte (GeoJSON)
│   └── gebirgsgruppen/         # AVE84, Boulaz/Höhne Polygone (GeoJSON)
│
├── src/                        # CODE
│   ├── acquire.py              # Stufe 1: Quelldaten herunterladen
│   ├── render.py               # Stufe 2: Bilder generieren
│   ├── build.py                # Stufe 3: Deck zusammenbauen
│   ├── regions.py              # Regionsdefinitionen und Extent-Berechnung
│   ├── layers.py               # Layer-Rendering (Basemap, Kontext, Einteilung)
│   ├── cards.py                # Kartentyp-spezifische Logik (Fragezeichen, Ringe, etc.)
│   └── utils.py                # Gemeinsame Hilfsfunktionen
│
├── output/                     # ARTEFAKTE (generiert, .gitignore)
│   ├── images/
│   │   ├── uebersicht/
│   │   ├── ostalpen/
│   │   └── westalpen/          # zurückgestellt
│   └── anki_alpen.apkg         # Einzelnes Deck mit allen Subdecks
│
└── tests/
    ├── conftest.py
    ├── test_render.py          # Bildabmessungen, Formatprüfung
    ├── test_build.py           # Deck-Struktur, Kartenzahl
    └── test_content.py         # Inhaltsdefinitionen validieren
```

## Pipeline

Die Build-Pipeline hat drei Stufen. Jede Stufe hat klar definierte Eingaben und Ausgaben:

```
content/ + data/
       │
       ▼
┌─────────────┐     ┌─────────────┐     ┌─────────────┐
│  1. acquire  │────▶│  2. render   │────▶│  3. build    │
│              │     │              │     │              │
│ Quelldaten   │     │ Bilder       │     │ .apkg Deck   │
│ herunterladen│     │ generieren   │     │ zusammenbauen│
└─────────────┘     └─────────────┘     └─────────────┘
       │                   │                   │
       ▼                   ▼                   ▼
    data/            output/*/images/     output/anki_alpen.apkg
```

### Stufe 1: acquire

- **Eingabe**: URLs und Parameter (im Code definiert, da externe API-Adressen keine Lehrinhalte sind)
- **Ausgabe**: `data/` mit DEM-Tiles und OSM-Extrakten
- **Trigger**: Manuell, nur bei Bedarf (Quelldaten ändern sich selten)

### Stufe 2: render

- **Eingabe**: `content/` (was darstellen) + `data/` (womit darstellen)
- **Ausgabe**: `output/*/images/` mit allen Bildlayern pro Region
- **Ablauf pro Region**:
  1. Basemap rendern (Hillshade + Gewässer)
  2. Standardlayer rendern (Kontext, Einteilung)
  3. Kartentyp-spezifische Layer rendern (Marker, Linien, Polygone, Fragezeichen)

### Stufe 3: build

- **Eingabe**: `content/` (Kartendefinitionen) + `output/*/images/` (gerenderte Bilder)
- **Ausgabe**: `output/anki_alpen.apkg` — ein einzelnes Deck mit allen Subdecks (Übersicht, Ostalpen, später Westalpen)
- **Ablauf**: Erzeugt Anki-Notes mit HTML-Templates, bindet Bilder als Media ein, baut .apkg

### Ausführung

```bash
python -m src.acquire          # Quelldaten herunterladen
python -m src.render           # Bilder generieren
python -m src.build            # Deck bauen
python -m pytest tests/        # Tests
```

## Regionen

Eine **Region** ist die zentrale Organisationseinheit. Jede Region definiert:

| Eigenschaft | Beispiel Ostalpen |
|------------|-------------------|
| Name | `ostalpen` |
| Extent (Bounding Box) | Wird so berechnet, dass der gesamte Alpenraum der Region sichtbar ist |
| Bildorientierung | Querformat (X > Y) |
| Basemap-Varianten | Normal (315°) + Rotiert (135°) |
| Einteilungssystem | AVE84 |
| Kartentypen | Täler, Seen, Gebirgsgruppen, Gipfel, Pässe |

Die Region "Übersicht" ist ein Sonderfall: sie deckt den gesamten Alpenraum ab, hat keine rotierte Basemap und eigene Kartentypen (Haupttäler, Einzugsgebiete, Großgliederung).

Regionen werden deklarativ in `content/regions.yaml` definiert:

```yaml
uebersicht:
  name: "Übersicht"
  basemap_rotation: false
  kartentypen: [taeler, einzugsgebiete, grossgliederung]

ostalpen:
  name: "Ostalpen"
  basemap_rotation: true
  einteilung: "ave84"
  kartentypen: [taeler, seen, gebirgsgruppen, gipfel, paesse]

westalpen:
  name: "Westalpen"                  # zurückgestellt
  basemap_rotation: true
  einteilung: "boulaz_hoehne"
  kartentypen: [taeler, seen, gebirgsgruppen, gipfel, paesse]
```

## Konkrete Inhalte (Erstausstattung)

Die folgenden Listen definieren den Mindestumfang für die erste Version. Sie dienen als Vorlage für die entsprechenden YAML-Dateien in `content/`. **Sobald die YAML-Dateien existieren, sind diese die alleinige Quelle** — die Listen hier werden dann entfernt.

### Haupttäler (Übersicht → `content/taeler.yaml`, regionen: [uebersicht])

Inntal, Rheintal, Etschtal, Drautal, Rhônetal, Ennstal, Salzachtal, Murtal, Mürztal, Wipptal

### Einzugsgebiete (Übersicht → `content/uebersicht/einzugsgebiete.yaml`)

Rhein, Donau, Rhône, Po, Etsch

### Städte (Kontext-Layer → `content/staedte.yaml`)

- **Basisstädte**: Wien, München, Lyon, Marseille, Laibach, Innsbruck
- **Zusätzliche Städte**: Aosta, Barcelonnette, Bozen, Meran, Briançon
```

## Inhaltsformat

Lehrinhalte werden als YAML-Dateien definiert. Jeder Eintrag hat mindestens einen `name` und eine Geometrie-Referenz.

### Punktförmige Inhalte (Gipfel, Seen, Pässe)

```yaml
# content/ostalpen/gipfel.yaml
- name: "Großglockner"
  lat: 47.0742
  lon: 12.6947
  hoehe: 3798
  gebirgsgruppe: "Glocknergruppe"

- name: "Wildspitze"
  lat: 46.8853
  lon: 10.8672
  hoehe: 3768
  gebirgsgruppe: "Ötztaler Alpen"
```

### Pässe

Pässe haben zusätzlich eine Übergangsachse (Azimut in Grad), die die Richtung des Doppelpfeils bestimmt:

```yaml
# content/ostalpen/paesse.yaml
- name: "Brennerpass"
  lat: 47.0422
  lon: 11.5078
  hoehe: 1370
  azimut: 170        # Richtung des Doppelpfeils (Grad, 0=Nord)
  taeler: ["Wipptal", "Eisacktal"]
```

### Linienförmige Inhalte (Täler)

Attribute zentral in `content/taeler.yaml`:
```yaml
- name: "Oberinntal"
  geschlecht: "n"
  geometrie_quelle: "osm"
  fluss: "Inn"
  laenge_km: 90
  quelle_url: "https://de.wikipedia.org/wiki/Oberinntal"
```

Regionale Namenslisten in `content/{region}/taeler.yaml`:
```yaml
# content/ostalpen/taeler.yaml
- Oberinntal
- Unterinntal
- Oberengadin
```

### Polygonförmige Inhalte (Gebirgsgruppen, Einzugsgebiete)

Polygone kommen direkt aus den Quelldaten (GeoJSON) und werden über den Namen verknüpft. Die YAML-Datei enthält nur Metadaten und die Zuordnung zur Großgliederung:

```yaml
# content/ostalpen/gebirgsgruppen.yaml definiert die AVE84-Gruppen
# mit Name, Nr, Großgliederung (N/Z/S/W) und OSM-Relations-ID(s).
# acquire.py lädt damit die Polygone via Overpass und erzeugt
# data/gebirgsgruppen/ave84.geojson.
```

## Tests

### Teststrategie

| Ebene | Was wird geprüft | Wann |
|-------|-----------------|------|
| **Content-Validierung** | YAML-Syntax, Pflichtfelder, Koordinaten im gültigen Bereich | Vor jedem Build |
| **Render-Tests** | Bildabmessungen ≤ 3840×2160, korrektes Format (IMG_EXT), Layer-Größen identisch | Nach Render |
| **Build-Tests** | Deck-Struktur, erwartete Kartenzahl, alle Medien eingebettet | Nach Build |

### Beispiel

```python
def test_image_dimensions():
    """Alle Bilder müssen innerhalb der 3840×2160-Grenze liegen."""
    for image_path in output_images():
        w, h = get_dimensions(image_path)
        assert max(w, h) <= 3840
        assert min(w, h) <= 2160
```

## Konventionen

### Dateinamen

- Kleinbuchstaben, Unterstriche als Trenner: `ostalpen_taeler.yaml`
- Regionsname als Präfix bei regionsspezifischen Dateien
- Bildnamen: `{region}_{layer}_{variante}.{IMG_EXT}`

### Python

- Python ≥ 3.11
- Type Hints für alle öffentlichen Funktionen
- Docstrings für Module und nicht-triviale Funktionen
- `pathlib.Path` statt String-Pfade
- Abhängigkeiten in `requirements.txt`

### YAML

- UTF-8
- Koordinaten als Dezimalgrad (WGS84)
- Listen von Items mit `-` Syntax

### Git

- `data/` und `output/` in `.gitignore`
- `content/` und `src/` versioniert
