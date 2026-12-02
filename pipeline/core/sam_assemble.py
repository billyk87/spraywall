"""Assemble the SAM 2 wall: one outline per hold from out/sam_candidates.json.

Every changed hold was reviewed by eye against the photo (photo | previous outline |
SAM best | alternatives). The choices that are not SAM's top-ranked mask are listed
in PICK_ALT; everything else takes the top mask. Holds locked in the app's review
flow keep their outline untouched. Hold 101 (a small insert on the big green volume)
keeps the previous outline: every SAM mask for it overlaps the volume, so all were
gated out.

Then:
  * 117 comes from a re-prompt: its previous outline sat on bare wall beside the
    S-shaped hold it belongs to (see docs/spraywall-sam2.md);
  * 448 and 449 are holds nobody had outlined, found by core/sam_find_missing.py;
    449 gets a 3 px opening to cut two chalk lines SAM kept as a tail;
  * SAM masks sit ~0.2 px outside the photo edge (audit offset_median +0.19 px over
    all holds), so every SAM outline is inset by 0.2 px.

    python3 core/sam_assemble.py      # -> out/sam_polygons.json
"""
import json
from pathlib import Path

import cv2
import numpy as np

PIPE = Path(__file__).resolve().parents[1]
BASE = PIPE / "out/refined7_polygons.json"
CANDS = PIPE / "out/sam_candidates.json"
APP_HOLDS = PIPE.parent / "app/holds.json"
OUT = PIPE / "out/sam_polygons.json"

# hold id -> index into that hold's "alts" (0 = second-ranked mask)
PICK_ALT = {403: 0, 376: 0, 326: 0, 99: 0, 280: 0, 102: 0, 373: 0, 165: 0,
            391: 1, 415: 1, 367: 1}
NEW_HOLDS = {448: 0, 449: 3}   # id -> opening radius (canonical px)
INSET = 0.2


def rnd(poly):
    return [[round(float(x), 2), round(float(y), 2)] for x, y in poly]


def open_poly(p, r):
    p = np.array(p)
    o = p.min(0) - r - 2
    s = 8
    sz = ((p.max(0) - o + r + 2) * s).astype(int)
    m = np.zeros((sz[1], sz[0]), np.uint8)
    cv2.fillPoly(m, [((p - o) * s).astype(np.int32)], 1)
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r * s + 1, 2 * r * s + 1))
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, k)
    c = max(cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0],
            key=cv2.contourArea)
    c = cv2.approxPolyDP(c, 0.35 * s, True)[:, 0, :] / s + o
    return rnd(c)


def inset(p, d):
    p = np.array(p, float)
    area = 0.5 * np.sum(p[:, 0] * np.roll(p[:, 1], -1) - np.roll(p[:, 0], -1) * p[:, 1])
    t = np.roll(p, -1, 0) - np.roll(p, 1, 0)
    n = np.stack([t[:, 1], -t[:, 0]], 1)
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-9)
    if area < 0:
        n = -n          # outward normal for either orientation
    return rnd(p - d * n)


def main():
    base = json.loads(BASE.read_text())
    cands = {h["hold_id"]: h for h in json.loads(CANDS.read_text())["holds"]}
    locked = {h["id"] for h in json.loads(APP_HOLDS.read_text())["holds"] if h.get("locked")}
    stats = {}
    for h in base["holds"]:
        k = h["hold_id"]
        c = cands.get(k)
        if k in locked:
            why = "locked"
        elif not c or "polygon" not in c:
            why = "kept"
        elif k in PICK_ALT:
            h["polygon"], why = c["alts"][PICK_ALT[k]]["polygon"], "sam2_alt"
        else:
            h["polygon"], why = c["polygon"], ("sam2_reprompt" if "prompt" in c else "sam2")
        if why.startswith("sam2"):
            h["source"] = why
        stats[why] = stats.get(why, 0) + 1
    for k, r in NEW_HOLDS.items():
        poly = cands[k]["polygon"]
        base["holds"].append({"hold_id": k, "polygon": open_poly(poly, r) if r else poly,
                              "source": "sam2_new", "fixed": None})
        stats["sam2_new"] = stats.get("sam2_new", 0) + 1
    for h in base["holds"]:
        if str(h.get("source", "")).startswith("sam2"):
            h["polygon"] = inset(h["polygon"], INSET)
    base["note"] = ("SAM 2.1 (hiera-large) re-segmentation of every hold on the clean photo, "
                    "prompted by the previous outline; per-hold choice reviewed by eye against "
                    "the photo (core/sam_assemble.py). Locked holds unchanged.")
    OUT.write_text(json.dumps(base))
    print(stats, "->", OUT)


if __name__ == "__main__":
    main()
