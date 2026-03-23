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

from src.regions import CONTENT_DIR, DATA_DIR, OUTPUT_DIR, Region, load_regions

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
.overlay.hidden {
  display: none;
}
.controls {
  margin: 8px 0;
  display: flex;
  gap: 8px;
  justify-content: center;
  flex-wrap: wrap;
}
.controls button {
  padding: 6px 14px;
  border: 1px solid #999;
  border-radius: 4px;
  background: #f0f0f0;
  cursor: pointer;
  font-size: 14px;
}
.controls button.active {
  background: #4a90d9;
  color: #fff;
  border-color: #4a90d9;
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
  color: #1a5c1a;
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

    // Zustand aus Session laden
    var stored = sessionStorage.getItem(key);
    var visible = stored === null ? (btn.dataset.default === 'on') : stored === '1';

    function apply() {
      layers.forEach(function(el) {
        el.classList.toggle('hidden', !visible);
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

  // Nordpfeil: Basemap-Rotation Toggle
  q('.basemap-toggle').forEach(function(arrow) {
    var normal = q('.basemap-normal')[0];
    var rotated = q('.basemap-rotated')[0];
    if (!normal || !rotated) return;

    var key = 'basemap_rot';
    var isRotated = sessionStorage.getItem(key) === '1';

    function apply() {
      normal.classList.toggle('hidden', isRotated);
      rotated.classList.toggle('hidden', !isRotated);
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
    region_key: str,
    has_rotation: bool,
    overlay_file: str | None = None,
    overlay_back_file: str | None = None,
    has_einteilung: bool = False,
    side: str = "front",
) -> str:
    """Baut den HTML-Block für die Kartenansicht.

    Args:
        region_key: z.B. "ostalpen"
        has_rotation: ob Nordpfeil-Toggle verfügbar ist
        overlay_file: Overlay-Bild (auf beiden Seiten oder nur VS)
        overlay_back_file: Overlay nur auf der Rückseite
        has_einteilung: ob Einteilungs-Layer verfügbar
        side: "front" oder "back"
    """
    prefix = region_key

    parts = ['<div class="map-container">']

    # Basemap
    if has_rotation:
        parts.append(_img_tag(f"{prefix}_basemap.avif", "basemap-normal"))
        parts.append(_img_tag(f"{prefix}_basemap_rot.avif", "basemap-rotated overlay hidden"))
    else:
        parts.append(_img_tag(f"{prefix}_basemap.avif", ""))

    # Kontext-Overlay
    parts.append(
        f'<div class="overlay layer-kontext hidden">'
        f'{_img_tag(f"{prefix}_kontext.avif")}'
        f'</div>'
    )

    # Einteilungs-Overlay
    if has_einteilung:
        parts.append(
            f'<div class="overlay layer-einteilung hidden">'
            f'{_img_tag(f"{prefix}_einteilung.avif")}'
            f'</div>'
        )

    # Kartentyp-Overlay (Vorderseite oder beide Seiten)
    if overlay_file and side == "front":
        parts.append(
            f'<div class="overlay">'
            f'{overlay_file}'
            f'</div>'
        )
    elif overlay_back_file and side == "back":
        parts.append(
            f'<div class="overlay">'
            f'{overlay_back_file}'
            f'</div>'
        )
    elif overlay_file and side == "back":
        parts.append(
            f'<div class="overlay">'
            f'{overlay_file}'
            f'</div>'
        )

    # Nordpfeil-Klickbereich
    if has_rotation:
        parts.append(
            '<div class="overlay clickable basemap-toggle" '
            'style="width:80px;height:80px;top:10px;right:10px;left:auto;">'
            '</div>'
        )

    parts.append('</div>')  # map-container

    # Buttons
    buttons = ['<div class="controls">']
    buttons.append(
        '<button class="toggle-btn" data-target="kontext" data-default="off">Kontext</button>'
    )
    if has_einteilung:
        buttons.append(
            '<button class="toggle-btn" data-target="einteilung" data-default="off">Einteilung</button>'
        )
    buttons.append('</div>')
    parts.extend(buttons)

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

    Fields: Name, Overlay, Question
    """
    front_overlay = "{{Overlay}}" if overlay_on_front else None
    back_overlay = "{{Overlay}}"

    front_html = (
        '<div class="card">\n'
        f'<div class="question">{question_field}</div>\n'
        + _map_html(region_key, has_rotation, front_overlay if overlay_on_front else None,
                    has_einteilung=has_einteilung, side="front")
        + "\n" + LAYER_JS
        + "\n</div>"
    )

    back_html = (
        '<div class="card">\n'
        f'{answer_fields_html}\n'
        + _map_html(region_key, has_rotation, back_overlay,
                    has_einteilung=has_einteilung, side="back")
        + "\n" + LAYER_JS
        + "\n</div>"
    )

    return genanki.Model(
        model_id=_stable_id(f"model_{name}_{region_key}"),
        name=f"Alpen {name}",
        fields=[
            {"name": "Name"},
            {"name": "Overlay"},
            {"name": "Extra"},     # Höhe, Gebirgsgruppe, Täler, etc.
            {"name": "Question"},
        ],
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

    Fields: Name, OverlayFront, OverlayBack, Extra, Question
    """
    front_html = (
        '<div class="card">\n'
        f'<div class="question">{question_field}</div>\n'
        + _map_html(region_key, has_rotation, "{{OverlayFront}}",
                    has_einteilung=has_einteilung, side="front")
        + "\n" + LAYER_JS
        + "\n</div>"
    )

    back_html = (
        '<div class="card">\n'
        f'{answer_fields_html}\n'
        + _map_html(region_key, has_rotation, None,
                    overlay_back_file="{{OverlayBack}}",
                    has_einteilung=has_einteilung, side="back")
        + "\n" + LAYER_JS
        + "\n</div>"
    )

    return genanki.Model(
        model_id=_stable_id(f"model_2o_{name}_{region_key}"),
        name=f"Alpen {name} (2 Overlays)",
        fields=[
            {"name": "Name"},
            {"name": "OverlayFront"},
            {"name": "OverlayBack"},
            {"name": "Extra"},
            {"name": "Question"},
        ],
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
        + _map_html(region_key, has_rotation,
                    has_einteilung=has_einteilung, side="front")
        + "\n" + LAYER_JS
        + "\n</div>"
    )

    back_html = (
        '<div class="card">\n'
        f'{answer_fields_html}\n'
        + _map_html(region_key, has_rotation, None,
                    overlay_back_file="{{Overlay}}",
                    has_einteilung=has_einteilung, side="back")
        + "\n" + LAYER_JS
        + "\n</div>"
    )

    return genanki.Model(
        model_id=_stable_id(f"model_bo_{name}_{region_key}"),
        name=f"Alpen {name} (Back Only)",
        fields=[
            {"name": "Name"},
            {"name": "Overlay"},
            {"name": "Extra"},
            {"name": "Question"},
        ],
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


def build_taeler_notes(
    region: Region, model: genanki.Model,
) -> list[genanki.Note]:
    """Erzeugt Notes für Täler."""
    subdir = "uebersicht" if region.key == "uebersicht" else region.key
    yaml_key = "haupttaeler" if region.key == "uebersicht" else "taeler"
    path = CONTENT_DIR / subdir / f"{yaml_key}.yaml"
    items = _load_yaml(path)

    notes = []
    for item in items:
        name = item["name"]
        overlay_file = _img_tag(f"{region.key}_tal_{_safe_filename(name)}.avif")
        notes.append(genanki.Note(
            model=model,
            fields=[
                name,
                overlay_file,
                "",
                "Welches Tal ist das?",
            ],
            guid=genanki.guid_for(f"tal_{region.key}_{name}"),
            tags=[region.key, "taeler"],
        ))
    return notes


def build_seen_notes(
    region: Region, model: genanki.Model,
) -> list[genanki.Note]:
    path = CONTENT_DIR / region.key / "seen.yaml"
    items = _load_yaml(path)

    notes = []
    for item in items:
        name = item["name"]
        overlay_file = _img_tag(f"{region.key}_see_{_safe_filename(name)}.avif")
        notes.append(genanki.Note(
            model=model,
            fields=[
                name,
                overlay_file,
                "",
                "Welcher See ist das?",
            ],
            guid=genanki.guid_for(f"see_{region.key}_{name}"),
            tags=[region.key, "seen"],
        ))
    return notes


def build_gipfel_notes(
    region: Region, model: genanki.Model,
) -> list[genanki.Note]:
    path = CONTENT_DIR / region.key / "gipfel.yaml"
    items = _load_yaml(path)

    notes = []
    for item in items:
        name = item["name"]
        hoehe = item["hoehe"]
        gg = item.get("gebirgsgruppe", "")
        overlay_file = _img_tag(f"{region.key}_gipfel_{_safe_filename(name)}.avif")
        extra = f"{hoehe} m"
        if gg:
            extra += f" · {gg}"
        notes.append(genanki.Note(
            model=model,
            fields=[
                name,
                overlay_file,
                extra,
                "Welcher Gipfel ist das?",
            ],
            guid=genanki.guid_for(f"gipfel_{region.key}_{name}"),
            tags=[region.key, "gipfel"],
        ))
    return notes


def build_paesse_notes(
    region: Region, model: genanki.Model,
) -> list[genanki.Note]:
    path = CONTENT_DIR / region.key / "paesse.yaml"
    items = _load_yaml(path)

    notes = []
    for item in items:
        name = item["name"]
        hoehe = item["hoehe"]
        taeler = item.get("taeler", [])
        overlay_front = _img_tag(f"{region.key}_pass_{_safe_filename(name)}_front.avif")
        overlay_back = _img_tag(f"{region.key}_pass_{_safe_filename(name)}_back.avif")
        extra = f"{hoehe} m"
        if taeler:
            extra += f" · {' ↔ '.join(taeler)}"
        notes.append(genanki.Note(
            model=model,
            fields=[
                name,
                overlay_front,
                overlay_back,
                extra,
                "Welcher Pass ist das?",
            ],
            guid=genanki.guid_for(f"pass_{region.key}_{name}"),
            tags=[region.key, "paesse"],
        ))
    return notes


def build_gebirgsgruppen_notes(
    region: Region, model: genanki.Model,
) -> list[genanki.Note]:
    """Erzeugt Notes für Gebirgsgruppen (AVE84)."""
    ave84_path = DATA_DIR / "gebirgsgruppen" / "ave84.geojson"
    if not ave84_path.exists():
        logger.warning("AVE84-GeoJSON nicht vorhanden: %s", ave84_path)
        return []
    import json
    with open(ave84_path, encoding="utf-8") as f:
        geojson = json.load(f)

    notes = []
    for feature in geojson["features"]:
        name = feature["properties"]["name"]
        safe = _safe_filename(name)
        overlay_front = _img_tag(f"{region.key}_gebirgsgruppe_{safe}_front.avif")
        overlay_back = _img_tag(f"{region.key}_gebirgsgruppe_{safe}_back.avif")
        notes.append(genanki.Note(
            model=model,
            fields=[
                name,
                overlay_front,
                overlay_back,
                "",
                "Welche Gebirgsgruppe ist das?",
            ],
            guid=genanki.guid_for(f"gebirgsgruppe_{region.key}_{name}"),
            tags=[region.key, "gebirgsgruppen"],
        ))
    return notes


def build_einzugsgebiete_notes(
    region: Region, model: genanki.Model,
) -> list[genanki.Note]:
    path = CONTENT_DIR / "uebersicht" / "einzugsgebiete.yaml"
    items = _load_yaml(path)

    notes = []
    for item in items:
        name = item["name"]
        overlay_file = _img_tag(f"{region.key}_einzugsgebiet_{_safe_filename(name)}.avif")
        notes.append(genanki.Note(
            model=model,
            fields=[
                name,
                overlay_file,
                "",
                f"Wo ist der {name} und wie ist sein Einzugsgebiet?",
            ],
            guid=genanki.guid_for(f"einzugsgebiet_{name}"),
            tags=[region.key, "einzugsgebiete"],
        ))
    return notes


def build_grossgliederung_notes(
    region: Region, model: genanki.Model,
) -> list[genanki.Note]:
    path = CONTENT_DIR / "uebersicht" / "grossgliederung.yaml"
    data = _load_yaml(path)

    notes = []
    for section_key in ("ostalpen", "westalpen"):
        section = data.get(section_key, [])
        for item in section:
            name = item["name"]
            overlay_file = _img_tag(f"{region.key}_grossgliederung_{_safe_filename(name)}.avif")
            notes.append(genanki.Note(
                model=model,
                fields=[
                    name,
                    overlay_file,
                    "",
                    f"Wo liegen die {name}?",
                ],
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
    for p in images_dir.rglob("*.avif"):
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

            if kartentyp in ("haupttaeler", "taeler"):
                model = _make_model_simple(
                    "Tal", region_key, has_rot, has_eint,
                    "{{Question}}",
                    '<div class="answer">{{Name}}</div>',
                )
                notes = build_taeler_notes(region, model)

            elif kartentyp == "seen":
                model = _make_model_simple(
                    "See", region_key, has_rot, has_eint,
                    "{{Question}}",
                    '<div class="answer">{{Name}}</div>',
                )
                notes = build_seen_notes(region, model)

            elif kartentyp == "gipfel":
                model = _make_model_simple(
                    "Gipfel", region_key, has_rot, has_eint,
                    "{{Question}}",
                    '<div class="answer">{{Name}}</div>'
                    '<div class="detail">{{Extra}}</div>',
                )
                notes = build_gipfel_notes(region, model)

            elif kartentyp == "paesse":
                model = _make_model_two_overlays(
                    "Pass", region_key, has_rot, has_eint,
                    "{{Question}}",
                    '<div class="answer">{{Name}}</div>'
                    '<div class="detail">{{Extra}}</div>',
                )
                notes = build_paesse_notes(region, model)

            elif kartentyp == "gebirgsgruppen":
                model = _make_model_two_overlays(
                    "Gebirgsgruppe", region_key, has_rot, has_eint,
                    "{{Question}}",
                    '<div class="answer">{{Name}}</div>',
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
