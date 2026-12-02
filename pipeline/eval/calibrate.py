#!/usr/bin/env python3
"""Calibration / self-test for the outline audit harness.

Answers three questions with measurements instead of assertions:

1. If an outline is displaced by a known amount, does `offset_median` report it
   with the right sign and magnitude?
2. How does `edge_support` decay as a boundary is displaced? This gives the
   transfer function used to argue the EDGE_SUPPORT_GOOD threshold.
3. Does the "holds are smooth, wall is rough" prior hold on this photo?

Run:
    PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 \
        scratch/lasso-v4/eval/calibrate.py --out scratch/lasso-v4/eval/calibration.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import measure as M  # noqa: E402


def perturb_scale(p: np.ndarray, centre: np.ndarray, s: float) -> np.ndarray:
    return centre + (p - centre) * s


def perturb_shift(p: np.ndarray, dx: float, dy: float) -> np.ndarray:
    return p + np.array([dx, dy])


def offset_curve(p: np.ndarray, d: float) -> np.ndarray:
    """Displace every boundary sample by d canonical px along its outward normal."""
    pts, nrm = M.densify(p, M.SAMPLE_STEP_CANON)
    return pts + nrm * d


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--photo", default=M.DEFAULT_PATHS["photo"])
    ap.add_argument("--locators", default=M.DEFAULT_PATHS["locators"])
    ap.add_argument("--trusted", default="scratch/outline-research/agentA/results_full.json",
                    help="polygon set used as the 'trusted' reference for perturbations")
    ap.add_argument("--n", type=int, default=60)
    ap.add_argument("--min-r", type=float, default=8.0)
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)

    photo = M.Photo(M._resolve_in(args.photo))
    locs = M.load_locators(M._resolve_in(args.locators))
    trusted, _ = M.load_polys(M._resolve_in(args.trusted))
    ids = [i for i in sorted(trusted) if i in locs and locs[i]["r"] >= args.min_r]
    if not ids:
        raise SystemExit("no trusted holds with locators")
    metrics = {i: M.measure_hold(photo, i, trusted[i], locs[i]) for i in ids}
    good = [i for i in ids if metrics[i]["edge_support"] >= 0.95]
    rng = np.random.default_rng(7)
    if len(good) > args.n:
        good = sorted(rng.choice(good, args.n, replace=False).tolist())
    print(f"trusted reference {args.trusted}: {len(good)} well-measured holds "
          f"(of {len(ids)}, r>={args.min_r})")

    results = {"holds": good, "offset_recovery": [], "support_decay": [], "roughness": {},
               "reference_stats": {}, "noise_floor": {},
               "photo": {"path": str(M._resolve_in(args.photo)), "sha256": photo.sha256},
               "trusted": str(M._resolve_in(args.trusted)), "min_r": args.min_r}

    # ---- 0. reference statistics (the 'good' level for each metric) -------- #
    ref = [M.measure_hold(photo, hid, trusted[hid], locs[hid]) for hid in good]
    def rq(key, q):
        v = np.array([m[key] for m in ref if np.isfinite(m.get(key, np.nan))], float)
        return float(np.percentile(v, q)) if v.size else float("nan")
    results["reference_stats"] = {
        "n": len(good),
        "edge_support_p50": rq("edge_support", 50),
        "offset_median_p50": rq("offset_median", 50),
        "offset_iqr_p50": rq("offset_iqr", 50),
        "offset_iqr_p90": rq("offset_iqr", 90),
        "abs_offset_median_p50": float(np.median([abs(m["offset_median"]) for m in ref
                                                  if np.isfinite(m.get("offset_median", np.nan))])),
        "contrast_p50": rq("contrast_dE_median", 50),
    }
    print(f"  reference: support p50 {results['reference_stats']['edge_support_p50']:.3f}, "
          f"|offset| p50 {results['reference_stats']['abs_offset_median_p50']:.2f}, "
          f"iqr p50/p90 {results['reference_stats']['offset_iqr_p50']:.2f}/"
          f"{results['reference_stats']['offset_iqr_p90']:.2f}")

    # ---- 0b. bare-wall gradient noise floor -------------------------------- #
    step = 8
    ys, xs = np.mgrid[24:1976:step, 24:1560:step]
    pts = np.stack([xs.ravel(), ys.ravel()], 1).astype(np.float32)
    cent = np.array([[locs[i]["cx"], locs[i]["cy"], locs[i]["r"]] for i in locs])
    dx = pts[:, 0:1] - cent[None, :, 0]
    dy = pts[:, 1:2] - cent[None, :, 1]
    dist = np.sqrt(dx * dx + dy * dy) / cent[None, :, 2]
    bare_pts = pts[(dist > 3.2).all(axis=1)]
    bare_pts = bare_pts[rng.choice(len(bare_pts), min(400, len(bare_pts)), replace=False)]
    vals = []
    for x, y in bare_pts:
        x0, y0 = int(x * 2), int(y * 2)
        vals.append(np.percentile(photo.grad[y0 - 20:y0 + 20, x0 - 20:x0 + 20], 95))
    vals = np.array(vals)
    results["noise_floor"] = {
        "n_patches": int(vals.size), "patch_px": 40,
        "p95_median": float(np.median(vals)),
        "p95_p90_across_patches": float(np.percentile(vals, 90)),
        "size_canonical": 20,
    }
    print(f"  bare wall: {vals.size} patches, p95 gradient median {np.median(vals):.2f} dE/px, "
          f"p90 across patches {np.percentile(vals, 90):.2f}")

    # ---- 1. offset recovery under a known uniform normal displacement ----- #
    # Moving every boundary sample along its own outward normal by d is exactly
    # the failure the metric is meant to catch (outline systematically too big).
    for d in (-3.0, -2.0, -1.0, -0.5, 0.0, 0.5, 1.0, 2.0, 3.0):
        vals, sup, ratio, iqr = [], [], [], []
        for hid in good:
            p = offset_curve(trusted[hid], d)
            m = M.measure_hold(photo, hid, p, locs[hid])
            if np.isfinite(m.get("offset_median", np.nan)):
                vals.append(m["offset_median"])
                sup.append(m["edge_support"])
                ratio.append(m["edge_peak_ratio_median"])
                if np.isfinite(m.get("offset_iqr", np.nan)):
                    iqr.append(m["offset_iqr"])
        vals = np.array(vals)
        results["offset_recovery"].append({
            "true_offset": d,
            "n": int(vals.size),
            "median": float(np.median(vals)),
            "p10": float(np.percentile(vals, 10)),
            "p90": float(np.percentile(vals, 90)),
            "support_median": float(np.median(sup)),
            "peak_ratio_median": float(np.median(ratio)),
            "iqr_median": float(np.median(iqr)) if iqr else float("nan"),
        })
        print(f"  true offset {d:+.1f} px -> recovered {np.median(vals):+.2f} px "
              f"(p10 {np.percentile(vals,10):+.2f}, p90 {np.percentile(vals,90):+.2f}); "
              f"support {np.median(sup):.3f}; peak_ratio {np.median(ratio):.3f}")

    # ---- 2. edge-support decay with uniform scale ------------------------- #
    for s in (1.00, 1.02, 1.05, 1.08, 1.12, 0.98, 0.95, 0.92, 0.88):
        sup, off = [], []
        for hid in good:
            p = trusted[hid]
            c = p.mean(axis=0)
            q = perturb_scale(p, c, s)
            m = M.measure_hold(photo, hid, q, locs[hid])
            sup.append(m["edge_support"])
            if np.isfinite(m.get("offset_median", np.nan)):
                off.append(m["offset_median"])
        results["support_decay"].append({
            "scale": s,
            "n": len(good),
            "support_mean": float(np.mean(sup)),
            "support_median": float(np.median(sup)),
            "offset_median": float(np.median(off)) if off else float("nan"),
        })
        print(f"  scale {s:.2f} -> support median {np.median(sup):.3f}, "
              f"offset median {np.median(off):+.2f} px")

    # ---- 3. roughness prior ------------------------------------------------ #
    cand, _ = M.load_polys(M._resolve_in(M.DEFAULT_PATHS["current"]))
    import cv2
    mask = np.zeros((M.CANON_H, M.CANON_W), np.uint8)
    for p in cand.values():
        cv2.fillPoly(mask, [np.round(p).astype(np.int32)], 1)
    mask = cv2.erode(mask, np.ones((5, 5), np.uint8))
    inside = np.argwhere(mask[::3, ::3] == 1) * 3
    bare = np.ones((M.CANON_H, M.CANON_W), np.uint8)
    for L in locs.values():
        cv2.circle(bare, (int(L["cx"]), int(L["cy"])), int(2.2 * L["r"]), 0, -1)
    outside = np.argwhere(bare[::3, ::3] == 1) * 3
    inside = inside[rng.choice(len(inside), min(3000, len(inside)), replace=False)]
    outside = outside[rng.choice(len(outside), min(3000, len(outside)), replace=False)]

    def tex(pix, win):
        hp = photo.L - cv2.GaussianBlur(photo.L, (0, 0), 4.0)
        x = (pix[:, 1] * 2).astype(int)
        y = (pix[:, 0] * 2).astype(int)
        o = win // 2
        vals = []
        for dy in range(-o, o + 1):
            for dx in range(-o, o + 1):
                vals.append(hp[np.clip(y + dy, 0, M.HIRES_H - 1),
                               np.clip(x + dx, 0, M.HIRES_W - 1)])
        return np.std(np.stack(vals, 0), 0)

    for win in (5, 9, 17):
        a, b = tex(inside, win), tex(outside, win)
        results["roughness"][f"win{win}"] = {
            "inside_p50": float(np.median(a)), "outside_p50": float(np.median(b)),
            "ratio_out_over_in": float(np.median(b) / max(np.median(a), 1e-9)),
        }
        print(f"  texture win {win}: hold interior {np.median(a):.2f}, bare wall "
              f"{np.median(b):.2f}, out/in ratio {np.median(b)/np.median(a):.2f}")

    if args.out:
        outp = M._out_path(args.out)
        outp.write_text(json.dumps(results, indent=1))
        print(f"wrote {outp}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
