"""02 - detect closed yellow ring candidates at HIRES.

For every (closeness threshold, morphological closing radius) pair, find enclosed
background regions ("holes") of the yellow stroke mask.  Each hole is the interior
of one drawn ring; the stroke centreline is traced by radial sampling from the
hole's most interior point:

    r_in(theta)  = first radius where the hole ends          (stroke inner edge)
    r_out(theta) = outer end of the contiguous stroke run    (stroke outer edge)
    guide(theta) = (r_in + r_out) / 2* (theta)               (stroke centreline)
    stroke width = median(r_out - r_in)

Cream/tan holds are filled blobs and produce no hole at all; where a bright
yellow hold merges with its own ring, a high closeness threshold (220) separates
the ring core from the hold surface.  Closing repairs fragmented strokes.

Dedupes equivalent holes found at several (t, k) settings, preferring no/small
closing and the threshold that cleaned the stroke.

Outputs under work/:
  ring_candidates.pkl   list of candidate dicts (guide curves etc.)
  ring_candidates.json  summary table
"""
import json
import os
import pickle
import time

import cv2
import numpy as np

import ringlib as R

THRESHOLDS = [128, 160, 220]
CLOSINGS = [0, 2, 4, 6, 8, 10, 14]
MIN_HOLE_AREA = 40
MAX_GUIDE_REQ = 175.0
MIN_GUIDE_REQ = 4.5


def disk(radius):
    if radius <= 0:
        return np.ones((1, 1), np.uint8)
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * radius + 1, 2 * radius + 1))


def candidates_for(cl, thr, k):
    bw = (cl > thr).astype(np.uint8)
    mask = cv2.morphologyEx(bw, cv2.MORPH_CLOSE, disk(k)) if k else bw
    # A 1-px stroke frame around the photo lets rings that are clipped by the
    # image border (only hold 444 here) close against the frame instead of
    # leaking into the wall background.  The frame itself encloses one huge
    # "wall" hole, which is discarded by the size prefilter below.
    PAD = 1
    mask_p = np.pad(mask, PAD, constant_values=1)
    lab_bg, st, cent, holes = R.find_holes(mask_p, min_area=MIN_HOLE_AREA)
    out = []
    for hi in holes:
        x, y, w, h, area = st[hi]
        if np.sqrt(area / np.pi) > MAX_GUIDE_REQ + 40:
            continue  # the wall / frame hole
        # local patch with margin for the stroke
        mar = int(max(24, 0.9 * max(w, h) * 0.5)) + 8
        pl_h, pl_w = mask_p.shape
        x0, x1 = max(0, x - mar), min(pl_w, x + w + mar)
        y0, y1 = max(0, y - mar), min(pl_h, y + h + mar)
        hole_m = (lab_bg[y0:y1, x0:x1] == hi).astype(np.uint8)
        stroke_m = mask_p[y0:y1, x0:x1].copy()
        feat = R.ring_from_hole(hole_m, stroke_m)
        if feat is None:
            continue
        req = float(np.sqrt(feat["guide_area"] / np.pi))
        if not (MIN_GUIDE_REQ <= req <= MAX_GUIDE_REQ):
            continue
        if not (1.2 <= feat["wmed"] <= 24.0):
            continue
        if feat["coverage"] < 0.92 or feat["good_coverage"] < 0.72:
            continue
        if feat["wmed"] / req > 0.34:
            continue
        # shift the pole to global HIRES coordinates (undo frame padding, then patch)
        feat["center"] = (feat["center"][0] + x0 - PAD, feat["center"][1] + y0 - PAD)
        # global curve + area recomputed from the actual polygon
        curve = R.ring_curve_global(feat, nang=360)
        curve = np.vstack([curve, curve[0]])
        area_poly = abs(R.shoelace(curve))
        feat.update(
            thr=thr,
            close_k=k,
            hole_area=int(area),
            hole_label=int(hi),
            req=float(np.sqrt(area_poly / np.pi)),
            bbox=(int(x0) - PAD, int(y0) - PAD, int(x1) - PAD, int(y1) - PAD),
            curve=curve[:-1].astype(np.float32),
        )
        out.append(feat)
    return out


def curve_distance(a, b):
    """Median distance from subsampled curve A to dense curve B."""
    ca = a["curve"][::5]
    cb = b["curve"]
    d = np.hypot(ca[:, None, 0] - cb[None, :, 0], ca[:, None, 1] - cb[None, :, 1])
    return float(np.median(d.min(axis=1)))


def same_ring(a, b):
    d = np.hypot(a["center"][0] - b["center"][0], a["center"][1] - b["center"][1])
    ra, rb = a["req"], b["req"]
    if d > 0.18 * min(ra, rb):
        return False
    ratio = ra / rb
    if not (0.85 <= ratio <= 1.18):
        return False
    return curve_distance(a, b) <= max(2.5, 0.06 * min(ra, rb))


def preference(c):
    """Lower is better: faithful, least repaired detection."""
    return (c["close_k"], abs(c["thr"] - 128))


def dedupe(cands):
    """Greedy strict dedupe (union-find is not used: chaining would merge the wall)."""
    order = sorted(range(len(cands)), key=lambda i: preference(cands[i]))
    reps = []
    for i in order:
        c = cands[i]
        matched = False
        for r in reps:
            if same_ring(c, r):
                r["n_detections"] += 1
                r["all_detections"].append((c["thr"], c["close_k"]))
                matched = True
                break
        if not matched:
            c = dict(c)
            c["n_detections"] = 1
            c["all_detections"] = [(c["thr"], c["close_k"])]
            reps.append(c)
    reps.sort(key=lambda c: (c["center"][1], c["center"][0]))
    return reps


def main():
    t0 = time.time()
    R.ensure_work()
    cl = R.load_closeness()
    all_c = []
    per_set = {}
    for thr in THRESHOLDS:
        for k in CLOSINGS:
            cs = candidates_for(cl, thr, k)
            all_c.extend(cs)
            per_set[f"t{thr}_k{k}"] = len(cs)
            print(f"thr {thr:3d} close {k:2d}: {len(cs):3d} hole candidates")
    reps = dedupe(all_c)
    print(f"raw candidates {len(all_c)} -> unique rings {len(reps)} in {time.time()-t0:.1f}s")
    with open(os.path.join(R.WORK, "ring_candidates.pkl"), "wb") as f:
        pickle.dump(reps, f)
    table = [
        dict(
            i=idx,
            center=[round(c["center"][0], 1), round(c["center"][1], 1)],
            req=round(c["req"], 2),
            wmed=round(c["wmed"], 2),
            coverage=round(c["coverage"], 3),
            thr=c["thr"],
            close_k=c["close_k"],
            n_det=c["n_detections"],
        )
        for idx, c in enumerate(reps)
    ]
    json.dump(
        dict(
            thresholds=THRESHOLDS,
            closings=CLOSINGS,
            per_set=per_set,
            raw_candidates=len(all_c),
            unique_rings=len(reps),
            candidates=table,
        ),
        open(os.path.join(R.WORK, "ring_candidates.json"), "w"),
        indent=1,
    )
    print("saved", len(reps), "candidates")


if __name__ == "__main__":
    main()
