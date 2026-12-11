"""Georeference DPW street drawings onto the corrected zoning frame and write site overlays.

Each drawing's CITY-BOUNDARY is matched to the zoning DXF's georeferenced boundary with a
similarity ICP (scale + rotation + shift). The result then goes through the same rigid fit and
quadratic warp that aligned the zoning map, then NAD27 Michigan South -> WGS84.

Usage: python tools/dpw_cad/build_overlays.py <work dir>   (needs <work dir>/dxf/*.dxf from ODA File Converter;
writes <work dir>/out/*.geojson to copy into public/). Needs ezdxf, pyproj, shapely, scipy, numpy.
"""
import collections
import json
import math
import sys
from pathlib import Path

import ezdxf
import numpy as np
from ezdxf import path as ezpath
from pyproj import Transformer
from scipy.spatial import cKDTree
from shapely.geometry import LineString, MultiLineString, Polygon, mapping
from shapely.ops import linemerge, transform, unary_union

D = Path(sys.argv[1])
DXF = D / "dxf"
OUT = D / "out"
OUT.mkdir(exist_ok=True)
HERE = Path(__file__).resolve().parent
align = json.load(open(HERE / "align.json", encoding="utf-8"))
warpc = json.load(open(HERE / "warp.json", encoding="utf-8"))
to_wgs = Transformer.from_crs(26813, 4326, always_xy=True).transform


def boundary_pts(msp, bbox=None):
    pts = []
    for e in msp.query('LWPOLYLINE[layer=="CITY-BOUNDARY"]'):
        p = np.array([(x, y) for x, y in e.get_points("xy")])
        if bbox is not None and not ((p[:, 0] >= bbox[0]) & (p[:, 0] <= bbox[2]) & (p[:, 1] >= bbox[1]) & (p[:, 1] <= bbox[3])).all():
            continue
        for a, b in zip(p[:-1], p[1:]):
            n = max(2, int(np.hypot(*(b - a)) / 50))
            pts.extend(a + (b - a) * t for t in np.linspace(0, 1, n))
    return np.array(pts)


zdoc = ezdxf.readfile(DXF / "ZONING MAP 2018.dxf")
REF = boundary_pts(zdoc.modelspace(), (2_170_000, 531_000, 2_205_000, 566_000))
ref_tree = cKDTree(REF)


def copies(msp):
    """Group CITY-BOUNDARY vertices into map copies by 20k-ft clustering of polyline starts."""
    polys = [np.array([(x, y) for x, y in e.get_points("xy")]) for e in msp.query('LWPOLYLINE[layer=="CITY-BOUNDARY"]')]
    allp = np.vstack(polys)
    tol = 0.003 * (allp.max(axis=0) - allp.min(axis=0)).max()
    parent = list(range(len(polys)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i in range(len(polys)):
        for j in range(i + 1, len(polys)):
            ei = polys[i][[0, -1]]; ej = polys[j][[0, -1]]
            if min(np.hypot(*(a - b)) for a in ei for b in ej) < tol:
                parent[find(i)] = find(j)
    groups = collections.defaultdict(list)
    for i, p in enumerate(polys):
        groups[find(i)].append(p)
    return [(np.vstack(g).min(axis=0), np.vstack(g).max(axis=0)) for g in groups.values()]


def street_pts(msp, layer="MAJOR-STREET"):
    pts = []
    for e in msp.query(f'LINE LWPOLYLINE[layer=="{layer}"]'):
        p = np.array(list(e.get_points("xy")) if e.dxftype() == "LWPOLYLINE" else [(e.dxf.start.x, e.dxf.start.y), (e.dxf.end.x, e.dxf.end.y)])
        for a, b in zip(p[:-1], p[1:]):
            n = max(2, int(np.hypot(*(b - a)) / 50))
            pts.extend(a + (b - a) * t for t in np.linspace(0, 1, n))
    return np.array(pts)


def fit_similarity(src, ref=None):
    """ICP: find s, R, t with ref ~ s R src + t (ref defaults to the zoning boundary)."""
    global REF, ref_tree
    saved = (REF, ref_tree)
    if ref is not None:
        REF, ref_tree = ref, cKDTree(ref)
    try:
        return _fit(src)
    finally:
        REF, ref_tree = saved


def _fit(src):
    smin, smax = src.min(axis=0), src.max(axis=0)
    rmin, rmax = REF.min(axis=0), REF.max(axis=0)
    s = ((rmax - rmin) / (smax - smin)).mean()
    th = 0.0
    t = (rmin + rmax) / 2 - s * (smin + smax) / 2
    for _ in range(60):
        R = np.array([[math.cos(th), -math.sin(th)], [math.sin(th), math.cos(th)]])
        moved = s * src @ R.T + t
        d, idx = ref_tree.query(moved)
        keep = d < np.percentile(d, 90)
        A, B = src[keep], REF[idx[keep]]
        ma, mb = A.mean(axis=0), B.mean(axis=0)
        A0, B0 = A - ma, B - mb
        H = A0.T @ B0
        th = math.atan2(H[0, 1] - H[1, 0], H[0, 0] + H[1, 1])
        R = np.array([[math.cos(th), -math.sin(th)], [math.sin(th), math.cos(th)]])
        s = np.sum(B0 * (A0 @ R.T)) / np.sum(A0 * A0)
        t = mb - s * (R @ ma)
    moved = s * src @ R.T + t
    d, _ = ref_tree.query(moved)
    return s, th, t, float(np.median(d))


def to_frame_fn(s, th, t):
    R = np.array([[math.cos(th), -math.sin(th)], [math.sin(th), math.cos(th)]])
    ox, oy, sc, rot = align["ox"], align["oy"], align["scale"], math.radians(align["rot"])
    Rr = np.array([[math.cos(rot), -math.sin(rot)], [math.sin(rot), math.cos(rot)]])
    cx, cy = np.array(warpc["cx"]), np.array(warpc["cy"])

    def fn(x, y, z=None):
        P = np.column_stack([np.asarray(x, float).ravel(), np.asarray(y, float).ravel()])
        P = s * P @ R.T + t                                   # drawing -> zoning frame
        P = (P - [ox, oy]) * sc @ Rr.T + [ox, oy] + [align["dx"], align["dy"]]  # rigid fit
        u, v = (P[:, 0] - warpc["x0"]) / 1e4, (P[:, 1] - warpc["y0"]) / 1e4
        Dm = np.column_stack([np.ones_like(u), u, v, u * u, u * v, v * v])
        X, Y = P[:, 0] + Dm @ cx, P[:, 1] + Dm @ cy          # warp
        lon, lat = to_wgs(X, Y)
        return np.asarray(lon).reshape(np.shape(x)), np.asarray(lat).reshape(np.shape(y))
    return fn


def lines(msp, layer, box):
    out = []
    for e in msp.query(f'LWPOLYLINE LINE ARC POLYLINE[layer=="{layer}"]'):
        try:
            pts = [(v.x, v.y) for v in ezpath.make_path(e).flattening(distance=2.0)]
        except Exception:  # noqa: BLE001
            continue
        if len(pts) >= 2 and box[0][0] <= pts[0][0] <= box[1][0] and box[0][1] <= pts[0][1] <= box[1][1]:
            out.append(LineString(pts))
    return out


def areas(msp, layer, box):
    out = []
    for h in msp.query(f'HATCH[layer=="{layer}"]'):
        for p in ezpath.from_hatch(h):
            pts = [(v.x, v.y) for v in p.flattening(distance=2.0)]
            if len(pts) >= 3 and box[0][0] <= pts[0][0] <= box[1][0] and box[0][1] <= pts[0][1] <= box[1][1]:
                out.append(Polygon(pts).buffer(0))
    for e in msp.query(f'LWPOLYLINE[layer=="{layer}"]'):
        if e.closed:
            pts = [(x, y) for x, y in e.get_points("xy")]
            if len(pts) >= 3 and box[0][0] <= pts[0][0] <= box[1][0] and box[0][1] <= pts[0][1] <= box[1][1]:
                out.append(Polygon(pts).buffer(0))
    return out


def prepare(name, want_layers):
    doc = ezdxf.readfile(DXF / name)
    msp = doc.modelspace()
    best = None
    cps = copies(msp)
    biggest = max((hi - lo).max() for lo, hi in cps)
    for lo, hi in cps:
        if (hi - lo).max() < 0.5 * biggest:
            continue
        n = sum(1 for e in msp.query("*") if e.dxf.layer in want_layers and hasattr(e, "dxf")
                and _start(e) is not None and lo[0] - 500 <= _start(e)[0] <= hi[0] + 500 and lo[1] - 500 <= _start(e)[1] <= hi[1] + 500)
        if best is None or n > best[0]:
            best = (n, lo, hi)
    _, lo, hi = best
    box = (lo - 1500, hi + 1500)
    src = boundary_pts(msp, (lo[0] - 1, lo[1] - 1, hi[0] + 1, hi[1] + 1))
    s, th, t, med = fit_similarity(src)
    print(f"{name}: copy {lo.round()}..{hi.round()}  scale {s:.5f} rot {math.degrees(th):.2f} deg  boundary fit median {med:.0f} ft")
    return msp, box, to_frame_fn(s, th, t)


def _start(e):
    try:
        if e.dxftype() == "LWPOLYLINE":
            return e.get_points("xy")[0]
        if e.dxftype() == "LINE":
            return (e.dxf.start.x, e.dxf.start.y)
        if e.dxftype() == "HATCH":
            v = ezpath.from_hatch(e)[0].start
            return (v.x, v.y)
    except Exception:  # noqa: BLE001
        return None
    return None


def write(fname, feats, source):
    fc = {"type": "FeatureCollection", "_source": source, "features": feats}
    with open(OUT / fname, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(fc, separators=(",", ":")) + "\n")
    print(f"  wrote {fname}: {len(feats)} features")


def rnd(o):
    return [rnd(x) for x in o] if isinstance(o[0], (list, tuple)) else [round(o[0], 6), round(o[1], 6)]


def line_feats(geoms, fn, props):
    if not geoms:
        return []
    merged = linemerge(unary_union(geoms))
    g = transform(fn, merged).simplify(0.00002)
    gj = mapping(g)
    return [{"type": "Feature", "properties": props,
             "geometry": {"type": gj["type"], "coordinates": rnd(gj["coordinates"])}}]


SRC = "City of Burton DPW AutoCAD map ({}), georeferenced to the city's zoning map frame; approximate (street-level)."

# ---- snow plow routes: majors vs secondaries (driver names dropped) ----
msp, box, fn = prepare("snow_plowing_map.dxf", {l for l in ["PR_Brian-Majors", "PR_RYAN-Majors", "PR_FRANK-Majors"]})
maj, sec = [], []
for lay in sorted({e.dxf.layer for e in msp}):
    if lay.startswith("PR_") or lay == "JAKE":
        (maj if "major" in lay.lower() else sec).extend(lines(msp, lay, box))
feats = line_feats(maj, fn, {"name": "Priority 1: major streets", "_color": "#c0392b", "_weight": 5,
                             "_popupRows": [["Plow priority", "First: major streets"]]})
feats += line_feats(sec, fn, {"name": "Priority 2: secondary and residential streets", "_color": "#2e86c1", "_weight": 3,
                              "_popupRows": [["Plow priority", "Second: secondary and residential streets"]]})
write("snow-routes.geojson", feats, SRC.format("snow_plowing_map.dwg, Dec 2026"))

# ---- truck routes ----
msp, box, fn = prepare("Truck_Route_map.dxf", {"CITY-ALL-SEASON", "CITY-ALL-OTHER", "CITY-TANDEM-ROUTE", "STATE-ROUTE"})
feats = []
for lay, label, color, w in [("STATE-ROUTE", "State truck route", "#6c3483", 5),
                             ("CITY-ALL-SEASON", "All-season truck route", "#c0392b", 4),
                             ("CITY-TANDEM-ROUTE", "Tandem truck route", "#e67e22", 4),
                             ("CITY-ALL-OTHER", "Other truck route (seasonal limits)", "#f1c40f", 3)]:
    feats += line_feats(lines(msp, lay, box), fn, {"name": label, "_color": color, "_weight": w,
                                                   "_popupRows": [["Truck route", label]]})
write("truck-routes.geojson", feats, SRC.format("Truck_Route_map.dwg, 2017"))

# ---- street types ----
msp, box, fn = prepare("class-map.dxf", {"city-major", "city-local", "gravel", "private-streets"})
feats = []
for lay, label, color, w in [("city-major", "City major street", "#1f4e9a", 4),
                             ("city-local", "Local paved street", "#5dade2", 2),
                             ("gravel", "Gravel street (dust control in summer)", "#a0522d", 3),
                             ("private-streets", "Private street (not city-maintained)", "#7f8c8d", 2)]:
    feats += line_feats(lines(msp, lay, box), fn, {"name": label, "_color": color, "_weight": w,
                                                   "_popupRows": [["Street type", label]]})
write("street-types.geojson", feats, SRC.format("class-map.dwg, Aug 2026"))

# ---- street sweeping ----
# no CITY-BOUNDARY here: anchor on MAJOR-STREET against class-map's majors (already in the zoning frame)
cdoc = ezdxf.readfile(DXF / "class-map.dxf").modelspace()
cs, cth, ct, _ = fit_similarity(boundary_pts(cdoc))
Rc = np.array([[math.cos(cth), -math.sin(cth)], [math.sin(cth), math.cos(cth)]])
ref_major = cs * street_pts(cdoc) @ Rc.T + ct
msp = ezdxf.readfile(DXF / "street-sweep.dxf").modelspace()
s_, th_, t_, med = fit_similarity(street_pts(msp), ref_major)
print(f"street-sweep.dxf: anchored on major streets, scale {s_:.5f} rot {math.degrees(th_):.2f} deg, fit median {med:.0f} ft")
fn = to_frame_fn(s_, th_, t_)
box = (np.array([-1e9, -1e9]), np.array([1e9, 1e9]))
feats = []
for lay, label, color, w in [("major-st-cg", "Swept: major street (curb and gutter)", "#117864", 4),
                             ("local-st-cg", "Swept: local street (curb and gutter)", "#48c9b0", 2)]:
    feats += line_feats(lines(msp, lay, box), fn, {"name": label, "_color": color, "_weight": w,
                                                   "_popupRows": [["Street sweeping", label]]})
write("street-sweeping.geojson", feats, SRC.format("street-sweep.dwg, 2025"))

# ---- trash pickup days ----
msp, box, fn = prepare("trash-pickup.dxf", {"TUESDAY", "WEDENSDAY", "THURSDAY", "FRIDAY"})
feats = []
for lay, day, color in [("TUESDAY", "Tuesday", "#2e86c1"), ("WEDENSDAY", "Wednesday", "#28b463"),
                        ("THURSDAY", "Thursday", "#f39c12"), ("FRIDAY", "Friday", "#8e44ad")]:
    polys = areas(msp, lay, box)
    if not polys:
        print("  no areas on", lay); continue
    g = transform(fn, unary_union(polys)).simplify(0.00003)
    gj = mapping(g)
    feats.append({"type": "Feature", "properties": {"name": f"{day} pickup", "_color": color, "_fillOpacity": 0.3, "_weight": 1,
                                                    "_popupRows": [["Trash pickup day", day]]},
                  "geometry": {"type": gj["type"], "coordinates": rnd(gj["coordinates"])}})
    print(f"  {day}: {sum(p.area for p in polys) / 43560:.0f} ac drawn")
write("trash-days.geojson", feats, SRC.format("trash-pickup.dwg, 2021"))
