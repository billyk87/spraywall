"""04 - audit montages for the extracted ring guides.

Reads guides.json (never writes it) and renders:
  montage_random.png  64 random holds (seed 1234)
  montage_worst.png   the 40 holds with the largest guide-vs-locator radial
                      deviation (relative to the locator radius)
Each tile is a 2x zoom crop of the annotated photo with the guide stroked on
top (1x / auto-fit only for rings too large to show at 2x).
"""
import json
import os

import cv2
import numpy as np

import ringlib as R

RANDOM_N = 64
WORST_N = 40
SEED = 1234
TILE = 260
SCALE = 2.0


def deviation(guide, loc, lr):
    g = np.asarray(guide, np.float64)
    d = np.hypot(g[:, 0] - loc[0], g[:, 1] - loc[1])
    return float(np.max(np.abs(d - lr) / max(lr, 1e-6)))


def draw_guide(crop, guide, x0, y0, scale, colour):
    q = ((np.asarray(guide, np.float64) - np.array([x0, y0])) * scale)
    cv2.polylines(crop, [np.rint(q).astype(np.int32)], True, colour, 2, cv2.LINE_AA)


def tile(ann, guides, locs, hid, dev):
    h = guides[hid]
    loc = locs[hid]["locator"]
    g = np.asarray(h["guide"], np.float64)
    cx = 0.5 * (g[:, 0].min() + g[:, 0].max())
    cy = 0.5 * (g[:, 1].min() + g[:, 1].max())
    ring_r = 0.5 * max(np.ptp(g[:, 0]), np.ptp(g[:, 1]))
    half = int(min(max(max(ring_r, loc[2]) * 1.35 + 10, 34), 150))
    scale = SCALE if half <= 68 else SCALE * 68.0 / half
    x0, x1 = int(cx) - half, int(cx) + half
    y0, y1 = int(cy) - half, int(cy) + half
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(R.HI_W, x1), min(R.HI_H, y1)
    crop = ann[y0:y1, x0:x1]
    crop = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    colour = (255, 0, 255) if h["source"] == "ring" else (255, 255, 0)
    draw_guide(crop, g, x0, y0, scale, colour)
    # locator cross
    lx = int((loc[0] - x0) * scale)
    ly = int((loc[1] - y0) * scale)
    cv2.drawMarker(crop, (lx, ly), (0, 255, 255), cv2.MARKER_CROSS, 10, 1)
    if crop.shape[0] < TILE or crop.shape[1] < TILE:
        crop = cv2.resize(crop, (TILE, TILE), interpolation=cv2.INTER_AREA)
    crop = crop[:TILE, :TILE]
    cv2.rectangle(crop, (0, 0), (crop.shape[1] - 1, 16), (0, 0, 0), -1)
    tag = f"{hid} {'R' if h['source'] == 'ring' else 'C'} dev={dev:.2f}"
    cv2.putText(crop, tag, (3, 12), cv2.FONT_HERSHEY_SIMPLEX, 0.36, (255, 255, 255), 1, cv2.LINE_AA)
    return crop


def sheet(ann, guides, locs, ids, devs, path, cols):
    tiles = [tile(ann, guides, locs, hid, devs[hid]) for hid in ids]
    rows = []
    for i in range(0, len(tiles), cols):
        row = tiles[i:i + cols]
        while len(row) < cols:
            row.append(np.zeros(tiles[0].shape, tiles[0].dtype))
        rows.append(np.hstack(row))
    out = np.vstack(rows)
    cv2.imwrite(path, out)
    print("wrote", path, out.shape)


def main():
    guides = {h["hold_id"]: h for h in json.load(open(R.GUIDES_JSON))["holds"]}
    _, locs = R.load_locators()
    ann = R.load_annotated_hi()
    ids = sorted(guides)
    devs = {hid: deviation(guides[hid]["guide"], locs[hid]["locator"][:2], locs[hid]["locator"][2]) for hid in ids}
    rng = np.random.RandomState(SEED)
    random_ids = sorted(rng.choice(ids, size=min(RANDOM_N, len(ids)), replace=False).tolist())
    worst_ids = sorted(ids, key=lambda h: -devs[h])[:WORST_N]
    sheet(ann, guides, locs, random_ids, devs, os.path.join(R.GUIDES_DIR, "montage_random.png"), 8)
    sheet(ann, guides, locs, worst_ids, devs, os.path.join(R.GUIDES_DIR, "montage_worst.png"), 8)
    sheet(ann, guides, locs, [26, 43, 58, 209, 261, 307, 445], devs,
          os.path.join(R.GUIDES_DIR, "required_holds.png"), 4)
    json.dump(dict(seed=SEED, random_ids=random_ids, worst_ids=worst_ids,
                   deviation={str(k): round(v, 4) for k, v in devs.items()},
                   deviation_definition="max over guide vertices of |dist(vertex, locator)-locator_r| / locator_r"),
              open(os.path.join(R.WORK, "montage_index.json"), "w"), indent=1)


if __name__ == "__main__":
    main()
