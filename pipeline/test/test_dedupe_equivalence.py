"""The indexed dedupe_proximity must match the original full pairwise scan."""
import copy
import math
import random

from src.merge import (
    _fill_missing,
    _haversine_m,
    _norm_name,
    _same_place_name,
    dedupe_proximity,
)


def _reference_dedupe(features, threshold_m=60.0):
    """Verbatim copy of the previous O(n^2) implementation."""
    kept = []
    for f in features:
        name = f["properties"].get("name", "")
        coord = (f.get("geometry") or {}).get("coordinates")
        twin = None
        if _norm_name(name) and coord:
            for k in kept:
                if not _same_place_name(name, k["properties"].get("name", "")):
                    continue
                kc = (k.get("geometry") or {}).get("coordinates")
                if kc and _haversine_m(coord, kc) <= threshold_m:
                    twin = k
                    break
        if twin is None:
            kept.append({**f, "properties": dict(f["properties"])})
        else:
            _fill_missing(twin, f)
    return kept


def _f(fid, name, lon=-83.6, lat=43.0, **props):
    p = {"name": name}
    p.update(props)
    geom = None if lon is None else {"type": "Point", "coordinates": [lon, lat]}
    return {"type": "Feature", "id": fid, "geometry": geom, "properties": p}


def _same(features, threshold=60.0):
    a = _reference_dedupe(copy.deepcopy(features), threshold)
    b = dedupe_proximity(copy.deepcopy(features), threshold)
    assert b == a
    return b


def test_threshold_boundary_exact_below_above():
    a = _f("a", "Sunoco", lon=-83.6000, lat=43.0)
    b = _f("b", "Sunoco Gas Station", lon=-83.6004, lat=43.0)
    d = _haversine_m(a["geometry"]["coordinates"], b["geometry"]["coordinates"])
    for t in (d, math.nextafter(d, 0), math.nextafter(d, math.inf)):
        out = _same([a, b], t)
        assert len(out) == (1 if d <= t else 2)


def test_edge_cases_match():
    feats = [
        _f("1", "Sunoco", address="1 Main"),
        _f("2", "Sunoco Gas Station", phone="555"),
        _f("3", "Blessed Sacrament"),
        _f("4", "Blessed Sacrament School"),
        _f("5", ""),
        _f("6", "   "),
        _f("7", "The Gas Co"),
        _f("8", "Gas Station"),
        _f("9", "No Geometry", lon=None),
        _f("10", "No Geometry"),
        _f("11", "Far Sunoco", lon=-83.7),
        _f("12", "Sunoco", lon=-83.7),
        _f("13", "  sunoco  ", category="x"),
    ]
    _same(feats)


def test_first_twin_wins_with_chained_matches():
    # Two kept records near the new one; the earliest must receive the backfill.
    feats = [
        _f("a", "Marathon Gas", lon=-83.6000),
        _f("b", "Marathon", lon=-83.6010),
        _f("c", "Marathon Co", lon=-83.6005, phone="1"),
    ]
    out = _same(feats, 60.0)
    assert len(out) == 2


def test_randomised_inputs_match():
    rng = random.Random(418)
    names = [
        "Sunoco", "Sunoco Gas Station", "The Sunoco", "Marathon", "Marathon Gas",
        "Blessed Sacrament", "Blessed Sacrament School", "Joe's Pizza",
        "Joes Pizza", "Parkside Dental P.C.", "Parkside Dental", "", " ", "Co",
    ]
    for trial in range(60):
        feats = []
        for i in range(rng.randint(0, 80)):
            nm = rng.choice(names)
            no_geom = rng.random() < 0.1
            feats.append(
                _f(
                    f"{trial}-{i}",
                    nm,
                    lon=None if no_geom else -83.6 + rng.uniform(0, 0.002),
                    lat=43.0 + rng.uniform(0, 0.002),
                    category=rng.choice(["a", "b"]),
                    address=rng.choice(["", "1 A St", None]),
                    phone=rng.choice(["", "555"]),
                )
            )
        _same(feats, rng.choice([0.0, 10.0, 60.0, 150.0]))
