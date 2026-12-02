"""Lasso v4 — ring-guided magnetic-lasso outline solver.

The user's yellow rings are rough guidance, not truth: they circle the hold to within a
few pixels but wobble and sit a little outside or inside the real edge. The solve is a
magnetic-lasso snap: each ring sample is allowed to slide along its normal to the edge,
with a smoothness/rubber-band cost along the closed loop so a single noisy point cannot
jump onto an interior paint patch.

Everything is HIRES px internally (3168x4000, 2x canonical) and canonical on output.

    PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 lasso.py --all
    PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 lasso.py --ids 26 58 129 --montage
"""
import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
import cv2

ROOT = Path("/data/home/Homelab")
HIRES = ROOT / "scratch/spraywall-v3/rectified_hi.png"
GUIDES = ROOT / "scratch/lasso-v4/guides.json"
LOCATORS = ROOT / "scratch/outline-research/locators_all.json"
HOLDS = ROOT / "projects/spraywall-dev/holds.json"
OUT = ROOT / "scratch/lasso-v4/out"

SCALE = 2                      # HIRES / canonical
W_MAX_HIRES = 12.0             # never slide more than 6 canonical px
W_FRAC = 0.18                  # ... or 0.18 r, whichever is smaller
N_SAMPLES = 256
LAM = 1.6                      # transition weight, (HIRES px)^-2
W_EDGE = 1.0
W_PRIOR = 0.7
EDGE_BASES = (1.5, 3.0, 5.0)   # HIRES px baselines for the normal step


# ---------------------------------------------------------------- image prep

class Scene:
    def __init__(self, photo=HIRES):
        self.path = Path(photo)
        self.hi = cv2.imread(str(self.path))
        if self.hi is None:
            raise SystemExit(f"missing {self.path}")
        self.lab = cv2.cvtColor(self.hi, cv2.COLOR_BGR2LAB).astype(np.float32)
        self.h, self.w = self.lab.shape[:2]

    def bilinear(self, x, y):
        x = np.clip(x, 1, self.w - 2)
        y = np.clip(y, 1, self.h - 2)
        x0 = x.astype(np.int32)
        y0 = y.astype(np.int32)
        fx = (x - x0)[..., None]
        fy = (y - y0)[..., None]
        out = (self.lab[y0, x0] * (1 - fx) * (1 - fy)
               + self.lab[y0, x0 + 1] * fx * (1 - fy)
               + self.lab[y0 + 1, x0] * (1 - fx) * fy
               + self.lab[y0 + 1, x0 + 1] * fx * fy)
        return out

    def edge_profile(self, pts, nrm, ds):
        """n x M normal-step response, averaged over baselines"""
        P = pts[:, None, :] + nrm[:, None, :] * ds[None, :, None]
        e = 0.0
        for base in EDGE_BASES:
            ap = self.bilinear(P[:, :, 0] + nrm[:, None, 0] * base,
                               P[:, :, 1] + nrm[:, None, 1] * base)
            am = self.bilinear(P[:, :, 0] - nrm[:, None, 0] * base,
                               P[:, :, 1] - nrm[:, None, 1] * base)
            e = e + np.sqrt(((ap - am) ** 2).sum(-1))
        return e / len(EDGE_BASES)


# ---------------------------------------------------------------- geometry

def resample(poly, n):
    p = np.vstack([poly, poly[:1]])
    seg = np.hypot(*(np.diff(p, axis=0).T))
    t = np.concatenate([[0.0], np.cumsum(seg)])
    if t[-1] <= 1e-6:
        raise ValueError("degenerate guide")
    qs = np.linspace(0, t[-1], n, endpoint=False)
    out = np.empty((n, 2))
    j = 0
    for k, q in enumerate(qs):
        while j + 1 < len(t) - 1 and t[j + 1] < q:
            j += 1
        f = (q - t[j]) / max(t[j + 1] - t[j], 1e-12)
        out[k] = p[j] + f * (p[j + 1] - p[j])
    return out


def normals(pts, centre=None):
    c = pts.mean(0) if centre is None else centre
    a = np.roll(pts, 1, axis=0)
    b = np.roll(pts, -1, axis=0)
    tan = b - a
    tan /= np.linalg.norm(tan, axis=1, keepdims=True) + 1e-9
    nrm = np.stack([-tan[:, 1], tan[:, 0]], axis=1)
    sign = np.sign(((pts - c) * nrm).sum(1))
    sign[sign == 0] = 1.0
    return nrm * sign[:, None]


def polygon_area(poly):
    x, y = poly[:, 0], poly[:, 1]
    return float(0.5 * abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))))


def centroid(poly):
    x, y = poly[:, 0], poly[:, 1]
    cr = x * np.roll(y, -1) - np.roll(x, -1) * y
    a = cr.sum() / 2.0
    if abs(a) < 1e-9:
        return poly.mean(0)
    return np.array([((x + np.roll(x, -1)) * cr).sum() / (6 * a),
                     ((y + np.roll(y, -1)) * cr).sum() / (6 * a)])


def self_intersects(poly):
    n = len(poly)
    if n < 4:
        return False
    p = poly
    q = np.roll(poly, -1, axis=0)
    for i in range(0, n, 2):          # sample, not all pairs, keeps it cheap
        for j in range(i + 2, min(n, i + 60)):
            if (j + 1) % n == i:
                continue
            if _seg_cross(p[i], q[i], p[j], q[j]):
                return True
    return False


def _seg_cross(a, b, c, d):
    def orient(p, q, r):
        return np.sign((q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0]))
    o1, o2 = orient(a, b, c), orient(a, b, d)
    o3, o4 = orient(c, d, a), orient(c, d, b)
    return o1 * o2 < 0 and o3 * o4 < 0


def simplify(poly, eps):
    pts = poly.reshape(-1, 1, 2).astype(np.float32)
    out = cv2.approxPolyDP(pts, eps, True)
    out = out.reshape(-1, 2)
    return out if len(out) >= 3 else poly


def smooth_closed(poly, passes=1):
    p = np.asarray(poly, np.float64)
    for _ in range(passes):
        p = 0.25 * np.roll(p, 1, 0) + 0.5 * p + 0.25 * np.roll(p, -1, 0)
    return p


def median_filter(d, k=5):
    half = k // 2
    out = np.empty_like(d)
    n = len(d)
    for i in range(n):
        idx = [(i + j) % n for j in range(-half, half + 1)]
        out[i] = np.median(d[idx])
    return out


# ---------------------------------------------------------------- solve

def solve(scene, guide, locator, params=None):
    """guide: guide polygon HIRES. locator: (x,y,r) HIRES. Returns dict."""
    p = dict(W_MAX_HIRES=W_MAX_HIRES, W_FRAC=W_FRAC, LAM=LAM,
             W_EDGE=W_EDGE, W_PRIOR=W_PRIOR, N=N_SAMPLES)
    if params:
        p.update(params)
    guide = np.asarray(guide, np.float64)
    if len(guide) < 8:
        raise ValueError("guide too short")

    x, y, r = locator
    W = max(3.0, min(p["W_MAX_HIRES"], p["W_FRAC"] * float(r)))
    step = 1.0
    M = int(2 * W / step) + 1
    ds = np.linspace(-W, W, M)

    pts = resample(guide, p["N"])
    nrm = normals(pts)
    e = scene.edge_profile(pts, nrm, ds)

    # per-hold normalisation: p90 of the response in the band
    s90 = float(np.percentile(e, 90)) + 1e-6
    edn = np.clip(e / s90, 0.0, 2.0) / 2.0
    prior = (ds[None, :] / W) ** 2
    cost = (p["W_EDGE"] * (1.0 - edn) + p["W_PRIOR"] * prior).astype(np.float32)

    trans = ((ds[:, None] - ds[None, :]) ** 2 * p["LAM"]).astype(np.float32)

    def run(cost_, init):
        n = len(cost_)
        acc = cost_[0] + init
        back = np.zeros((n, M), np.int32)
        for i in range(1, n):
            tot = acc[None, :] + trans
            bj = tot.argmin(1)
            acc = cost_[i] + tot[np.arange(M), bj]
            back[i] = bj
        j = int(np.argmin(acc))
        path = [j]
        for i in range(n - 1, 0, -1):
            j = int(back[i, j])
            path.append(j)
        return np.array(path[::-1])

    path = run(cost, np.zeros(M, np.float32))
    for _ in range(6):
        path = run(cost, trans[:, path[-1]])
    d = ds[path].copy()
    d = median_filter(d, 5)
    d = median_filter(d, 5)

    # apply progressively weaker displacement until the closed loop is simple;
    # a fold is always a solver artefact, never a real hold shape
    snapped = None
    for scale in (1.0, 0.6, 0.35, 0.15, 0.0):
        cand = pts + nrm * (d * scale)[:, None]
        cand = smooth_closed(cand, 1)
        if not self_intersects(cand):
            snapped = cand
            break
    if snapped is None:
        snapped = smooth_closed(pts, 1)
    d_used = (snapped - pts)
    d = (d_used * nrm).sum(1)

    # diagnostics
    e_at = scene.edge_profile(snapped, nrm, np.array([0.0]))[:, 0]
    conf_edge = float(np.median(e_at) / s90)
    area = polygon_area(snapped)
    guide_area = polygon_area(pts)
    c_s, c_g = centroid(snapped), centroid(pts)
    shift = float(np.hypot(*(c_s - c_g)) / max(r, 1e-6))
    out = dict(
        snapped=snapped,
        d=d,
        W=W,
        conf_edge=conf_edge,
        area_ratio=float(area / max(guide_area, 1e-6)),
        centroid_shift=shift,
        self_intersects=self_intersects(snapped),
    )
    return out


def _mask_iou(a, b):
    """IoU of two HIRES polygons in their common local frame"""
    pts = np.vstack([a, b])
    x0, y0 = np.floor(pts.min(0)) - 2
    w = int(np.ceil(pts[:, 0].max() - x0)) + 3
    h = int(np.ceil(pts[:, 1].max() - y0)) + 3
    ma = np.zeros((h, w), np.uint8)
    mb = np.zeros((h, w), np.uint8)
    cv2.fillPoly(ma, [np.round(a - [x0, y0]).astype(np.int32)], 1)
    cv2.fillPoly(mb, [np.round(b - [x0, y0]).astype(np.int32)], 1)
    inter = int(np.count_nonzero(ma & mb))
    union = int(np.count_nonzero(ma | mb))
    return inter / union if union else 0.0


def _rounded_rect(corners, radius, per_corner=5):
    """4 corners (any consistent order) -> polygon with rounded corners"""
    out = []
    n = len(corners)
    for i in range(n):
        p_prev = corners[(i - 1) % n]
        p = corners[i]
        p_next = corners[(i + 1) % n]
        v1 = p_prev - p
        v2 = p_next - p
        l1 = np.linalg.norm(v1)
        l2 = np.linalg.norm(v2)
        if l1 < 1e-6 or l2 < 1e-6:
            out.append(p)
            continue
        rr = min(radius, 0.45 * l1, 0.45 * l2)
        c = p + (v1 / l1) * rr
        d = p + (v2 / l2) * rr
        for t in np.linspace(0, 1, per_corner + 2)[1:-1]:
            # quadratic bezier p -> corner -> corner
            q = (1 - t) ** 2 * c + 2 * (1 - t) * t * p + t ** 2 * d
            out.append(q)
        out.append(d)
    return np.array(out)


def _ellipse_poly(fit, n=96):
    (cx, cy), (MA, ma), ang = fit
    t = np.linspace(0, 2 * np.pi, n, endpoint=False)
    ca, sa = np.cos(np.deg2rad(ang)), np.sin(np.deg2rad(ang))
    x = cx + (MA / 2) * np.cos(t) * ca - (ma / 2) * np.sin(t) * sa
    y = cy + (MA / 2) * np.cos(t) * sa + (ma / 2) * np.sin(t) * ca
    return np.stack([x, y], 1)


def finish(poly, scale=SCALE, eps_canon=0.8):
    """HIRES lasso polygon -> canonical polygon, lightly smoothed.

    The lasso already follows the real edge; a small Douglas-Peucker tolerance plus one
    Chaikin pass removes the pixel staircase and the last of the hand wobble without
    turning a gribble into an ellipse or shaving a corner.
    """
    poly = simplify(np.asarray(poly, np.float64), eps_canon * scale)
    poly = smooth_closed(poly, 1)
    return [[round(float(px) / scale, 2), round(float(py) / scale, 2)] for px, py in poly]


def load_guides(path=None):
    data = json.loads(Path(path or GUIDES).read_text())
    return {int(h["hold_id"]): h for h in data["holds"]}


def load_locators():
    data = json.loads(LOCATORS.read_text())
    return {int(h["hold_id"]): h for h in data["holds"]}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--guides", default=str(GUIDES))
    ap.add_argument("--photo", default=str(HIRES))
    ap.add_argument("--ids", nargs="*", type=int)
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--montage", action="store_true")
    ap.add_argument("--out", default=str(OUT / "lasso_polygons.json"))
    args = ap.parse_args(argv)

    scene = Scene(args.photo)
    guides = load_guides(args.guides)
    locs = load_locators()
    ids = args.ids or (sorted(guides) if args.all else sorted(guides)[:12])

    records = []
    bad = []
    for hid in ids:
        g = guides.get(hid)
        if not g:
            bad.append((hid, "no guide"))
            continue
        loc = (locs[hid]["locator"] if hid in locs else guide_locator(g))
        try:
            res = solve(scene, np.array(g["guide"], np.float64), loc)
        except Exception as exc:                      # noqa: BLE001
            bad.append((hid, f"{type(exc).__name__}: {exc}"))
            continue
        poly = finish(res["snapped"])
        rec = dict(hold_id=hid, polygon=poly, source=g.get("source", "ring"),
                   conf_edge=round(res["conf_edge"], 4),
                   area_ratio=round(res["area_ratio"], 4),
                   centroid_shift=round(res["centroid_shift"], 4),
                   self_intersects=res["self_intersects"],
                   offset_median=round(float(np.median(res["d"])), 2),
                   offset_max=round(float(np.max(np.abs(res["d"]))), 2))
        records.append(rec)

    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps({"space": "canonical 1584x2000",
                                          "holds": records}, indent=1))
    print(f"wrote {len(records)} polygons -> {args.out}; {len(bad)} skipped")
    for hid, why in bad:
        print("  skip", hid, why)
    if records:
        for key in ("conf_edge", "area_ratio", "centroid_shift", "offset_max"):
            vals = np.array([r[key] for r in records], float)
            print(f"  {key:14s} p10 {np.percentile(vals,10):6.3f} "
                  f"med {np.median(vals):6.3f} p90 {np.percentile(vals,90):6.3f}")
        print("  self-intersect:", sum(r["self_intersects"] for r in records))

    if args.montage:
        montage(scene, records, guides, locs, OUT / "lasso_montage.png")


def guide_locator(g):
    arr = np.array(g["guide_canon"], float)
    c = centroid(arr)
    r = math.sqrt(polygon_area(arr) / math.pi)
    return (c[0] * SCALE, c[1] * SCALE, r * SCALE)


def montage(scene, records, guides, locs, path, cols=6, size=260):
    tiles = []
    for rec in records:
        hid = rec["hold_id"]
        x, y, r = locs[hid]["locator"]
        pad = int(max(18, r * 1.8))
        x0, y0 = max(0, int(x - pad)), max(0, int(y - pad))
        x1, y1 = min(scene.w, int(x + pad)), min(scene.h, int(y + pad))
        roi = scene.hi[y0:y1, x0:x1].copy()
        sx, sy = size / (x1 - x0), size / (y1 - y0)
        if hid in guides:
            gp = np.array(guides[hid]["guide"], float)
            cv2.polylines(roi, [np.round(np.stack([(gp[:, 0] - x0) * sx,
                                                   (gp[:, 1] - y0) * sy], 1)).astype(np.int32)],
                          True, (0, 0, 255), 1)
        pp = np.array(rec["polygon"], float) * SCALE
        cv2.polylines(roi, [np.round(np.stack([(pp[:, 0] - x0) * sx,
                                               (pp[:, 1] - y0) * sy], 1)).astype(np.int32)],
                      True, (255, 0, 0), 1)
        cv2.putText(roi, str(hid), (4, 14), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (0, 255, 255), 1)
        tile = cv2.resize(roi, (size, size), interpolation=cv2.INTER_CUBIC)
        tiles.append(tile)
    rows = (len(tiles) + cols - 1) // cols
    while len(tiles) < rows * cols:
        tiles.append(np.zeros((size, size, 3), np.uint8))
    grid = np.vstack([np.hstack(tiles[i * cols:(i + 1) * cols]) for i in range(rows)])
    cv2.imwrite(str(path), grid)
    print("montage ->", path)


if __name__ == "__main__":
    main()
