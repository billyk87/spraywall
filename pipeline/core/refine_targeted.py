"""Wider shape pass for the holds the audit still flags.

The standard polish searches +-3.2 canonical px. Holds whose outline is further off
(the audit's offset/support failures) get a wider search (4.5 and 5.5 px) and are kept
only if the audit score improves. This is the "small tweaks" pass applied where they are
actually needed, without dragging already-good holds around.

    PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 refine_targeted.py
"""
import importlib.util
import json
from pathlib import Path
import sys

import numpy as np
import cv2

import refine_shapes as R

ROOT = Path("/data/home/Homelab")
MEASURE = ROOT / "scratch/lasso-v4/eval/measure.py"
SRC = ROOT / "scratch/lasso-v4/out/refined2_polygons.json"
OUT = ROOT / "scratch/lasso-v4/out/refined3_polygons.json"
PHOTO = ROOT / "scratch/lasso-v4/out/clean/clean_hi.png"


def load_measure():
    spec = importlib.util.spec_from_file_location("audit_measure", MEASURE)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["audit_measure"] = mod
    spec.loader.exec_module(mod)
    return mod


def main():
    M = load_measure()
    photo = M.Photo(PHOTO)
    locs = M.load_locators(Path(M.DEFAULT_PATHS["locators"]))
    src = {r["hold_id"]: r for r in json.loads(SRC.read_text())["holds"]}
    bgr = cv2.imread(str(PHOTO))
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB).astype(np.float32)

    out, changed, flagged = [], 0, 0
    for hid in sorted(src):
        loc = locs.get(hid)
        rec = src[hid]
        poly = np.array(rec["polygon"], float)
        if loc is None:
            out.append(dict(hold_id=hid, polygon=rec["polygon"], source=rec.get("source")))
            continue
        m = M.measure_hold(photo, hid, poly, loc)
        base_score, _, _ = M.failure_score(m)
        if base_score < 4.0 and abs(m.get("offset_median") or 0) < 1.0:
            out.append(dict(hold_id=hid, polygon=rec["polygon"], source=rec.get("source")))
            continue
        flagged += 1
        best = ("base", poly, float(base_score))
        for w in (4.5, 5.5):
            try:
                r = R.refine_one(lab, poly, w_canon=w)
            except Exception:
                continue
            cand = r["snapped"]
            a0, a1 = R.area(poly), R.area(cand)
            if (R.self_intersects(cand) or not (0.80 <= a1 / max(a0, 1e-6) <= 1.20)
                    or np.max(np.abs(r["d"])) > w + 0.1):
                continue
            try:
                mm = M.measure_hold(photo, hid, cand, loc)
                s, _, _ = M.failure_score(mm)
            except Exception:
                continue
            if s < best[2] - 0.2:
                best = (f"w{w}", cand, float(s))
        if best[0] != "base":
            changed += 1
        out.append(dict(hold_id=hid,
                        polygon=[[round(float(x), 2), round(float(y), 2)] for x, y in best[1]],
                        source=rec.get("source"), pass3=best[0], score=round(best[2], 2)))
    OUT.write_text(json.dumps({"space": "canonical 1584x2000", "holds": out}, indent=1))
    print(f"flagged {flagged}, changed {changed} -> {OUT}")


if __name__ == "__main__":
    main()
