"""Shared helpers for yellow ring-guide extraction (lasso v4, task-1).

Coordinate spaces
-----------------
annotated photo : 6048 x 8064 RGBA (projects/spraywall.png)
canonical       : 1584 x 2000
HIRES           : 3168 x 4000 (2x canonical)

Ah (annotated -> HIRES) is built from the verified homography, exactly as in
CONTRACT.md.  Everything in guides.json is in HIRES px (canonical = HIRES/2).

Only this module and the numbered scripts write inside scratch/lasso-v4/guides/.
"""
from __future__ import annotations

import json
import os
import re

import cv2
import numpy as np

ROOT = "/data/home/Homelab"
ANN = os.path.join(ROOT, "projects/spraywall.png")
RECT_HI = os.path.join(ROOT, "scratch/spraywall-v3/rectified_hi.png")
HOMOGRAPHY = os.path.join(ROOT, "scratch/spraywall-v3/homography.json")
LOCATORS = os.path.join(ROOT, "scratch/outline-research/locators_all.json")
HOLDS_JSON = os.path.join(ROOT, "projects/spraywall-dev/holds.json")
GUIDES_DIR = os.path.join(ROOT, "scratch/lasso-v4/guides")
WORK = os.path.join(GUIDES_DIR, "work")
GUIDES_JSON = os.path.join(ROOT, "scratch/lasso-v4/guides.json")

CANON_W, CANON_H = 1584, 2000
HI_W, HI_H = 3168, 4000

# annotated photo target yellow #FFED65 -> BGR
TARGET_BGR = np.array([101, 237, 255], dtype=np.int16)
# closeness = clip(1 - sum|BGR-target| / K, 0, 1).  K=180 puts the 0.5 level at
# sum|dRGB| = 90, i.e. exactly the tolerance of the old masks_raw.npz sanity mask.
K_CLOSE = 180.0

CLOSE_HI_U8 = os.path.join(WORK, "closeness_hi.npy")   # uint8, 255*closeness
ANN_HI = os.path.join(WORK, "annotated_hi.png")        # warped annotated photo


# --------------------------------------------------------------------------- io
def ensure_work():
    os.makedirs(WORK, exist_ok=True)


def load_locators():
    data = json.load(open(LOCATORS))
    holds = data["holds"]
    return holds, {h["hold_id"]: h for h in holds}


def load_holds_json():
    data = json.load(open(HOLDS_JSON))
    return data["holds"], {h["id"]: h for h in data["holds"]}


def build_maps():
    """Return (A, Ah): annotated -> canonical, annotated -> HIRES (3x3)."""
    M = np.array(json.load(open(HOMOGRAPHY))["matrix"], dtype=np.float64)
    s_ann = 6048.0 / 1773.0
    A = M @ np.diag([1.0 / s_ann, 1.0 / s_ann, 1.0])
    Ah = np.diag([2.0, 2.0, 1.0]) @ A
    return A, Ah


def load_closeness():
    return np.load(CLOSE_HI_U8)


def load_annotated_hi():
    return cv2.imread(ANN_HI)


# ------------------------------------------------------------------- geometry
def shoelace(poly):
    p = np.asarray(poly, dtype=np.float64)
    x, y = p[:, 0], p[:, 1]
    return 0.5 * float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))


def polygon_resample(poly, n=192):
    """Resample a closed polygon to n points ordered along the curve."""
    p = np.asarray(poly, dtype=np.float64)
    if not np.allclose(p[0], p[-1]):
        p = np.vstack([p, p[0]])
    seg = np.diff(p, axis=0)
    seglen = np.hypot(seg[:, 0], seg[:, 1])
    total = seglen.sum()
    if total <= 0:
        raise ValueError("degenerate polygon")
    cum = np.concatenate([[0.0], np.cumsum(seglen)])
    targets = np.linspace(0.0, total, n, endpoint=False)
    out = np.empty((n, 2), dtype=np.float64)
    j = 0
    for i, t in enumerate(targets):
        while j < len(seglen) - 1 and cum[j + 1] < t:
            j += 1
        frac = (t - cum[j]) / seglen[j] if seglen[j] > 0 else 0.0
        out[i] = p[j] + frac * seg[j]
    return out


def signed_area(poly):
    return shoelace(poly)


def ensure_positive_area(poly):
    if shoelace(poly) < 0:
        return np.asarray(poly)[::-1].copy()
    return np.asarray(poly, dtype=np.float64)


def polygon_is_simple(poly):
    """True if the closed polygon has no non-adjacent edge intersections."""
    p = np.asarray(poly, dtype=np.float64)
    n = len(p)
    if n < 4:
        return False
    a = p
    b = np.roll(p, -1, axis=0)
    # vectorised segment intersection over all i<j pairs, skipping neighbours
    ok = True
    for i in range(n):
        j = np.arange(i + 2, n)
        if i == 0:
            j = j[j != n - 1]
        if len(j) == 0:
            continue
        # segment i: a[i]->b[i]; segments j
        ax, ay = a[i]
        bx, by = b[i]
        cx, cy = a[j][:, 0], a[j][:, 1]
        dx, dy = b[j][:, 0], b[j][:, 1]
        r = (bx - ax, by - ay)
        s = (dx - cx, dy - cy)
        den = r[0] * s[1] - r[1] * s[0]
        qx, qy = cx - ax, cy - ay
        with np.errstate(divide="ignore", invalid="ignore"):
            t = (qx * s[1] - qy * s[0]) / den
            u = (qx * r[1] - qy * r[0]) / den
        hit = (den != 0) & (t >= 0) & (t <= 1) & (u >= 0) & (u <= 1)
        if np.any(hit):
            ok = False
            break
    return ok


def parse_hold_path(d):
    """Parse holds.json path (M/L/Z only) -> list of Nx2 canonical polygons."""
    toks = re.findall(r"[MLZmlz]|-?\d+\.?\d*(?:e[-+]?\d+)?", d)
    polys, cur = [], []
    i = 0
    while i < len(toks):
        t = toks[i]
        if t in "MLZmlz":
            if t in "Zz":
                if cur:
                    polys.append(np.array(cur, dtype=np.float64))
                    cur = []
            i += 1
            continue
        cur.append((float(toks[i]), float(toks[i + 1])))
        i += 2
    if cur:
        polys.append(np.array(cur, dtype=np.float64))
    return polys  # canonical px


def silhouette_hires(hold_json, scale=2.0):
    """Return (mask, x0, y0, area, centroid) for one hold silhouette at HIRES."""
    polys = [p * scale for p in parse_hold_path(hold_json["d"])]
    allp = np.vstack(polys)
    x0 = int(np.floor(allp[:, 0].min())) - 2
    y0 = int(np.floor(allp[:, 1].min())) - 2
    x1 = int(np.ceil(allp[:, 0].max())) + 2
    y1 = int(np.ceil(allp[:, 1].max())) + 2
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(HI_W, x1), min(HI_H, y1)
    m = np.zeros((y1 - y0, x1 - x0), np.uint8)
    for p in polys:
        q = (p - np.array([x0, y0])).round().astype(np.int32)
        cv2.fillPoly(m, [q], 1)
    area = int(m.sum())
    if area == 0:
        return None
    ys, xs = np.nonzero(m)
    centroid = (float(xs.mean()) + x0, float(ys.mean()) + y0)
    return m, x0, y0, area, centroid


# --------------------------------------------------------------- ring detect
def find_holes(mask, min_area=30):
    """Interior background components of a binary stroke mask."""
    inv = (1 - mask).astype(np.uint8)
    n, lab, st, cent = cv2.connectedComponentsWithStats(inv, connectivity=4)
    border = set(np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]])).tolist())
    holes = [i for i in range(1, n) if i not in border and st[i, cv2.CC_STAT_AREA] >= min_area]
    return lab, st, cent, holes


def pole_of_hole(hole_mask):
    """Most interior point of the hole (max distance-transform)."""
    dt = cv2.distanceTransform(hole_mask.astype(np.uint8), cv2.DIST_L2, 5)
    y, x = np.unravel_index(int(np.argmax(dt)), dt.shape)
    return int(x), int(y), float(dt[y, x])


def ring_from_hole(hole_mask, stroke_mask, nang=360, step=0.6, max_gap=2):
    """Trace the stroke ring around one hole.

    hole_mask, stroke_mask : local uint8 arrays with the same shape, the hole
        fully inside.  Returns dict with pole (local), r_in/r_out/rmid (nang),
    or None if the hole is not surrounded by a usable stroke.
    """
    h, w = hole_mask.shape
    px, py, pr = pole_of_hole(hole_mask)
    if pr <= 0:
        return None
    # patch must contain outer stroke
    ys, xs = np.nonzero(hole_mask)
    rmax_corner = max(
        np.hypot(xs.max() - px, ys.max() - py),
        np.hypot(xs.min() - px, ys.max() - py),
        np.hypot(xs.max() - px, ys.min() - py),
        np.hypot(xs.min() - px, ys.min() - py),
    )
    R = int(np.ceil(rmax_corner)) + 40
    x0, x1 = max(0, px - R), min(w, px + R + 1)
    y0, y1 = max(0, py - R), min(h, py + R + 1)
    Hm = hole_mask[y0:y1, x0:x1]
    Sm = stroke_mask[y0:y1, x0:x1]
    cx, cy = px - x0, py - y0
    rlocmax = int(max(np.hypot(cx, cy), np.hypot(x1 - x0 - cx - 1, y1 - y0 - cy - 1))) + 2
    ts = np.arange(0.0, rlocmax, step)
    ang = np.linspace(0.0, 2.0 * np.pi, nang, endpoint=False)
    ca, sa = np.cos(ang), np.sin(ang)
    PX = np.rint(cx + np.outer(ca, ts)).astype(np.int32)
    PY = np.rint(cy + np.outer(sa, ts)).astype(np.int32)
    np.clip(PX, 0, x1 - x0 - 1, out=PX)
    np.clip(PY, 0, y1 - y0 - 1, out=PY)
    hole_s = Hm[PY, PX] > 0
    stroke_s = Sm[PY, PX] > 0
    nt = len(ts)
    rows = np.arange(nang)
    r_in = np.full(nang, np.nan)
    r_out = np.full(nang, np.nan)

    # first radius where the hole ends (vectorised over angles)
    nonhole = ~hole_s
    has_exit = nonhole.any(axis=1)
    idx = np.argmax(nonhole, axis=1)
    t_in = np.where(has_exit, ts[np.clip(idx - 1, 0, nt - 1)], np.nan)
    # stroke start within max_gap+6 samples outward (vectorised)
    start = np.full(nang, -1, dtype=np.int64)
    for off in range(0, 10):
        j = idx + off
        valid = has_exit & (start < 0) & (j < nt)
        v = np.zeros(nang, dtype=bool)
        v[valid] = stroke_s[rows[valid], j[valid]]
        start[v] = j[v]
    # contiguous stroke run outward, tolerating max_gap missed samples
    last = start.copy()
    gap = np.zeros(nang, dtype=np.int64)
    active = start >= 0
    for off in range(1, 80):
        j = start + off
        valid = active & (j < nt)
        if not valid.any():
            break
        v = np.zeros(nang, dtype=bool)
        v[valid] = stroke_s[rows[valid], j[valid]]
        gap = np.where(active & valid, np.where(v, 0, gap + 1), gap)
        last = np.where(active & valid & v, j, last)
        active = valid & (gap <= max_gap)
    got = start >= 0
    r_in[got] = t_in[got]
    r_out[got] = np.where(last[got] >= 0, ts[np.clip(last[got], 0, nt - 1)], np.nan)
    ok = np.isfinite(r_in) & np.isfinite(r_out) & (r_out > r_in)
    if ok.sum() < 0.6 * nang:
        return None
    widths = (r_out - r_in)[ok]
    wmed = float(np.median(widths))
    if not np.isfinite(wmed) or wmed <= 0:
        return None
    # reject outlier outer edges (touching rings, merged blobs)
    good = ok & ((r_out - r_in) <= max(2.5 * wmed, wmed + 6.0)) & ((r_out - r_in) >= 0.35 * wmed)
    if good.sum() < 0.55 * nang:
        return None
    rmid = np.where(good, 0.5 * (r_in + r_out), np.nan)
    # circular interpolation of rejected/missing angles
    idx = np.arange(nang)
    valid = np.isfinite(rmid)
    if valid.sum() < 0.55 * nang:
        return None
    rmid = np.interp(idx, idx[valid], rmid[valid], period=nang)
    r_in_i = np.interp(idx, idx[np.isfinite(r_in)], r_in[np.isfinite(r_in)], period=nang)
    r_out_i = np.interp(idx, idx[np.isfinite(r_out)], r_out[np.isfinite(r_out)], period=nang)
    # circular smoothed width for reporting
    wavail = np.isfinite(widths)
    return dict(
        pole=(float(px), float(py)),
        r_in=r_in_i,
        r_out=r_out_i,
        rmid=rmid,
        wmed=wmed,
        wmean=float(np.mean(widths)),
        wmin=float(np.percentile(widths, 5)),
        wmax=float(np.percentile(widths, 95)),
        coverage=float(ok.mean()),
        good_coverage=float(good.mean()),
        guide_area=float(np.pi * np.mean(rmid ** 2)),
        center=(float(px), float(py)),  # in the coordinates of the passed-in masks
        patch=(x0, y0),
    )


def ring_curve_global(feat, nang=360):
    """Global HIRES closed curve from ring feature (nang points)."""
    ang = np.linspace(0.0, 2.0 * np.pi, nang, endpoint=False)
    px, py = feat["center"]
    return np.column_stack([px + feat["rmid"] * np.cos(ang), py + feat["rmid"] * np.sin(ang)])


def mask_from_label(lab, label, x0, y0, x1, y1):
    return (lab[y0:y1, x0:x1] == label).astype(np.uint8)
