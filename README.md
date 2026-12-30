# Anki "Alpen"

Dies ist die Spezifikation für das Anki-Deck "Alpen".

Mit diesem Projekt wird automatisch ein Deck für die Lernsoftware "Anki" generiert. Es heißt "Alpen", weil es zum Lernen der Geographie der Alpen bestimmt ist. Es richtet sich speziell an Segelflieger, d.h. an Personen, die sich im Alpenraum großräumig orientieren müssen.

## Aufbau des Decks

Das Deck ist mehrstufig aufgebaut (numerische Präfixe erzwingen die Sortierreihenfolge in Anki):

- **Alpen** (Hauptdeck)
  - **1 Übersicht** — Karten zur Gliederung des gesamten Alpenraums (eigene Basemap für den gesamten Alpenraum). Inhalte:
    - Haupttäler (vereinfachte, großräumige Täler, z.B. "Inntal" statt "Oberinntal"/"Unterinntal")
    - Einzugsgebiete der großen Flusssysteme
    - Großgliederung (Ostalpen: Nördliche/Zentrale/Südliche/Westliche; Westalpen: Östliche/Südwestliche)
  - **2 Ostalpen** (Subdeck nur für die Ostalpen)
    - Täler (feingranular, z.B. "Oberinntal", "Unterinntal")
    - Einzugsgebiete der regionalen Flusssysteme (Inn, Salzach, Lech, ...)
    - Seen
    - Gebirgsgruppen (nach AVE84 — Alpenvereinseinteilung der Ostalpen, 1984)
    - Gipfel
    - Pässe
  - **3 Westalpen** (Subdeck für die Westalpen)
    - Täler (feingranular)
    - Einzugsgebiete der regionalen Flusssysteme (Isère, Durance, Adda, ...)
    - Seen
    - Gebirgsgruppen (nach der Einteilung von Boulaz/Höhne, Quelle: [Wikipedia Alpenkarte](https://de.wikipedia.org/wiki/Alpen#/media/Datei:Alpenkarte.svg))
    - Gipfel
    - Pässe

## Karten

Allen Karten ist der prinzipielle Aufbau gemeinsam: Vorder- und/oder Rückseite haben eine stumme Karte der Alpen (oder einen Ausschnitt) und ggf. weitere Layer, die über Buttons vom Benutzer ein- und ausgeblendet werden können. Der Zustand der Buttons wird in der Session gespeichert.

Die meisten Kartentypen folgen dem **Recall-Prinzip** (Name → Karte): Die Vorderseite zeigt die Frage mit dem Namen ("Wo liegt der Brennerpass?") auf einer stummen Basemap ohne Markierung. Die Rückseite zeigt die Antwort mit einer Markierung auf der Karte (Ring, Linie, Polygon). Eine Ausnahme bilden die **Gebirgsgruppen**, die dem Recognition-Prinzip folgen (Karte → Name): Fragezeichen markieren die Position, der Lernende muss den Namen erraten.

#### Blindflug-Button

Auf der Vorderseite gibt es zusätzlich den Button **"Blindflug"**. Wenn aktiviert, wird die Basemap auf der Vorderseite ausgeblendet — es bleibt nur der Frage-Text. Die Rückseite zeigt weiterhin die volle Karte. Dies ermöglicht fortgeschrittenen Lernenden, die Position rein aus dem Gedächtnis zu konstruieren.

### Projektion und Bildformat

- Projektion: **EPSG:4326** (Plate Carrée / Equirectangular)
- Aspekt-Korrektur: **cos(mid_lat)** — korrigiert das Seitenverhältnis, damit 1° Länge und 1° Breite im Bild proportional korrekt dargestellt werden (ohne Korrektur wäre die Karte bei 47° N um ~47% zu breit)
- Bildformat: **AVIF** (konfigurierbar über `IMG_EXT` in `src/regions.py`)
- Alle Layer eines Subdecks haben identische Abmessungen
- Maximale Abmessungen: Die längste Seite ist max. **3840 px**, die kürzeste max. **2160 px** (hartes Maximum). Bei den Ostalpen ist die X-Achse die längere, bei den Westalpen die Y-Achse.
- Zielgeräte: Desktop und Mobil
- Kartenausschnitt: Jedes Subdeck zeigt den vollständigen jeweiligen Alpenraum

### Datenquellen

- **DEM**: Copernicus GLO-30 (1 arc-second, ~30 m)
- **Flüsse, Seen, Ländergrenzen**: OpenStreetMap
- **Täler**: OpenStreetMap (manuell kuratierte Liste)
- **Gebirgsgruppen Ostalpen**: AVE84 (Alpenvereinseinteilung 1984)
- **Gebirgsgruppen Westalpen**: Boulaz/Höhne (nach Wikipedia Alpenkarte.svg)
- **Einzugsgebiete**: HydroBASINS Level 08 Europe (hydrosheds.org)

## Standardlayer

Jede Karte hat drei Standardlayer, die übereinander dargestellt werden:

1. **Stumme Karte** (immer sichtbar)
2. **Kontext-Layer** (ein-/ausblendbar per Button "Kontext")
3. **Einteilungs-Layer** (ein-/ausblendbar per Button "Einteilung")

### Stumme Karte

Die stumme Karte zeigt das Relief (Hillshade), sowie sichtbare Flüsse, Seen und Meere. Sie wird mit Lichteinfall aus **315°** (Nordwest), einer Lichthöhe von **30°** und einer vertikalen Überhöhung von **2×** gerendert. Die Kombination aus flachem Lichtwinkel und Überhöhung erzeugt ein plastisches, knackiges Relief.

Die **Farbcodierung** ist hypsometrisch (Höhe → Farbe), basierend auf der XCSoar-Palette "Mountainous" (13 Stützstellen): Mintgrün (Tiefland, 0 m) → Gelb (1000 m) → Warmbraun (1500 m) → Hellgrau (3000 m) → Lavendel/Blaulila (5000 m+). Die Palette ist in der Segelflug-Navigation bewährt und in `HYPSOMETRIC_PALETTE` in `src/layers.py` definiert.

Für die Subdecks "Ostalpen" und "Westalpen" wird eine zusätzliche **rotierte** Version mit Lichteinfall aus **135°** gerendert. Beide Versionen haben in ihrer oberen rechten Ecke einen Nordpfeil — auf der Normalansicht zeigt er nach oben, auf der rotierten Ansicht (Süd oben) nach unten. Mit Klick auf den Nordpfeil wird die jeweils andere Beleuchtungsvariante gezeigt. Auch dieser Zustand wird in der Session gespeichert.

**Technische Umsetzung (Option C):** Zwei vorgerenderte Basemaps pro Region — 315° (Nord-oben) und 135° + 180°-Drehung (Süd-oben). Per Klick wird die sichtbare Basemap gewechselt und alle Overlays per CSS `transform: rotate(180deg)` gedreht. So bleibt die Hillshade-Beleuchtung in beiden Orientierungen physikalisch korrekt (Licht immer von links oben).

### Kontext-Layer

Zeigt **Städte** und **Ländergrenzen**. Dieser Layer ist mit dem Button "Kontext" ein- und ausblendbar.

- **Basisstädte** sind in jeder Region sichtbar (sofern im Kartenausschnitt)
- **Zusätzliche Städte** erscheinen nur in den Regionen, in deren Ausschnitt sie liegen
- Die konkreten Städte sind in `content/staedte.yaml` definiert

### Einteilungs-Layer

Zeigt die Einteilung des jeweiligen Alpenraums. Alle Einteilungs-Layer sind grundsätzlich **halbtransparent**. Benachbarte Polygone werden durch eine gleichmäßige Lücke voneinander abgegrenzt (jedes Polygon wird im Pixelraum um einen festen Betrag geschrumpft). In jedem Polygon wird eine automatisch generierte **Abkürzung** des Namens angezeigt (weiße Schrift mit schwarzem Rand, im Schwerpunkt des Polygons).

- **1 Übersicht**: Großgliederung — Nördliche/Zentrale/Südliche/Westliche Ostalpen und Östliche/Südwestliche Westalpen, aggregiert aus den AVE84- und Boulaz/Höhne-Daten
- **2 Ostalpen**: Gebirgsgruppen nach AVE84 (Alpenvereinseinteilung 1984), farblich nach Großgliederung:
  - Nördliche Ostalpen: **türkis**
  - Zentrale Ostalpen: **orange**
  - Südliche Ostalpen: **grün**
  - Westliche Ostalpen: **violett**
- **3 Westalpen**: Gebirgsgruppen nach Boulaz/Höhne, farblich nach Großgliederung:
  - Östliche Westalpen: **blau**
  - Südwestliche Westalpen: **rosa**

Dieser Layer ist mit dem Button "Einteilung" ein- und ausblendbar.

## Kartentypen

### Täler

- **Vorderseite**: "Wo liegt [Artikel] [Talname]?" (z.B. "Wo liegt das Inntal?", "Wo liegt der Vinschgau?") — Stumme Karte ohne Markierung. Der Artikel richtet sich nach dem grammatischen Geschlecht (`geschlecht` in YAML). Falls das Tal Gebirgsgruppen trennt (`trennt` in YAML), wird die Frage ergänzt: "Welche Gebirgsgruppen trennt es?" Falls das Tal in der Entwässerungshierarchie (`talsysteme_baum.yaml`) ein Mündungstal hat, wird gefragt: "In welche Täler mündet es?"
- **Rückseite**: Name des Tals. Eine **rote Umrisslinie** (gebufferter Korridor entlang des Talverlaufs) markiert das Tal. Täler ohne OSM-Valley-Feature (z.B. Veltlintal, Vorderrheintal) nutzen die Flusslinie als Geometrie-Fallback.

### Seen

- **Vorderseite**: "Wo liegt [Artikel] [Seename]?" (z.B. "Wo liegt der Bodensee?") — Stumme Karte ohne Markierung.
- **Rückseite**: Name des Sees. Ein **roter Ring** mit einem **blauen Punkt** (Seesymbol) markiert die Position.

### Gebirgsgruppen

Eine Gebirgsgruppe wird durch ein Polygon definiert. Auf der Vorderseite wird das Polygon nicht direkt angezeigt, damit der Lernende die Form nicht wiedererkennt. Stattdessen wird gefragt: "Welche Gebirgsgruppe ist das?" und das Polygon wird durch **rote Fragezeichen mit dünnem weißen Rand** ersetzt.

**Fragezeichen-Platzierungs-Algorithmus:**

1. Finde den **größten einbeschriebenen Kreis** innerhalb des Polygons (Largest Inscribed Circle).
2. Setze ein Fragezeichen in diesen Kreis, so groß wie der Kreis es erlaubt.
3. Markiere diese Fläche als belegt.
4. Finde den nächstgrößten einbeschriebenen Kreis in der verbleibenden freien Fläche des Polygons.
5. Wiederhole ab Schritt 2 — **abbrechen**, wenn der neue Kreis kleiner als **1/3 des ersten** wäre.

- **Vorderseite**: Fragezeichen-Darstellung + Frage "Welche Gebirgsgruppe ist das?"
- **Rückseite**: Name der Gebirgsgruppe und der **Polygon-Umriss** (nur Kontur, nicht gefüllt) anstelle der Fragezeichen.

### Gipfel

- Es werden nur **Gipfel mit mindestens einer Relation** (`relationen` in YAML) als Karten erzeugt.
- **Vorderseite**: "Wo liegt [Artikel] [Gipfelname]? In welcher Gebirgsgruppe ist das? In welche Richtung und wie weit sind folgende Berge entfernt: [Liste der Relationsgipfel]?" (z.B. "Wo liegt die Zugspitze? In welcher Gebirgsgruppe ist das? In welche Richtung und wie weit sind folgende Berge entfernt: Wildspitze?") — Stumme Karte ohne Markierung. Der Artikel richtet sich nach dem grammatischen Geschlecht (`geschlecht` in YAML).
- **Rückseite**: Name des Gipfels, Höhe und Gebirgsgruppe. Ein **roter Ring** mit einem **roten Dreieck** (Bergsymbol) markiert die Position. Zusätzlich wird der **Umriss der zugehörigen Gebirgsgruppe** als roter Polygon-Umriss eingezeichnet (falls in den Daten vorhanden). **Pfeile zu benachbarten Gipfeln** mit Richtung und Entfernung werden eingezeichnet. Die Antwort listet die Relationen als "Name (Richtung, km)".

### Pässe

- **Vorderseite**: "Wo liegt [Artikel] [Passname]? Welche Täler verbindet [Pronomen]?" (z.B. "Wo liegt das Timmelsjoch? Welche Täler verbindet es?") — Stumme Karte ohne Markierung.
- **Rückseite**: Name des Passes, Höhe und verbundene Täler. Ein **roter Ring** mit einem **roten ][‑Symbol** (Passsymbol, nach Azimut rotiert) markiert die Position.

### Einzugsgebiete

- **Vorderseite**: "Wo fließt [Artikel] [Flussname] und wie sieht [Possessiv] Einzugsgebiet aus?" (z.B. "Wo fließt die Salzach und wie sieht ihr Einzugsgebiet aus?") — Stumme Karte ohne Markierung. Artikel und Possessivpronomen richten sich nach dem grammatischen Geschlecht (`geschlecht` in YAML).
- **Rückseite**: Flussname. Der **Umriss des Einzugsgebiets** (rote Linie) und der **Flussverlauf** (blaue Linie) markieren das Gebiet.

### Großgliederung

- **Vorderseite**: "Wo liegen die [Name]?" (z.B. "Wo liegen die Nördlichen Ostalpen?") — Karte ohne Markierung.
- **Rückseite**: Ein **rotes Polygon**, das den gefragten Bereich markiert, sowie die geographischen Merkmale (Täler, Flüsse), die diese Grenze definieren.