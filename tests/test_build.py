"""Tests für src/build.py — Deck-Assembly."""

import pytest
import genanki

from src.build import (
    _stable_id,
    _safe_filename,
    _make_model_simple,
    _make_model_two_overlays,
    _make_model_back_only,
    build_taeler_notes,
    build_seen_notes,
    build_gipfel_notes,
    build_paesse_notes,
    build_einzugsgebiete_notes,
    build_grossgliederung_notes,
    CARD_CSS,
)
from src.regions import Region


def _make_region(key="ostalpen", **kwargs):
    config = {
        "name": "Ostalpen",
        "bbox": [9.5, 45.5, 17.5, 48.5],
        "basemap_rotation": True,
        "einteilung": "ave84",
        "kartentypen": ["taeler", "seen", "gipfel", "paesse"],
    }
    config.update(kwargs)
    return Region(key, config)


def _make_uebersicht():
    config = {
        "name": "Übersicht",
        "bbox": [4.0, 43.0, 18.0, 49.5],
        "basemap_rotation": False,
        "kartentypen": ["haupttaeler", "einzugsgebiete", "grossgliederung"],
    }
    return Region("uebersicht", config)


# ==============================================================
# IDs & Hilfsfunktionen
# ==============================================================

class TestStableId:
    def test_deterministic(self):
        assert _stable_id("test") == _stable_id("test")

    def test_different_inputs(self):
        assert _stable_id("a") != _stable_id("b")

    def test_positive(self):
        assert _stable_id("anything") > 0


class TestSafeFilename:
    def test_basic(self):
        assert _safe_filename("Großglockner") == "grossglockner"

    def test_umlaut(self):
        assert _safe_filename("Ötztaler Alpen") == "oetztaler_alpen"

    def test_special_chars(self):
        assert _safe_filename("Mur-Mürztal") == "mur-muerztal"

    def test_pass_name(self):
        result = _safe_filename("Tauernpass (Radstädter Tauern)")
        assert "(" not in result
        assert ")" not in result


# ==============================================================
# Models
# ==============================================================

class TestModels:
    def test_simple_model(self):
        model = _make_model_simple(
            "Test", "ostalpen", True, True,
            "{{Question}}", '<div>{{Name}}</div>',
        )
        assert isinstance(model, genanki.Model)
        assert len(model.fields) == 8
        assert model.fields[0]["name"] == "Name"

    def test_two_overlay_model(self):
        model = _make_model_two_overlays(
            "Test", "ostalpen", True, True,
            "{{Question}}", '<div>{{Name}}</div>',
        )
        assert len(model.fields) == 9
        assert model.fields[1]["name"] == "OverlayFront"
        assert model.fields[2]["name"] == "OverlayBack"

    def test_back_only_model(self):
        model = _make_model_back_only(
            "Test", "ostalpen", True, True,
            "{{Question}}", '<div>{{Name}}</div>',
        )
        assert len(model.fields) == 8

    def test_css_present(self):
        assert ".card" in CARD_CSS
        assert ".map-container" in CARD_CSS

    def test_templates_have_script(self):
        model = _make_model_simple(
            "Test", "ostalpen", True, True,
            "{{Question}}", '<div>{{Name}}</div>',
        )
        qfmt = model.templates[0]["qfmt"]
        afmt = model.templates[0]["afmt"]
        assert "<script>" in qfmt
        assert "<script>" in afmt

    def test_rotation_basemap_tags(self):
        model = _make_model_simple(
            "Test", "ostalpen", True, True,
            "{{Question}}", '<div>{{Name}}</div>',
        )
        qfmt = model.templates[0]["qfmt"]
        assert "basemap-toggle" in qfmt
        assert "{{Basemap}}" in qfmt
        assert "{{BasemapRot}}" in qfmt
        assert "basemap-normal" in qfmt
        assert "basemap-rotated" in qfmt
        assert "overlay-wrap" in qfmt

    def test_no_rotation_no_toggle_element(self):
        """Ohne Rotation: kein klickbares Toggle-Element im HTML-Markup."""
        model = _make_model_simple(
            "Test", "uebersicht", False, False,
            "{{Question}}", '<div>{{Name}}</div>',
        )
        qfmt = model.templates[0]["qfmt"]
        assert 'class="overlay clickable basemap-toggle"' not in qfmt


# ==============================================================
# Notes aus Content-Dateien
# ==============================================================

class TestTaelerNotes:
    def test_ostalpen_taeler(self):
        region = _make_region()
        model = _make_model_simple(
            "Tal", "ostalpen", True, True,
            "{{Question}}", '<div>{{Name}}</div>',
        )
        notes = build_taeler_notes(region, model)
        assert len(notes) == 45  # 45 Täler mit regionen: [ostalpen]
        names = [n.fields[0] for n in notes]
        assert "Oberinntal" in names

    def test_uebersicht_haupttaeler(self):
        region = _make_uebersicht()
        model = _make_model_simple(
            "Tal", "uebersicht", False, False,
            "{{Question}}", '<div>{{Name}}</div>',
        )
        notes = build_taeler_notes(region, model)
        assert len(notes) == 12  # 12 Haupttäler mit regionen: [uebersicht]
        names = [n.fields[0] for n in notes]
        assert "Inntal" in names

    def test_question_field(self):
        region = _make_region()
        model = _make_model_back_only(
            "Tal", "ostalpen", True, True,
            "{{Question}}", '<div>{{Name}}</div>',
        )
        notes = build_taeler_notes(region, model)
        assert notes[0].fields[3].startswith("Wo liegt das ")


class TestSeenNotes:
    def test_count(self):
        region = _make_region()
        model = _make_model_back_only(
            "See", "ostalpen", True, True,
            "{{Question}}", '<div>{{Name}}</div>',
        )
        notes = build_seen_notes(region, model)
        assert len(notes) == 12
        names = [n.fields[0] for n in notes]
        assert "Bodensee" in names


class TestGipfelNotes:
    def test_count_and_extra(self):
        region = _make_region()
        model = _make_model_back_only(
            "Gipfel", "ostalpen", True, True,
            "{{Question}}", '<div>{{Name}}</div><div>{{Extra}}</div>',
        )
        notes = build_gipfel_notes(region, model)
        assert len(notes) == 14
        # Extra enthält Höhe und Relationen, aber keine Gebirgsgruppe mehr
        gk = [n for n in notes if n.fields[0] == "Großglockner"][0]
        assert "3798" in gk.fields[2]
        assert "Glocknergruppe" not in gk.fields[2]
        assert "Relationen:" in gk.fields[2]
        assert "Großvenediger" in gk.fields[3]
        assert "In welcher Gebirgsgruppe ist das?" in gk.fields[3]


class TestPaesseNotes:
    def test_count_and_fields(self):
        region = _make_region()
        model = _make_model_back_only(
            "Pass", "ostalpen", True, True,
            "{{Question}}", '<div>{{Name}}</div>',
        )
        notes = build_paesse_notes(region, model)
        assert len(notes) == 43
        brenner = [n for n in notes if n.fields[0] == "Brennerpass"][0]
        # Overlay (single file, back only)
        assert "pass_brennerpass" in brenner.fields[1]
        # Extra: Höhe + Täler
        assert "1370" in brenner.fields[2]
        assert "Wipptal" in brenner.fields[2]


class TestEinzugsgebieteNotes:
    def test_count(self):
        region = _make_uebersicht()
        model = _make_model_back_only(
            "Einzugsgebiet", "uebersicht", False, False,
            "{{Question}}", '<div>{{Name}}</div>',
        )
        notes = build_einzugsgebiete_notes(region, model)
        assert len(notes) == 5
        assert any("Donau" in n.fields[0] for n in notes)

    def test_question_format(self):
        region = _make_uebersicht()
        model = _make_model_back_only(
            "Einzugsgebiet", "uebersicht", False, False,
            "{{Question}}", '<div>{{Name}}</div>',
        )
        notes = build_einzugsgebiete_notes(region, model)
        rhein = [n for n in notes if n.fields[0] == "Rhein"][0]
        assert "Wo fließt der Rhein" in rhein.fields[3]


class TestGrossgliederungNotes:
    def test_count(self):
        region = _make_uebersicht()
        model = _make_model_back_only(
            "Großgliederung", "uebersicht", False, False,
            "{{Question}}", '<div>{{Name}}</div>',
        )
        notes = build_grossgliederung_notes(region, model)
        # 4 Ostalpen + 2 Westalpen = 6
        assert len(notes) == 6

    def test_question_format(self):
        region = _make_uebersicht()
        model = _make_model_back_only(
            "Großgliederung", "uebersicht", False, False,
            "{{Question}}", '<div>{{Name}}</div>',
        )
        notes = build_grossgliederung_notes(region, model)
        nord = [n for n in notes if "Nördliche Ostalpen" in n.fields[0]][0]
        assert "Wo liegen die Nördliche" in nord.fields[3]
