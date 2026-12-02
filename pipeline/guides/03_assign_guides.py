"""03 - assign one extracted ring candidate to each hold and write guides.json.

Identity scoring
----------------
Each hold has up to two anchors:
  * silhouette anchor - the current build's hold silhouette (holds.json, ids 1..444),
    which is more reliable than the stored locator for a few holds whose locator
    came from a failed ring match (e.g. 98).  Used only to decide *which drawn
    ring belongs to which hold*; the guide geometry itself comes from the ring.
  * locator anchor - locator (x, y) + 2*radius (all 447 holds, including 445-447
    which the current holds.json no longer contains).
The pair score rewards a ring whose size matches the hold's expected ring size,
whose interior contains the hold, and whose centre is close to the hold centre.

Passes
  1. one ring per hold, best score first;
  2. unmatched holds: fragments whose build silhouette is smaller than the ring
     drawn around their physical hold (ratio up to 4.5), unused candidates;
  3. unmatched holds: ring that the locator sits on/near (clipped/offset guides).

Anything still unmatched gets a locator-radius circle, source="circle", flagged.

guide  : HIRES (3168x4000) closed polygon, 192 equidistant points,
         positive shoelace area (consistent orientation), simple.
guide_canon = guide / 2 (HIRES is exactly 2x canonical).
"""
import json
import math
import os
import pickle

import cv2
import numpy as np

import ringlib as R

RES = 192
SCORE_PASS1 = 1.75
SCORE_PASS2 = 2.25
RATIO_MAX_PASS2 = 4.5
SCORE_PASS3 = 1.9


def log(*a):
    print(*a, flush=True)


def inside_curve(curve, pts):
    """Even-odd point-in-polygon for an (N,2) point array."""
    x = pts[:, 0]
    y = pts[:, 1]
    inside = np.zeros(len(pts), bool)
    n = len(curve)
    for i in range(n):
        xi, yi = curve[i]
        xj, yj = curve[(i + 1) % n]
        cond = ((yi > y) != (yj > y)) & (x < (xj - xi) * (y - yi) / (yj - yi + 1e-12) + xi)
        inside ^= cond
    return inside


def poly_centroid(poly):
    p = np.asarray(poly, np.float64)
    x, y = p[:, 0], p[:, 1]
    xr = np.roll(x, -1)
    yr = np.roll(y, -1)
    cross = x * yr - xr * y
    a = cross.sum() / 2.0
    if abs(a) < 1e-9:
        return p.mean(axis=0)
    cx = ((x + xr) * cross).sum() / (6.0 * a)
    cy = ((y + yr) * cross).sum() / (6.0 * a)
    return np.array([cx, cy])


def circle_poly(cx, cy, r, n=128):
    a = np.linspace(0.0, 2.0 * np.pi, n, endpoint=False)
    return np.column_stack([cx + r * np.cos(a), cy + r * np.sin(a)])


def silhouette_anchor(hold_json):
    polys = [p * 2.0 for p in R.parse_hold_path(hold_json["d"])]
    area = sum(abs(R.shoelace(p)) for p in polys)
    pts = []
    for p in polys:
        if len(p) > 120:
            p = p[np.linspace(0, len(p) - 1, 120).astype(int)]
        pts.append(p)
    pts = np.vstack(pts)
    cen = np.array([hold_json["cx"] * 2.0, hold_json["cy"] * 2.0])
    return dict(req=float(np.sqrt(area / np.pi)), pts=pts, centre=cen, source="silhouette")


def main():
    R.ensure_work()
    cands = pickle.load(open(os.path.join(R.WORK, "ring_candidates.pkl"), "rb"))
    holds, _ = R.load_locators()
    # Per-candidate fidelity to the actual yellow stroke, measured *along the
    # polygon*, not just at its vertices (360-degree polar curves connect sparse
    # directions with long chords).  5x5 dilation tolerates ~2 px jitter.
    cl = R.load_closeness()
    stroke = (cl > 128).astype(np.uint8)
    stroke_tol = cv2.dilate(stroke, np.ones((5, 5), np.uint8))

    def dense_fit(poly, n=720):
        p = R.polygon_resample(poly, n)
        x = np.clip(np.rint(p[:, 0]).astype(int), 0, R.HI_W - 1)
        y = np.clip(np.rint(p[:, 1]).astype(int), 0, R.HI_H - 1)
        return float(stroke_tol[y, x].mean())

    for c in cands:
        c["fit"] = dense_fit(c["curve"])
        rm = np.asarray(c["rmid"], np.float64)
        c["jag"] = float(np.abs(np.diff(np.r_[rm, rm[0]])).max() / max(c["req"], 1.0))
    jholds, jby = R.load_holds_json()
    log(f"{len(cands)} ring candidates, {len(holds)} holds")

    # ---------------------------------------------------------------- anchors
    anchors = {}   # hold_id -> list of anchor dicts
    for h in holds:
        hid = h["hold_id"]
        x, y, lr = h["locator"]
        a = [dict(req=2.0 * h["radius"], pts=None, centre=np.array([x, y]), source="locator")]
        if hid in jby:
            a.insert(0, silhouette_anchor(jby[hid]))
        anchors[hid] = a
    loc_xy = np.array([[h["locator"][0], h["locator"][1]] for h in holds])
    loc_r = np.array([h["locator"][2] for h in holds])
    hold_ids = [h["hold_id"] for h in holds]
    hid2idx = {hid: i for i, hid in enumerate(hold_ids)}

    # ---------------------------------------------------- candidate/hold scores
    # restrict candidate list per hold with cheap geometric gates
    pairs = {}  # (hold_idx, cand_idx) -> dict
    for hi, h in enumerate(holds):
        hid = h["hold_id"]
        for ci, c in enumerate(cands):
            curve = c["curve"]
            bx0, by0 = curve.min(axis=0)
            bx1, by1 = curve.max(axis=0)
            best = None
            for a in anchors[hid]:
                ac = a["centre"]
                d = float(np.hypot(c["center"][0] - ac[0], c["center"][1] - ac[1]))
                ratio = c["req"] / a["req"]
                if d > 2.0 * c["req"] + 20 or not (0.5 <= ratio <= 6.6):
                    continue
                if a["pts"] is not None:
                    # silhouette boundary containment
                    vs = a["pts"]
                    sel = (vs[:, 0] >= bx0) & (vs[:, 0] <= bx1) & (vs[:, 1] >= by0) & (vs[:, 1] <= by1)
                    frac = float(inside_curve(curve, vs).mean())
                else:
                    frac = 1.0 if inside_curve(curve, ac[None, :])[0] else 0.0
                loc_in = bool(inside_curve(curve, loc_xy[hi][None, :])[0])
                offset = d / max(c["req"], 1.0)
                score = (
                    1.5 * abs(math.log(ratio / 1.03))
                    + 0.9 * (1.0 - frac)
                    + 0.55 * min(offset, 3.0)
                    + (0.0 if loc_in else 0.25)
                    + 1.3 * (1.0 - c["fit"])
                    + 0.7 * min(c["jag"], 1.5)
                )
                rec = dict(
                    score=score, ratio=ratio, dist=d, frac=frac, loc_in=loc_in,
                    anchor=a["source"], anchor_req=a["req"], anchor_centre=ac,
                )
                if best is None or rec["score"] < best["score"]:
                    best = rec
            if best is not None and best["score"] <= 3.6:
                pairs[(hi, ci)] = best
    log(f"{len(pairs)} candidate/hold pairs scored")

    assigned = {}        # hold_idx -> dict(ci, pass, pair)
    used = {}            # cand_idx -> hold_idx
    # ------------------------------------------------------------- pass 1
    order = sorted(pairs.items(), key=lambda kv: kv[1]["score"])
    for (hi, ci), p in order:
        if p["score"] > SCORE_PASS1:
            break
        if hi in assigned or ci in used:
            continue
        assigned[hi] = dict(ci=ci, pass_no=1, pair=p)
        used[ci] = hi
    log(f"pass1 (one ring per hold): {len(assigned)}")

    # ------------------------------------------------------------- pass 2
    # fragments: build silhouette much smaller than the drawn ring.  Require the
    # silhouette anchor (or a contained locator for 445-447) so bolts sitting in
    # someone else's ring are not given that ring.
    for (hi, ci), p in order:
        if hi in assigned:
            continue
        if p["score"] > SCORE_PASS2:
            continue
        if p["ratio"] > RATIO_MAX_PASS2:
            continue
        if p["anchor"] == "silhouette" and p["frac"] < 0.85:
            continue
        if p["anchor"] == "locator" and not p["loc_in"]:
            continue
        if ci in used:
            continue
        assigned[hi] = dict(ci=ci, pass_no=2, pair=p)
        used[ci] = hi
    log(f"after pass2: {len(assigned)}")

    # ------------------------------------------------------------ pass 2b
    # nearby-ring search for unmatched centroid holds (requested by the task):
    # the build silhouette is a small fragment/bolt inside the ring drawn around
    # its physical hold.  Only unused candidates whose interior contains the
    # locator and whose centreline follows the yellow stroke are eligible.
    for (hi, ci), p in order:
        if hi in assigned or ci in used:
            continue
        if p["score"] > 3.0 or p["ratio"] > 6.5:
            continue
        if not p["loc_in"]:
            continue
        c = cands[ci]
        if c["fit"] < 0.78 or c["jag"] > 0.9:
            continue
        if p["anchor"] == "silhouette" and p["frac"] < 0.6:
            continue
        assigned[hi] = dict(ci=ci, pass_no=4, pair=p)
        used[ci] = hi
    log(f"after pass2b (nearby ring for fragment holds): {len(assigned)}")

    # ------------------------------------------------------------- pass 3
    # ring the locator sits on (locator offset onto the ring stroke / just outside)
    for hi, h in enumerate(holds):
        if hi in assigned:
            continue
        best = None
        for ci, c in enumerate(cands):
            if ci in used:
                continue
            d = float(np.hypot(c["center"][0] - loc_xy[hi][0], c["center"][1] - loc_xy[hi][1]))
            ratio = c["req"] / (2.0 * h["radius"])
            if not (0.6 <= ratio <= 2.4):
                continue
            if abs(d - c["req"]) > 0.55 * c["req"]:
                continue
            score = 1.5 * abs(math.log(ratio / 1.03)) + 0.9 * min(abs(d - c["req"]) / c["req"], 3.0) + 0.4
            if best is None or score < best[0]:
                best = (score, ci, ratio, d)
        if best is not None and best[0] <= SCORE_PASS3:
            score, ci, ratio, d = best
            assigned[hi] = dict(ci=ci, pass_no=3, pair=dict(
                score=score, ratio=ratio, dist=d, frac=0.0,
                loc_in=bool(inside_curve(cands[ci]["curve"], loc_xy[hi][None, :])[0]),
                anchor="locator", anchor_req=2.0 * h["radius"], anchor_centre=loc_xy[hi],
            ))
            used[ci] = hi
    log(f"after pass3: {len(assigned)}")

    # ------------------------------------------------------------ build JSON
    out_holds = []
    for hi, h in enumerate(holds):
        hid = h["hold_id"]
        x, y, lr = h["locator"]
        flags = []
        if hi in assigned:
            a = assigned[hi]
            ci = a["ci"]
            c = cands[ci]
            p = a["pair"]
            guide = R.polygon_resample(c["curve"], RES)
            guide = R.ensure_positive_area(guide)
            # clamp to image bounds (only the border-clipped ring 444 comes close)
            clipped = np.clip(guide, 0.0, [R.HI_W - 1.0, R.HI_H - 1.0])
            if not np.allclose(clipped, guide):
                guide = clipped
                flags.append("clipped_to_image_border")
            stroke = float(c["wmed"])
            quality = dict(
                method="ring_polar_midline",
                score=round(float(p["score"]), 3),
                pass_no=a["pass_no"],
                thr=int(c["thr"]),
                close_k=int(c["close_k"]),
                n_detections=int(c["n_detections"]),
                stroke_px=round(stroke, 2),
                stroke_px_p5=round(float(c["wmin"]), 2),
                stroke_px_p95=round(float(c["wmax"]), 2),
                angular_coverage=round(float(c["coverage"]), 3),
                stroke_fit=round(float(c["fit"]), 3),
                jaggedness=round(float(c["jag"]), 3),
                expected_radius_px=round(float(p["anchor_req"]), 1),
                expected_from=p["anchor"],
                size_ratio=round(float(p["ratio"]), 3),
                locator_inside=bool(p["loc_in"]),
                silhouette_inside_frac=round(float(p["frac"]), 3) if p["anchor"] == "silhouette" else None,
                centre_offset_px=round(float(np.hypot(*(poly_centroid(guide) - np.array([x, y])))), 1),
                flags=flags,
            )
            if p["ratio"] > 1.5:
                flags.append("fragment_scale_ring")
            if p["ratio"] < 0.7:
                flags.append("oversized_expected_radius")
            if not p["loc_in"]:
                flags.append("locator_outside_ring")
            if int(c["close_k"]) > 0:
                flags.append(f"gap_repaired_{int(c['close_k'])}px")
            if int(c["thr"]) > 128:
                flags.append("bright_yellow_hold_separation")
            if float(p["frac"]) < 0.9 and p["anchor"] == "silhouette":
                flags.append("silhouette_crosses_ring")
            if float(c["fit"]) < 0.85:
                flags.append("guide_off_stroke")
            if float(c["jag"]) > 0.6:
                flags.append("jagged_centreline")
            if float(c["fit"]) < 0.75 or float(c["jag"]) > 1.2:
                quality["low_quality"] = True
            src = "ring"
        else:
            guide = circle_poly(float(x), float(y), float(lr), n=128)
            guide = R.ensure_positive_area(guide)
            flags = ["no_ring_found", "locator_radius_circle"]
            stroke = 0.0
            quality = dict(
                method="circle_fallback",
                score=None,
                pass_no=None,
                expected_radius_px=round(2.0 * h["radius"], 1),
                expected_from="locator",
                size_ratio=None,
                locator_inside=True,
                silhouette_inside_frac=None,
                centre_offset_px=0.0,
                flags=flags,
                reason="no drawn ring detected for this hold (see REPORT.md)",
            )
            src = "circle"
        guide = np.asarray(guide, np.float64)
        guide_canon = guide / 2.0
        out_holds.append(dict(
            hold_id=int(hid),
            guide=[[round(float(v), 2) for v in pt] for pt in guide],
            guide_canon=[[round(float(v), 2) for v in pt] for pt in guide_canon],
            source=src,
            stroke_px=round(stroke, 2),
            locator_source=h["locator_source"],
            quality=quality,
            n=int(len(guide)),
        ))

    # ------------------------------------------------------------- validate
    problems = []
    for h in out_holds:
        g = np.array(h["guide"], np.float64)
        if len(g) != h["n"] or h["n"] < 128:
            problems.append((h["hold_id"], "bad point count"))
        if abs(R.shoelace(g)) < 25.0:
            problems.append((h["hold_id"], "degenerate area"))
        if R.shoelace(g) <= 0:
            problems.append((h["hold_id"], "negative orientation"))
        if not R.polygon_is_simple(g):
            problems.append((h["hold_id"], "self-intersecting"))
        if not np.all(np.isfinite(g)):
            problems.append((h["hold_id"], "non-finite"))
    log(f"validation problems: {len(problems)}")
    for p in problems[:20]:
        log("  ", p)

    n_ring = sum(1 for h in out_holds if h["source"] == "ring")
    n_circle = len(out_holds) - n_ring
    doc = dict(
        space="HIRES 3168x4000",
        canonical_space="1584x2000 (guide_canon = guide / 2)",
        orientation="positive shoelace area in image coordinates (x right, y down)",
        generated_by="scratch/lasso-v4/guides/03_assign_guides.py",
        counts=dict(total=len(out_holds), ring=n_ring, circle=n_circle),
        holds=out_holds,
    )
    # sanity: ids must be exactly 1..447 once
    ids = [h["hold_id"] for h in out_holds]
    assert sorted(ids) == list(range(1, 448)), (len(ids), min(ids), max(ids))
    json.dump(doc, open(R.GUIDES_JSON, "w"), indent=1)
    # diagnostics
    diag = dict(
        counts=doc["counts"],
        problems=problems,
        candidates=len(cands),
        pass_counts={p: sum(1 for a in assigned.values() if a["pass_no"] == p) for p in (1, 2, 3)},
        assignment={hid: dict(ci=int(a["ci"]), pass_no=a["pass_no"], score=round(float(a["pair"]["score"]), 3),
                              ratio=round(float(a["pair"]["ratio"]), 3), anchor=a["pair"]["anchor"])
                    for hid, a in [(hold_ids[k], v) for k, v in assigned.items()]},
    )
    json.dump(diag, open(os.path.join(R.WORK, "assign_diag.json"), "w"), indent=1)
    log(f"wrote {R.GUIDES_JSON}: ring={n_ring} circle={n_circle}")
    log("pass counts", diag["pass_counts"])
    if problems:
        raise SystemExit("validation problems present")


if __name__ == "__main__":
    main()
