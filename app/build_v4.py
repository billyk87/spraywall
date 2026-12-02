#!/usr/bin/env python3
"""Build the "Lasso v4" wall variant from per-hold outline polygons.

For every hold in the current holds.json this either

  * copies the hold through untouched when it is locked (user-approved),
  * rebuilds the cartoon (shape + quantised photo tones) from the new polygon
    with rebuild_core.rebuild(), or
  * keeps the current hold and records why it could not be rebuilt.

Colours are sampled from the clean original-photo reference
(scratch/lasso-v4/out/clean/clean_canon.jpg) by default - NOT from
projects/spraywall-dev/rectified.jpg, whose hold interiors were overwritten by
an older flat-colour pass. Pass --photo <path> to sample a different image.

Outputs, all beside the current build:

    holds_lasso.json          same top-level contract as holds.json
    walls/wall_lasso.svg      same markup contract as serve.write_wall_svg
    walls/wall_lasso.png      1100 px wide (cairosvg, optional)

The current holds.json / wall.svg are never written.

    PYTHONPATH=/tmp/svgrender /workspace/.venv/bin/python3 build_v4.py \
        --polys /data/home/Homelab/scratch/lasso-v4/out/lasso_polygons.json

Until the solve lands, point --polys at the development fixture:

    PYTHONPATH=/tmp/svgrender /workspace/.venv/bin/python3 build_v4.py \
        --polys /tmp/magnet/lasso_full.json
"""
import argparse
import copy
import numpy as np
import hashlib
import json
import math
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import rebuild_core as rc          # noqa: E402

SCRATCH_OUT = HERE.parent.parent / "scratch" / "lasso-v4" / "out"
DEFAULT_POLYS = SCRATCH_OUT / "lasso_polygons.json"
# Phantom locators from the old pipeline. 161 and 351 are bolt-hole records that
# duplicate the real holds 446 and 447; 257 is a washer on the wall with no hold under
# it. They are in holds.json (the old build) but must not appear in the Lasso wall.
EXCLUDED_IDS = {161, 257, 351}

# Chroma multiplier applied to every rebuilt hold's fill, stroke and tone patches.
# 1.0 = raw photo colours; below 1 pulls them toward grey (keeps the shading).
SAT_FACTOR = 1.0

# Cartoon paint: fewer, larger tone patches make a hold read as shaded plastic rather
# than camouflage. rebuild_core's defaults (k=4, 1.2% min patch, dE 8) are tuned for
# clarity at 3x; at wall scale they turn dirty/textured holds speckly.
PATCH_K = 3
PATCH_MIN_SHARE = 0.022
PATCH_MERGE_DE = 12.0

DEFAULT_PHOTO = SCRATCH_OUT / "clean" / "clean_canon.jpg"
DEFAULT_STATS = SCRATCH_OUT / "build" / "build_stats.json"

# A polygon that is geometrically invalid (self-intersecting, a fold, or
# near-zero area) cannot be rebuilt honestly; the current hold is kept and the
# reason is logged. A polygon that is *valid but wrong* is still rebuilt and
# shipped - the wall must show what the solve actually produced - and the
# disagreement is recorded as a quality flag in build_stats.json.
MIN_VALID_AREA = 8.0          # px2; below this a polygon is a dot/spike, not a hold
# quality flags, not gates: rebuilt outlines outside these shares of the
# current hold's area are outliers worth naming in the report
QUALITY_AREA_SEVERE_LOW = 0.20
QUALITY_AREA_SEVERE_HIGH = 4.0
QUALITY_AREA_NOTE_LOW = 0.50
QUALITY_AREA_NOTE_HIGH = 2.0
QUALITY_CENTRE_SHIFT = 0.75   # x current equivalent radius, plus the fixed slack
CENTRE_SLACK = 3.0
# the locator disc is an independent size prior; a large change that lands on
# this scale is a correction of a sliver, not an over-grab
SLIVER_OLD_SHARE = 0.30
SLIVER_NEW_MIN = 0.40
SLIVER_NEW_MAX = 3.00
# polygon points may overhang the wall by this much before it is called broken
WALL_OVERHANG = 2.0

DEFAULT_LOCATORS = (HERE.parents[1] / "scratch" / "outline-research" /
                    "locators_all.json")

_NUM = re.compile(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")


# ---------------------------------------------------------------- geometry

def path_loops(d):
    """parse the absolute M/L/Z paths this project writes into lists of points"""
    loops, cur = [], []
    for cmd, args in re.findall(r"([MLZmlz])\s*([^MLZmlz]*)", d or ""):
        if cmd in "zZ":
            if len(cur) >= 3:
                loops.append(cur)
            cur = []
            continue
        if cmd in "mM":
            if len(cur) >= 3:
                loops.append(cur)
            cur = []
        elif cmd in "lL":
            pass
        nums = [float(n) for n in _NUM.findall(args)]
        for i in range(0, len(nums) - 1, 2):
            cur.append((nums[i], nums[i + 1]))
    if len(cur) >= 3:
        loops.append(cur)
    return loops


def polygon_area(points):
    area = 0.0
    n = len(points)
    for i in range(n):
        x1, y1 = points[i]
        x2, y2 = points[(i + 1) % n]
        area += x1 * y2 - x2 * y1
    return abs(area) / 2.0


def _orientation(a, b, c):
    v = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    return 0 if abs(v) < 1e-9 else (1 if v > 0 else -1)


def _segments_cross(a, b, c, d):
    """proper crossing of two segments (shared endpoints do not count)"""
    o1, o2 = _orientation(a, b, c), _orientation(a, b, d)
    o3, o4 = _orientation(c, d, a), _orientation(c, d, b)
    return o1 != o2 and o3 != o4 and 0 not in (o1, o2, o3, o4)


def self_intersects(points):
    """True when a closed polygon crosses itself (a fold/lasso tangle)"""
    n = len(points)
    if n < 4:
        return False
    for i in range(n):
        a, b = points[i], points[(i + 1) % n]
        if abs(a[0] - b[0]) < 1e-9 and abs(a[1] - b[1]) < 1e-9:
            return True                 # zero-length edge: a fold
        for j in range(i + 1, n):
            if j == i or (j + 1) % n == i or (i + 1) % n == j:
                continue                # neighbouring edges share an endpoint
            c, d = points[j], points[(j + 1) % n]
            if _segments_cross(a, b, c, d):
                return True
    return False


def polygon_validity(points, w, h):
    """None when the polygon is usable, else the reason it cannot be rebuilt"""
    if len(points) < 3:
        return f"polygon has {len(points)} points, need 3"
    for x, y in points:
        if not (math.isfinite(x) and math.isfinite(y)):
            return "polygon has a non-finite point"
        if x < -WALL_OVERHANG or y < -WALL_OVERHANG or x > w + WALL_OVERHANG or y > h + WALL_OVERHANG:
            return f"polygon leaves the wall at ({x:.1f}, {y:.1f})"
    area = polygon_area(points)
    if area < MIN_VALID_AREA:
        return f"polygon is a near-zero-area spike ({area:.1f} px2)"
    if self_intersects(points):
        return "polygon folds back on itself (self-intersecting)"
    return None


def path_area(d):
    return sum(polygon_area(loop) for loop in path_loops(d))


def bbox(points):
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def crop_box(points, w, h, pad=2):
    """polygon bbox padded, clamped to the wall"""
    x0, y0, x1, y1 = bbox(points)
    cx0 = max(0, int(math.floor(x0)) - pad)
    cy0 = max(0, int(math.floor(y0)) - pad)
    cx1 = min(w, int(math.ceil(x1)) + pad)
    cy1 = min(h, int(math.ceil(y1)) + pad)
    return cx0, cy0, cx1 - cx0, cy1 - cy0


# ---------------------------------------------------------------- fixture

def load_polygons(path):
    """{hold_id: [(x, y), ...]} plus the selection metadata around it.

    The fused file carries source ("current"/"magnet"), score and
    needs_review per hold; older fixtures only have hold_id/polygon, which is
    still accepted (metadata then reads "unknown").
    """
    data = json.loads(Path(path).read_text())
    records = data.get("holds") if isinstance(data, dict) else data
    if not isinstance(records, list):
        raise ValueError(f"{path}: no holds list")
    polys, origins, needs_review = {}, {}, []
    for rec in records:
        hid = rec.get("hold_id", rec.get("id"))
        if hid is None:
            raise ValueError(f"{path}: a record has no hold_id")
        hid = int(hid)
        poly = rec.get("polygon")
        if poly is None:
            raise ValueError(f"{path}: hold {hid} has no polygon")
        polys[hid] = [(float(p[0]), float(p[1])) for p in poly]
        origins[hid] = str(rec.get("source") or rec.get("origin") or
                           rec.get("method") or "unknown")
        if rec.get("needs_review"):
            needs_review.append(hid)
    info = {
        "space": data.get("space") if isinstance(data, dict) else None,
        "photo": data.get("photo") if isinstance(data, dict) else None,
        "note": data.get("note") if isinstance(data, dict) else None,
        "record_count": len(records),
        "origins": origins,
        "needs_review": sorted(needs_review),
    }
    return polys, info


def load_bolts(path):
    """{hold_id: [(x, y, r, hex), ...]} from the bolt detector (canonical)"""
    if not path:
        return None
    raw = json.loads(Path(path).read_text())
    out = {}
    for rec in raw.get("holds", []):
        hid = int(rec["hold_id"])
        out[hid] = [(round(float(b["x"]), 2), round(float(b["y"]), 2),
                     round(float(b["r"]), 2), str(b.get("colour", "#3a3a3a")))
                    for b in rec.get("bolts", [])]
    return out


def load_photo(path):
    """the colour reference: clean original photo in canonical space"""
    from PIL import Image
    im = Image.open(path)
    if im.mode != "RGB":
        im = im.convert("RGB")
    return im


# ---------------------------------------------------------------- rebuild

def _reason_value(exc):
    return f"{type(exc).__name__}: {exc}"


def load_locator_discs(path):
    """{hold_id: locator disc area} from the existing per-hold locators"""
    if not path or not Path(path).exists():
        return {}, None
    try:
        data = json.loads(Path(path).read_text())
    except ValueError:
        return {}, None
    recs = data.get("holds") if isinstance(data, dict) else data
    discs = {}
    for rec in recs or []:
        try:
            hid = int(rec.get("hold_id", rec.get("id")))
            loc = rec.get("locator_canon") or rec.get("locator")
            r = float(loc[2])
        except (TypeError, ValueError, IndexError, KeyError):
            continue
        if r > 0:
            discs[hid] = math.pi * r * r
    return discs, str(path)


SAT_MAP = None      # (x, y) knots: raw saturation -> target saturation


def _tone_hex(hex_colour, sat):
    """tone a hex colour: optional saturation histogram map, then a linear factor"""
    if sat >= 0.999 and SAT_MAP is None:
        return hex_colour
    h = hex_colour.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    L, a, bb = rc._srgb_to_lab(r, g, b)
    chroma = math.hypot(a, bb)
    scale = sat
    if SAT_MAP is not None and chroma > 1e-3:
        # convert Lab chroma to an HSV-like saturation for the map
        mx = max(r, g, b) / 255.0
        mn = min(r, g, b) / 255.0
        hsv_sat = (mx - mn) / mx if mx > 1e-6 else 0.0
        target = float(np.interp(hsv_sat, SAT_MAP[0], SAT_MAP[1]))
        scale = sat * (target / hsv_sat) if hsv_sat > 1e-6 else sat
    r2, g2, b2 = rc._lab_to_rgb(L, a * scale, bb * scale)
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(round(c)))) for c in (r2, g2, b2))


def _apply_tone(hold, sat):
    """tone down a built hold's colours, keeping its tone/shading patches"""
    hold["fill"] = _tone_hex(hold["fill"], sat)
    hold["stroke"] = _tone_hex(hold.get("stroke", hold["fill"]), sat)
    for p in hold.get("patches") or []:
        p["fill"] = _tone_hex(p["fill"], sat)


def _clean_patch(patch, eps=2.0):
    """simplify a tone patch so it reads as shading, not traced texture"""
    try:
        loops = path_loops(patch["d"])
    except Exception:
        return patch
    out = []
    for loop in loops:
        loop = rc.simplify(loop, eps)
        if len(loop) >= 3:
            out.append(rc.smooth(loop, 1))
    if not out:
        return patch
    return {"d": rc.to_path(out), "fill": patch["fill"]}


def _mask_bolts(pixels, cw, ch, x0, y0, bolts):
    """replace each bolt hole in the crop with its surrounding hold colour.

    The tone quantiser otherwise turns a dark bolt recess into a dark "tone patch"
    which sits under the drawn bolt and reads as a dirty speck. Masking the hole
    before quantisation keeps the paint clean; the bolt graphic is drawn separately.
    """
    if not bolts:
        return pixels
    arr = np.frombuffer(pixels, np.uint8).reshape(ch, cw, 3).copy()
    for b in bolts:
        bx, by = b[0] - x0, b[1] - y0
        br = max(2.0, float(b[2]))
        if bx < -br or by < -br or bx > cw + br or by > ch + br:
            continue
        ys, xs = np.mgrid[0:ch, 0:cw]
        d = np.hypot(xs - bx, ys - by)
        ring = (d >= br + 2) & (d <= br + 6)
        if ring.sum() < 3:
            continue
        med = np.median(arr[ring], axis=0)
        arr[d <= br + 1.6] = med
    return arr.tobytes()


def _patch_keep(patch, fill_hex):
    a = path_area(patch["d"])
    if a < 30.0:
        return False
    try:
        fh = fill_hex.lstrip("#")
        ph = patch["fill"].lstrip("#")
        fl = rc._srgb_to_lab(*(int(fh[i:i+2], 16) for i in (0, 2, 4)))[0]
        pl = rc._srgb_to_lab(*(int(ph[i:i+2], 16) for i in (0, 2, 4)))[0]
    except Exception:
        return True
    # a small dark blob reads as a hole/speck, not as shading
    if a < 140.0 and pl < fl - 16.0:
        return False
    return True


def rebuild_one(old, points, im, w, h, locator_disc=None, bolts=None):
    """(hold, record) for one non-locked hold with a polygon.

    Invalid geometry falls back to the current hold. A *valid but wrong*
    polygon is rebuilt and shipped with quality flags - the staged wall is the
    honest output of the solve, and the flags are what the report is for.
    """
    hid = old["id"]
    invalid = polygon_validity(points, w, h)
    if invalid:
        return old, {"id": hid, "status": "failed", "invalid": True,
                     "reason": invalid}

    x0, y0, cw, ch = crop_box(points, w, h)
    if cw < 4 or ch < 4:
        return old, {"id": hid, "status": "failed", "invalid": True,
                     "reason": f"crop {cw}x{ch} is too small to rebuild"}
    pixels = im.crop((x0, y0, x0 + cw, y0 + ch)).tobytes()
    if len(pixels) < cw * ch * 3:
        return old, {"id": hid, "status": "failed", "invalid": True,
                     "reason": "short pixel buffer"}

    pixels = _mask_bolts(pixels, cw, ch, x0, y0, bolts or [])
    try:
        out = rc.rebuild(points, (x0, y0, cw, ch), pixels, k=PATCH_K, seed=hid)
    except Exception as exc:                       # noqa: BLE001 - recorded, not swallowed
        hint = ""
        if "encloses too little" in str(exc):
            hint = (f"; the polygon itself is valid ({polygon_area(points):.0f} px2, "
                    f"{len(points)} points) but below rebuild_core's 40-px minimum")
        return old, {"id": hid, "status": "failed", "invalid": False,
                     "reason": f"rebuild rejected: {_reason_value(exc)}{hint}"}

    shape_loops = path_loops(out["d"])
    if not shape_loops or polygon_area(shape_loops[0]) < 1.0:
        return old, {"id": hid, "status": "failed", "invalid": True,
                     "reason": "rebuild produced a degenerate outline"}

    old_area = path_area(old["d"])
    if old_area <= 0.0:
        old_area = math.pi * old["r"] ** 2
    new_area = float(out["area"])
    ratio = new_area / old_area if old_area > 0 else 1.0
    shift = math.hypot(out["cx"] - old["cx"], out["cy"] - old["cy"])

    flags = []
    if ratio < QUALITY_AREA_SEVERE_LOW:
        flags.append("collapsed")
    elif ratio > QUALITY_AREA_SEVERE_HIGH:
        flags.append("overgrown")
    elif ratio < QUALITY_AREA_NOTE_LOW:
        flags.append("tight")
    elif ratio > QUALITY_AREA_NOTE_HIGH:
        flags.append("loose")
    if shift > QUALITY_CENTRE_SHIFT * max(old["r"], 1.0) + CENTRE_SLACK:
        flags.append("centre-moved")

    grown_from_sliver = False
    old_share = new_share = None
    if locator_disc:
        old_share = old_area / locator_disc
        new_share = new_area / locator_disc
        grown_from_sliver = (
            ratio > QUALITY_AREA_SEVERE_HIGH and
            old_share < SLIVER_OLD_SHARE and
            SLIVER_NEW_MIN <= new_share <= SLIVER_NEW_MAX)
    if grown_from_sliver:
        flags.append("grew-from-sliver")

    hold = copy.deepcopy(old)
    hold["d"] = out["d"]
    hold["fill"] = out["fill"]
    hold["stroke"] = out["stroke"]
    kept = [p for p in out["patches"] if _patch_keep(p, out["fill"])]
    kept.sort(key=lambda p: -path_area(p["d"]))
    limited = []
    fh = out["fill"].lstrip("#")
    flab = rc._srgb_to_lab(*(int(fh[i:i + 2], 16) for i in (0, 2, 4)))
    for i, p in enumerate(kept):
        a = path_area(p["d"])
        if i < 2:
            limited.append(p)
            continue
        # keep extra patches only when they are a distinct coloured insert
        ph = p["fill"].lstrip("#")
        plab = rc._srgb_to_lab(*(int(ph[j:j + 2], 16) for j in (0, 2, 4)))
        gap = rc._hue_gap(rc._hue_deg(plab), rc._hue_deg(flab))
        if gap >= 30.0 and a >= 60.0:
            limited.append(p)
    hold["patches"] = [_clean_patch(p) for p in limited]
    hold["cx"] = out["cx"]
    hold["cy"] = out["cy"]
    hold["r"] = out["r"]
    hold["shape"] = "lasso"
    hold["method"] = "lasso-v4"
    if SAT_FACTOR < 0.999 or SAT_MAP is not None:
        _apply_tone(hold, SAT_FACTOR)
    rec = {"id": hid, "status": "rebuilt",
           "area_ratio": round(ratio, 3),
           "centre_shift_px": round(shift, 1),
           "patches": len(hold["patches"]),
           "flags": flags}
    if grown_from_sliver:
        rec["grown_from_sliver"] = True
    if old_share is not None:
        rec["old_share_of_locator"] = round(old_share, 3)
        rec["new_share_of_locator"] = round(new_share, 3)
    return hold, rec


def _apply_bolts(hold, found):
    """replace a hold's bolt graphics with the detected ones (canonical coords)"""
    hold["bolts"] = [[b[0], b[1], b[2]] for b in found]
    hold["bolt_colours"] = [b[3] for b in found]


def _stub_hold(hid, points, w, h):
    """a new hold record for an id the old build never had (e.g. 445-447)"""
    from rebuild_core import to_path
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    area = max(polygon_area(points), 1.0)
    return {"id": hid, "d": to_path([[(x, y) for x, y in points]]),
            "fill": "#808080", "stroke": "#5a5a5a", "patches": [],
            "cx": round(sum(xs) / len(xs), 2), "cy": round(sum(ys) / len(ys), 2),
            "r": round(math.sqrt(area / math.pi), 2),
            "bolts": [], "bolt_colours": [], "label": None,
            "shape": "lasso", "method": "lasso-v4"}


def build(old_data, polygons, im, locator_discs=None, space_note=None,
          origin_of=None, bolts=None):
    w, h = old_data["viewBox"][2], old_data["viewBox"][3]
    origin_of = origin_of or {}
    out_holds, records = [], []
    for old in old_data["holds"]:
        hid = old["id"]
        if hid in EXCLUDED_IDS:
            records.append({"id": hid, "status": "excluded",
                            "reason": "phantom locator: not a real hold"})
            continue
        if old.get("locked"):
            out_holds.append(copy.deepcopy(old))
            records.append({"id": hid, "status": "locked",
                            "reason": "locked hold copied through unchanged"})
            continue
        points = polygons.get(hid)
        if points is None:
            out_holds.append(copy.deepcopy(old))
            records.append({"id": hid, "status": "kept",
                            "reason": "no polygon for this hold in the solve output"})
            continue
        disc = (locator_discs or {}).get(hid)
        hold, rec = rebuild_one(old, points, im, w, h, disc,
                                bolts=(bolts or {}).get(hid, []) if bolts is not None else None)
        rec["origin"] = origin_of.get(hid)
        if rec["status"] == "rebuilt" and bolts is not None:
            _apply_bolts(hold, bolts.get(hid, []))
            rec["bolts"] = len(hold.get("bolts") or [])
        records.append(rec)
        out_holds.append(hold if rec["status"] == "rebuilt" else copy.deepcopy(old))

    # holds that exist in the solve output but not in the old build (445-447)
    old_ids = {h["id"] for h in old_data["holds"]}
    for hid in sorted(set(polygons) - old_ids - EXCLUDED_IDS):
        points = polygons[hid]
        stub = _stub_hold(hid, points, w, h)
        disc = (locator_discs or {}).get(hid)
        hold, rec = rebuild_one(stub, points, im, w, h, disc,
                                bolts=(bolts or {}).get(hid, []) if bolts is not None else None)
        rec["origin"] = origin_of.get(hid)
        rec["added"] = True
        if rec["status"] != "rebuilt":
            rec["status"] = "failed"
        elif bolts is not None:
            _apply_bolts(hold, bolts.get(hid, []))
            rec["bolts"] = len(hold.get("bolts") or [])
        records.append(rec)
        out_holds.append(hold if rec["status"] == "rebuilt" else stub)

    out_holds.sort(key=lambda h: h["id"])

    data = copy.deepcopy(old_data)
    data["holds"] = out_holds
    return data, records


# ---------------------------------------------------------------- outputs

def hold_group_markup(hold):
    """one <g class="hold"> block, byte-compatible with serve.write_wall_svg"""
    hid = hold["id"]
    fills = [hold["fill"]] + [p["fill"] for p in hold.get("patches", [])]
    out = [f'<g class="hold" data-hold-id="{hid}" data-hex="{hold["fill"]}" '
           f'data-colours="{",".join(dict.fromkeys(fills))}" '
           f'data-shape="{hold.get("shape", "poly")}">']
    out.append(f'<path class="hold-shape" d="{hold["d"]}" fill="{hold["fill"]}" '
               f'stroke="{hold.get("stroke", rc.darken(hold["fill"]))}" '
               f'stroke-width="0.7"/>')
    for patch in hold.get("patches", []):
        out.append(f'<path class="hold-tone" d="{patch["d"]}" fill="{patch["fill"]}"/>')
    for i, bolt in enumerate(hold.get("bolts") or []):
        bx, by, br = bolt[0], bolt[1], bolt[2]
        colour = (hold.get("bolt_colours") or ["#3a3a3a"] * (i + 1))[i] \
            if hold.get("bolt_colours") else "#3a3a3a"
        out.append(f'<circle class="bolt-outer" cx="{bx:.1f}" cy="{by:.1f}" '
                   f'r="{br + 2.4:.2f}" fill="#1d2128"/>')
        out.append(f'<circle class="bolt-silver" cx="{bx:.1f}" cy="{by:.1f}" '
                   f'r="{br + 1.3:.2f}" fill="#c9ccd1"/>')
        out.append(f'<circle class="bolt-core" cx="{bx:.1f}" cy="{by:.1f}" '
                   f'r="{br:.2f}" fill="{colour}"/>')
    out.append("</g>")
    return "\n".join(out)


def write_wall_svg(data, path):
    """the serve.write_wall_svg markup contract, written to `path`"""
    w, h = data["viewBox"][2], data["viewBox"][3]
    wall = data.get("wall", {})
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" '
           f'width="{w}" height="{h}" role="img" aria-label="Spray wall hold map">']
    out.append(f'<rect class="wall" x="0" y="0" width="{w}" height="{h}" fill="#14161c"/>')
    kb = wall.get("kickboard") or {}
    if kb.get("y0") and kb.get("y1"):
        out.append(f'<rect class="kickboard" x="0" y="{kb["y0"]}" '
                   f'width="{w}" height="{kb["y1"] - kb["y0"]}" fill="#8d8577"/>')
    else:
        out.append(f'<rect class="kickboard" x="0" y="{int(h * 0.898)}" width="{w}" '
                   f'height="{h - int(h * 0.898)}" fill="#8d8577"/>')
    for hold in data["holds"]:
        out.append(hold_group_markup(hold))
    out.append("</svg>")
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text("\n".join(out))


def render_png(svg_path, png_path, width=1100):
    try:
        import cairosvg
    except ImportError as exc:
        return False, (f"cairosvg not importable ({exc}); run with "
                       f"PYTHONPATH=/tmp/svgrender")
    Path(png_path).parent.mkdir(parents=True, exist_ok=True)
    cairosvg.svg2png(url=str(svg_path), write_to=str(png_path), output_width=width)
    return True, str(png_path)


def _origin_counts(origins):
    counts = {}
    for value in origins.values():
        counts[value] = counts.get(value, 0) + 1
    return counts


def file_sha256(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


# ---------------------------------------------------------------- cli

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--polys", default=str(DEFAULT_POLYS),
                    help=f"solve output JSON (default: {DEFAULT_POLYS})")
    ap.add_argument("--holds", default=str(HERE / "holds.json"),
                    help="current build to rebuild from (default: holds.json)")
    ap.add_argument("--photo", default=str(DEFAULT_PHOTO),
                    help="colour reference, canonical 1584x2000 (default: "
                         "the clean original photo; rectified.jpg has flat "
                         "cartoon interiors and is only for comparison)")
    ap.add_argument("--out", default=str(HERE / "holds_lasso.json"))
    ap.add_argument("--svg", default=str(HERE / "walls" / "wall_lasso.svg"))
    ap.add_argument("--png", default=str(HERE / "walls" / "wall_lasso.png"))
    ap.add_argument("--locators", default=str(DEFAULT_LOCATORS),
                    help="per-hold locator JSON, used as an independent size "
                         "check for quality flags (default: %(default)s)")
    ap.add_argument("--sat-map", default=None,
                    help="optional saturation histogram map JSON (x: raw, y: target)")
    ap.add_argument("--sat", type=float, default=1.0,
                    help="chroma multiplier for rebuilt hold colours (1.0 = raw photo; "
                         "0.8 = a little less vibrant, shading kept)")
    ap.add_argument("--png-width", type=int, default=1100)
    ap.add_argument("--no-png", action="store_true", help="skip the PNG render")
    ap.add_argument("--bolts", default=None,
                    help="detected bolts JSON (scratch/lasso-v4/bolts/bolts.json); "
                         "when given it replaces the old bolt graphics on every "
                         "rebuilt hold and removes bolts where none were detected")
    ap.add_argument("--stats", default=str(DEFAULT_STATS),
                    help=f"JSON build record (default: {DEFAULT_STATS})")
    args = ap.parse_args(argv)

    global SAT_FACTOR, SAT_MAP
    rc.MIN_PATCH_SHARE = PATCH_MIN_SHARE
    rc.MERGE_DELTA_E = PATCH_MERGE_DE
    SAT_FACTOR = max(0.0, min(1.5, args.sat))
    if args.sat_map:
        raw = json.loads(Path(args.sat_map).read_text())
        SAT_MAP = (raw["x"], raw["y"])
    t0 = time.time()
    polys_path = Path(args.polys)
    if not polys_path.exists():
        print(f"error: no solve output at {polys_path}", file=sys.stderr)
        print("  pass the file with --polys (fixture: /tmp/magnet/lasso_full.json)",
              file=sys.stderr)
        return 2

    old_data = json.loads(Path(args.holds).read_text())
    polygons, poly_info = load_polygons(polys_path)
    space_note = poly_info.get("space")
    w, h = old_data["viewBox"][2], old_data["viewBox"][3]
    photo_path = Path(args.photo)
    if not photo_path.exists():
        print(f"error: colour reference {photo_path} does not exist", file=sys.stderr)
        print("  the clean original is scratch/lasso-v4/out/clean/clean_canon.jpg;"
              " rectified.jpg is the old flat-colour build and must not be used"
              " for colours", file=sys.stderr)
        return 2
    im = load_photo(photo_path)
    if im.size != (w, h):
        print(f"error: {photo_path} is {im.size}, viewBox is {(w, h)}",
              file=sys.stderr)
        return 2

    locator_discs, locators_note = load_locator_discs(args.locators)
    bolts = load_bolts(args.bolts)
    data, records = build(old_data, polygons, im, locator_discs, space_note,
                          poly_info["origins"], bolts=bolts)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(data, separators=(",", ":")))
    write_wall_svg(data, args.svg)
    png_ok, png_note = (False, "disabled") if args.no_png \
        else render_png(args.svg, args.png, args.png_width)

    counts = {"rebuilt": 0, "locked": 0, "kept": 0, "failed": 0, "excluded": 0}
    for rec in records:
        counts[rec["status"]] = counts.get(rec["status"], 0) + 1
    failed = [r for r in records if r["status"] == "failed"]
    rebuilt_recs = [r for r in records if r["status"] == "rebuilt"]
    quality = [r for r in rebuilt_recs if r.get("flags")]
    grown = [r for r in records if r.get("grown_from_sliver")]
    build_ids = {h["id"] for h in data["holds"]}
    absent_polys = sorted(set(polygons) - build_ids)
    absent_locators = sorted(set(locator_discs) - build_ids)
    stats = {
        "hold_count": len(data["holds"]),
        "inputs_sha256": {
            "holds": file_sha256(args.holds),
            "photo": file_sha256(photo_path),
            "polys": file_sha256(polys_path),
            "locators": file_sha256(args.locators),
            "wall_svg": file_sha256(HERE / "wall.svg"),
        },
        "polys": str(polys_path),
        "polys_space": space_note,
        "polys_note": poly_info.get("note"),
        "polys_photo_field": poly_info.get("photo"),
        "poly_record_count": poly_info["record_count"],
        "poly_origin_counts": _origin_counts(poly_info["origins"]),
        "poly_origin": poly_info["origins"],
        "needs_review_ids": poly_info["needs_review"],
        "photo": str(photo_path),
        "counts": counts,
        "failed": [{"id": r["id"], "origin": r.get("origin"),
                    "invalid": bool(r.get("invalid")),
                    "reason": r["reason"]} for r in failed],
        "rebuilt_quality": [
            {"id": r["id"], "origin": r.get("origin"),
             "area_ratio": r["area_ratio"],
             "centre_shift_px": r["centre_shift_px"],
             "flags": r["flags"],
             "old_share_of_locator": r.get("old_share_of_locator"),
             "new_share_of_locator": r.get("new_share_of_locator")}
            for r in quality],
        "grown_from_sliver": [r["id"] for r in grown],
        "locators": locators_note,
        "locator_discs_loaded": len(locator_discs),
        "absent_from_build": {
            "in_solve_output": absent_polys,
            "in_locators": absent_locators,
        },
        "bolts_file": str(args.bolts) if args.bolts else None,
        "bolts_holds": (sum(1 for h in data["holds"] if h.get("bolts")) if bolts is not None else None),
        "bolts_total": (sum(len(h.get("bolts") or []) for h in data["holds"]) if bolts is not None else None),
        "locked_ids": [r["id"] for r in records if r["status"] == "locked"],
        "excluded_ids": sorted(r["id"] for r in records if r["status"] == "excluded"),
        "added_ids": sorted(r["id"] for r in records if r.get("added")),
        "no_polygon_ids": [r["id"] for r in records if r["status"] == "kept"],
        "rebuilt_ids": [r["id"] for r in rebuilt_recs],
        "elapsed_seconds": round(time.time() - t0, 2),
        "outputs": {"json": args.out, "svg": args.svg,
                    "png": args.png if png_ok else None},
        "png": png_ok,
    }
    stats_path = Path(args.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps(stats, indent=1) + "\n")

    print("Lasso v4 wall build")
    print(f"  polygons : {polys_path}"
          + (f"  (space={space_note})" if space_note else ""))
    print(f"  colours  : {photo_path}")
    print(f"  sources  : {stats['poly_origin_counts']}"
          f"  ({stats['poly_record_count']} records in file)")
    if stats["needs_review_ids"]:
        print(f"  needs review: {len(stats['needs_review_ids'])}"
              f" {stats['needs_review_ids']}")
    print(f"  holds    : {len(data['holds'])}")
    print(f"  rebuilt  : {counts['rebuilt']}")
    print(f"  locked   : {counts['locked']}  {stats['locked_ids']}")
    print(f"  kept     : {counts['kept']}  (no polygon: {stats['no_polygon_ids']})")
    print(f"  failed   : {counts['failed']}  (invalid or unrebuildable; hold kept)")
    for rec in failed:
        print(f"    - hold {rec['id']}: {rec['reason']}")
    severe = [r for r in quality if set(r["flags"]) &
              {"collapsed", "overgrown", "centre-moved"}]
    if quality:
        print(f"  quality flags on rebuilt holds: {len(quality)}"
              f" ({len(severe)} severe):")
        for rec in severe or quality:
            print(f"    - hold {rec['id']}: {', '.join(rec['flags'])}"
                  f"  area {rec['area_ratio']:.2f}x current,"
                  f" centre {rec['centre_shift_px']} px")
    if grown:
        print(f"  grew from a sliver: {stats['grown_from_sliver']}")
    if absent_polys or absent_locators:
        print(f"  absent from current build: {sorted(set(absent_polys) | set(absent_locators))}"
              f" (skipped, not invented)")
    print(f"  json     : {args.out}")
    print(f"  svg      : {args.svg}")
    print(f"  png      : {png_note}" if png_ok else f"  png      : skipped - {png_note}")
    print(f"  stats    : {stats_path}")
    print(f"  elapsed  : {stats['elapsed_seconds']}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
