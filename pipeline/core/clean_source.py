"""Rebuild a CLEAN reference photo for outline detection.

Why: the reference image the whole pipeline has been reading
(`scratch/spraywall-v3/rectified_hi.png` and `projects/spraywall-dev/rectified.jpg`,
both written 11:59-12:00) is NOT the photograph. Hold interiors were replaced with
flat cartoon colour patches by a later "colour pass" — a red hold near hold 26 is a
disc of flat pink/beige/red polygons instead of a red plastic hold. Every edge
detector then sees fake interior edges, which is what pulled the lasso onto paint
patches and what inflated every edge-based audit score.

This script rebuilds the reference from the original photograph using the stored
homography and the same grading as 90_rectify.py, with no recolouring:

    projects/spraywall.png           6048x8064 annotated (rings only, geometry source)
    scratch/spraywall-research/img/wall.jpg   1773x2364 original photo  <- the truth
    scratch/spraywall-v3/homography.json      original -> canonical 1584x2000

Outputs (in scratch/lasso-v4/out/clean/):
    clean_hi.png    3168x4000, graded, no recolour, detection space
    clean_canon.jpg 1584x2000, graded, candidate replacement for the app reference
    clean_meta.json hashes + grading parameters

    PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 clean_source.py
"""
import hashlib
import json
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageFilter

ROOT = Path("/data/home/Homelab")
ORIG = ROOT / "scratch/spraywall-research/img/wall.jpg"
HOMO = ROOT / "scratch/spraywall-v3/homography.json"
OUT = ROOT / "scratch/lasso-v4/out/clean"
HI_W, HI_H = 3168, 4000


def grey_world(a):
    a = a.astype(np.float32)
    mx, mn = a.max(2), a.min(2)
    sat = (mx - mn) / np.maximum(mx, 1)
    luma = a.mean(2)
    wall = (sat < 0.35) & (luma > 35) & (luma < 220)
    means = a[wall].mean(0)
    gain = np.clip(means.mean() / np.maximum(means, 1), 0.75, 1.35)
    return np.clip(a * gain, 0, 255).astype(np.uint8), gain


def luma_stretch(a, lo=0.5, hi=99.5):
    a = a.astype(np.float32)
    p1, p99 = np.percentile(a.mean(2), [lo, hi])
    scale = min(245.0 / max(p99 - p1, 1), 2.0)
    return np.clip((a - p1) * scale + 5, 0, 255).astype(np.uint8)


def sel_sat(img, strength=0.55):
    hsv = cv2.cvtColor(img, cv2.COLOR_RGB2HSV).astype(np.float32)
    s = hsv[..., 1]
    hsv[..., 1] = np.clip(s + s * (s / 255.0) * strength, 0, 255)
    return cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2RGB)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    M = np.array(json.loads(HOMO.read_text())["matrix"], np.float64)
    M2 = np.diag([2.0, 2.0, 1.0]) @ M

    orig = np.asarray(Image.open(ORIG).convert("RGB"))
    warp = cv2.warpPerspective(orig, M2, (HI_W, HI_H), flags=cv2.INTER_CUBIC)
    # same light median as the old canonical pipeline (3 px at canonical = 6 px here
    # would be heavy; 3 px at HIRES preserves the real edge)
    warp = cv2.medianBlur(warp, 3)
    graded, gain = grey_world(warp)
    graded = luma_stretch(graded)
    graded = sel_sat(graded)
    graded = np.clip(graded.astype(np.float32) * 1.10, 0, 255).astype(np.uint8)

    hi_path = OUT / "clean_hi.png"
    cv2.imwrite(str(hi_path), cv2.cvtColor(graded, cv2.COLOR_RGB2BGR))
    canon = cv2.resize(graded, (1584, 2000), interpolation=cv2.INTER_AREA)
    canon_path = OUT / "clean_canon.jpg"
    cv2.imwrite(str(canon_path), cv2.cvtColor(canon, cv2.COLOR_RGB2BGR),
                [cv2.IMWRITE_JPEG_QUALITY, 92])

    def sha(p):
        return hashlib.sha256(Path(p).read_bytes()).hexdigest()[:16]

    meta = dict(
        source=str(ORIG), homography_scale=2.0,
        grading=dict(grey_world_gain=[round(float(g), 4) for g in gain],
                     luma_percentiles=[0.5, 99.5], saturation=0.55, contrast=1.10),
        clean_hi=dict(path=str(hi_path), size=[HI_W, HI_H], sha=sha(hi_path)),
        clean_canon=dict(path=str(canon_path), size=[1584, 2000], sha=sha(canon_path)),
        note="no recolouring, no inpainting: original photograph only",
    )
    (OUT / "clean_meta.json").write_text(json.dumps(meta, indent=1))
    print(json.dumps(meta, indent=1))
    print("wrote", hi_path, canon_path)


if __name__ == "__main__":
    main()
