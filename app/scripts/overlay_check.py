"""Two-sided hold shape audit: does the drawn border clip the hold, or swell past it?

The user sees two distinct faults:
  * shapes that grab the background and run too big,
  * shapes that cut the corners off the hold and run too small, on holds that
    otherwise look fine.

One test cannot see both, so this does two, per boundary point:

  SWELL   sample 2-4 px just INSIDE the drawn border. If that band is wall-coloured
          rather than hold-coloured, the border has swallowed background.
  CLIP    sample 2-4 px just OUTSIDE the border. If that band is strongly
          hold-coloured, the border has cut into the hold — a clipped corner.

Colours are compared in Lab against two per-hold models: the hold, taken from its
inner core, and the wall, taken from a band well outside it.

    /workspace/.venv/bin/python3 scripts/overlay_check.py                 # audit all
    /workspace/.venv/bin/python3 scripts/overlay_check.py x0 y0 x1 y1     # + overlay

Writes boundary_score.json (per-hold detail) and, with a region, overlay_region.png
and blend_region.png beside this script.
"""
import json
import re
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

SITE = Path("/data/home/Homelab/projects/spraywall-dev")
PHOTO = SITE / "rectified.jpg"
HOLDS = SITE / "holds.json"
RENDER = Path("/tmp/_wall_flat.png")
NUM = re.compile(r"-?\d+(?:\.\d+)?")

INSIDE = (-4.0, -2.0)     # offsets along the outward normal
OUTSIDE = (2.0, 4.0)
HOLD_TOL = 16.0           # Lab distance that counts as "this hold's colour"
WALL_TOL = 20.0


def polygon_of(d):
    nums = [float(n) for n in NUM.findall(d)]
    return np.array(list(zip(nums[0::2], nums[1::2])), dtype=np.float32)


def lab(rgb):
    return rgb


def audit_hold(poly, img_lab, r):
    """returns swell fraction, clip fraction, and counts"""
    import cv2

    n = len(poly)
    cx, cy = poly.mean(axis=0)
    h, w = img_lab.shape[:2]

    # per-hold colour models
    mask = np.zeros((h, w), np.uint8)
    cv2.fillPoly(mask, [np.round(poly).astype(np.int32)], 255)
    core = cv2.erode(mask, np.ones((3, 3), np.uint8),
                     iterations=max(1, int(round(r * 0.45))))
    if core.sum() < 30:
        core = mask
    hold_lab = np.median(img_lab[core > 0], axis=0)
    ring = cv2.dilate(mask, np.ones((3, 3), np.uint8),
                      iterations=max(2, int(round(r * 0.55))))
    ring = cv2.subtract(ring, cv2.dilate(mask, np.ones((3, 3), np.uint8), iterations=1))
    wall_lab = np.median(img_lab[ring > 0], axis=0) if ring.sum() > 30 else hold_lab

    seg = np.roll(poly, -1, axis=0) - poly
    lengths = np.linalg.norm(seg, axis=1)
    swell = clip = total = 0

    def labat(px, py):
        x, y = int(round(px)), int(round(py))
        if 0 <= x < w and 0 <= y < h:
            return img_lab[y, x]
        return None

    for i in range(n):
        steps = max(1, int(lengths[i]))
        for s in range(steps):
            t = s / steps
            px, py = poly[i] + seg[i] * t
            nx, ny = px - cx, py - cy
            norm = np.hypot(nx, ny) or 1.0
            nx, ny = nx / norm, ny / norm
            total += 1
            ins = [v for v in (labat(px + nx * o, py + ny * o)
                               for o in np.arange(INSIDE[0], INSIDE[1] + .1, 1.0))
                   if v is not None]
            out = [v for v in (labat(px + nx * o, py + ny * o)
                               for o in np.arange(OUTSIDE[0], OUTSIDE[1] + .1, 1.0))
                   if v is not None]
            if ins:
                d_hold = np.linalg.norm(np.mean(ins, axis=0) - hold_lab)
                d_wall = np.linalg.norm(np.mean(ins, axis=0) - wall_lab)
                if d_hold > HOLD_TOL and d_wall < WALL_TOL:
                    swell += 1
            if out:
                d_hold = np.linalg.norm(np.mean(out, axis=0) - hold_lab)
                if d_hold < HOLD_TOL:
                    clip += 1
    return (swell / total if total else 0), (clip / total if total else 0), total


def to_lab(rgb):
    import cv2
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(np.float32)


def ensure_render(width=1584):
    import subprocess
    cmd = ["/workspace/.venv/bin/python3", "-c",
           "import cairosvg;"
           f"cairosvg.svg2png(url={str(SITE / 'wall.svg')!r},"
           f" write_to={str(RENDER)!r}, output_width={width})"]
    subprocess.run(cmd, check=True,
                   env={"PYTHONPATH": "/tmp/svgrender", "PATH": "/usr/bin:/bin"})


def main():
    photo = Image.open(PHOTO).convert("RGB")
    img_lab = to_lab(np.asarray(photo))
    data = json.loads(HOLDS.read_text())
    holds = data["holds"]

    detail = {}
    for h in holds:
        poly = polygon_of(h["d"])
        if len(poly) < 3:
            continue
        sw, cl, _ = audit_hold(poly, img_lab, float(h.get("r", 10)))
        detail[h["id"]] = {"swell": round(sw, 3), "clip": round(cl, 3)}

    out = SITE / "scripts" / "boundary_score.json"
    out.write_text(json.dumps(detail))

    n = len(detail)
    swelling = [i for i, d in detail.items() if d["swell"] > 0.25]
    clipping = [i for i, d in detail.items() if d["clip"] > 0.25]
    both = [i for i in swelling if i in set(clipping)]
    print(f"{n} holds audited")
    print(f"  swollen past the border (>25% of boundary): {len(swelling)}")
    print(f"  clipping the hold     (>25% of boundary): {len(clipping)}")
    print(f"  both: {len(both)}")
    worst_sw = sorted(detail.items(), key=lambda kv: -kv[1]["swell"])[:10]
    worst_cl = sorted(detail.items(), key=lambda kv: -kv[1]["clip"])[:10]
    print("  worst swell:", ", ".join(f"{i}:{d['swell']:.2f}" for i, d in worst_sw))
    print("  worst clip :", ", ".join(f"{i}:{d['clip']:.2f}" for i, d in worst_cl))

    if len(sys.argv) == 5:
        x0, y0, x1, y1 = (int(a) for a in sys.argv[1:5])
        draw = ImageDraw.Draw(photo)
        for h in holds:
            poly = polygon_of(h["d"])
            if len(poly) < 3:
                continue
            if not (x0 <= h["cx"] <= x1 and y0 <= h["cy"] <= y1):
                continue
            d = detail.get(h["id"], {})
            if d.get("swell", 0) > 0.25:
                colour = (240, 130, 30)      # too big
            elif d.get("clip", 0) > 0.25:
                colour = (220, 40, 140)      # clipped in
            else:
                colour = (40, 210, 100)
            draw.line([tuple(p) for p in poly] + [tuple(poly[0])],
                      fill=colour, width=2)
        crop = photo.crop((x0, y0, x1, y1))
        scale = max(2, int(1300 / max(x1 - x0, 1)))
        crop = crop.resize(((x1 - x0) * scale, (y1 - y0) * scale), Image.LANCZOS)
        dst = SITE / "scripts" / "overlay_region.png"
        crop.save(dst)
        print(f"  overlay -> {dst} ({crop.size}, {scale}x)  orange=too big  pink=clipped")

        ensure_render()
        flat = Image.open(RENDER).convert("RGB").resize(photo.size, Image.LANCZOS)
        blend = Image.blend(photo, flat, 0.5).crop((x0, y0, x1, y1))
        blend = blend.resize(((x1 - x0) * scale, (y1 - y0) * scale), Image.LANCZOS)
        dst2 = SITE / "scripts" / "blend_region.png"
        blend.save(dst2)
        print(f"  blend   -> {dst2}")


if __name__ == "__main__":
    main()
