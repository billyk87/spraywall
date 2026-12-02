"""Add the holds the ring pass missed.

The old locator set has a few records whose "locator" is a bolt hole or a wall patch,
and whose physical hold was never outlined (they were not circled by hand). This file
holds rough hand-drawn guides for those holds and refines each one with the same
livewire solver used for the rest of the wall, then renders a QA sheet.

Rough guides are canonical, eyeballed from the clean photo with a 10-px grid; the
livewire snaps them to the real edge. Run against the clean photo only.

    PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 manual_holds.py
"""
import json
import math
from pathlib import Path

import numpy as np
import cv2

import magnet as M

ROOT = Path("/data/home/Homelab")
OUT = ROOT / "scratch/lasso-v4/out"

# id -> (canonical rough polygon, note). These are deliberately loose outlines drawn
# over the photograph; magnet() snaps to the edge. Hold 445 is the orange hold the user
# said they forgot to circle; 446/447 already have rings and are added from magnet_polygons.
MANUAL = {
    49: dict(poly=[[1298, 210], [1345, 216], [1354, 238], [1347, 270], [1324, 283],
                    [1300, 269], [1288, 243], [1289, 220]],
             note="dark hold with three bolts; old locator was the middle bolt"),
    89: dict(poly=[[996, 400], [1009, 385], [1031, 389], [1047, 400], [1054, 418],
                   [1046, 435], [1026, 441], [1010, 434], [997, 418]],
             note="pale curved hold; old locator was a bolt"),
    194: dict(poly=[[695, 828], [705, 818], [717, 821], [733, 830], [734, 845],
                    [725, 855], [711, 859], [701, 850], [696, 840]],
              note="white angular hold with two bolts; old locator was above its tip"),
    209: dict(poly=[[54, 878], [63, 860], [77, 857], [91, 866], [102, 872],
                    [101, 882], [88, 891], [70, 889]],
              note="small pale triangular hold; old locator was a washer on the wall above it"),
    314: dict(poly=[[1212, 1178], [1227, 1173], [1240, 1181], [1254, 1197], [1253, 1214],
                    [1237, 1222], [1223, 1218], [1213, 1206]],
              note="green hold; old locator was a bolt on it"),
    445: dict(poly=None, note="orange hold the user forgot to circle; use existing circle guide"),
}


def main():
    scene = M.Scene()
    guides = M.load_guides()
    locs = M.load_locators()
    out = []
    qa = []
    for hid, spec in MANUAL.items():
        g = guides.get(hid)
        loc = locs[hid]["locator"]
        if spec["poly"] is not None:
            rough = np.array(spec["poly"], float)
            guide_hi = rough * 2.0
            r_c = math.sqrt(abs(cv2.contourArea(rough.astype(np.float32))) / math.pi)
        else:
            guide_hi = np.array(g["guide"], float)
            rough = np.array(g["guide_canon"], float)
            r_c = math.sqrt(abs(cv2.contourArea(rough.astype(np.float32))) / math.pi)
        res = M.solve(scene, hid, guide_hi, loc, r_override=max(8.0, r_c * 2.0))
        poly = M.finish(res["poly"], np.array(guide_hi, float),
                        M.polygon_area(np.array(rough, float)))
        area = M.polygon_area(np.array(poly, float))
        out.append(dict(hold_id=hid, polygon=poly, source="manual_fix",
                        note=spec["note"], area=round(area, 1)))

        # QA tile: photo + rough guide + final polygon
        x, y = float(loc[0]), float(loc[1])
        pad = max(50, int(r_c * 2.4))
        x0, y0 = max(0, int(x - pad)), max(0, int(y - pad))
        x1, y1 = min(scene.w, int(x + pad)), min(scene.h, int(y + pad))
        roi = scene.bgr[y0:y1, x0:x1].copy()
        cv2.polylines(roi, [np.round(np.array(rough) * 2 - [x0, y0]).astype(np.int32)],
                      True, (0, 0, 255), 1)
        cv2.polylines(roi, [np.round(np.array(poly) * 2 - [x0, y0]).astype(np.int32)],
                      True, (255, 0, 0), 1)
        cv2.putText(roi, str(hid), (4, 14), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 1)
        qa.append(cv2.resize(roi, (260, 260), interpolation=cv2.INTER_CUBIC))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "manual_holds.json").write_text(json.dumps(
        {"space": "canonical 1584x2000", "holds": out}, indent=1))
    while len(qa) % 4:
        qa.append(np.zeros_like(qa[0]))
    cv2.imwrite(str(OUT / "manual_holds_qa.png"),
                np.vstack([np.hstack(qa[i:i + 4]) for i in range(0, len(qa), 4)]))
    for rec in out:
        print(rec["hold_id"], "area", rec["area"])
    print("wrote", OUT / "manual_holds.json")


if __name__ == "__main__":
    main()
