"""Ring-guided magnetic lasso (livewire) outline solver — the v4 detector.

The user's yellow rings are guidance, not truth: they circle the right hold but sit
a little outside it, so treating the ring as the shape makes every hold fat. What
worked for the user in Photopea was a magnetic lasso with a few guidance clicks:
click near the edge, and the tool snaps a shortest path along the strongest edges
between the clicks.

This does exactly that, automatically:
  1. sample ~14 anchor points from the ring;
  2. snap each anchor along the ring normal to the strongest local edge (the "click");
  3. run livewire (Dijkstra over an edge-cost image) between consecutive anchors, so
     the path follows the real plastic/wall boundary and bridges weak evidence;
  4. close the loop, simplify and smooth.

It runs on the CLEAN reference (out/clean/clean_hi.png), never on the colour-passed
image: that image has flat cartoon patches inside every hold, whose edges are fake
and are what pulled the earlier ring-snap onto paint patches.

    PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 magnet.py --all \
        --out ../out/lasso_polygons.json
"""
import argparse
import heapq
import json
import math
import sys
from pathlib import Path

import numpy as np
import cv2

ROOT = Path("/data/home/Homelab")
CLEAN_HI = ROOT / "scratch/lasso-v4/out/clean/clean_hi.png"
GUIDES = ROOT / "scratch/lasso-v4/guides.json"
LOCATORS = ROOT / "scratch/outline-research/locators_all.json"
OUT = ROOT / "scratch/lasso-v4/out"

SCALE = 2                     # HIRES / canonical
N_ANCHORS = 14
SNAP_IN = 0.30                # how far inside the guide an anchor may slide
SNAP_OUT = 0.12               # how far outside
CORRIDOR = 0.55               # livewire corridor half-width, in r
FINISH_EPS = 1.1              # canonical px simplification


class Scene:
    def __init__(self, photo=CLEAN_HI):
        self.path = Path(photo)
        self.bgr = cv2.imread(str(self.path))
        if self.bgr is None:
            raise SystemExit(f"missing {self.path}")
        self.h, self.w = self.bgr.shape[:2]
        self.lab = cv2.cvtColor(self.bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
        self.lab = cv2.bilateralFilter(self.lab, 7, 45, 5)

    def gradient(self, roi):
        g = np.zeros(roi.shape[:2], np.float32)
        lab = cv2.cvtColor(roi, cv2.COLOR_BGR2LAB).astype(np.float32)
        lab = cv2.bilateralFilter(lab, 7, 45, 5)
        for c in range(3):
            gx = cv2.Sobel(lab[:, :, c], cv2.CV_32F, 1, 0, ksize=3)
            gy = cv2.Sobel(lab[:, :, c], cv2.CV_32F, 0, 1, ksize=3)
            g += gx * gx + gy * gy
        g = np.sqrt(g)
        return cv2.GaussianBlur(g, (3, 3), 0)


# ------------------------------------------------------------------ geometry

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


def normals(pts):
    ctr = pts.mean(0)
    a = np.roll(pts, 1, 0)
    b = np.roll(pts, -1, 0)
    tan = b - a
    tan /= np.linalg.norm(tan, axis=1, keepdims=True) + 1e-9
    nrm = np.stack([-tan[:, 1], tan[:, 0]], axis=1)
    s = np.sign(((pts - ctr) * nrm).sum(1))
    s[s == 0] = 1.0
    return nrm * s[:, None]


def polygon_area(p):
    x, y = p[:, 0], p[:, 1]
    return float(0.5 * abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))))


def self_intersects(poly):
    n = len(poly)
    q = np.roll(poly, -1, axis=0)

    def orient(p, qq, r):
        return np.sign((qq[0] - p[0]) * (r[1] - p[1]) - (qq[1] - p[1]) * (r[0] - p[0]))

    for i in range(n):
        for j in range(i + 2, n):
            if (j + 1) % n == i:
                continue
            o1 = orient(poly[i], q[i], poly[j])
            o2 = orient(poly[i], q[i], q[j])
            o3 = orient(poly[j], q[j], poly[i])
            o4 = orient(poly[j], q[j], q[i])
            if o1 * o2 < 0 and o3 * o4 < 0:
                return True
    return False


def simplify(poly, eps):
    out = cv2.approxPolyDP(poly.reshape(-1, 1, 2).astype(np.float32), eps, True).reshape(-1, 2)
    return out if len(out) >= 3 else poly


def smooth_closed(poly, passes=1):
    p = np.asarray(poly, np.float64)
    for _ in range(passes):
        p = 0.25 * np.roll(p, 1, 0) + 0.5 * p + 0.25 * np.roll(p, -1, 0)
    return p


# ------------------------------------------------------------------ livewire

def dijkstra(cost, start, end, allow):
    h, w = cost.shape
    INF = 1e18
    dist = np.full((h, w), INF, np.float64)
    prev = np.full((h, w), -1, np.int32)
    sy, sx = start
    ey, ex = end
    if not (allow[sy, sx] and allow[ey, ex]):
        return None
    dist[sy, sx] = 0.0
    pq = [(0.0, sy * w + sx)]
    dirs = ((-1, 0, 1.0), (1, 0, 1.0), (0, -1, 1.0), (0, 1, 1.0),
            (-1, -1, 1.41421356), (-1, 1, 1.41421356),
            (1, -1, 1.41421356), (1, 1, 1.41421356))
    while pq:
        d, u = heapq.heappop(pq)
        uy, ux = divmod(u, w)
        if d > dist[uy, ux]:
            continue
        if uy == ey and ux == ex:
            break
        cu = cost[uy, ux]
        for dy, dx, ln in dirs:
            vy, vx = uy + dy, ux + dx
            if vy < 0 or vx < 0 or vy >= h or vx >= w or not allow[vy, vx]:
                continue
            nd = d + ln * 0.5 * (cu + cost[vy, vx])
            if nd < dist[vy, vx] - 1e-12:
                dist[vy, vx] = nd
                prev[vy, vx] = u
                heapq.heappush(pq, (nd, vy * w + vx))
    if not np.isfinite(dist[ey, ex]) or dist[ey, ex] >= INF:
        return None
    path = []
    u = ey * w + ex
    while u != -1:
        uy, ux = divmod(u, w)
        path.append((ux, uy))
        u = prev[uy, ux]
    return path[::-1]


def solve(scene, hid, guide, locator, n_anchors=N_ANCHORS, r_override=None):
    x, y, r = [float(v) for v in locator]
    if r_override is not None:
        r = float(r_override)
    guide = np.asarray(guide, np.float64)
    gpts = resample(guide, 192)
    gnrm = normals(gpts)

    pad = int(max(22, r * 0.5))
    x0 = max(0, int(guide[:, 0].min()) - pad)
    y0 = max(0, int(guide[:, 1].min()) - pad)
    x1 = min(scene.w, int(guide[:, 0].max()) + pad)
    y1 = min(scene.h, int(guide[:, 1].max()) + pad)
    roi = scene.bgr[y0:y1, x0:x1]
    g = scene.gradient(roi)
    g99 = float(np.percentile(g, 85)) + 1e-6
    cost = (1.0 / (1.0 + (g / g99) ** 2)).astype(np.float32)

    corr = np.zeros(g.shape, np.uint8)
    cv2.polylines(corr, [np.round(gpts - [x0, y0]).astype(np.int32)], True, 1,
                  max(2, int(r * CORRIDOR)))
    allow = corr > 0

    step = max(1, len(gpts) // n_anchors)
    idx = np.arange(0, len(gpts), step)[:n_anchors]
    anchors = []
    anchor_strength = []
    for i in idx:
        p = gpts[i]
        nrm = gnrm[i]
        best = (-1.0, None)
        for t in np.arange(SNAP_IN * r, -SNAP_OUT * r - 0.5, -1.0):
            q = p + nrm * t
            qx, qy = int(q[0] - x0), int(q[1] - y0)
            if qx < 1 or qy < 1 or qx >= roi.shape[1] - 1 or qy >= roi.shape[0] - 1:
                continue
            if not allow[qy, qx]:
                continue
            v = float(g[qy, qx])
            if v > best[0]:
                best = (v, q.copy())
        anchors.append(best[1] if best[1] is not None else p)
        anchor_strength.append(best[0] / g99 if best[0] > 0 else 0.0)
    anchors = np.array(anchors)

    poly = []
    seg_fail = 0
    roi_h, roi_w = roi.shape[:2]
    for i in range(len(anchors)):
        a = anchors[i]
        b = anchors[(i + 1) % len(anchors)]
        sa = (int(a[1] - y0), int(a[0] - x0))
        sb = (int(b[1] - y0), int(b[0] - x0))
        sa = (min(max(sa[0], 0), roi_h - 1), min(max(sa[1], 0), roi_w - 1))
        sb = (min(max(sb[0], 0), roi_h - 1), min(max(sb[1], 0), roi_w - 1))
        pth = dijkstra(cost, sa, sb, allow)
        if pth is None:
            seg_fail += 1
            poly.extend([a, b])
            continue
        poly.extend([(px + x0, py + y0) for px, py in pth[:-1]])
    poly = np.array(poly, float)

    if self_intersects(poly) or len(poly) < 8 or polygon_area(poly) < 4.0:
        poly = smooth_closed(simplify(guide, FINISH_EPS * SCALE), 1)
    return dict(poly=poly, anchors=anchors, guide=guide,
                roi=(x0, y0, x1, y1), seg_fail=seg_fail,
                anchor_strength=float(np.median(anchor_strength)))


def finish(poly, guide, guide_area):
    """HIRES livewire polygon -> canonical polygon, repaired if it folded.

    The simplification tolerance is scaled to the hold: 1.1 canonical px is right for a
    40 px hold but destroys a 4 px one (approxPolyDP collapses it to a triangle). A fold
    is never a real hold shape, so try a coarser tolerance, then fall back to the user's
    own guide shape.
    """
    area_canon = max(guide_area, 1.0)
    base_eps = min(FINISH_EPS, max(0.30, 0.06 * math.sqrt(area_canon)))
    poly = np.asarray(poly, np.float64)
    for mult in (1.0, 1.6, 2.3):
        cand = smooth_closed(simplify(poly, base_eps * mult * SCALE), 1)
        a = polygon_area(cand) / SCALE ** 2
        if not self_intersects(cand) and 0.30 <= a / area_canon <= 1.35:
            return [[round(float(px) / SCALE, 2), round(float(py) / SCALE, 2)]
                    for px, py in cand]
    cand = smooth_closed(simplify(np.asarray(guide, np.float64),
                                  base_eps * SCALE), 1)
    return [[round(float(px) / SCALE, 2), round(float(py) / SCALE, 2)] for px, py in cand]


# ------------------------------------------------------------------ io

def load_guides(path=GUIDES):
    data = json.loads(Path(path).read_text())
    return {int(h["hold_id"]): h for h in data["holds"]}


def load_locators():
    return {int(h["hold_id"]): h for h in json.loads(LOCATORS.read_text())["holds"]}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--photo", default=str(CLEAN_HI))
    ap.add_argument("--guides", default=str(GUIDES))
    ap.add_argument("--ids", nargs="*", type=int)
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--out", default=str(OUT / "lasso_polygons.json"))
    ap.add_argument("--montage", action="store_true")
    args = ap.parse_args(argv)

    scene = Scene(args.photo)
    guides = load_guides(args.guides)
    locs = load_locators()
    ids = args.ids or (sorted(guides) if args.all else sorted(guides)[:12])

    recs, bad = [], []
    for hid in ids:
        g = guides.get(hid)
        loc = locs.get(hid)
        if not g or not loc:
            bad.append((hid, "no guide/locator"))
            continue
        try:
            res = solve(scene, hid, g["guide"], loc["locator"])
        except Exception as exc:                       # noqa: BLE001
            bad.append((hid, f"{type(exc).__name__}: {exc}"))
            continue
        guide_canon = np.array(g["guide_canon"], float)
        guide_area = polygon_area(guide_canon)
        poly = finish(res["poly"], np.array(g["guide"], float), guide_area)
        area = polygon_area(np.array(poly))
        ratio = area / max(guide_area, 1e-6)
        recs.append(dict(hold_id=hid, polygon=poly,
                         source=g.get("source", "ring"),
                         area_ratio=round(ratio, 4),
                         seg_fail=res["seg_fail"],
                         anchor_strength=round(res["anchor_strength"], 3)))

    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(
        {"space": "canonical 1584x2000",
         "note": "ring-guided livewire on the clean original photo",
         "holds": recs}, indent=1))
    print(f"wrote {len(recs)} -> {args.out}; skipped {len(bad)}")
    for hid, why in bad:
        print("  skip", hid, why)
    if recs:
        ar = np.array([r["area_ratio"] for r in recs])
        sf = np.array([r["seg_fail"] for r in recs])
        print(f"  area/guide p10 {np.percentile(ar,10):.3f} med {np.median(ar):.3f} "
              f"p90 {np.percentile(ar,90):.3f}")
        print(f"  segments failed: total {int(sf.sum())}, holds {int((sf>0).sum())}")
    if args.montage:
        montage(scene, recs, guides, locs, Path(args.out).with_name("lasso_montage.png"))


def montage(scene, recs, guides, locs, path, cols=6, size=250):
    tiles = []
    for rec in recs:
        hid = rec["hold_id"]
        x, y, r = locs[hid]["locator"]
        pad = int(max(22, r * 1.55))
        x0, y0 = max(0, int(x - pad)), max(0, int(y - pad))
        x1, y1 = min(scene.w, int(x + pad)), min(scene.h, int(y + pad))
        roi = scene.bgr[y0:y1, x0:x1].copy()
        sx, sy = size / (x1 - x0), size / (y1 - y0)
        gp = np.array(guides[hid]["guide"])
        cv2.polylines(roi, [np.round(np.stack([(gp[:, 0] - x0) * sx,
                                               (gp[:, 1] - y0) * sy], 1)).astype(np.int32)],
                      True, (0, 0, 255), 1)
        pp = np.array(rec["polygon"]) * SCALE
        cv2.polylines(roi, [np.round(np.stack([(pp[:, 0] - x0) * sx,
                                               (pp[:, 1] - y0) * sy], 1)).astype(np.int32)],
                      True, (255, 0, 0), 1)
        cv2.putText(roi, str(hid), (4, 14), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (0, 255, 255), 1)
        tiles.append(cv2.resize(roi, (size, size), interpolation=cv2.INTER_CUBIC))
    rows = (len(tiles) + cols - 1) // cols
    while len(tiles) < rows * cols:
        tiles.append(np.zeros((size, size, 3), np.uint8))
    cv2.imwrite(str(path), np.vstack([np.hstack(tiles[i * cols:(i + 1) * cols])
                                      for i in range(rows)]))
    print("montage ->", path)


if __name__ == "__main__":
    main()
