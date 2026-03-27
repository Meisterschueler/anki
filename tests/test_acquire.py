"""Tests für src/regions.py und src/acquire.py."""

from src.regions import BBox, Region, load_regions, get_alpen_bbox
from src.acquire import (
    glo30_tiles_for_bbox,
    _glo30_tile_name,
    overpass_to_geojson,
    load_gebirgsgruppen_yaml,
    _build_ave84_query,
    _assemble_rings,
    _relation_to_polygon,
    _merge_polygons,
    overpass_to_ave84_geojson,
)


class TestBBox:
    def test_landscape_detection(self):
        bbox = BBox(9.5, 45.5, 17.5, 48.5)  # Ostalpen: breiter als hoch
        assert bbox.is_landscape

    def test_portrait_detection(self):
        bbox = BBox(10.0, 43.0, 13.0, 49.0)  # schmaler Streifen: höher als breit
        assert not bbox.is_landscape

    def test_overpass_str(self):
        bbox = BBox(4.0, 43.0, 18.0, 49.5)
        assert bbox.overpass_str() == "43.0,4.0,49.5,18.0"

    def test_dimensions(self):
        bbox = BBox(9.5, 45.5, 17.5, 48.5)
        assert bbox.width_deg == 8.0
        assert bbox.height_deg == 3.0


class TestRegion:
    def test_load_regions(self):
        regions = load_regions()
        assert "uebersicht" in regions
        assert "ostalpen" in regions

    def test_region_has_bbox(self):
        regions = load_regions()
        r = regions["ostalpen"]
        assert r.bbox.west < r.bbox.east
        assert r.bbox.south < r.bbox.north

    def test_image_size_within_limits(self):
        regions = load_regions()
        for key, r in regions.items():
            w, h = r.image_size()
            assert max(w, h) <= 3840, f"{key}: max dimension {max(w, h)} > 3840"
            assert min(w, h) <= 2160, f"{key}: min dimension {min(w, h)} > 2160"

    def test_ostalpen_is_landscape(self):
        regions = load_regions()
        w, h = regions["ostalpen"].image_size()
        assert w > h, "Ostalpen sollte Querformat sein"

    def test_uebersicht_no_rotation(self):
        regions = load_regions()
        assert not regions["uebersicht"].basemap_rotation


class TestAlpenBBox:
    def test_covers_all_regions(self):
        regions = load_regions()
        alpen = get_alpen_bbox()
        for key, r in regions.items():
            assert alpen.west <= r.bbox.west, f"{key} west außerhalb"
            assert alpen.south <= r.bbox.south, f"{key} south außerhalb"
            assert alpen.east >= r.bbox.east, f"{key} east außerhalb"
            assert alpen.north >= r.bbox.north, f"{key} north außerhalb"


class TestGlo30Tiles:
    def test_alpen_tile_count(self):
        bbox = BBox(4.0, 43.0, 18.0, 49.5)
        tiles = glo30_tiles_for_bbox(bbox)
        # 1°×1°-Tiles: 15 Lon (4..18) × 7 Lat (43..49) = 105
        assert len(tiles) == 105

    def test_tile_name_format(self):
        assert _glo30_tile_name(46, 11) == "Copernicus_DSM_COG_10_N46_00_E011_00_DEM"
        assert _glo30_tile_name(43, 6) == "Copernicus_DSM_COG_10_N43_00_E006_00_DEM"

    def test_tile_coordinates(self):
        bbox = BBox(10.0, 46.0, 12.0, 47.5)
        tiles = glo30_tiles_for_bbox(bbox)
        for lat, lon in tiles:
            assert 46 <= lat <= 47
            assert 10 <= lon <= 12


class TestOverpassToGeojson:
    def test_empty_response(self):
        data = {"elements": []}
        geojson = overpass_to_geojson(data)
        assert geojson["type"] == "FeatureCollection"
        assert len(geojson["features"]) == 0

    def test_node_conversion(self):
        data = {
            "elements": [
                {
                    "type": "node",
                    "id": 123,
                    "lat": 47.0,
                    "lon": 11.0,
                    "tags": {"name": "Test"},
                }
            ]
        }
        geojson = overpass_to_geojson(data)
        assert len(geojson["features"]) == 1
        f = geojson["features"][0]
        assert f["geometry"]["type"] == "Point"
        assert f["properties"]["name"] == "Test"
        assert f["properties"]["osm_id"] == 123

    def test_way_conversion(self):
        data = {
            "elements": [
                {
                    "type": "way",
                    "id": 456,
                    "tags": {"waterway": "river"},
                    "geometry": [
                        {"lat": 47.0, "lon": 11.0},
                        {"lat": 47.1, "lon": 11.1},
                        {"lat": 47.2, "lon": 11.2},
                    ],
                }
            ]
        }
        geojson = overpass_to_geojson(data)
        assert len(geojson["features"]) == 1
        f = geojson["features"][0]
        assert f["geometry"]["type"] == "LineString"
        assert len(f["geometry"]["coordinates"]) == 3


# ============================================================
# AVE84 Gebirgsgruppen
# ============================================================

class TestLoadGebirgsgruppen:
    def test_loads_yaml(self):
        gruppen = load_gebirgsgruppen_yaml("ostalpen")
        assert len(gruppen) >= 70  # 75 erwartet

    def test_required_keys(self):
        gruppen = load_gebirgsgruppen_yaml("ostalpen")
        for g in gruppen:
            assert "name" in g
            assert "nr" in g
            assert "osm_relation_ids" in g
            assert isinstance(g["osm_relation_ids"], list)
            assert len(g["osm_relation_ids"]) >= 1
            assert "grossgliederung" in g

    def test_nr_unique(self):
        gruppen = load_gebirgsgruppen_yaml("ostalpen")
        nrs = [g["nr"] for g in gruppen]
        assert len(nrs) == len(set(nrs)), "Doppelte AVE84-Nummern"

    def test_nr_format(self):
        """Nr ist ein String wie '1', '3a', '45c'."""
        import re
        gruppen = load_gebirgsgruppen_yaml("ostalpen")
        for g in gruppen:
            assert re.match(r"^\d+[a-d]?$", g["nr"]), (
                f"{g['name']}: ungültiges nr-Format '{g['nr']}'"
            )

    def test_grossgliederung_values(self):
        gruppen = load_gebirgsgruppen_yaml("ostalpen")
        for g in gruppen:
            assert g["grossgliederung"] in ("N", "Z", "S", "W"), (
                f"{g['name']}: ungültige Großgliederung '{g['grossgliederung']}'"
            )

    def test_unique_relation_ids(self):
        gruppen = load_gebirgsgruppen_yaml("ostalpen")
        ids = [rid for g in gruppen for rid in g["osm_relation_ids"]]
        assert len(ids) == len(set(ids)), "Doppelte OSM-Relations-IDs"

    def test_single_relation_per_group(self):
        """Jede Gruppe hat genau eine OSM-Relation (Überrelation statt Einzel-IDs)."""
        gruppen = load_gebirgsgruppen_yaml("ostalpen")
        for g in gruppen:
            assert len(g["osm_relation_ids"]) == 1, (
                f"{g['name']} hat {len(g['osm_relation_ids'])} Relationen"
            )

    def test_unique_names(self):
        gruppen = load_gebirgsgruppen_yaml("ostalpen")
        names = [g["name"] for g in gruppen]
        assert len(names) == len(set(names)), "Doppelte Gruppennamen"

    def test_grossgliederung_counts(self):
        gruppen = load_gebirgsgruppen_yaml("ostalpen")
        counts = {}
        for g in gruppen:
            counts[g["grossgliederung"]] = counts.get(g["grossgliederung"], 0) + 1
        assert counts.get("N", 0) == 27
        assert counts.get("Z", 0) == 27
        assert counts.get("S", 0) == 15
        assert counts.get("W", 0) == 6

    def test_total_count(self):
        gruppen = load_gebirgsgruppen_yaml("ostalpen")
        assert len(gruppen) == 75


class TestLoadGebirsgruppenWestalpen:
    def test_loads_yaml(self):
        gruppen = load_gebirgsgruppen_yaml("westalpen")
        assert len(gruppen) == 31

    def test_required_keys(self):
        gruppen = load_gebirgsgruppen_yaml("westalpen")
        for g in gruppen:
            assert "name" in g
            assert "nr" in g
            assert "osm_relation_ids" in g
            assert isinstance(g["osm_relation_ids"], list)
            assert "grossgliederung" in g

    def test_grossgliederung_values(self):
        gruppen = load_gebirgsgruppen_yaml("westalpen")
        for g in gruppen:
            assert g["grossgliederung"] in ("O", "SW"), (
                f"{g['name']}: ungültige Großgliederung '{g['grossgliederung']}'"
            )

    def test_grossgliederung_counts(self):
        gruppen = load_gebirgsgruppen_yaml("westalpen")
        counts = {}
        for g in gruppen:
            counts[g["grossgliederung"]] = counts.get(g["grossgliederung"], 0) + 1
        assert counts.get("O", 0) == 13
        assert counts.get("SW", 0) == 18

    def test_unique_names(self):
        gruppen = load_gebirgsgruppen_yaml("westalpen")
        names = [g["name"] for g in gruppen]
        assert len(names) == len(set(names))

    def test_unique_nrs(self):
        gruppen = load_gebirgsgruppen_yaml("westalpen")
        nrs = [g["nr"] for g in gruppen]
        assert len(nrs) == len(set(nrs))

    def test_groups_without_osm_id(self):
        """Tambogruppe und Drôme-Alpen haben keine OSM-Relation."""
        gruppen = load_gebirgsgruppen_yaml("westalpen")
        no_osm = [g["name"] for g in gruppen if not g["osm_relation_ids"]]
        assert "Tambogruppe" in no_osm
        assert "Drôme-Alpen" in no_osm
        assert len(no_osm) == 2

    def test_groups_with_osm_id(self):
        """29 von 31 Gruppen haben eine OSM-Relation."""
        gruppen = load_gebirgsgruppen_yaml("westalpen")
        with_osm = [g for g in gruppen if g["osm_relation_ids"]]
        assert len(with_osm) == 29


class TestBuildAve84Query:
    def test_contains_all_ids(self):
        query = _build_ave84_query([111, 222, 333])
        assert "111" in query
        assert "222" in query
        assert "333" in query

    def test_out_geom(self):
        query = _build_ave84_query([111])
        assert "out geom" in query

    def test_timeout(self):
        query = _build_ave84_query([111])
        assert "timeout" in query


class TestAssembleRings:
    def test_single_closed_way(self):
        way = [[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]
        rings = _assemble_rings([way])
        assert len(rings) == 1
        assert rings[0][0] == rings[0][-1]

    def test_two_ways_forming_ring(self):
        w1 = [[0, 0], [1, 0], [1, 1]]
        w2 = [[1, 1], [0, 1], [0, 0]]
        rings = _assemble_rings([w1, w2])
        assert len(rings) == 1
        assert rings[0][0] == rings[0][-1]
        assert len(rings[0]) >= 5  # min. 4 Punkte + Schließung

    def test_two_ways_reversed(self):
        """Zweiter Way muss umgedreht werden."""
        w1 = [[0, 0], [1, 0], [1, 1]]
        w2 = [[0, 0], [0, 1], [1, 1]]  # Startpunkt = Startpunkt von w1
        rings = _assemble_rings([w1, w2])
        assert len(rings) == 1
        assert rings[0][0] == rings[0][-1]

    def test_empty_input(self):
        assert _assemble_rings([]) == []

    def test_two_separate_rings(self):
        r1 = [[0, 0], [1, 0], [1, 1], [0, 0]]
        r2 = [[5, 5], [6, 5], [6, 6], [5, 5]]
        rings = _assemble_rings([r1, r2])
        assert len(rings) == 2


class TestRelationToPolygon:
    def _make_relation(self, outer_ways):
        """Hilfsfunktion: Overpass-Relation mit outer-Ways."""
        members = []
        for coords in outer_ways:
            members.append({
                "type": "way",
                "role": "outer",
                "geometry": [{"lon": c[0], "lat": c[1]} for c in coords],
            })
        return {"type": "relation", "id": 999, "members": members}

    def test_single_polygon(self):
        rel = self._make_relation([
            [[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]],
        ])
        geom = _relation_to_polygon(rel)
        assert geom is not None
        assert geom["type"] == "Polygon"

    def test_multipolygon(self):
        rel = self._make_relation([
            [[0, 0], [1, 0], [1, 1], [0, 0]],
            [[5, 5], [6, 5], [6, 6], [5, 5]],
        ])
        geom = _relation_to_polygon(rel)
        assert geom is not None
        assert geom["type"] == "MultiPolygon"

    def test_no_outer_ways(self):
        rel = {"type": "relation", "id": 999, "members": [
            {"type": "way", "role": "inner", "geometry": [
                {"lon": 0, "lat": 0}, {"lon": 1, "lat": 1},
            ]},
        ]}
        geom = _relation_to_polygon(rel)
        assert geom is None

    def test_assembled_polygon(self):
        """Zwei Ways ergeben zusammen ein Polygon."""
        rel = self._make_relation([
            [[0, 0], [1, 0], [1, 1]],
            [[1, 1], [0, 1], [0, 0]],
        ])
        geom = _relation_to_polygon(rel)
        assert geom is not None
        assert geom["type"] == "Polygon"


class TestMergePolygons:
    def test_two_polygons_to_multi(self):
        a = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}
        b = {"type": "Polygon", "coordinates": [[[5, 5], [6, 5], [6, 6], [5, 5]]]}
        merged = _merge_polygons(a, b)
        assert merged["type"] == "MultiPolygon"
        assert len(merged["coordinates"]) == 2

    def test_polygon_plus_multi(self):
        a = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}
        b = {"type": "MultiPolygon", "coordinates": [
            [[[5, 5], [6, 5], [6, 6], [5, 5]]],
            [[[8, 8], [9, 8], [9, 9], [8, 8]]],
        ]}
        merged = _merge_polygons(a, b)
        assert merged["type"] == "MultiPolygon"
        assert len(merged["coordinates"]) == 3


class TestOverpassToAve84Geojson:
    def _make_overpass_relation(self, rid, coords):
        return {
            "type": "relation",
            "id": rid,
            "members": [{
                "type": "way",
                "role": "outer",
                "geometry": [{"lon": c[0], "lat": c[1]} for c in coords],
            }],
        }

    def test_basic_conversion(self):
        gruppen = [
            {"name": "Testgruppe", "osm_relation_ids": [42], "grossgliederung": "N"},
        ]
        data = {
            "elements": [
                self._make_overpass_relation(42, [
                    [10, 47], [11, 47], [11, 48], [10, 48], [10, 47],
                ]),
            ]
        }
        geojson = overpass_to_ave84_geojson(data, gruppen)
        assert geojson["type"] == "FeatureCollection"
        assert len(geojson["features"]) == 1
        f = geojson["features"][0]
        assert f["properties"]["name"] == "Testgruppe"
        assert f["properties"]["grossgliederung"] == "N"
        assert f["geometry"]["type"] == "Polygon"

    def test_multi_relation_group(self):
        """Zwei Relationen werden zu einem MultiPolygon zusammengeführt."""
        gruppen = [
            {"name": "Kombi", "osm_relation_ids": [10, 20], "grossgliederung": "N"},
        ]
        data = {
            "elements": [
                self._make_overpass_relation(10, [
                    [0, 0], [1, 0], [1, 1], [0, 1], [0, 0],
                ]),
                self._make_overpass_relation(20, [
                    [5, 5], [6, 5], [6, 6], [5, 6], [5, 5],
                ]),
            ]
        }
        geojson = overpass_to_ave84_geojson(data, gruppen)
        assert len(geojson["features"]) == 1
        f = geojson["features"][0]
        assert f["properties"]["name"] == "Kombi"
        assert f["geometry"]["type"] == "MultiPolygon"
        assert len(f["geometry"]["coordinates"]) == 2

    def test_unknown_relation_ignored(self):
        gruppen = [
            {"name": "A", "osm_relation_ids": [1], "grossgliederung": "N"},
        ]
        data = {
            "elements": [
                {"type": "relation", "id": 999, "members": []},
            ]
        }
        geojson = overpass_to_ave84_geojson(data, gruppen)
        assert len(geojson["features"]) == 0

    def test_empty_elements(self):
        geojson = overpass_to_ave84_geojson({"elements": []}, [])
        assert geojson["type"] == "FeatureCollection"
        assert len(geojson["features"]) == 0
