"""Hybrid bolt fix: keep the old build's bolt recall, correct its placement.

The old wall carried 445 bolts on 423 holds: mostly on a real fixing, some on bare
plastic, many a few pixels off. This seeds from those positions, snaps each to the
darkest circular hole within +-7 canonical px, drops bolts that do not validate
(centre not darker than the hold surface, no ring), and adds a bolt for holds that
have an obvious one but no old record.

Output is the same schema as boltsmith's bolts.json.

    PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 bolt_hybrid.py
"""
import json
import math
from pathlib import Path

import numpy as np
import cv2

ROOT = Path("/data/home/Homelab")
HI = ROOT / "scratch/lasso-v4/out/clean/clean_hi.png"
FUSED = ROOT / "scratch/lasso-v4/out/fused_polygons.json"
HOLDS = ROOT / "projects/spraywall-dev/holds.json"
OUT = ROOT / "scratch/lasso-v4/out/bolts_hybrid.json"
SCALE = 2


def load_lab():
    bgr = cv2.imread(str(HI))
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
    L = lab[..., 0] * (100.0 / 255.0)
    return bgr, L


def disc_samples(r, n=24, r0=0.0, r1=1.0, phase=0.0):
    pts = []
    for k in range(2):
        rad = r * (r0 + (r1 - r0) * (0.5 + 0.5 * k)) if r1 > r0 else r * r0
        for a in np.linspace(0, 2 * np.pi, n, endpoint=False):
            pts.append((rad * math.cos(a + phase), rad * math.sin(a + phase)))
    return pts


def _ring_pts(r, count=28, phase=0.0):
    return [(r * math.cos(a + phase), r * math.sin(a + phase))
            for a in np.linspace(0, 2 * np.pi, count, endpoint=False)]


def score_at(L, x, y, r):
    """bolt-likeness at (x,y), radius r in HIRES px. Returns (score, parts)."""
    h, w = L.shape
    if x < 3 or y < 3 or x > w - 4 or y > h - 4:
        return -1e9, {}
    def mean_ring(rr, n=28):
        vals = []
        for dx, dy in _ring_pts(rr, n):
            xi, yi = int(round(x + dx)), int(round(y + dy))
            if 0 <= xi < w and 0 <= yi < h:
                vals.append(L[yi, xi])
        return float(np.mean(vals)) if vals else 0.0
    def mean_disc(rr, n=20):
        vals = [L[int(round(y)), int(round(x))]]
        for frac in (0.45, 0.8):
            for dx, dy in _ring_pts(rr * frac, n):
                xi, yi = int(round(x + dx)), int(round(y + dy))
                if 0 <= xi < w and 0 <= yi < h:
                    vals.append(L[yi, xi])
        return float(np.mean(vals)) if vals else 0.0
    centre = mean_disc(r * 0.45)
    ring = mean_ring(r * 0.85)
    outer = mean_ring(r * 1.75)
    dark = outer - centre                      # hole darker than the hold
    ring_contrast = abs(ring - centre)         # a washer edge
    score = dark + 0.35 * ring_contrast
    return score, dict(centre=round(centre,1), ring=round(ring,1), outer=round(outer,1),
                       dark=round(dark,1), ring_contrast=round(ring_contrast,1))


def snap(L, x, y, r, span=7):
    """search +-span canonical px for the best bolt centre at a few radii"""
    best = (-1e9, None)
    for rr in (r * 0.85, r, r * 1.2):
        rr = max(3.0, min(14.0, rr))
        for dy in range(-span * SCALE, span * SCALE + 1):
            for dx in range(-span * SCALE, span * SCALE + 1):
                s, parts = score_at(L, x + dx, y + dy, rr)
                # mild prior towards the seed position
                s -= 0.08 * math.hypot(dx, dy) / SCALE
                if s > best[0]:
                    best = (s, (x + dx, y + dy, rr, parts))
    return best


def wall_colour(bgr, x, y, r):
    h, w = bgr.shape[:2]
    vals = []
    for dx, dy in _ring_pts(r * 0.9, 24):
        xi, yi = int(round(x + dx)), int(round(y + dy))
        if 0 <= xi < w and 0 <= yi < h:
            b, g, rr = bgr[yi, xi]
            vals.append((int(b), int(g), int(rr)))
    if not vals:
        return "#3a3a3a"
    med = np.median(np.array(vals), axis=0).astype(int)
    b, g, r_ = [int(v) for v in med]
    # a dark washer reads as a dark bolt, not a black dot
    if max(b, g, r_) < 60:
        return "#3a3a3a"
    return "#%02x%02x%02x" % (r_, g, b)


def main():
    bgr, L = load_lab()
    fused = {r["hold_id"]: r for r in json.loads(FUSED.read_text())["holds"]}
    old = {h["id"]: h for h in json.loads(HOLDS.read_text())["holds"]}
    recs = []
    dropped = kept = added = moved = 0
    for hid in sorted(fused):
        poly = np.array(fused[hid]["polygon"], float)
        if len(poly) < 3:
            continue
        old_bolts = (old.get(hid) or {}).get("bolts") or []
        out = []
        for b in old_bolts:
            x, y, r = float(b[0]) * SCALE, float(b[1]) * SCALE, max(3.0, float(b[2]) * SCALE)
            s, snapped = snap(L, x, y, r)
            if snapped is None:
                dropped += 1
                continue
            sx, sy, sr, parts = snapped
            if parts.get("dark", 0) < 6.0:
                dropped += 1
                continue
            cx, cy = sx / SCALE, sy / SCALE
            rr = max(1.6, min(8.0, sr / SCALE))
            if math.hypot(cx - b[0], cy - b[1]) > 1.2:
                moved += 1
            out.append(dict(x=round(cx, 2), y=round(cy, 2), r=round(rr, 2),
                            colour=wall_colour(bgr, sx, sy, sr),
                            score=round(float(s), 1), evidence=parts))
            kept += 1
        # add a bolt for holds with none, if there is a strong dark hole inside
        if not old_bolts:
            cx, cy = poly.mean(0)
            best = (-1e9, None)
            for dy in range(-14, 15, 2):
                for dx in range(-14, 15, 2):
                    for rr in (4.0, 6.0, 8.0, 10.0):
                        s, parts = score_at(L, (cx + dx) * SCALE, (cy + dy) * SCALE, rr)
                        if s > best[0]:
                            best = (s, (cx + dx, cy + dy, rr, parts))
            s, cand = best
            if cand is not None and cand[3].get("dark", 0) > 12.0:
                x, y, rr, parts = cand
                out.append(dict(x=round(x, 2), y=round(y, 2), r=round(rr / SCALE, 2),
                                colour=wall_colour(bgr, x * SCALE, y * SCALE, rr),
                                score=round(float(s), 1), evidence=parts))
                added += 1
        if out:
            recs.append(dict(hold_id=hid, bolts=out))
    OUT.write_text(json.dumps(dict(space="canonical 1584x2000", method="hybrid old-seeded snap",
                                   holds=recs), indent=1))
    print(f"holds with bolts {len(recs)}; bolts {sum(len(r['bolts']) for r in recs)}; "
          f"kept {kept}, dropped {dropped}, moved {moved}, added {added}")
    print("wrote", OUT)


if __name__ == "__main__":
    main()
