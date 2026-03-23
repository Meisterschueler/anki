"""Tests für src/regions.py und src/acquire.py."""

from src.regions import BBox, Region, load_regions, get_alpen_bbox
from src.acquire import srtm_tiles_for_bbox, overpass_to_geojson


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


class TestSrtmTiles:
    def test_alpen_tile_count(self):
        bbox = BBox(4.0, 43.0, 18.0, 49.5)
        tiles = srtm_tiles_for_bbox(bbox)
        assert len(tiles) >= 4, "Mindestens 4 SRTM-Tiles für den Alpenraum"
        assert len(tiles) <= 12, "Nicht mehr als 12 Tiles erwartet"

    def test_tile_coordinates_positive(self):
        bbox = BBox(4.0, 43.0, 18.0, 49.5)
        tiles = srtm_tiles_for_bbox(bbox)
        for col, row in tiles:
            assert col > 0
            assert row > 0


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
