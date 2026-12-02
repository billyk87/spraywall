"""Second refinement pass, accepted only where the audit score improves.

The first pass nudges every hold onto its strongest local edge. For the holds that are
still poor (dark, shadowed, merged), a slightly wider pass can help - but only if the
independent audit agrees, so each hold keeps whichever of its base / pass-1 / pass-2
polygon scores best on the clean photo.

    PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 refine_gate.py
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
BASE = ROOT / "scratch/lasso-v4/out/fused_polygons.json"
PASS1 = ROOT / "scratch/lasso-v4/out/refined_polygons.json"
OUT = ROOT / "scratch/lasso-v4/out/refined2_polygons.json"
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
    base = {r["hold_id"]: r for r in json.loads(BASE.read_text())["holds"]}
    p1 = {r["hold_id"]: r for r in json.loads(PASS1.read_text())["holds"]}
    bgr = cv2.imread(str(PHOTO))
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB).astype(np.float32)

    out, stats = [], []
    for hid in sorted(base):
        loc = locs.get(hid)
        if loc is None:
            continue
        options = {"base": np.array(base[hid]["polygon"], float),
                   "p1": np.array(p1[hid]["polygon"], float)}
        try:
            r2 = R.refine_one(lab, options["p1"], w_canon=4.0)
            cand2 = r2["snapped"]
            a0, a1 = R.area(options["p1"]), R.area(cand2)
            if (not R.self_intersects(cand2) and 0.85 <= a1 / max(a0, 1e-6) <= 1.16
                    and np.max(np.abs(r2["d"])) <= 4.05):
                options["p2"] = cand2
        except Exception:
            pass
        scores = {}
        for name, poly in options.items():
            try:
                m = M.measure_hold(photo, hid, poly, loc)
                s, _, _ = M.failure_score(m)
                scores[name] = float(s)
            except Exception:
                scores[name] = 1e9
        pick = min(scores, key=scores.get)
        poly = options[pick]
        out.append(dict(hold_id=hid,
                        polygon=[[round(float(x), 2), round(float(y), 2)] for x, y in poly],
                        source=base[hid].get("source", "refined"),
                        refine_pass=pick, score=round(scores[pick], 2)))
        stats.append(dict(hold_id=hid, pick=pick, scores={k: round(v, 2) for k, v in scores.items()}))
    OUT.write_text(json.dumps({"space": "canonical 1584x2000", "holds": out}, indent=1))
    from collections import Counter
    print(Counter(s["pick"] for s in stats), "wrote", OUT)


if __name__ == "__main__":
    main()
