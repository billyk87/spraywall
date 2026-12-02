"""01 - build the soft yellow closeness map at 6048 px, warp it to HIRES.

closeness = clip(1 - sum|BGR - #FFED65| / 180, 0, 1)

The 0.5 level of this map is sum|dRGB| = 90, i.e. the same tolerance as the old
binary rough mask (scratch/spraywall-v3/masks_raw.npz), so a `closeness > 0.5`
threshold is directly comparable while staying soft: antialiased ring edges keep
intermediate values and the warp uses INTER_AREA, never nearest neighbour.

Outputs (under scratch/lasso-v4/guides/work/):
  closeness_hi.npy  uint8 = 255*closeness, HIRES 3168x4000
  annotated_hi.png  annotated photo warped to HIRES (montage backdrop)
  sanity.json       measured agreement between the warped soft map and the old
                    rough `yellow` mask warped with INTER_AREA
"""
import json
import os
import time

import cv2
import numpy as np

import ringlib as R


def main():
    t0 = time.time()
    R.ensure_work()
    im = cv2.imread(R.ANN, cv2.IMREAD_UNCHANGED)
    assert im is not None, R.ANN
    assert im.shape == (8064, 6048, 4), im.shape
    assert im[..., 3].min() == 255, "expected opaque RGBA"
    bgr = im[..., :3].astype(np.int16)
    del im

    d = np.abs(bgr - R.TARGET_BGR).sum(axis=2, dtype=np.int32).astype(np.uint16)
    del bgr
    closeness = np.clip(1.0 - d.astype(np.float32) / R.K_CLOSE, 0.0, 1.0)
    del d
    cl_u8_ann = np.clip(np.rint(closeness * 255.0), 0, 255).astype(np.uint8)
    del closeness

    A, Ah = R.build_maps()
    cl_hi = cv2.warpPerspective(cl_u8_ann, Ah, (R.HI_W, R.HI_H), flags=cv2.INTER_AREA)
    np.save(R.CLOSE_HI_U8, cl_hi)

    # warped annotated photo for montages / visual audit
    ann = cv2.imread(R.ANN, cv2.IMREAD_UNCHANGED)[..., :3]
    ann_hi = cv2.warpPerspective(ann, Ah, (R.HI_W, R.HI_H), flags=cv2.INTER_AREA)
    cv2.imwrite(R.ANN_HI, ann_hi)
    del ann

    # --- sanity check: compare against the old binary rough mask, warped soft
    rough = np.load(os.path.join(R.ROOT, "scratch/spraywall-v3/masks_raw.npz"))["yellow"].astype(np.float32)
    rough_hi = cv2.warpPerspective(rough, Ah, (R.HI_W, R.HI_H), flags=cv2.INTER_AREA)
    del rough
    cl = cl_hi > 128
    rm = rough_hi > 0.5
    inter = int((cl & rm).sum())
    union = int((cl | rm).sum())
    sanity = dict(
        space="HIRES 3168x4000",
        closeness_formula="clip(1 - sum_abs(BGR-#FFED65)/180, 0, 1) stored as uint8 255*x",
        threshold_used="128 (0.502 -> sum|dRGB| <= 89.6, matches rough-mask tolerance 90)",
        warped_with="cv2.warpPerspective(..., INTER_AREA) with Ah from CONTRACT.md",
        close_px=int(cl.sum()),
        rough_px=int(rm.sum()),
        intersect_px=inter,
        union_px=union,
        iou=round(inter / union, 4),
        rough_recall=round(inter / int(rm.sum()), 4),
        closeness_precision_vs_rough=round(inter / int(cl.sum()), 4),
        rough_mask_mean_closeness=round(float(cl_hi[rm].mean()) / 255.0, 4),
        other_pixels_mean_closeness=round(float(cl_hi[~rm].mean()) / 255.0, 4),
        seconds=round(time.time() - t0, 2),
    )
    json.dump(sanity, open(os.path.join(R.WORK, "sanity.json"), "w"), indent=1)
    print(json.dumps(sanity, indent=1))
    print("saved", R.CLOSE_HI_U8, R.ANN_HI)


if __name__ == "__main__":
    main()
