"""Validierung der Content-YAML-Dateien."""

from pathlib import Path

import yaml
import pytest


def load_yaml(path: Path) -> list | dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


class TestRegions:
    def test_regions_exist(self, content_dir: Path):
        path = content_dir / "regions.yaml"
        assert path.exists()

    def test_regions_have_required_fields(self, content_dir: Path):
        regions = load_yaml(content_dir / "regions.yaml")
        for key, region in regions.items():
            assert "name" in region, f"Region '{key}' hat kein 'name'-Feld"
            assert "kartentypen" in region, f"Region '{key}' hat kein 'kartentypen'-Feld"


class TestStaedte:
    def test_staedte_exist(self, content_dir: Path):
        path = content_dir / "staedte.yaml"
        assert path.exists()

    def test_staedte_have_coordinates(self, content_dir: Path):
        data = load_yaml(content_dir / "staedte.yaml")
        for kategorie in ("basis", "zusaetzlich"):
            assert kategorie in data, f"Kategorie '{kategorie}' fehlt"
            for stadt in data[kategorie]:
                assert "name" in stadt, f"Stadt ohne Name in '{kategorie}'"
                assert "lat" in stadt, f"Stadt '{stadt.get('name')}' ohne lat"
                assert "lon" in stadt, f"Stadt '{stadt.get('name')}' ohne lon"
                assert -90 <= stadt["lat"] <= 90
                assert -180 <= stadt["lon"] <= 180


class TestGipfel:
    def test_gipfel_have_required_fields(self, content_dir: Path):
        for subdir in ("ostalpen", "westalpen"):
            path = content_dir / subdir / "gipfel.yaml"
            if not path.exists():
                continue
            gipfel = load_yaml(path)
            for g in gipfel:
                assert "name" in g
                assert "lat" in g
                assert "lon" in g
                assert "hoehe" in g
                assert "gebirgsgruppe" in g
                assert g["hoehe"] > 0


class TestPaesse:
    def test_paesse_have_required_fields(self, content_dir: Path):
        for subdir in ("ostalpen", "westalpen"):
            path = content_dir / subdir / "paesse.yaml"
            if not path.exists():
                continue
            paesse = load_yaml(path)
            for p in paesse:
                assert "name" in p
                assert "lat" in p
                assert "lon" in p
                assert "hoehe" in p
                assert "azimut" in p
                assert "taeler" in p
                assert len(p["taeler"]) == 2, f"Pass '{p['name']}' hat nicht genau 2 Täler"
                assert 0 <= p["azimut"] < 360


class TestTaeler:
    def test_taeler_have_required_fields(self, content_dir: Path):
        path = content_dir / "taeler.yaml"
        taeler = load_yaml(path)
        for t in taeler:
            assert "name" in t, f"Tal ohne Name in {path}"

    def test_regional_names_exist_in_central(self, content_dir: Path):
        """Alle Namen in den regionalen Listen müssen in der zentralen taeler.yaml existieren."""
        central = load_yaml(content_dir / "taeler.yaml")
        central_names = {t["name"] for t in central}
        for subdir in ("uebersicht", "ostalpen", "westalpen"):
            path = content_dir / subdir / "taeler.yaml"
            if not path.exists():
                continue
            names = load_yaml(path)
            for name in names:
                assert name in central_names, \
                    f"'{name}' in {path} fehlt in content/taeler.yaml"


class TestEinzugsgebiete:
    def test_einzugsgebiete_have_required_fields(self, content_dir: Path):
        path = content_dir / "uebersicht" / "einzugsgebiete.yaml"
        if not path.exists():
            pytest.skip("einzugsgebiete.yaml existiert noch nicht")
        gebiete = load_yaml(path)
        for g in gebiete:
            assert "name" in g


class TestGebirgsgruppen:
    @pytest.fixture(params=["ostalpen", "westalpen"])
    def gruppen_data(self, content_dir: Path, request):
        path = content_dir / request.param / "gebirgsgruppen.yaml"
        items = load_yaml(path)
        return request.param, items

    def test_geschlecht_required(self, gruppen_data):
        region, items = gruppen_data
        for g in items:
            assert "geschlecht" in g, (
                f"{region}/{g['name']}: geschlecht fehlt"
            )
            assert g["geschlecht"] in ("m", "f", "n", "pl"), (
                f"{region}/{g['name']}: ungültiges geschlecht '{g['geschlecht']}'"
            )

    def test_nachbarn_field_exists(self, gruppen_data):
        region, items = gruppen_data
        for g in items:
            assert "nachbarn" in g, (
                f"{region}/{g['name']}: nachbarn fehlt"
            )
            assert isinstance(g["nachbarn"], list), (
                f"{region}/{g['name']}: nachbarn muss eine Liste sein"
            )

    def test_nachbarn_names_exist(self, gruppen_data, content_dir):
        """Alle Nachbar-Referenzen müssen auf existierende Gruppen verweisen
        (eigene Region oder systemübergreifend)."""
        region, items = gruppen_data
        # Alle Gruppen aus beiden Regionen sammeln
        all_names = set()
        for r in ("ostalpen", "westalpen"):
            path = content_dir / r / "gebirgsgruppen.yaml"
            if path.exists():
                all_names.update(g["name"] for g in load_yaml(path))
        for g in items:
            for n in g.get("nachbarn", []):
                assert n in all_names, (
                    f"{region}/{g['name']}: Nachbar '{n}' nicht in Gruppen-Liste"
                )

    def test_no_self_reference(self, gruppen_data):
        region, items = gruppen_data
        for g in items:
            assert g["name"] not in g.get("nachbarn", []), (
                f"{region}/{g['name']}: Selbstreferenz in nachbarn"
            )
