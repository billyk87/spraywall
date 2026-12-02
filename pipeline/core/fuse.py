"""Per-hold outline selection, measured on the CLEAN photo.

Candidates (each a polygon set that covers the wall) are scored per hold with the
independent audit harness, then the best candidate that passes the ring gate is
chosen. The ring gate stops a candidate from being selected when its centroid has
drifted off the hold the ring marks, or when its area is wildly different from the
ring's; within the gate the photo evidence decides.

The scoring photo must be the clean original (out/clean/clean_hi.png). Scoring on
the colour-passed reference flatters any outline that follows the fake cartoon
patches inside holds.

    PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 fuse.py \
      --photo ../out/clean/clean_hi.png \
      --cand magnet=../out/lasso_polygons.json \
      --cand current=../../../projects/spraywall-dev/holds.json \
      --out ../out/fused_polygons.json
"""
import argparse
import importlib.util
import json
import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path("/data/home/Homelab")
HERE = Path(__file__).resolve().parent
MEASURE = ROOT / "scratch/lasso-v4/eval/measure.py"
GUIDES = ROOT / "scratch/lasso-v4/guides.json"
LOCATORS = ROOT / "scratch/outline-research/locators_all.json"
CLEAN_HI = ROOT / "scratch/lasso-v4/out/clean/clean_hi.png"

CENTROID_GATE_R = 0.62
AREA_GATE = (0.42, 1.30)
REVIEW_SCORE = 25.0


def load_measure():
    spec = importlib.util.spec_from_file_location("audit_measure", MEASURE)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["audit_measure"] = mod
    spec.loader.exec_module(mod)
    return mod


def _parse_svg(d):
    nums = [float(v) for v in __import__("re").findall(r"[-0-9.]+", d)]
    pts = [[nums[i], nums[i + 1]] for i in range(0, len(nums) - 1, 2)]
    return np.array(pts, np.float64) if len(pts) >= 3 else None


def load_poly_set(path):
    """list / {holds:[{hold_id,polygon}]} / holds.json / agent results"""
    raw = json.loads(Path(path).read_text())
    out = {}
    if isinstance(raw, dict) and "holds" in raw:
        for h in raw["holds"]:
            if "polygon" in h and len(h.get("polygon") or []) >= 3:
                out[int(h["hold_id"])] = np.array(h["polygon"], np.float64)
            elif "d" in h:
                poly = _parse_svg(h["d"])
                if poly is not None:
                    out[int(h["id"])] = poly
    elif isinstance(raw, dict) and "results" in raw:
        for r in raw["results"]:
            if r.get("abstain_flag"):
                continue
            poly = r.get("predicted_polygon")
            if poly and len(poly) >= 3:
                out[int(r["hold_id"])] = np.array(poly, np.float64)
    elif isinstance(raw, list):
        for r in raw:
            if len(r.get("polygon") or []) >= 3:
                out[int(r["hold_id"])] = np.array(r["polygon"], np.float64)
    return out


def poly_area(p):
    x, y = p[:, 0], p[:, 1]
    return 0.5 * abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))


def poly_centroid(p):
    x, y = p[:, 0], p[:, 1]
    cr = x * np.roll(y, -1) - np.roll(x, -1) * y
    a = cr.sum() / 2.0
    if abs(a) < 1e-9:
        return p.mean(0)
    return np.array([((x + np.roll(x, -1)) * cr).sum() / (6 * a),
                     ((y + np.roll(y, -1)) * cr).sum() / (6 * a)])


def parse_cands(items):
    cands = {}
    for item in items:
        name, _, path = item.partition("=")
        if not path:
            raise SystemExit(f"--cand needs name=path, got {item!r}")
        cands[name] = load_poly_set(path)
        print(f"candidate {name}: {len(cands[name])} polygons from {path}")
    return cands


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--photo", default=str(CLEAN_HI))
    ap.add_argument("--cand", action="append", required=True)
    ap.add_argument("--out", default=str(ROOT / "scratch/lasso-v4/out/fused_polygons.json"))
    ap.add_argument("--report", default=str(ROOT / "scratch/lasso-v4/out/fuse_report.md"))
    ap.add_argument("--prefer", default="magnet",
                    help="candidate that wins ties/near-ties (within --prefer-margin)")
    ap.add_argument("--prefer-margin", type=float, default=2.0)
    args = ap.parse_args(argv)

    M = load_measure()
    photo = M.Photo(Path(args.photo))
    locs = M.load_locators(LOCATORS)
    guides = {}
    if GUIDES.exists():
        guides = {int(h["hold_id"]): np.array(h["guide_canon"], np.float64)
                  for h in json.loads(GUIDES.read_text())["holds"]
                  if len(h.get("guide_canon") or []) >= 3}
    cands = parse_cands(args.cand)

    ids = sorted(set(locs) | set().union(*[set(c) for c in cands.values()]))
    rows = []
    source_counts = {}
    for hid in ids:
        loc = locs.get(hid)
        if loc is None:
            continue
        guide = guides.get(hid)
        if guide is not None:
            gc, ga = poly_centroid(guide), poly_area(guide)
        else:
            gc = np.array([loc["cx"], loc["cy"]])
            ga = math.pi * loc["r"] ** 2

        scored = {}
        for name, polys in cands.items():
            poly = polys.get(hid)
            if poly is None:
                continue
            try:
                m = M.measure_hold(photo, hid, poly, loc)
                score, comps, fails = M.failure_score(m)
            except Exception:                    # noqa: BLE001
                continue
            # an invalid polygon is never selected, whatever it scores
            if (m.get("self_intersections", 0) > 0 or m.get("tiny")
                    or m.get("outside_image")):
                continue
            c = poly_centroid(poly)
            dist = float(np.hypot(*(c - gc)) / max(loc["r"], 1e-6))
            ratio = poly_area(poly) / max(ga, 1e-6)
            scored[name] = dict(poly=poly, score=float(score), dist=dist, ratio=float(ratio),
                                gate=bool(dist <= CENTROID_GATE_R
                                          and AREA_GATE[0] <= ratio <= AREA_GATE[1]),
                                fails=fails)
        if not scored:
            continue
        gated = {k: v for k, v in scored.items() if v["gate"]}
        forced = False
        if not gated:
            # nothing fits the ring: use the user's own guide shape rather than the
            # least-bad wild polygon, and send it to review
            if guide is not None:
                scored["guide"] = dict(poly=guide, score=REVIEW_SCORE, dist=0.0,
                                       ratio=1.0, gate=True, fails=["fallback_guide"])
                gated = {"guide": scored["guide"]}
            else:
                gated = scored
            forced = True
        pick = min(gated, key=lambda k: gated[k]["score"])
        best = gated[pick]["score"]
        if (not forced and args.prefer in gated
                and gated[args.prefer]["score"] <= best + args.prefer_margin):
            pick = args.prefer
        chosen = gated[pick]
        source_counts[pick] = source_counts.get(pick, 0) + 1
        rows.append(dict(
            hold_id=hid,
            polygon=[[round(float(x), 2), round(float(y), 2)] for x, y in chosen["poly"]],
            source=pick,
            score=round(chosen["score"], 2),
            centroid_gate_dist=round(chosen["dist"], 3),
            area_vs_guide=round(chosen["ratio"], 3),
            needs_review=bool(chosen["score"] >= REVIEW_SCORE or forced),
            options={k: round(v["score"], 1) for k, v in scored.items()},
        ))

    out = dict(space="canonical 1584x2000",
               photo=str(args.photo),
               note="per-hold selection from candidates, scored on the clean photo",
               holds=rows)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, indent=1))

    scores = np.array([r["score"] for r in rows])
    lines = ["# Per-hold outline selection", "",
             f"holds: **{len(rows)}**  ·  photo: `{args.photo}`", "",
             "sources: " + ", ".join(f"{k} {v}" for k, v in
                                     sorted(source_counts.items(), key=lambda t: -t[1])), "",
             "| metric | p10 | p50 | p90 |", "|---|---|---|---|",
             f"| score | {np.percentile(scores,10):.1f} | {np.median(scores):.1f} | "
             f"{np.percentile(scores,90):.1f} |", "",
             f"needs review (score >= {REVIEW_SCORE}): "
             f"**{sum(r['needs_review'] for r in rows)}**", "",
             "## Worst 30", "", "| id | source | score | options |", "|---|---|---|---|"]
    for r in sorted(rows, key=lambda r: -r["score"])[:30]:
        lines.append(f"| {r['hold_id']} | {r['source']} | {r['score']:.1f} | {r['options']} |")
    Path(args.report).write_text("\n".join(lines) + "\n")
    print(f"fused {len(rows)} -> {args.out}")
    print("sources", source_counts)
    print(f"score p50 {np.median(scores):.1f} p90 {np.percentile(scores,90):.1f} "
          f"review {sum(r['needs_review'] for r in rows)}")


if __name__ == "__main__":
    main()
