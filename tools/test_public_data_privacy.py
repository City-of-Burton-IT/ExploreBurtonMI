"""CI contracts for ADR-0003's minimized public data, including generated files.

Allowlists are intentional: adding a published field requires a privacy review,
not merely adding another spelling to a sensitive-field denylist.
"""

import csv
import io
import json
import math
import re
from datetime import date, timedelta
from pathlib import Path

import pytest

import build_sales_tiles as sales


ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "public"
SALES_FIELDS = {
    "name", "geoid", "sales", "median", "ppsf", "_color", "_weight",
    "_fillOpacity", "_popupRows",
}
BUSINESS_FIELDS = {"name", "parcel", "propclass", "acres", "zoning", "_color", "_popupRows"}
HOME_FIELDS = {"name", "year", "units", "_color", "_radius", "_popupRows"}
BUSINESS_POPUPS = {
    "Type", "Lot size", "Frontage", "Zoning", "Traffic on nearest counted road", "Parcel", "Details",
}
SALES_POPUPS = {
    "Arms-length home sales", "Median sale price", "Median price per sq ft",
    "Change vs prior 24 months", "Est. City tax on the median home",
    "Est. full tax bill (homestead)", "School district", "Owner-occupied homes", "Median rent",
}


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _centroid_contract(text):
    rows = list(csv.reader(io.StringIO(text)))
    assert rows and rows[0] == ["parcel", "lat", "lng"], "centroid columns"
    assert len(rows) > 1, "empty centroids"
    seen = set()
    for row in rows[1:]:
        assert len(row) == 3, "centroid row width"
        parcel, lat_text, lng_text = row
        # The source includes condominium common areas and a right-of-way row.
        assert re.fullmatch(r"(?:59-\d{2}-\d{3}-(?:\d{3}|COM)|ROW)", parcel), "parcel identifier"
        assert parcel not in seen, "duplicate centroid"
        seen.add(parcel)
        try:
            lat, lng = float(lat_text), float(lng_text)
        except ValueError:
            pytest.fail("centroid coordinate is not numeric")
        assert _number(lat) and -90 <= lat <= 90, "latitude"
        assert _number(lng) and -180 <= lng <= 180, "longitude"


def _geometry(geometry, allowed):
    assert isinstance(geometry, dict) and set(geometry) == {"type", "coordinates"}, "geometry fields"
    assert geometry["type"] in allowed, "geometry type"
    coordinates = geometry["coordinates"]

    def point(pair):
        assert isinstance(pair, list) and len(pair) == 2, "coordinate pair"
        assert _number(pair[0]) and -180 <= pair[0] <= 180, "longitude"
        assert _number(pair[1]) and -90 <= pair[1] <= 90, "latitude"

    if geometry["type"] == "Point":
        point(coordinates)
    else:
        assert isinstance(coordinates, list) and coordinates, "polygon coordinates"
        polygons = coordinates if geometry["type"] == "MultiPolygon" else [coordinates]
        for polygon in polygons:
            assert isinstance(polygon, list) and polygon, "polygon rings"
            for ring in polygon:
                assert isinstance(ring, list) and len(ring) >= 4, "polygon ring"
                assert ring[0] == ring[-1], "unclosed polygon"
                for pair in ring:
                    point(pair)


def _features(payload, allowed_geometry):
    assert isinstance(payload, dict) and set(payload) == {"type", "features"}, "collection fields"
    assert payload["type"] == "FeatureCollection", "collection type"
    assert isinstance(payload["features"], list) and payload["features"], "empty features"
    for feature in payload["features"]:
        assert isinstance(feature, dict) and set(feature) == {"type", "geometry", "properties"}, "feature fields"
        assert feature["type"] == "Feature", "feature type"
        _geometry(feature["geometry"], allowed_geometry)
        assert isinstance(feature["properties"], dict), "properties object"
        yield feature["properties"], feature["geometry"]["type"]


def _popups(value, labels):
    assert isinstance(value, list) and value, "popup rows"
    result = {}
    for row in value:
        assert isinstance(row, list) and len(row) == 2, "popup pair"
        label, text = row
        assert isinstance(label, str) and label in labels, "popup label"
        assert isinstance(text, str), "popup text"
        assert label not in result, "duplicate popup label"
        result[label] = text
    return result


def _scalars(properties):
    for key, value in properties.items():
        if key != "_popupRows":
            assert value is None or type(value) in (str, int, float), "nested property"
            if type(value) in (int, float):
                assert _number(value), "nonfinite property"


def _sales_contract(payload):
    for p, _ in _features(payload, {"Polygon", "MultiPolygon"}):
        assert set(p) == SALES_FIELDS, "sales fields"
        _scalars(p)
        assert isinstance(p["name"], str) and isinstance(p["geoid"], str), "group identity"
        popup = _popups(p["_popupRows"], SALES_POPUPS)
        assert {"Arms-length home sales", "Median sale price"} <= set(popup), "sales popup required"
        count = p["sales"]
        if count is None or (type(count) is int and count < 5):
            assert count is None, "small count must be bucketed"
            assert p["median"] is None, "suppressed sale values"
            assert re.fullmatch(r"(?:0|1 to 4) \([A-Za-z]{3} \d{4} to [A-Za-z]{3} \d{4}\)", popup["Arms-length home sales"]), "suppressed count label"
        else:
            assert type(count) is int and count >= 5, "sales count"
            assert re.fullmatch(rf"{count} \([A-Za-z]{{3}} \d{{4}} to [A-Za-z]{{3}} \d{{4}}\)", popup["Arms-length home sales"]), "count label"
        if p["median"] is None:
            # Total volume may reach five while fewer than five single-property
            # prices qualify. Count-only bundles never unlock monetary values.
            assert p["ppsf"] is None, "suppressed sale values"
            assert popup["Median sale price"] == "Not shown: fewer than 5 single-property sales", "suppressed popup price"
            assert not ({"Median price per sq ft", "Change vs prior 24 months", "Est. City tax on the median home", "Est. full tax bill (homestead)"} & set(popup)), "suppressed derived values"
        else:
            assert _number(p["median"]) and p["median"] > 0, "median price"
            assert p["ppsf"] is None or (_number(p["ppsf"]) and p["ppsf"] >= 0), "median ppsf"
            assert popup["Median sale price"] == sales._money(p["median"]), "popup median mismatch"


def _business_contract(payload):
    for p, geometry_type in _features(payload, {"Point", "Polygon"}):
        style = {"_radius"} if geometry_type == "Point" else {"_weight", "_fillOpacity"}
        assert set(p) == BUSINESS_FIELDS | style, "business fields"
        _scalars(p)
        assert isinstance(p["name"], str) and isinstance(p["zoning"], str), "business text"
        assert isinstance(p["parcel"], str) and p["parcel"], "business parcel"
        assert p["propclass"] in {"201", "202", "301", "302"}, "business class"
        assert _number(p["acres"]) and p["acres"] >= 0, "business acreage"
        popup = _popups(p["_popupRows"], BUSINESS_POPUPS)
        assert {"Type", "Parcel", "Details"} <= set(popup), "business popup required"
        assert popup["Parcel"] == p["parcel"], "popup parcel mismatch"


def _homes_contract(payload):
    for p, _ in _features(payload, {"Point"}):
        assert set(p) == HOME_FIELDS, "home fields"
        _scalars(p)
        assert isinstance(p["name"], str), "home name"
        assert type(p["year"]) is int and 1900 <= p["year"] <= 2200, "home year"
        assert type(p["units"]) is int and p["units"] >= 1, "home units"
        popup = _popups(p["_popupRows"], {"New-home permit issued", "Homes permitted here", "Note"})
        assert {"New-home permit issued", "Note"} <= set(popup), "home popup required"
        assert popup["New-home permit issued"] == str(p["year"]), "popup year mismatch"
        assert popup["Note"] == "A permit is permission to build, not proof the home was finished", "home note"


def _read(name):
    return json.loads((PUBLIC / name).read_text(encoding="utf-8"))


def test_committed_parcel_centroids_are_minimized():
    _centroid_contract((ROOT / "pipeline/data/parcel-centroids.csv").read_text(encoding="utf-8-sig"))


def test_committed_sales_tiles_are_suppressed_and_minimized():
    _sales_contract(_read("sales-tiles.geojson"))


def test_every_committed_business_layer_is_minimized():
    paths = sorted(PUBLIC.glob("business-sites-*.geojson"))
    assert {p.name for p in paths} >= {"business-sites-vacant.geojson", "business-sites-improved.geojson"}
    for path in paths:
        _business_contract(json.loads(path.read_text(encoding="utf-8")))


def test_committed_new_home_layer_is_minimized():
    _homes_contract(_read("new-homes.geojson"))


def test_centroid_guard_accepts_real_common_area_and_right_of_way_identifiers():
    _centroid_contract("parcel,lat,lng\n59-01-100-001,43,-83\n59-01-676-COM,43,-83\nROW,43,-83\n")


@pytest.mark.parametrize("filename,contract,field", [
    ("sales-tiles.geojson", _sales_contract, "geoid"),
    ("business-sites-improved.geojson", _business_contract, "parcel"),
    ("new-homes.geojson", _homes_contract, "year"),
])
@pytest.mark.parametrize("missing", [False, True])
def test_guards_reject_null_or_missing_required_fields(filename, contract, field, missing):
    payload = _read(filename)
    properties = payload["features"][0]["properties"]
    if missing:
        del properties[field]
    else:
        properties[field] = None
    with pytest.raises(AssertionError):
        contract(payload)


@pytest.mark.parametrize("text", [
    "parcel,lat,lng,owner\n59-01-100-001,43,-83,Example\n",
    "parcel,lat,lng\n59-01-100-001,43,-83,extra\n",
    "parcel,lat,lng\n59-01-100-001,43\n",
    "parcel,lat,lng\n59-01-100-001,NaN,-83\n",
    "parcel,lat,lng\n59-01-100-001,43,Infinity\n",
    "parcel,lat,lng\n59-01-100-001,91,-83\n",
    "parcel,lat,lng\n59-01-100-001,43,-181\n",
    "parcel,lat,lng\n,43,-83\n",
    "parcel,lat,lng\n59-01-100-001,43,-83\n59-01-100-001,43,-83\n",
    "parcel,lat,lng\n",
])
def test_centroid_guard_rejects_extra_missing_and_invalid_data(text):
    with pytest.raises(AssertionError):
        _centroid_contract(text)


@pytest.mark.parametrize("filename,contract", [
    ("sales-tiles.geojson", _sales_contract),
    ("business-sites-vacant.geojson", _business_contract),
    ("business-sites-improved.geojson", _business_contract),
    ("new-homes.geojson", _homes_contract),
])
@pytest.mark.parametrize("location", ["collection", "feature", "geometry", "property", "popup", "nested"])
def test_guards_reject_sensitive_fields_at_every_published_boundary(filename, contract, location):
    payload = _read(filename)
    feature = payload["features"][0]
    if location == "collection":
        payload["owner"] = "Example owner"
    elif location == "feature":
        feature["applicant"] = "Example applicant"
    elif location == "geometry":
        feature["geometry"]["contractor"] = "Example contractor"
    elif location == "property":
        feature["properties"]["assessed_value"] = 123456
    elif location == "popup":
        feature["properties"]["_popupRows"].append(["Owner", "Example owner"])
    else:
        feature["properties"]["name"] = {"owner": "Example owner"}
    with pytest.raises(AssertionError):
        contract(payload)


def _group():
    ring = [[-83.7, 42.9], [-83.5, 42.9], [-83.5, 43.1], [-83.7, 43.1], [-83.7, 42.9]]
    return {"geoid": "260490000001", "name": "Synthetic group", "geometry": {"type": "Polygon", "coordinates": [ring]}, "rings": [ring]}


def _sale(today, days, index, sqft=1000):
    return {"date": today - timedelta(days=days), "price": 100000 + index * 1000,
            "sqft": sqft, "lat": 43.0, "lng": -83.6, "parcel": f"private-{index}",
            "street": "PRIVATE STREET", "liberpage": f"private-page-{index}"}


@pytest.mark.parametrize("current,prior", [(0, 5), (1, 5), (4, 5), (5, 0), (5, 1), (5, 4), (5, 5)])
def test_actual_sales_builder_suppresses_current_and_prior_windows(current, prior):
    today = date(2026, 12, 10)
    rows = [_sale(today, 30, i) for i in range(current)] + [_sale(today, 800, i) for i in range(prior)]
    group = _group()
    ctx = {"city_mills": 13, "district_mills": {"Example": 40}, "districts": [{"name": "Example schools", "short": "Example", "rings": group["rings"]}]}
    stats = sales.group_stats({group["geoid"]: rows}, [group], today, ctx)
    for key, count in (("cur", current), ("prior", prior)):
        assert stats[0][key]["n"] == count
        if count < 5:
            assert stats[0][key]["median"] is None
            assert stats[0][key]["ppsf"] is None
    if min(current, prior) < 5:
        assert stats[0]["change"] is None
    else:
        assert stats[0]["change"] == 0
    if current < 5:
        assert all(value is None for value in stats[0]["tax"].values())
    payload = sales.build_geojson(stats, today)
    _sales_contract(payload)
    popup = dict(payload["features"][0]["properties"]["_popupRows"])
    if current >= 5 and prior < 5:
        assert popup["Change vs prior 24 months"] == "n/a"
    panel = sales.build_panel(rows, stats, 0, today, ctx)
    published = json.dumps([payload, panel])
    for source_only in ("PRIVATE STREET", "private-page-", "private-"):
        assert source_only not in published
    table = panel["tables"][0]
    cell = dict(zip(table["columns"], table["rows"][0]["cells"]))
    if current < 5:
        for column in ("Median price", "Median $/sq ft", "Change vs prior 24 months", "Est. City tax on median home", "Est. full tax bill"):
            assert cell[column] == "n/a", column
    if prior < 5:
        assert cell["Change vs prior 24 months"] == "n/a"


def test_price_per_square_foot_requires_five_usable_floor_areas():
    today = date(2026, 12, 10)
    rows = [_sale(today, 30, i, sqft=1000 if i < 4 else 0) for i in range(5)]
    assert sales.summarise(rows) == {"n": 5, "priced_n": 5, "median": 102000, "ppsf": None}


@pytest.mark.parametrize("leak", ["median", "ppsf", "price popup", "tax popup", "change popup", "exact count"])
def test_sales_guard_rejects_suppressed_values_and_derivatives(leak):
    today = date(2026, 12, 10)
    group = _group()
    stats = sales.group_stats({group["geoid"]: [_sale(today, 30, 0)]}, [group], today)
    payload = sales.build_geojson(stats, today)
    _sales_contract(payload)
    p = payload["features"][0]["properties"]
    if leak in {"median", "ppsf"}:
        p[leak] = 123
    elif leak == "exact count":
        p["sales"] = 1
    elif leak == "price popup":
        p["_popupRows"][1][1] = "$100,000"
    else:
        label = "Est. City tax on the median home" if leak == "tax popup" else "Change vs prior 24 months"
        p["_popupRows"].append([label, "$123" if leak == "tax popup" else "+10%"])
    with pytest.raises(AssertionError):
        _sales_contract(payload)


@pytest.mark.parametrize('leak', ['none', 'median', 'ppsf', 'tax popup', 'change popup'])
def test_bundled_volume_does_not_unlock_four_single_property_prices(leak):
    today = date(2026, 12, 10)
    group = _group()
    singles = [_sale(today, 30, i) for i in range(4)]
    bundles = [dict(_sale(today, 30, i + 10), multi_parcel=True) for i in range(2)]
    rows = singles + bundles
    ctx = {'city_mills': 13}
    stats = sales.group_stats({group['geoid']: rows}, [group], today, ctx)
    assert stats[0]['cur']['n'] == 6
    assert stats[0]['cur']['priced_n'] == 4
    assert stats[0]['cur']['median'] is None
    assert stats[0]['cur']['ppsf'] is None
    assert all(value is None for value in stats[0]['tax'].values())
    payload = sales.build_geojson(stats, today)
    _sales_contract(payload)
    p = payload['features'][0]['properties']
    assert p['sales'] == 6
    if leak == 'none':
        panel = sales.build_panel(rows, stats, 0, today, ctx)
        cell = dict(zip(panel['tables'][0]['columns'], panel['tables'][0]['rows'][0]['cells']))
        assert cell['Sales'] == '6'
        assert all(cell[key] == 'n/a' for key in ('Median price', 'Median $/sq ft', 'Change vs prior 24 months',
                                                 'Est. City tax on median home', 'Est. full tax bill'))
        return
    if leak in {'median', 'ppsf'}:
        p[leak] = 123
    else:
        label = 'Est. City tax on the median home' if leak == 'tax popup' else 'Change vs prior 24 months'
        p['_popupRows'].append([label, '$123' if leak == 'tax popup' else '+10%'])
    with pytest.raises(AssertionError):
        _sales_contract(payload)
