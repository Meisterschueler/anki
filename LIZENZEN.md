# Lizenzen der verwendeten Datenquellen

## Höhendaten

**Copernicus GLO-30 DEM**
- Quelle: European Space Agency (ESA) / Copernicus Programme
- Auflösung: 1 Bogensekunde (~30 m)
- Lizenz: [Copernicus DEM – Licence](https://spacedata.copernicus.eu/documents/20126/0/CSCDA_ESA_Mission-specific+Annex+%282%29.pdf) (im Wesentlichen CC-BY-4.0)
- Bezug: AWS Open Data — `s3://copernicus-dem-30m`
- Zitat: "© DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved."

## Gewässer, Grenzen, Täler

**OpenStreetMap**
- Quelle: OpenStreetMap Contributors
- Lizenz: [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/) (Open Data Commons Open Database License)
- Bezug: Overpass API (`overpass-api.de`)
- Zitat: "© OpenStreetMap contributors"
- Verwendete Daten: Flüsse (Relations `waterway=river`), Seen (`natural=water`), Ländergrenzen (`admin_level=2`), Täler (`natural=valley`)

## Gebirgsgruppen

**AVE84 — Alpenvereinseinteilung der Ostalpen 1984**
- Quelle: Deutscher/Österreichischer Alpenverein
- Polygone: Abgeleitet aus OpenStreetMap-Relationen (ODbL 1.0)

**Westalpen-Gliederung nach Boulaz/Höhne**
- Quelle: [Wikipedia Alpenkarte.svg](https://de.wikipedia.org/wiki/Alpen#/media/Datei:Alpenkarte.svg)
- Polygone: Abgeleitet aus OpenStreetMap-Relationen (ODbL 1.0)

## Einzugsgebiete

**HydroBASINS Level 08 Europe**
- Quelle: WWF / McGill University (hydrosheds.org)
- Lizenz: [HydroSHEDS License](https://www.hydrosheds.org/page/license) — frei für nicht-kommerzielle und kommerzielle Nutzung, Zitat erforderlich
- Zitat: "Lehner, B., Grill G. (2013): Global river hydrography and network routing: baseline data and new approaches to study the world's large river systems. Hydrological Processes, 27(15): 2171–2186."

## Farbpalette

**XCSoar "Mountainous" (Ramp 1)**
- Quelle: `XCSoar/src/Terrain/TerrainRenderer.cpp`
- Lizenz: [GPL-2.0-or-later](https://www.gnu.org/licenses/old-licenses/gpl-2.0.html)
- 13 Stützstellen, verwendet für die hypsometrische Kartenfarbe
