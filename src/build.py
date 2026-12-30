"""Stufe 3: Anki-Deck zusammenbauen.

Erzeugt aus content/ und output/images/ ein einzelnes .apkg-Deck
mit der Struktur: Alpen → Übersicht | Ostalpen | (Westalpen)

Usage:
    python -m src.build
"""

import argparse
import hashlib
import logging
from pathlib import Path

import genanki
import yaml

from src.cards import get_drainage_chain
from src.regions import CONTENT_DIR, DATA_DIR, IMG_EXT, OUTPUT_DIR, Region, load_regions

logger = logging.getLogger(__name__)

# ==============================================================
# Stabile IDs (deterministisch aus Strings)
# ==============================================================

def _stable_id(name: str) -> int:
    """Erzeugt eine stabile numerische ID aus einem String (für genanki)."""
    h = hashlib.sha256(name.encode()).hexdigest()
    return int(h[:10], 16)


# ==============================================================
# CSS + JavaScript für Layer-Buttons
# ==============================================================

CARD_CSS = """\
.card {
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  font-size: 16px;
  text-align: center;
  color: #333;
  background: #fff;
  padding: 8px;
}
.map-container {
  position: relative;
  display: inline-block;
  max-width: 100%;
}
.map-container img {
  max-width: 100%;
  height: auto;
  display: block;
}
.basemap-rotated {
  display: none;
}
.overlay-wrap {
  position: absolute;
  top: 0;
  left: 0;
  width: 100%;
  height: 100%;
}
.overlay-wrap.rotated {
  transform: rotate(180deg);
}
.overlay {
  position: absolute;
  top: 0;
  left: 0;
  width: 100%;
  height: 100%;
  pointer-events: none;
}
.overlay.clickable {
  pointer-events: auto;
  cursor: pointer;
}
.hidden {
  display: none !important;
}
.controls {
  position: absolute;
  top: 8px;
  left: 8px;
  display: flex;
  gap: 6px;
  z-index: 5;
  flex-wrap: wrap;
}
.controls button {
  padding: 5px 12px;
  font-size: 12px;
  color: #2E86C1;
  background: rgba(235, 245, 251, 0.9);
  border: 1px solid #AED6F1;
  border-radius: 5px;
  cursor: pointer;
  line-height: normal;
}
.controls button:hover {
  background: rgba(212, 230, 241, 0.95);
}
.controls button.active {
  background: rgba(174, 214, 241, 0.95);
  color: #1a5276;
  border-color: #85c1e9;
}
.question {
  font-size: 20px;
  font-weight: bold;
  margin: 12px 0 4px;
}
.answer {
  font-size: 22px;
  font-weight: bold;
  margin: 8px 0;
}
.detail {
  font-size: 16px;
  color: #555;
  margin: 4px 0;
}
"""

# JavaScript für persistentes Layer-Toggle (sessionStorage)
LAYER_JS = """\
<script>
(function() {
  var card = document.currentScript.closest('.card') || document.body;
  function q(sel) { return card.querySelectorAll(sel); }

  // Toggle-Button Logik mit Session-Persistenz
  q('.toggle-btn').forEach(function(btn) {
    var target = btn.dataset.target;
    var key = 'layer_' + target;
    var layers = q('.layer-' + target);
    var invert = btn.dataset.invert === 'true';

    // Zustand aus Session laden
    var stored = sessionStorage.getItem(key);
    var visible = stored === null ? (btn.dataset.default === 'on') : stored === '1';

    function apply() {
      var show = invert ? !visible : visible;
      layers.forEach(function(el) {
        el.classList.toggle('hidden', !show);
      });
      btn.classList.toggle('active', visible);
    }
    apply();

    btn.addEventListener('click', function() {
      visible = !visible;
      sessionStorage.setItem(key, visible ? '1' : '0');
      apply();
    });
  });

  // Nordpfeil: Basemap wechseln + Overlays drehen
  q('.basemap-toggle').forEach(function(arrow) {
    var container = card.querySelector('.map-container');
    if (!container) return;
    var bmNormal = container.querySelector('.basemap-normal');
    var bmRotated = container.querySelector('.basemap-rotated');
    var overlayWrap = container.querySelector('.overlay-wrap');

    var key = 'basemap_rot';
    var isRotated = sessionStorage.getItem(key) === '1';

    function apply() {
      if (bmNormal) bmNormal.style.display = isRotated ? 'none' : '';
      if (bmRotated) bmRotated.style.display = isRotated ? 'block' : 'none';
      if (overlayWrap) overlayWrap.classList.toggle('rotated', isRotated);
    }
    apply();

    arrow.addEventListener('click', function() {
      isRotated = !isRotated;
      sessionStorage.setItem(key, isRotated ? '1' : '0');
      apply();
    });
  });
})();
</script>
"""


# ==============================================================
# HTML-Generierung
# ==============================================================

def _img_tag(filename: str, css_class: str = "") -> str:
    """Erzeugt ein <img>-Tag für eine Anki-Media-Datei."""
    cls = f' class="{css_class}"' if css_class else ""
    return f'<img src="{filename}"{cls}>'


def _map_html(
    has_rotation: bool,
    overlay_field: str | None = None,
    overlay_back_field: str | None = None,
    has_einteilung: bool = False,
    side: str = "front",
) -> str:
    """Baut den HTML-Block für die Kartenansicht.

    Alle Bilder (Basemap, Kontext, Einteilung) kommen aus Notiz-Feldern,
    die als {{Feldname}} im Template expandiert werden.

    Args:
        has_rotation: ob Nordpfeil-Toggle verfügbar ist
        overlay_field: Feld-Referenz für Overlay (auf beiden Seiten oder nur VS)
        overlay_back_field: Feld-Referenz für Overlay nur auf RS
        has_einteilung: ob Einteilungs-Layer verfügbar
        side: "front" oder "back"
    """
    parts = ['<div class="map-container">']

    # Basemap Normal (aus Notiz-Feld)
    bf = " layer-blindflug" if side == "front" else ""
    parts.append(f'<div class="basemap-normal{bf}">{{{{Basemap}}}}</div>')

    # Basemap Rotiert (aus Notiz-Feld, initial versteckt per CSS)
    if has_rotation:
        parts.append(f'<div class="basemap-rotated{bf}">{{{{BasemapRot}}}}</div>')

    # Overlay-Wrapper (wird per CSS gedreht)
    parts.append('<div class="overlay-wrap">')

    # Einteilungs-Overlay (aus Notiz-Feld) — unter dem Kontext
    if has_einteilung:
        parts.append(
            '<div class="overlay layer-einteilung hidden">'
            '{{Einteilung}}'
            '</div>'
        )

    # Kontext-Overlay (aus Notiz-Feld) — über der Einteilung
    parts.append(
        '<div class="overlay layer-kontext hidden">'
        '{{Kontext}}'
        '</div>'
    )

    # Kartentyp-Overlay (Vorderseite oder beide Seiten)
    if overlay_field and side == "front":
        parts.append(
            f'<div class="overlay">'
            f'{overlay_field}'
            f'</div>'
        )
    elif overlay_back_field and side == "back":
        parts.append(
            f'<div class="overlay">'
            f'{overlay_back_field}'
            f'</div>'
        )
    elif overlay_field and side == "back":
        parts.append(
            f'<div class="overlay">'
            f'{overlay_field}'
            f'</div>'
        )

    # Nordpfeil-Klickbereich (außerhalb overlay-wrap, damit er bei Rotation
    # an Ort und Stelle bleibt)
    if has_rotation:
        north_arrow_div = (
            '<div class="overlay clickable basemap-toggle" '
            'style="width:120px;height:120px;top:0;right:0;left:auto;">'
            '</div>'
        )

    parts.append('</div>')  # overlay-wrap

    if has_rotation:
        parts.append(north_arrow_div)

    # Buttons (absolut positioniert auf der Karte, außerhalb overlay-wrap)
    buttons = ['<div class="controls">']
    buttons.append(
        '<button class="toggle-btn" data-target="kontext" data-default="off">Kontext</button>'
    )
    if has_einteilung:
        buttons.append(
            '<button class="toggle-btn" data-target="einteilung" data-default="off">Einteilung</button>'
        )
    if side == "front":
        buttons.append(
            '<button class="toggle-btn" data-target="blindflug" data-default="off" '
            'data-invert="true">Blindflug</button>'
        )
    buttons.append('</div>')
    parts.extend(buttons)

    parts.append('</div>')  # map-container

    return "\n".join(parts)


# ==============================================================
# Anki Models (Note Types)
# ==============================================================

def _make_model_simple(
    name: str,
    region_key: str,
    has_rotation: bool,
    has_einteilung: bool,
    question_field: str,
    answer_fields_html: str,
    overlay_on_front: bool = True,
) -> genanki.Model:
    """Modell für einfache Kartentypen (Ring/Linie auf Karte, Antwort als Text).

    Fields: Name, Overlay, Extra, Question, Basemap, Kontext, Einteilung
    """
    front_overlay = "{{Overlay}}" if overlay_on_front else None
    back_overlay = "{{Overlay}}"

    front_html = (
        '<div class="card">\n'
        f'<div class="question">{question_field}</div>\n'
        '<hr>\n'
        + _map_html(has_rotation, front_overlay if overlay_on_front else None,
                    has_einteilung=has_einteilung, side="front")
        + "\n" + LAYER_JS
        + "\n</div>"
    )

    back_html = (
        '<div class="card">\n'
        f'{answer_fields_html}\n'
        '<hr>\n'
        + _map_html(has_rotation, back_overlay,
                    has_einteilung=has_einteilung, side="back")
        + "\n" + LAYER_JS
        + "\n</div>"
    )

    fields = [
        {"name": "Name"},
        {"name": "Overlay"},
        {"name": "Extra"},
        {"name": "Question"},
        {"name": "Basemap"},
        {"name": "BasemapRot"},
        {"name": "Kontext"},
        {"name": "Einteilung"},
    ]

    return genanki.Model(
        model_id=_stable_id(f"model_{name}_{region_key}"),
        name=f"Alpen {name}",
        fields=fields,
        templates=[{
            "name": "Karte",
            "qfmt": front_html,
            "afmt": back_html,
        }],
        css=CARD_CSS,
    )


def _make_model_two_overlays(
    name: str,
    region_key: str,
    has_rotation: bool,
    has_einteilung: bool,
    question_field: str,
    answer_fields_html: str,
) -> genanki.Model:
    """Modell mit getrennten Overlays für VS und RS (z.B. Gebirgsgruppen, Pässe).

    Fields: Name, OverlayFront, OverlayBack, Extra, Question, Basemap, Kontext, Einteilung
    """
    front_html = (
        '<div class="card">\n'
        f'<div class="question">{question_field}</div>\n'
        '<hr>\n'
        + _map_html(has_rotation, "{{OverlayFront}}",
                    has_einteilung=has_einteilung, side="front")
        + "\n" + LAYER_JS
        + "\n</div>"
    )

    back_html = (
        '<div class="card">\n'
        f'{answer_fields_html}\n'
        '<hr>\n'
        + _map_html(has_rotation, None,
                    overlay_back_field="{{OverlayBack}}",
                    has_einteilung=has_einteilung, side="back")
        + "\n" + LAYER_JS
        + "\n</div>"
    )

    fields = [
        {"name": "Name"},
        {"name": "OverlayFront"},
        {"name": "OverlayBack"},
        {"name": "Extra"},
        {"name": "Question"},
        {"name": "Basemap"},
        {"name": "BasemapRot"},
        {"name": "Kontext"},
        {"name": "Einteilung"},
    ]

    return genanki.Model(
        model_id=_stable_id(f"model_2o_{name}_{region_key}"),
        name=f"Alpen {name} (2 Overlays)",
        fields=fields,
        templates=[{
            "name": "Karte",
            "qfmt": front_html,
            "afmt": back_html,
        }],
        css=CARD_CSS,
    )


def _make_model_back_only(
    name: str,
    region_key: str,
    has_rotation: bool,
    has_einteilung: bool,
    question_field: str,
    answer_fields_html: str,
) -> genanki.Model:
    """Modell ohne Overlay auf VS, Polygon nur auf RS (Einzugsgebiete, Großgliederung)."""
    front_html = (
        '<div class="card">\n'
        f'<div class="question">{question_field}</div>\n'
        '<hr>\n'
        + _map_html(has_rotation,
                    has_einteilung=has_einteilung, side="front")
        + "\n" + LAYER_JS
        + "\n</div>"
    )

    back_html = (
        '<div class="card">\n'
        f'{answer_fields_html}\n'
        '<hr>\n'
        + _map_html(has_rotation, None,
                    overlay_back_field="{{Overlay}}",
                    has_einteilung=has_einteilung, side="back")
        + "\n" + LAYER_JS
        + "\n</div>"
    )

    fields = [
        {"name": "Name"},
        {"name": "Overlay"},
        {"name": "Extra"},
        {"name": "Question"},
        {"name": "Basemap"},
        {"name": "BasemapRot"},
        {"name": "Kontext"},
        {"name": "Einteilung"},
    ]

    return genanki.Model(
        model_id=_stable_id(f"model_bo_{name}_{region_key}"),
        name=f"Alpen {name} (Back Only)",
        fields=fields,
        templates=[{
            "name": "Karte",
            "qfmt": front_html,
            "afmt": back_html,
        }],
        css=CARD_CSS,
    )


# ==============================================================
# Notes erzeugen
# ==============================================================

def _load_yaml(path: Path) -> list | dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def _layer_fields(region: Region) -> list[str]:
    """Erzeugt die 4 Layer-Feldwerte [Basemap, BasemapRot, Kontext, Einteilung].

    Alle Felder enthalten <img>-Tags. BasemapRot ist leer,
    wenn die Region keine Rotation hat. Einteilung ist leer,
    wenn die Region keine Einteilung hat.
    """
    prefix = region.key
    basemap = _img_tag(f"{prefix}_basemap.{IMG_EXT}")
    basemap_rot = _img_tag(f"{prefix}_basemap_rot.{IMG_EXT}") if region.basemap_rotation else ""
    kontext = _img_tag(f"{prefix}_kontext.{IMG_EXT}")
    einteilung = _img_tag(f"{prefix}_einteilung.{IMG_EXT}") if region.einteilung else ""
    return [basemap, basemap_rot, kontext, einteilung]


# Artikel und Pronomen nach Geschlecht
_ARTIKEL = {"m": "der", "f": "die", "n": "das", "pl": "die"}
_PRONOMEN = {"m": "er", "f": "sie", "n": "es", "pl": "sie"}
_POSSESSIV = {"m": "sein", "f": "ihr", "n": "sein", "pl": "ihr"}
_VERB_SEIN = {"m": "ist", "f": "ist", "n": "ist", "pl": "sind"}
_VERB_GRENZEN = {"m": "grenzt", "f": "grenzt", "n": "grenzt", "pl": "grenzen"}


def _load_taeler_for_region(region_key: str) -> list[dict]:
    """Lädt Täler für eine Region.

    Namensliste aus {region}/taeler.yaml, Attribute aus der zentralen taeler.yaml.
    """
    subdir = "uebersicht" if region_key == "uebersicht" else region_key
    names_path = CONTENT_DIR / subdir / "taeler.yaml"
    names = _load_yaml(names_path)  # Liste von Strings

    all_items = _load_yaml(CONTENT_DIR / "taeler.yaml")
    lookup = {t["name"]: t for t in all_items}
    return [lookup[n] for n in names]


def build_taeler_notes(
    region: Region, model: genanki.Model,
) -> list[genanki.Note]:
    """Erzeugt Notes für Täler."""
    items = _load_taeler_for_region(region.key)
    layers = _layer_fields(region)

    notes = []
    for item in items:
        name = item["name"]
        altname = item.get("alternativname", "")
        art = _ARTIKEL.get(item.get("geschlecht", "n"), "das")
        overlay_file = _img_tag(f"{region.key}_tal_{_safe_filename(name)}.{IMG_EXT}")
        # Anzeigename: "Misox (Val Mesolcina)" oder nur "Stubaital"
        display = f"{name} ({altname})" if altname else name
        # Hierarchie-Kette: Stubaital → Wipptal → Unterinntal → Inntal
        chain = get_drainage_chain(name)
        trennt = item.get("trennt", [])

        # Extra-Zeilen für Rückseite
        extra_parts: list[str] = []
        if trennt:
            extra_parts.append(f"Trennt: {trennt[0]} | {trennt[1]}")
        if chain:
            extra_parts.append(" → ".join([name] + chain))
        bemerkung = item.get("bemerkung", "")
        if bemerkung:
            extra_parts.append(f"<i>{bemerkung}</i>")
        extra = "<br>".join(extra_parts)

        # Frage für Vorderseite
        question = f"Wo liegt {art} {name}?"
        if trennt:
            question += " Welche Gebirgsgruppen trennt es?"
        if chain:
            question += " In welche Täler mündet es?"

        notes.append(genanki.Note(
            model=model,
            fields=[
                display,
                overlay_file,
                extra,
                question,
            ] + layers,
            guid=genanki.guid_for(f"tal_{region.key}_{name}"),
            tags=[region.key, "taeler"],
        ))
    return notes


def build_seen_notes(
    region: Region, model: genanki.Model,
) -> list[genanki.Note]:
    path = CONTENT_DIR / region.key / "seen.yaml"
    items = _load_yaml(path)
    layers = _layer_fields(region)

    notes = []
    for item in items:
        name = item["name"]
        art = _ARTIKEL.get(item.get("geschlecht", "m"), "der")
        overlay_file = _img_tag(f"{region.key}_see_{_safe_filename(name)}.{IMG_EXT}")
        notes.append(genanki.Note(
            model=model,
            fields=[
                name,
                overlay_file,
                "",
                f"Wo liegt {art} {name}?",
            ] + layers,
            guid=genanki.guid_for(f"see_{region.key}_{name}"),
            tags=[region.key, "seen"],
        ))
    return notes


def build_gipfel_notes(
    region: Region, model: genanki.Model,
) -> list[genanki.Note]:
    path = CONTENT_DIR / region.key / "gipfel.yaml"
    items = [item for item in _load_yaml(path) if item.get("relationen")]
    layers = _layer_fields(region)

    notes = []
    for item in items:
        name = item["name"]
        hoehe = item["hoehe"]
        relationen = item.get("relationen", [])
        overlay_file = _img_tag(f"{region.key}_gipfel_{_safe_filename(name)}.{IMG_EXT}")
        extra = f"{hoehe} m"
        if relationen:
            rel_text = ", ".join(
                f'{r["name"]} ({r["richtung"]}, {r["distanz_km"]} km)' for r in relationen
            )
            extra += f"<br>Relationen: {rel_text}"
        g = item.get("geschlecht", "m")
        art = _ARTIKEL.get(g, "der")
        rel_names = ", ".join(r["name"] for r in relationen)
        question = (
            f"Wo liegt {art} {name}? In welcher Gebirgsgruppe ist das? "
            f"In welche Richtung und wie weit sind folgende Berge entfernt: {rel_names}?"
        )
        notes.append(genanki.Note(
            model=model,
            fields=[
                name,
                overlay_file,
                extra,
                question,
            ] + layers,
            guid=genanki.guid_for(f"gipfel_{region.key}_{name}"),
            tags=[region.key, "gipfel"],
        ))
    return notes


def _tal_display_name(tal_name: str, tal_lookup: dict[str, dict]) -> str:
    """Anzeigename für ein Tal: 'Misox (Val Mesolcina)' oder nur 'Stubaital'."""
    entry = tal_lookup.get(tal_name)
    if entry:
        altname = entry.get("alternativname", "")
        if altname:
            return f"{tal_name} ({altname})"
    return tal_name


def build_paesse_notes(
    region: Region, model: genanki.Model,
) -> list[genanki.Note]:
    path = CONTENT_DIR / region.key / "paesse.yaml"
    items = _load_yaml(path)
    layers = _layer_fields(region)

    all_taeler = _load_yaml(CONTENT_DIR / "taeler.yaml")
    tal_lookup = {t["name"]: t for t in all_taeler}

    notes = []
    for item in items:
        name = item["name"]
        hoehe = item["hoehe"]
        taeler = item.get("taeler", [])
        overlay_file = _img_tag(f"{region.key}_pass_{_safe_filename(name)}.{IMG_EXT}")
        extra = f"{hoehe} m"
        if taeler:
            display_taeler = [_tal_display_name(t, tal_lookup) for t in taeler]
            extra += f" · {' ↔ '.join(display_taeler)}"
        g = item.get("geschlecht", "m")
        art = _ARTIKEL.get(g, "der")
        pron = _PRONOMEN.get(g, "er")
        notes.append(genanki.Note(
            model=model,
            fields=[
                name,
                overlay_file,
                extra,
                f"Wo liegt {art} {name}? Welche T\u00e4ler verbindet {pron}?",
            ] + layers,
            guid=genanki.guid_for(f"pass_{region.key}_{name}"),
            tags=[region.key, "paesse"],
        ))
    return notes


def build_gebirgsgruppen_notes(
    region: Region, model: genanki.Model,
) -> list[genanki.Note]:
    """Erzeugt Notes für Gebirgsgruppen."""
    if not region.einteilung:
        logger.warning("Keine Einteilung für %s — Gebirgsgruppen übersprungen", region.key)
        return []
    geojson_path = DATA_DIR / "gebirgsgruppen" / f"{region.einteilung}.geojson"
    if not geojson_path.exists():
        logger.warning("Gebirgsgruppen-GeoJSON nicht vorhanden: %s", geojson_path)
        return []
    import json
    with open(geojson_path, encoding="utf-8") as f:
        geojson = json.load(f)

    # YAML für Geschlecht laden
    yaml_path = CONTENT_DIR / region.key / "gebirgsgruppen.yaml"
    yaml_items = _load_yaml(yaml_path) if yaml_path.exists() else []
    geschlecht_by_name: dict[str, str] = {
        item["name"]: item.get("geschlecht", "f") for item in yaml_items
    }
    nachbarn_by_name: dict[str, list[str]] = {
        item["name"]: item.get("nachbarn", []) for item in yaml_items
    }

    layers = _layer_fields(region)

    notes = []
    for feature in geojson["features"]:
        name = feature["properties"]["name"]
        # Nur Features einbeziehen, die im YAML der Region definiert sind
        if geschlecht_by_name and name not in geschlecht_by_name:
            continue
        safe = _safe_filename(name)
        overlay_file = _img_tag(f"{region.key}_gebirgsgruppe_{safe}.{IMG_EXT}")

        g = geschlecht_by_name.get(name, "f")
        art = _ARTIKEL.get(g, "die")
        ist = _VERB_SEIN.get(g, "ist")
        grenzt = _VERB_GRENZEN.get(g, "grenzt")
        pron = _PRONOMEN.get(g, "sie")

        nachbarn = nachbarn_by_name.get(name, [])
        if nachbarn:
            question = (
                f"Wo {ist} {art} {name} und an welche "
                f"Gebirgsgruppen {grenzt} {pron}?"
            )
        else:
            question = f"Wo {ist} {art} {name}?"

        extra = ", ".join(nachbarn) if nachbarn else ""

        notes.append(genanki.Note(
            model=model,
            fields=[
                name,
                overlay_file,
                extra,
                question,
            ] + layers,
            guid=genanki.guid_for(f"gebirgsgruppe_{region.key}_{name}"),
            tags=[region.key, "gebirgsgruppen"],
        ))
    return notes


def build_einzugsgebiete_notes(
    region: Region, model: genanki.Model,
) -> list[genanki.Note]:
    path = CONTENT_DIR / region.key / "einzugsgebiete.yaml"
    if not path.exists():
        return []
    items = _load_yaml(path)
    layers = _layer_fields(region)

    notes = []
    for item in items:
        name = item["name"]
        overlay_file = _img_tag(f"{region.key}_einzugsgebiet_{_safe_filename(name)}.{IMG_EXT}")
        g = item.get("geschlecht", "m")
        art = _ARTIKEL.get(g, "der")
        poss = _POSSESSIV.get(g, "sein")
        notes.append(genanki.Note(
            model=model,
            fields=[
                name,
                overlay_file,
                "",
                f"Wo flie\u00dft {art} {name} und wie sieht {poss} Einzugsgebiet aus?",
            ] + layers,
            guid=genanki.guid_for(f"einzugsgebiet_{region.key}_{name}"),
            tags=[region.key, "einzugsgebiete"],
        ))
    return notes


def build_grossgliederung_notes(
    region: Region, model: genanki.Model,
) -> list[genanki.Note]:
    path = CONTENT_DIR / "uebersicht" / "grossgliederung.yaml"
    data = _load_yaml(path)
    layers = _layer_fields(region)

    notes = []
    for section_key in ("ostalpen", "westalpen"):
        section = data.get(section_key, [])
        for item in section:
            name = item["name"]
            overlay_file = _img_tag(f"{region.key}_grossgliederung_{_safe_filename(name)}.{IMG_EXT}")
            notes.append(genanki.Note(
                model=model,
                fields=[
                    name,
                    overlay_file,
                    "",
                    f"Wo liegen die {name}?",
                ] + layers,
                guid=genanki.guid_for(f"grossgliederung_{name}"),
                tags=[region.key, "grossgliederung"],
            ))
    return notes


# ==============================================================
# Hilfsfunktionen
# ==============================================================

def _safe_filename(name: str) -> str:
    """Erzeugt einen sicheren Dateinamen aus einem Namen."""
    import re
    safe = name.lower()
    safe = safe.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
    safe = safe.replace("ß", "ss").replace(" ", "_")
    safe = re.sub(r"[^a-z0-9_\-]", "", safe)
    return safe


def collect_media_files(images_dir: Path) -> list[str]:
    """Sammelt alle Bilddateien aus dem Images-Verzeichnis."""
    if not images_dir.exists():
        return []
    media = []
    for p in images_dir.rglob(f"*.{IMG_EXT}"):
        media.append(str(p))
    return sorted(media)


# ==============================================================
# Deck bauen
# ==============================================================

def build_deck() -> Path:
    """Baut das komplette Anki-Deck und gibt den Pfad zur .apkg zurück."""
    regions = load_regions()

    # Hauptdeck
    main_deck = genanki.Deck(
        deck_id=_stable_id("deck_alpen"),
        name="Alpen",
    )

    all_decks = [main_deck]
    all_media: list[str] = []

    for region_key, region in regions.items():
        deck_name = f"Alpen::{region.name}"
        deck = genanki.Deck(
            deck_id=_stable_id(f"deck_{region_key}"),
            name=deck_name,
        )

        has_rot = region.basemap_rotation
        has_eint = region.einteilung is not None

        # Media sammeln
        img_dir = OUTPUT_DIR / "images" / region_key
        all_media.extend(collect_media_files(img_dir))

        for kartentyp in region.kartentypen:
            logger.info("Baue %s/%s …", region_key, kartentyp)

            if kartentyp == "taeler":
                model = _make_model_back_only(
                    "Tal", region_key, has_rot, has_eint,
                    "{{Question}}",
                    '<div class="answer">{{Name}}</div>'
                    '<div class="detail">{{Extra}}</div>',
                )
                notes = build_taeler_notes(region, model)

            elif kartentyp == "seen":
                model = _make_model_back_only(
                    "See", region_key, has_rot, has_eint,
                    "{{Question}}",
                    '<div class="answer">{{Name}}</div>',
                )
                notes = build_seen_notes(region, model)

            elif kartentyp == "gipfel":
                model = _make_model_back_only(
                    "Gipfel", region_key, has_rot, has_eint,
                    "{{Question}}",
                    '<div class="answer">{{Name}}</div>'
                    '<div class="detail">{{Extra}}</div>',
                )
                notes = build_gipfel_notes(region, model)

            elif kartentyp == "paesse":
                model = _make_model_back_only(
                    "Pass", region_key, has_rot, has_eint,
                    "{{Question}}",
                    '<div class="answer">{{Name}}</div>'
                    '<div class="detail">{{Extra}}</div>',
                )
                notes = build_paesse_notes(region, model)

            elif kartentyp == "gebirgsgruppen":
                model = _make_model_back_only(
                    "Gebirgsgruppe", region_key, has_rot, has_eint,
                    "{{Question}}",
                    '<div class="answer">{{Name}}</div>'
                    '<div class="detail">{{Extra}}</div>',
                )
                notes = build_gebirgsgruppen_notes(region, model)

            elif kartentyp == "einzugsgebiete":
                model = _make_model_back_only(
                    "Einzugsgebiet", region_key, has_rot, has_eint,
                    "{{Question}}",
                    '<div class="answer">{{Name}}</div>',
                )
                notes = build_einzugsgebiete_notes(region, model)

            elif kartentyp == "grossgliederung":
                model = _make_model_back_only(
                    "Großgliederung", region_key, has_rot, has_eint,
                    "{{Question}}",
                    '<div class="answer">{{Name}}</div>',
                )
                notes = build_grossgliederung_notes(region, model)

            else:
                logger.warning("Unbekannter Kartentyp: %s", kartentyp)
                continue

            for note in notes:
                deck.add_note(note)
            logger.info("  → %d Notes", len(notes))

        all_decks.append(deck)

    # Package
    output_path = OUTPUT_DIR / "anki_alpen.apkg"
    output_path.parent.mkdir(parents=True, exist_ok=True)

    pkg = genanki.Package(all_decks, media_files=all_media)
    pkg.write_to_file(str(output_path))

    total_notes = sum(len(d.notes) for d in all_decks)
    logger.info("Deck geschrieben: %s (%d Notes, %d Media)", output_path, total_notes, len(all_media))
    return output_path


# ==============================================================
# CLI
# ==============================================================

def main() -> None:
    parser = argparse.ArgumentParser(description="Anki-Deck bauen (Stufe 3).")
    parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    build_deck()


if __name__ == "__main__":
    main()
