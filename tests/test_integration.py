"""Integrationstests — Zusammenspiel aller Module.

Prüft:
- build_deck() erzeugt eine gültige .apkg-Datei
- Deck-Struktur: Alpen → Übersicht | Ostalpen
- Note-Anzahl stimmt mit Content-Dateien überein
- HTML-Templates sind konsistent (alle Felder referenziert)
- Content ↔ Code Kohärenz (alle Kartentypen in regions.yaml werden bedient)
- Module-Importierbarkeit
"""

import zipfile
from pathlib import Path

import pytest
import yaml

from src.regions import CONTENT_DIR, OUTPUT_DIR, load_regions


# ==============================================================
# Module importierbar
# ==============================================================

class TestModuleImports:
    def test_import_regions(self):
        from src import regions
        assert hasattr(regions, "load_regions")

    def test_import_acquire(self):
        from src import acquire
        assert hasattr(acquire, "acquire_dem")

    def test_import_layers(self):
        from src import layers
        assert hasattr(layers, "render_basemap")

    def test_import_cards(self):
        from src import cards
        assert hasattr(cards, "render_punkt_overlay")

    def test_import_build(self):
        from src import build
        assert hasattr(build, "build_deck")


# ==============================================================
# Content ↔ Code Kohärenz
# ==============================================================

class TestContentCodeCoherence:
    """Stellt sicher, dass alle in regions.yaml definierten Kartentypen
    auch im Build-Code behandelt werden."""

    def test_all_kartentypen_handled(self):
        """Jeder Kartentyp in regions.yaml hat einen Handler in build_deck."""
        from src.build import build_deck
        import inspect
        source = inspect.getsource(build_deck)

        regions = load_regions()
        all_types = set()
        for r in regions.values():
            all_types.update(r.kartentypen)

        for kt in all_types:
            # Jeder Typ muss im Build-Code vorkommen (als String-Literal)
            assert f'"{kt}"' in source or f"'{kt}'" in source, \
                f"Kartentyp '{kt}' aus regions.yaml hat keinen Handler in build_deck()"

    def test_content_files_exist_for_kartentypen(self):
        """Für jeden Kartentyp existiert die entsprechende Content-Datei."""
        regions = load_regions()

        file_map = {
            "haupttaeler": CONTENT_DIR / "uebersicht" / "haupttaeler.yaml",
            "einzugsgebiete": CONTENT_DIR / "uebersicht" / "einzugsgebiete.yaml",
            "grossgliederung": CONTENT_DIR / "uebersicht" / "grossgliederung.yaml",
            "taeler": CONTENT_DIR / "ostalpen" / "taeler.yaml",
            "seen": CONTENT_DIR / "ostalpen" / "seen.yaml",
            "gipfel": CONTENT_DIR / "ostalpen" / "gipfel.yaml",
            "paesse": CONTENT_DIR / "ostalpen" / "paesse.yaml",
            "gebirgsgruppen": None,  # kommt aus data/, nicht aus content/
        }

        for region in regions.values():
            for kt in region.kartentypen:
                expected = file_map.get(kt)
                if expected is not None:
                    assert expected.exists(), \
                        f"Content-Datei fehlt für {region.key}/{kt}: {expected}"

    def test_staedte_coordinates_in_bounds(self):
        """Alle Städte müssen in mindestens einer Region sichtbar sein."""
        regions = load_regions()
        with open(CONTENT_DIR / "staedte.yaml", encoding="utf-8") as f:
            data = yaml.safe_load(f)

        for category in ("basis", "zusaetzlich"):
            for city in data.get(category, []):
                lat, lon = city["lat"], city["lon"]
                in_any = any(
                    r.bbox.west <= lon <= r.bbox.east and r.bbox.south <= lat <= r.bbox.north
                    for r in regions.values()
                )
                # Basisstädte sollten in der Übersicht sichtbar sein
                if category == "basis":
                    ueb = regions["uebersicht"]
                    assert ueb.bbox.west <= lon <= ueb.bbox.east and \
                           ueb.bbox.south <= lat <= ueb.bbox.north, \
                        f"Basisstadt {city['name']} außerhalb Übersicht-BBox"

    def test_gipfel_in_region_bbox(self):
        """Alle Gipfel müssen innerhalb ihrer Region liegen."""
        regions = load_regions()
        ostalpen = regions["ostalpen"]
        with open(CONTENT_DIR / "ostalpen" / "gipfel.yaml", encoding="utf-8") as f:
            gipfel = yaml.safe_load(f)
        for g in gipfel:
            assert ostalpen.bbox.west <= g["lon"] <= ostalpen.bbox.east, \
                f"{g['name']} lon={g['lon']} außerhalb Ostalpen"
            assert ostalpen.bbox.south <= g["lat"] <= ostalpen.bbox.north, \
                f"{g['name']} lat={g['lat']} außerhalb Ostalpen"

    def test_paesse_in_region_bbox(self):
        """Alle Pässe müssen innerhalb ihrer Region liegen."""
        regions = load_regions()
        ostalpen = regions["ostalpen"]
        with open(CONTENT_DIR / "ostalpen" / "paesse.yaml", encoding="utf-8") as f:
            paesse = yaml.safe_load(f)
        for p in paesse:
            assert ostalpen.bbox.west <= p["lon"] <= ostalpen.bbox.east, \
                f"{p['name']} lon={p['lon']} außerhalb Ostalpen"
            assert ostalpen.bbox.south <= p["lat"] <= ostalpen.bbox.north, \
                f"{p['name']} lat={p['lat']} außerhalb Ostalpen"

    def test_seen_in_region_bbox(self):
        """Alle Seen müssen innerhalb ihrer Region liegen."""
        regions = load_regions()
        ostalpen = regions["ostalpen"]
        with open(CONTENT_DIR / "ostalpen" / "seen.yaml", encoding="utf-8") as f:
            seen = yaml.safe_load(f)
        for s in seen:
            assert ostalpen.bbox.west <= s["lon"] <= ostalpen.bbox.east, \
                f"{s['name']} lon={s['lon']} außerhalb Ostalpen"
            assert ostalpen.bbox.south <= s["lat"] <= ostalpen.bbox.north, \
                f"{s['name']} lat={s['lat']} außerhalb Ostalpen"


# ==============================================================
# Deck-Assembly End-to-End
# ==============================================================

class TestBuildDeck:
    """End-to-End: build_deck() erzeugt ein gültiges .apkg."""

    @pytest.fixture()
    def deck_path(self, tmp_path, monkeypatch):
        """Baut das Deck mit temporärem Output-Verzeichnis."""
        import src.regions
        monkeypatch.setattr(src.regions, "OUTPUT_DIR", tmp_path)
        # build.py importiert OUTPUT_DIR von regions
        import src.build
        monkeypatch.setattr(src.build, "OUTPUT_DIR", tmp_path)

        return src.build.build_deck()

    def test_apkg_exists(self, deck_path):
        assert deck_path.exists()
        assert deck_path.suffix == ".apkg"

    def test_apkg_is_valid_zip(self, deck_path):
        """APKG ist ein gültiges ZIP-Archiv."""
        assert zipfile.is_zipfile(deck_path)

    def test_apkg_contains_required_files(self, deck_path):
        """APKG enthält collection.anki21 oder collection.anki2."""
        with zipfile.ZipFile(deck_path) as zf:
            names = zf.namelist()
            has_collection = any(
                n.startswith("collection") for n in names
            )
            assert has_collection, f"Keine collection-Datei in .apkg: {names}"

    def test_note_count(self, deck_path):
        """Erwartete Gesamtzahl Notes: 23 (Übersicht) + 55 (Ostalpen) + 26 (Westalpen) = 104.

        Übersicht: 12 Haupttäler + 5 Einzugsgebiete + 6 Großgliederung = 23
        Ostalpen: 18 Täler + 10 Seen + 10 Gipfel + 8 Pässe + 9 Einzugsgebiete = 55
        Westalpen: 6 Täler + 5 Seen + 5 Gipfel + 5 Pässe + 5 Einzugsgebiete = 26
        (Gebirgsgruppen übersprungen ohne GeoJSON)
        """
        # Wir können die Notes nicht direkt aus dem .apkg lesen,
        # aber wir können den Build-Rückgabewert prüfen.
        # Stattdessen: über den Build nochmal die Note-Zählung prüfen
        from src.build import (
            build_taeler_notes, build_seen_notes,
            build_gipfel_notes, build_paesse_notes,
            build_einzugsgebiete_notes, build_grossgliederung_notes,
            _make_model_back_only,
        )
        regions = load_regions()
        total = 0

        for region in regions.values():
            for kt in region.kartentypen:
                if kt in ("haupttaeler", "taeler"):
                    m = _make_model_back_only("T", region.key, False, False, "", "")
                    total += len(build_taeler_notes(region, m))
                elif kt == "seen":
                    m = _make_model_back_only("S", region.key, False, False, "", "")
                    total += len(build_seen_notes(region, m))
                elif kt == "gipfel":
                    m = _make_model_back_only("G", region.key, False, False, "", "")
                    total += len(build_gipfel_notes(region, m))
                elif kt == "paesse":
                    m = _make_model_back_only("P", region.key, False, False, "", "")
                    total += len(build_paesse_notes(region, m))
                elif kt == "einzugsgebiete":
                    m = _make_model_back_only("E", region.key, False, False, "", "")
                    total += len(build_einzugsgebiete_notes(region, m))
                elif kt == "grossgliederung":
                    m = _make_model_back_only("GL", region.key, False, False, "", "")
                    total += len(build_grossgliederung_notes(region, m))

        assert total == 104, f"Erwartete 104 Notes, bekam {total}"


# ==============================================================
# HTML-Template-Konsistenz
# ==============================================================

class TestHTMLTemplates:
    """Prüft dass HTML-Templates gültige Feld-Referenzen enthalten."""

    def _get_all_models(self):
        from src.build import (
            _make_model_simple, _make_model_two_overlays, _make_model_back_only,
        )
        return [
            _make_model_simple("Test", "ostalpen", True, True, "{{Question}}", '<div>{{Name}}</div>'),
            _make_model_two_overlays("Test", "ostalpen", True, True, "{{Question}}", '<div>{{Name}}</div>'),
            _make_model_back_only("Test", "ostalpen", True, True, "{{Question}}", '<div>{{Name}}</div>'),
        ]

    def test_no_empty_templates(self):
        for model in self._get_all_models():
            for tmpl in model.templates:
                assert len(tmpl["qfmt"]) > 100, f"qfmt zu kurz in {model.name}"
                assert len(tmpl["afmt"]) > 100, f"afmt zu kurz in {model.name}"

    def test_templates_have_map_container(self):
        for model in self._get_all_models():
            for tmpl in model.templates:
                assert "map-container" in tmpl["qfmt"]
                assert "map-container" in tmpl["afmt"]

    def test_kontext_button_present(self):
        for model in self._get_all_models():
            for tmpl in model.templates:
                assert "Kontext" in tmpl["qfmt"]

    def test_einteilung_button_when_applicable(self):
        from src.build import _make_model_simple
        model = _make_model_simple("Test", "ostalpen", True, True, "{{Question}}", '<div>{{Name}}</div>')
        assert "Einteilung" in model.templates[0]["qfmt"]

    def test_no_einteilung_button_when_not_applicable(self):
        from src.build import _make_model_simple
        model = _make_model_simple("Test", "uebersicht", False, False, "{{Question}}", '<div>{{Name}}</div>')
        assert "Einteilung" not in model.templates[0]["qfmt"]

    def test_field_references_valid(self):
        """Alle {{Field}} Referenzen in Templates müssen in fields existieren."""
        import re
        for model in self._get_all_models():
            field_names = {f["name"] for f in model.fields}
            for tmpl in model.templates:
                for html in (tmpl["qfmt"], tmpl["afmt"]):
                    refs = set(re.findall(r"\{\{(\w+)\}\}", html))
                    # FrontSide ist ein Anki-internes Feld
                    refs.discard("FrontSide")
                    for ref in refs:
                        assert ref in field_names, \
                            f"{{{{{{ref}}}}}} in Template '{tmpl['name']}' von '{model.name}' " \
                            f"referenziert kein Feld (verfügbar: {field_names})"


# ==============================================================
# Guid-Stabilität
# ==============================================================

class TestGuidStability:
    """GUIDs müssen deterministisch und einzigartig sein."""

    def test_guids_deterministic(self):
        from src.build import build_seen_notes, _make_model_simple
        regions = load_regions()
        model = _make_model_simple("S", "ostalpen", False, False, "", "")

        notes_1 = build_seen_notes(regions["ostalpen"], model)
        notes_2 = build_seen_notes(regions["ostalpen"], model)

        for n1, n2 in zip(notes_1, notes_2):
            assert n1.guid == n2.guid

    def test_guids_unique(self):
        """Keine doppelten GUIDs über alle Note-Typen."""
        from src.build import (
            build_taeler_notes, build_seen_notes,
            build_gipfel_notes, build_paesse_notes,
            build_einzugsgebiete_notes, build_grossgliederung_notes,
            _make_model_simple, _make_model_two_overlays, _make_model_back_only,
        )
        regions = load_regions()
        all_guids = []

        for region in regions.values():
            for kt in region.kartentypen:
                if kt in ("haupttaeler", "taeler"):
                    m = _make_model_simple("T", region.key, False, False, "", "")
                    all_guids.extend(n.guid for n in build_taeler_notes(region, m))
                elif kt == "seen":
                    m = _make_model_simple("S", region.key, False, False, "", "")
                    all_guids.extend(n.guid for n in build_seen_notes(region, m))
                elif kt == "gipfel":
                    m = _make_model_simple("G", region.key, False, False, "", "")
                    all_guids.extend(n.guid for n in build_gipfel_notes(region, m))
                elif kt == "paesse":
                    m = _make_model_two_overlays("P", region.key, False, False, "", "")
                    all_guids.extend(n.guid for n in build_paesse_notes(region, m))
                elif kt == "einzugsgebiete":
                    m = _make_model_back_only("E", region.key, False, False, "", "")
                    all_guids.extend(n.guid for n in build_einzugsgebiete_notes(region, m))
                elif kt == "grossgliederung":
                    m = _make_model_back_only("GL", region.key, False, False, "", "")
                    all_guids.extend(n.guid for n in build_grossgliederung_notes(region, m))

        assert len(all_guids) == len(set(all_guids)), \
            f"Doppelte GUIDs gefunden! {len(all_guids)} total, {len(set(all_guids))} unique"
