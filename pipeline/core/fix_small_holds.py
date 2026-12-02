"""Re-derive the holds whose outline sits well inside the drawn ring.

A ring is a loose outer seed, so a polygon at 40-55% of the ring's area is not
automatically wrong - but a handful are visibly clipped. For those, run the magnetic
lasso from the ring again (which is free to find a larger boundary) and keep the
result only if the independent audit scores it better.

    PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 fix_small_holds.py
"""
import importlib.util
import json
import math
from pathlib import Path
import sys

import numpy as np
import cv2

import magnet as M

ROOT = Path("/data/home/Homelab")
MEASURE = ROOT / "scratch/lasso-v4/eval/measure.py"
SRC = ROOT / "scratch/lasso-v4/out/refined3_polygons.json"
OUT = ROOT / "scratch/lasso-v4/out/refined4_polygons.json"
PHOTO = ROOT / "scratch/lasso-v4/out/clean/clean_hi.png"


def load_measure():
    spec = importlib.util.spec_from_file_location("audit_measure", MEASURE)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["audit_measure"] = mod
    spec.loader.exec_module(mod)
    return mod


def area(p):
    x, y = p[:, 0], p[:, 1]
    return 0.5 * abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))


def main():
    A = load_measure()
    photo = A.Photo(PHOTO)
    locs = A.load_locators(Path(A.DEFAULT_PATHS["locators"]))
    src = {r["hold_id"]: r for r in json.loads(SRC.read_text())["holds"]}
    guides = M.load_guides()
    scene = M.Scene()
    out, changed = [], []
    for hid in sorted(src):
        rec = src[hid]
        poly = np.array(rec["polygon"], float)
        loc = locs.get(hid)
        g = guides.get(hid)
        if loc is None or g is None or hid not in guides:
            out.append(dict(hold_id=hid, polygon=rec["polygon"], source=rec.get("source")))
            continue
        guide = np.array(g["guide_canon"], float)
        ratio = area(poly) / max(area(guide), 1e-6)
        if ratio >= 0.55:
            out.append(dict(hold_id=hid, polygon=rec["polygon"], source=rec.get("source")))
            continue
        try:
            res = M.solve(scene, hid, np.array(g["guide"], float), locs[hid]["locator"],
                          r_override=max(10.0, math.sqrt(area(guide) / math.pi) * 2))
            cand = np.array(M.finish(res["poly"], np.array(g["guide"], float),
                                     area(guide)), float)
            if M.self_intersects(cand) or not (0.5 <= area(cand) / max(area(poly), 1e-6) <= 2.2):
                raise ValueError("bad candidate")
            m1 = A.measure_hold(photo, hid, poly, loc); s1 = A.failure_score(m1)[0]
            m2 = A.measure_hold(photo, hid, cand, loc); s2 = A.failure_score(m2)[0]
        except Exception as exc:              # noqa: BLE001
            out.append(dict(hold_id=hid, polygon=rec["polygon"], source=rec.get("source")))
            continue
        pick = "magnet" if s2 < s1 - 0.5 else "refined"
        chosen = cand if pick == "magnet" else poly
        if pick == "magnet":
            changed.append((hid, round(float(s1), 1), round(float(s2), 1),
                            round(float(area(cand) / max(area(guide), 1e-6)), 2)))
        out.append(dict(hold_id=hid,
                        polygon=[[round(float(x), 2), round(float(y), 2)] for x, y in chosen],
                        source=rec.get("source"), fix_small=pick,
                        score=round(float(min(s1, s2)), 2)))
    OUT.write_text(json.dumps({"space": "canonical 1584x2000", "holds": out}, indent=1))
    print(f"changed {len(changed)} holds -> {OUT}")
    for c in changed:
        print("  ", c)


if __name__ == "__main__":
    main()
