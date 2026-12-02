"""Turn the user's hand-traced outline layer into per-hold polygons.

The tracing kit (see the HOWTO sent to the PC) produces one transparent PNG at 2x the
wall coordinate space with a thin magenta stroke round every hold. This module finds
each closed stroke, recovers its centreline (the stroke is drawn *on* the edge, so the
stroke's middle is the outline), assigns it to a hold by its centroid, and writes
canonical polygons.

    PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 user_outlines.py \
        --png /path/outlines.png --out ../out/user_outlines.json

A stroke that cannot be matched to a hold is reported, never guessed. Holds with no
stroke are left out of the output; the merge step keeps their previous shape.
"""
import argparse
import json
import math
from collections import Counter
from pathlib import Path

import numpy as np
import cv2

ROOT = Path("/data/home/Homelab")
HERE = Path(__file__).resolve().parent
GUIDES = ROOT / "scratch/lasso-v4/guides.json"
LOCATORS = ROOT / "scratch/outline-research/locators_all.json"
FUSED = ROOT / "scratch/lasso-v4/out/fused_polygons.json"
SCALE = 2                       # tracing PNG is 2x canonical
N_RESAMPLE = 192


def load_guides():
    data = json.loads(GUIDES.read_text())
    return {int(h["hold_id"]): h for h in data["holds"]}


def load_locators():
    return {int(h["hold_id"]): h for h in json.loads(LOCATORS.read_text())["holds"]}


def polygon_area(p):
    x, y = p[:, 0], p[:, 1]
    return 0.5 * abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))


def resample(poly, n):
    p = np.vstack([poly, poly[:1]])
    seg = np.hypot(*(np.diff(p, axis=0).T))
    t = np.concatenate([[0.0], np.cumsum(seg)])
    if t[-1] <= 1e-6:
        raise ValueError("degenerate polygon")
    qs = np.linspace(0, t[-1], n, endpoint=False)
    out = np.empty((n, 2))
    j = 0
    for k, q in enumerate(qs):
        while j + 1 < len(t) - 1 and t[j + 1] < q:
            j += 1
        f = (q - t[j]) / max(t[j + 1] - t[j], 1e-12)
        out[k] = p[j] + f * (p[j + 1] - p[j])
    return out


def simplify(poly, eps):
    out = cv2.approxPolyDP(poly.reshape(-1, 1, 2).astype(np.float32), eps, True)
    out = out.reshape(-1, 2)
    return out if len(out) >= 3 else poly


def stroke_mask(img):
    """alpha (exported transparent layer) or magenta fallback"""
    if img.shape[2] == 4 and int((img[:, :, 3] > 20).sum()) > 500:
        return (img[:, :, 3] > 20).astype(np.uint8)
    b, g, r = img[:, :, 0].astype(np.int16), img[:, :, 1].astype(np.int16), img[:, :, 2].astype(np.int16)
    magenta = (r > 140) & (b > 140) & (g < 120)
    return magenta.astype(np.uint8)


def components_polygons(mask, min_px=60):
    """one polygon per drawn loop, recovering the stroke centreline.

    Each loop encloses a hole (the hold). The hole's boundary is the stroke's inner
    edge, so the stroke centreline is that boundary offset outward by half the
    measured stroke width. When a loop has no enclosed hole (a gap in the stroke),
    fall back to the outer boundary eroded by half the width.
    """
    n, lab, stats, cents = cv2.connectedComponentsWithStats(mask, 8)
    out = []
    for i in range(1, n):
        area = int(stats[i, 4])
        if area < min_px:
            continue
        comp = (lab == i).astype(np.uint8)
        cnts, _ = cv2.findContours(comp, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        if not cnts:
            continue
        perimeter = cv2.arcLength(max(cnts, key=cv2.contourArea), True)
        width = 2.0 * area / max(perimeter, 1.0)
        holes = _holes(comp)
        for h in holes:
            poly = _loop_from_hole(h, width)
            if poly is not None:
                out.append(dict(poly=poly, stroke=width, centre=poly.mean(0), area=area))
        if not holes:
            poly = _loop_from_filled(comp, width)
            if poly is not None:
                out.append(dict(poly=poly, stroke=width, centre=poly.mean(0), area=area))
    return out


def _holes(comp):
    filled = comp.copy()
    cnts, _ = cv2.findContours(comp, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    for c in cnts:
        cv2.drawContours(filled, [c], -1, 1, -1)
    holes = (filled == 1) & (comp == 0)
    n, lab, stats, cents = cv2.connectedComponentsWithStats(holes.astype(np.uint8), 8)
    out = []
    for i in range(1, n):
        if stats[i, 4] < 30:
            continue
        out.append((lab == i).astype(np.uint8))
    return out


def _loop_from_filled(comp, width):
    cnts, _ = cv2.findContours(comp, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not cnts:
        return None
    filled = np.zeros_like(comp)
    cv2.drawContours(filled, [max(cnts, key=cv2.contourArea)], -1, 1, -1)
    k = max(1, int(round(width * 0.5)))
    eroded = cv2.erode(filled, np.ones((2 * k + 1, 2 * k + 1), np.uint8))
    if eroded.sum() < 20:
        eroded = filled
    cnts, _ = cv2.findContours(eroded, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not cnts:
        return None
    p = max(cnts, key=cv2.contourArea)[:, 0, :].astype(np.float64)
    return p if len(p) >= 8 else None


def _loop_from_hole(hole, width):
    """inner boundary of the stroke, offset outward by half the stroke width"""
    cnts, _ = cv2.findContours(hole.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not cnts:
        return None
    c = max(cnts, key=cv2.contourArea)[:, 0, :].astype(np.float64)
    if len(c) < 8:
        return None
    p = resample(c, 256)
    ctr = p.mean(0)
    a = np.roll(p, 1, axis=0)
    b = np.roll(p, -1, axis=0)
    tan = b - a
    tan /= np.linalg.norm(tan, axis=1, keepdims=True) + 1e-9
    nrm = np.stack([-tan[:, 1], tan[:, 0]], axis=1)
    sign = np.sign(((p - ctr) * nrm).sum(1))
    sign[sign == 0] = 1.0
    nrm *= sign[:, None]
    return p + nrm * (width * 0.5)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--png", required=True)
    ap.add_argument("--out", default=str(HERE.parent / "out/user_outlines.json"))
    ap.add_argument("--report", default=str(HERE.parent / "out/user_outlines_report.md"))
    ap.add_argument("--max-gap", type=float, default=90.0,
                    help="max centroid distance to a guide centre, HIRES px")
    args = ap.parse_args(argv)

    img = cv2.imread(args.png, cv2.IMREAD_UNCHANGED)
    if img is None:
        raise SystemExit(f"cannot read {args.png}")
    if img.shape[0] != 4000 or img.shape[1] != 3168:
        print(f"warning: image is {img.shape[1]}x{img.shape[0]}, expected 3168x4000 (2x canonical)")
    mask = stroke_mask(img)
    loops = components_polygons(mask)
    print(f"stroke pixels {int(mask.sum())}; closed loops found {len(loops)}")

    guides = load_guides()
    locs = load_locators()
    gcent = {}
    for hid, g in guides.items():
        gp = np.array(g["guide"], float)
        gcent[hid] = gp.mean(0)
        loc = locs.get(hid)
        if loc:
            # prefer the guide centre, but allow the locator as a second anchor
            pass

    # greedy one-to-one assignment by centroid distance
    pairs = []
    for li, loop in enumerate(loops):
        c = loop["centre"]
        best = []
        for hid, gc in gcent.items():
            d = float(np.hypot(*(c - gc)))
            best.append((d, hid))
        best.sort()
        if best and best[0][0] <= args.max_gap:
            pairs.append((best[0][0], li, best[0][1]))
    pairs.sort()
    taken_loop, taken_hold, assigned = set(), set(), {}
    for d, li, hid in pairs:
        if li in taken_loop or hid in taken_hold:
            continue
        taken_loop.add(li)
        taken_hold.add(hid)
        assigned[hid] = (li, d)

    recs, worst = [], []
    for hid, (li, d) in sorted(assigned.items()):
        loop = loops[li]
        poly = simplify(loop["poly"], 1.0 * SCALE)          # HIRES
        canon = [[round(float(px) / SCALE, 2), round(float(py) / SCALE, 2)] for px, py in poly]
        recs.append(dict(hold_id=hid, polygon=canon, source="user",
                         centroid_gap=round(d, 1), stroke_px=round(loop["stroke"], 2)))
        worst.append((d, hid))

    unmatched_loops = [i for i in range(len(loops)) if i not in taken_loop]
    missing_holds = [h for h in guides if h not in taken_hold]
    out = dict(space="canonical 1584x2000", note="hand-traced outlines imported from PNG strokes",
               holds=recs)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, indent=1))

    lines = ["# Imported hand-traced outlines", "",
             f"source PNG: `{args.png}`", f"stroke pixels: {int(mask.sum())}",
             f"closed loops: {len(loops)}",
             f"assigned to holds: **{len(recs)} / {len(guides)}**",
             f"unmatched loops: {len(unmatched_loops)}",
             f"holds with no outline: {len(missing_holds)}",
             "", "## Weakest assignments (largest centroid gap)", ""]
    for d, hid in sorted(worst, reverse=True)[:25]:
        lines.append(f"- hold {hid}: gap {d:.1f} px HIRES ({d/2:.1f} canonical)")
    if missing_holds:
        lines.append("")
        lines.append("## Holds with no outline (kept previous shape)")
        lines.append(", ".join(str(h) for h in missing_holds[:200]))
    if unmatched_loops:
        lines.append("")
        lines.append("## Unmatched loops (ignored)")
        for i in unmatched_loops[:40]:
            lines.append(f"- loop {i}: centre {np.round(loops[i]['centre'], 1)} HIRES, "
                         f"area {loops[i]['area']} px")
    Path(args.report).write_text("\n".join(lines) + "\n")
    print(f"assigned {len(recs)} / {len(guides)}; unmatched loops {len(unmatched_loops)}; "
          f"missing {len(missing_holds)}")
    print("wrote", args.out)


if __name__ == "__main__":
    main()
