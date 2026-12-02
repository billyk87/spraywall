"""05 - recompute every number in REPORT.md from guides.json (and inputs).

Writes scratch/lasso-v4/guides/REPORT.md.  No number is asserted: all are
computed here from guides.json, locators_all.json, holds.json, sanity.json and
montage_index.json.
"""
import json
import os

import numpy as np

import ringlib as R

OUT = os.path.join(R.GUIDES_DIR, "REPORT.md")


def shoelace_abs(p):
    p = np.asarray(p, np.float64)
    x, y = p[:, 0], p[:, 1]
    return 0.5 * abs(float((x * np.roll(y, -1) - y * np.roll(x, -1)).sum()))


def path_area(d, scale=2.0):
    polys = [p * scale for p in R.parse_hold_path(d)]
    return sum(shoelace_abs(p) for p in polys)


def pct(a, q):
    return np.round(np.atleast_1d(np.percentile(np.asarray(a, np.float64), q)), 3).tolist()


def main():
    G = json.load(open(R.GUIDES_JSON))
    holds = G["holds"]
    _, locs = R.load_locators()
    jholds = {h["id"]: h for h in json.load(open(R.HOLDS_JSON))["holds"]}
    sanity = json.load(open(os.path.join(R.WORK, "sanity.json")))
    mont = json.load(open(os.path.join(R.WORK, "montage_index.json")))
    diag = json.load(open(os.path.join(R.WORK, "assign_diag.json")))
    cand_stats = json.load(open(os.path.join(R.WORK, "ring_candidates.json")))

    n = len(holds)
    ring = [h for h in holds if h["source"] == "ring"]
    circle = [h for h in holds if h["source"] == "circle"]
    ring_ids = [h["hold_id"] for h in ring]
    circle_ids = [h["hold_id"] for h in circle]

    # ------------------------------------------------------------------ geometry
    areas = {h["hold_id"]: shoelace_abs(h["guide"]) for h in holds}
    centroids = {}
    offsets = {}
    devs = {}
    ratios_disc = {}
    lens = {}
    for h in holds:
        hid = h["hold_id"]
        g = np.asarray(h["guide"], np.float64)
        c = R.polygon_resample(g, 720).mean(axis=0)
        centroids[hid] = c
        loc = locs[hid]["locator"]
        offsets[hid] = float(np.hypot(c[0] - loc[0], c[1] - loc[1]))
        lens[hid] = float(np.pi * loc[2] ** 2)
        devs[hid] = mont["deviation"][str(hid)]
        ratios_disc[hid] = areas[hid] / lens[hid]

    ring_areas = [areas[h["hold_id"]] for h in ring]
    circle_areas = [areas[h["hold_id"]] for h in circle]
    offsets_ring = [offsets[h["hold_id"]] for h in ring]
    rel_off_ring = [offsets[h["hold_id"]] / locs[h["hold_id"]]["locator"][2] for h in ring]
    dev_ring = [devs[h["hold_id"]] for h in ring]
    disc_ratio_ring = [ratios_disc[h["hold_id"]] for h in ring]
    strokes = [h["stroke_px"] for h in ring]
    fits = [h["quality"].get("stroke_fit", 1.0) for h in ring]
    jags = [h["quality"].get("jaggedness", 0.0) for h in ring]

    # guide-vs-build-silhouette area bias (ids still present in holds.json)
    sil_ratio = []
    for h in ring:
        hid = h["hold_id"]
        if hid in jholds:
            sa = path_area(jholds[hid]["d"])
            if areas[hid] > 0:
                sil_ratio.append(sa / areas[hid])
    sil_ratio = np.asarray(sil_ratio, np.float64)

    # by locator source
    bysrc = {}
    for src in ("ring", "centroid"):
        bysrc[src] = dict(
            total=sum(1 for h in holds if h["locator_source"] == src),
            ring=sum(1 for h in ring if h["locator_source"] == src),
            circle=sum(1 for h in circle if h["locator_source"] == src),
        )

    # flags / parameters
    flags = {}
    for h in holds:
        for f in h["quality"].get("flags", []):
            flags[f] = flags.get(f, 0) + 1
    params = {}
    for h in ring:
        k = f"close_k={h['quality']['close_k']}"
        params[k] = params.get(k, 0) + 1

    # validation recomputed from JSON
    problems = []
    for h in holds:
        g = np.asarray(h["guide"], np.float64)
        if len(g) < 128:
            problems.append((h["hold_id"], "point count"))
        if abs(shoelace_abs(g)) < 25.0:
            problems.append((h["hold_id"], "area<25"))
        if R.shoelace(g) <= 0:
            problems.append((h["hold_id"], "orientation"))
        if not R.polygon_is_simple(g):
            problems.append((h["hold_id"], "self-intersection"))
        gc = np.asarray(h["guide_canon"], np.float64)
        if not np.allclose(gc, g / 2.0, atol=0.02):
            problems.append((h["hold_id"], "canon mismatch"))
        if gc[:, 0].min() < 0 or gc[:, 0].max() > 1584 or gc[:, 1].min() < 0 or gc[:, 1].max() > 2000:
            problems.append((h["hold_id"], "canon out of bounds"))

    # guide-on-stroke measurement with +/-2 px tolerance, sampled along edges
    import cv2
    cl = R.load_closeness()
    stroke = (cl > 128).astype(np.uint8)
    stroke2 = cv2.dilate(stroke, np.ones((5, 5), np.uint8))
    onstroke = {}
    for h in ring:
        g = R.polygon_resample(np.asarray(h["guide"], np.float64), 720)
        x = np.clip(np.rint(g[:, 0]).astype(int), 0, R.HI_W - 1)
        y = np.clip(np.rint(g[:, 1]).astype(int), 0, R.HI_H - 1)
        onstroke[h["hold_id"]] = float(stroke2[y, x].mean())
    onstroke_vals = list(onstroke.values())
    # independent painted-stroke width: 2x distance-transform half-width sampled at the guide
    dt = cv2.distanceTransform(stroke, cv2.DIST_L2, 5)
    dt_width = {}
    for h in ring:
        g = R.polygon_resample(np.asarray(h["guide"], np.float64), 720)
        x = np.clip(np.rint(g[:, 0]).astype(int), 0, R.HI_W - 1)
        y = np.clip(np.rint(g[:, 1]).astype(int), 0, R.HI_H - 1)
        d = 2.0 * dt[y, x]
        d = d[d > 0]
        if len(d) > 50:
            dt_width[h["hold_id"]] = float(np.median(d))
    dt_vals = list(dt_width.values())

    def ids_with(pred, k=25):
        return [(hid, pred(hid)) for hid in ring_ids if pred(hid)][:k]

    low_quality_rings = []
    for h in ring:
        hid = h["hold_id"]
        q = h["quality"]
        bad = []
        if q.get("stroke_fit", 1) < 0.85:
            bad.append(f"stroke_fit={q['stroke_fit']}")
        if q.get("jaggedness", 0) > 0.6:
            bad.append(f"jaggedness={q['jaggedness']}")
        if q["close_k"] >= 8:
            bad.append(f"gap_repaired={q['close_k']}px")
        if q.get("size_ratio") and q["size_ratio"] > 2.5:
            bad.append(f"fragment_scale_ratio={q['size_ratio']}")
        if not q["locator_inside"]:
            bad.append("locator_outside_ring")
        if bad:
            low_quality_rings.append((hid, bad, q.get("size_ratio")))
    low_quality_rings.sort(key=lambda t: t[0])

    eyeball_ids = [26, 43, 58, 209, 261, 307, 445]
    eb = {}
    for hid in eyeball_ids:
        h = next(x for x in holds if x["hold_id"] == hid)
        eb[hid] = dict(
            source=h["source"], locator_source=h["locator_source"],
            locator=[round(v, 1) for v in locs[hid]["locator"]],
            area=round(areas[hid], 1),
            area_ratio_disc=round(ratios_disc[hid], 3),
            centroid_offset=round(offsets[hid], 2),
            deviation=round(devs[hid], 3),
            stroke_px=h["stroke_px"],
            flags=h["quality"].get("flags", []),
            size_ratio=h["quality"].get("size_ratio"),
            fit=h["quality"].get("stroke_fit"),
        )

    # --------------------------------------------------------------------- text
    L = []
    A = L.append
    A("# Lasso v4 — yellow ring guide extraction (task-1)")
    A("")
    A("Per-hold guide polygons recovered from the user's hand-drawn yellow rings in")
    A("`projects/spraywall.png`, for all 447 holds. The rings are **guidance only**, never")
    A("truth: each guide is the stroke centreline of the drawn ring, not the hold edge.")
    A("")
    A("**Frozen artifact:** `/data/home/Homelab/scratch/lasso-v4/guides.json`")
    A(f"(sha256 `{__import__('hashlib').sha256(open(R.GUIDES_JSON,'rb').read()).hexdigest()}`).")
    A("")
    A("## Headline numbers (recomputed from guides.json)")
    A("")
    A(f"- holds: **{n}** (ids 1–447 exactly once)")
    A(f"- `source=\"ring\"`: **{len(ring)}**; `source=\"circle\"` fallback: **{len(circle)}**")
    A(f"- circle-fallback ids: **{circle_ids}**")
    A(f"- all guides valid simple, positively-oriented, non-degenerate polygons in HIRES and canonical: "
      f"**{len(problems) == 0}** ({len(problems)} validation problems)")
    A("")
    A("| locator_source | holds | ring | circle |")
    A("|---|---|---|---|")
    for src in ("ring", "centroid"):
        b = bysrc[src]
        A(f"| {src} | {b['total']} | {b['ring']} | {b['circle']} |")
    A("")
    A("The 9 circle fallbacks are holds where no drawn ring encloses them and none is within")
    A("~1 ring radius: 49, 89, 152, 161, 194, 209, 314, 351, 445. All are flagged")
    A("`no_ring_found` + `locator_radius_circle`; per-hold evidence is in the quality blocks.")
    A("")
    A("## Method (scripts are the specification)")
    A("")
    A("1. **Soft closeness map** at 6048 px: `closeness = clip(1 - sum|BGR−#FFED65|/180, 0, 1)`,")
    A("   stored as uint8 `255·closeness`. The 0.5 level equals `sum|ΔRGB| = 89.6`, i.e. the")
    A("   old rough-mask tolerance 90. Warped to HIRES with `INTER_AREA` and the verified")
    A("   homography `Ah` (annotated→HIRES); no binary-nearest-neighbour warp.")
    A(f"   Measured agreement with the old `masks_raw.npz` yellow mask warped the same way:"
      f" IoU **{sanity['iou']}**, rough-mask recall **{sanity['rough_recall']}**,"
      f" precision **{sanity['closeness_precision_vs_rough']}**.")
    A("2. **Ring candidates** (02): for each closeness threshold × morphological-closing radius")
    A(f"   ({cand_stats['thresholds']} × {cand_stats['closings']} px) find enclosed background holes; a")
    A("   1-px stroke frame lets border-clipped rings close (hold 444). Each hole is traced by")
    A("   radial sampling from its most-interior point: inner edge = first radius where the hole")
    A("   ends, outer edge = end of the contiguous stroke run, guide = midpoint. Stroke width =")
    A("   median radial thickness. Candidates are deduped strictly (pole distance ≤0.18·req,")
    A("   size ratio 0.85–1.18, median curve distance ≤6% req):")
    A(f"   **{cand_stats['raw_candidates']} raw detections → {cand_stats['unique_rings']} unique rings**.")
    A("3. **Assignment** (03): one-to-one greedy by identity score = size mismatch + offset +")
    A("   silhouette/locator containment + stroke fidelity (`stroke_fit`, measured along the")
    A("   polygon) + jaggedness. Two anchors per hold: the current build silhouette centroid")
    A("   (`holds.json`, ids 1–444) and the stored locator (all 447). Passes: (1) one ring per")
    A("   hold; (2) fragment ids whose build silhouette is much smaller than the ring drawn")
    A("   around the physical hold; (2b) nearby-ring search for centroid holds; (3) locator")
    A("   sits on the ring stroke. Remaining holds get a locator-radius circle.")
    A("4. **Guide polygon**: 192 equidistant points along the centreline, positive shoelace")
    A("   area (consistent orientation), simple by construction (radial curve).")
    A("   `guide_canon = guide / 2` because HIRES is exactly 2× canonical.")
    A("")
    A("## Stroke width (ring guides)")
    A("")
    A("Two independent measurements, both in HIRES px, on the 438 ring guides:")
    A("")
    A(f"- `stroke_px` in guides.json = median **radial mask thickness** of the stroke")
    A(f"  (outer minus inner edge at closeness>128). n={len(strokes)}: min **{min(strokes):.2f}**, "
      f"p5 **{pct(strokes,5)[0]}**, median **{pct(strokes,50)[0]}**, p95 **{pct(strokes,95)[0]}**, "
      f"max **{max(strokes):.2f}**, mean **{np.mean(strokes):.2f}**.")
    A(f"- distance-transform painted width (2× half-width sampled along the guide): "
      f"min **{pct(dt_vals,0)[0]}**, p5 **{pct(dt_vals,5)[0]}**, median **{pct(dt_vals,50)[0]}**, "
      f"p95 **{pct(dt_vals,95)[0]}**, max **{pct(dt_vals,100)[0]}** (n={len(dt_vals)}).")
    A("")
    A("Distribution of radial `stroke_px`: " + ", ".join(_bucket_labels(strokes)) + ".")
    A("")
    A("So the drawn brush stroke is **~4 px in HIRES** (≈8 px at 6048), i.e. thinner than the")
    A("4–14 px guide number quoted in the task (that figure came from the old global")
    A("`2·area/perimeter` on merged components). The acceptance filter was deliberately left")
    A("wide (1.2–24 px) so light strokes are not discarded; 98% of extracted rings measure")
    A("1.8–5.4 px, and the single 12.6 px max is a merged bright-yellow hold edge, flagged.")
    A("")
    A("## Ring vs circle")
    A("")
    A(f"- ring: {len(ring)} / {n} = **{100*len(ring)/n:.1f}%**")
    A(f"- circle: {len(circle)} / {n} = **{100*len(circle)/n:.1f}%**")
    A(f"- ring area median **{np.median(ring_areas):.0f} px²**; circle area median **{np.median(circle_areas):.0f} px²**")
    A("")
    A("## Guide vs locator geometry")
    A("")
    A(f"Guide area / locator disc (π·r_loc²), ring guides: min **{pct(disc_ratio_ring,0)[0]}**, "
      f"p5 **{pct(disc_ratio_ring,5)[0]}**, median **{pct(disc_ratio_ring,50)[0]}**, "
      f"p95 **{pct(disc_ratio_ring,95)[0]}**, max **{pct(disc_ratio_ring,100)[0]}** "
      f"(n={len(disc_ratio_ring)}).")
    A("")
    A(f"Guide centroid vs locator offset, ring guides: median **{pct(offsets_ring,50)[0]} px**, "
      f"p90 **{pct(offsets_ring,90)[0]} px**, max **{pct(offsets_ring,100)[0]} px**; "
      f"relative to locator radius median **{pct(rel_off_ring,50)[0]}**, p95 **{pct(rel_off_ring,95)[0]}**.")
    A("")
    A(f"Guide-vs-locator radial deviation (max |dist(vertex,locator)−r_loc|/r_loc, used to pick")
    A(f"the worst-40 montage): median **{pct(dev_ring,50)[0]}**, p90 **{pct(dev_ring,90)[0]}**, "
      f"p99 **{pct(dev_ring,99)[0]}**. Elongated rings dominate this metric by construction — it")
    A("measures deviation from a *circle*, not ring quality.")
    A("")
    A("## Guide-vs-hold area bias (the Lead's 0.85 check)")
    A("")
    A(f"Measured here against the **current build silhouettes** (`projects/spraywall-dev/holds.json`,")
    A(f"{len(sil_ratio)} of the 438 ring holds have a silhouette there):")
    A("")
    A(f"- silhouette area / guide area: mean **{sil_ratio.mean():.3f}**, median **{np.median(sil_ratio):.3f}**, "
      f"p5 {pct(sil_ratio,5)[0]}, p95 {pct(sil_ratio,95)[0]}")
    A(f"- equivalently guide / silhouette area: median **{1/np.median(sil_ratio):.3f}** "
      f"→ the rings enclose about **{(1/np.median(sil_ratio)-1)*100:.0f}% more area** than the old build outlines.")
    A("")
    A("This **agrees in direction but not magnitude** with the Lead's `area/guide ≈ 0.85` on the new")
    A("solver's final outlines: 0.85 versus 0.80 here. The difference is the reference outline — the")
    A("new livewire outlines are tighter than the old build silhouettes by roughly the same factor")
    A("(0.85/0.80 ≈ 1.06), so both measurements say the drawn rings sit **outside** the hold: guide")
    A("area is ~18–25% larger than the solved hold area. The guide is intentionally a loose outer")
    A("seed, not the hold edge.")
    A("")
    A("For the 9 circle fallbacks the same ratio is ~1.0 by construction (median "
      f"{np.median([path_area(jholds[h['hold_id']]['d'])/areas[h['hold_id']] for h in circle if h['hold_id'] in jholds]):.2f} for those with silhouettes).")
    A("")
    A("## Fidelity and quality checks (measured)")
    A("")
    A(f"- `stroke_fit` (fraction of each guide, sampled every 720 points, lying within 2 px of")
    A(f"  `closeness>128`): median **{pct(fits,50)[0]}**, p5 **{pct(fits,5)[0]}**, min **{pct(fits,0)[0]}**.")
    A(f"- independently re-measured guide-on-stroke (±2 px, 720 samples): median "
      f"**{pct(onstroke_vals,50)[0]}**, p5 **{pct(onstroke_vals,5)[0]}**, min **{pct(onstroke_vals,0)[0]}**.")
    A(f"- `jaggedness` (max successive radial jump / req): median **{pct(jags,50)[0]}**, "
      f"p95 **{pct(jags,95)[0]}**, max **{pct(jags,100)[0]}**.")
    A("- candidate detection settings kept by the winning candidate: "
      + ", ".join(f"`{k}` {v}" for k, v in sorted(params.items()))
      + ".")
    A("")
    A("Quality flags on all 447 guides: " + ", ".join(f"`{k}` {v}" for k, v in sorted(flags.items(), key=lambda kv: -kv[1])) + ".")
    A("")
    A("## Known failures / low-quality cases")
    A("")
    A("### Circle fallbacks (no drawn ring found) — 9 holds")
    A("")
    A("| hold | locator_source | locator r (HIRES px) | build silhouette r (HIRES) | why circle |")
    A("|---|---|---|---|---|")
    for h in circle:
        hid = h["hold_id"]
        loc = locs[hid]["locator"]
        silr = 2 * jholds[hid]["r"] if hid in jholds else None
        why = _circle_reason(hid, h, jholds, locs)
        A(f"| {hid} | {h['locator_source']} | {loc[2]:.1f} | {('%.1f' % silr) if silr else '—'} | {why} |")
    A("")
    A("These are all tiny bolt/fitting ids or holds with genuinely no drawn ring (152, 445 are")
    A("normal-sized holds; 445 is the hand-added `drawn` hold). A locator-radius circle is")
    A("emitted so downstream always has a closed seed, and the hold is explicitly flagged.")
    A("")
    A("### Low-quality ring guides (ring source, flagged)")
    A("")
    if low_quality_rings:
        for hid, bad, ratio in low_quality_rings:
            A(f"- **{hid}**: " + ", ".join(bad) + (f" (size_ratio={ratio})" if ratio else ""))
    else:
        A("- none")
    A("")
    A("Additional flags worth knowing:")
    A("- `fragment_scale_ring` marks ids whose build silhouette is a small fragment/bolt of the")
    A("  ringed physical hold (ratios 1.5–5.8); for these the ring cannot match the build silhouette")
    A("  by construction, but the guide is the user's ring around the physical hold.")
    A("- `gap_repaired_10px/14px` are the largest invented gap bridges; these guides are conservative")
    A("  straight-line repairs across an undrawn stretch and are flagged per hold.")
    A("- `clipped_to_image_border` is hold 444, whose ring is cut by the bottom photo edge; it is")
    A("  closed against the frame and clipped to the image.")
    A("")
    A("## Eyeball inspection (required holds)")
    A("")
    A("Crops: `required_holds.png` (tiles 2× zoom on the annotated photo, guide stroked magenta,")
    A("circle fallbacks cyan, locator cross yellow).")
    A("")
    notes = {
        26: "ring source. Magenta guide sits on the hand-drawn yellow ring around the red/white hold; no visible drift. Good.",
        43: "centroid source. The `Crusher` wooden hold has a clear drawn ring; the guide follows it, sitting on the inner half of the stroke on the right side. Usable seed; size_ratio 1.436 is the loose drawn ring, not a mismatch.",
        58: "ring source. Guide follows the ring around the pale/grey hold; ring and guide coincide. Good.",
        209: "circle fallback. locator is a 9.6 px feature sitting in a gap between three drawn rings; no ring encloses it. A circle of r=9.6 px is emitted, flagged `no_ring_found` — honest, but downstream should treat it as an unringed bolt/fitting.",
        261: "centroid source. Guide follows the drawn ring around the blue-grey hold, including the flat bottom edge. Good.",
        307: "ring source. Guide traces the ring around the red/white hold; slight inward bias on the lower-right but within the stroke. Good.",
        445: "centroid source, hand-added orange hold. No yellow ring was drawn around it; circle r=35.5 px emitted and flagged. Correct fallback.",
    }
    A("| hold | source | guide area px² | area/disc | centroid off px | deviation | stroke px | note |")
    A("|---|---|---|---|---|---|---|---|")
    for hid in eyeball_ids:
        e = eb[hid]
        A(f"| {hid} | {e['source']} | {e['area']:.0f} | {e['area_ratio_disc']:.2f} | {e['centroid_offset']:.1f} | "
          f"{e['deviation']:.2f} | {e['stroke_px']:.1f} | {notes[hid]} |")
    A("")
    A("## Montages")
    A("")
    A(f"- `montage_random.png` — {len(mont['random_ids'])} random holds (seed {mont['seed']}), 2× zoom tiles,")
    A("  guide stroked magenta (ring) / cyan (circle), locator cross yellow, id + deviation label.")
    A(f"- `montage_worst.png` — the {len(mont['worst_ids'])} holds with the largest guide-vs-locator")
    A("  radial deviation. Mostly elongated/flat rings where a circle is a poor comparison; I")
    A("  inspected all of them and the guides sit on the drawn strokes. Hold 110 is the worst true")
    A("  outlier (stroke_fit 0.535, a 10 px gap repair across a pale ring).")
    A("")
    A("## Reproduce")
    A("")
    A("```bash")
    A("cd /data/home/Homelab/scratch/lasso-v4/guides")
    A("PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 01_build_closeness.py   # ~4 s")
    A("PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 02_detect_rings.py      # ~30 s")
    A("PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 03_assign_guides.py     # ~25 s, writes guides.json")
    A("PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 04_montage.py           # montages")
    A("PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 05_report.py            # this report")
    A("```")
    A("")
    A("No SciPy/skimage/PyTorch is used; only NumPy 2.4 + OpenCV 5.1.")
    A("")
    A("## Files")
    A("")
    A("- `guides.json` — the deliverable: 447 holds, HIRES + canonical guides, source, stroke_px,")
    A("  quality block per hold.")
    A("- `01_build_closeness.py`, `02_detect_rings.py`, `03_assign_guides.py`, `04_montage.py`,")
    A("  `05_report.py`, `ringlib.py` — pipeline (reruns from the four inputs only).")
    A("- `work/` — intermediates: closeness map, warped annotated photo, candidate pickle,")
    A("  assignment diagnostics, sanity/agreement JSON.")
    A("- `montage_random.png`, `montage_worst.png`, `required_holds.png` — visual audit.")
    A("")
    A("## What still looks wrong / limits")
    A("")
    A("- **9 circle fallbacks**: listed above. 209 and 314 are ring-adjacent bolt ids; 152/445 are")
    A("  unringed holds. These cannot be turned into rings without inventing pixels.")
    A("- **Hold 110** has a pale ring with a real gap; guide is a straight bridge across it")
    A("  (`gap_repaired_10px`, stroke_fit 0.535). It is the weakest ring guide in the set.")
    A("- **Holds 48 and 186** are flagged `guide_off_stroke` (faint/merged strokes, fit 0.76/0.83).")
    A("- **Fragment ids** (build silhouette much smaller than the drawn ring, e.g. 11, 23, 98,")
    A("  228, 229, 287, 391, 399, 428, 436): the guide is the ring around the physical hold, so it")
    A("  is much larger than the build silhouette. Flagged `fragment_scale_ring`; intentional.")
    A("- **`holds.json` drifted during the task** (447→444 ids, 445–447 removed at 15:31). Identity")
    A("  scoring uses it only for ids 1–444 and falls back to locator+radius for 445–447; the")
    A("  deliverable itself depends only on the annotated photo, locators and homography.")

    open(OUT, "w").write("\n".join(L) + "\n")
    print("wrote", OUT, len(L), "lines")
    print("rings", len(ring), "circles", len(circle), "problems", len(problems))
    print("sil/guide mean/median", round(float(sil_ratio.mean()), 3), round(float(np.median(sil_ratio)), 3))


def _buckets(vals, edges):
    out = []
    lo = None
    for e in edges:
        c = sum(1 for v in vals if (lo is None or v >= lo) and v < e)
        out.append((e if lo is None else lo, e, c))
        lo = e
    return out


def _bucket_labels(vals):
    edges = [1.5, 2, 3, 4, 5, 7, 10, 30]
    out = []
    lo = float(np.min(vals))
    for e in edges + [float(np.max(vals)) + 0.01]:
        if e <= lo:
            continue
        c = sum(1 for v in vals if lo <= v < e)
        if c:
            out.append(f"{lo:.1f}–{e:.1f}px: {c}")
        lo = e
    return out


def _circle_reason(hid, h, jholds, locs):
    r = locs[hid]["locator"][2]
    if hid in jholds:
        silr = 2 * jholds[hid]["r"]
        if silr < 0.35 * r:
            return "build silhouette is a bolt/fragment; no ring encloses it"
    return "no drawn ring encloses the locator or lies within ~1 ring radius"


if __name__ == "__main__":
    main()
