# Outline detection, redesigned: ring-guided magnetic lasso

2 Dec 2026. Supersedes the outlining sections of `spraywall-plan.md`,
`spraywall-outlining-design.md`, `spraywall-outline-bakeoff.md`, `spraywall-variants.md` and
`spraywall-ensemble-report.md`. The old builds and their measurements are still on disk; this
document says which of them are valid and which are not.

Live: <http://192.168.0.76:8100/> — the **Lasso · ring-guided** wall is now the default outline,
the old build is the **cartoon (old build)** option, and the reference photo has both the clean
original and the old processed one.

---

## 1. The reference image was not the photograph

The largest single fault was found late: the reference the whole extraction had been reading,
`scratch/spraywall-v3/rectified_hi.png` and `projects/spraywall-dev/rectified.jpg` (both written
11:59-12:00), had been put through a "colour pass" that replaced hold interiors with flat cartoon
colour patches. It is not a photograph any more.

The evidence is unambiguous. The red hold beside hold 26 is a uniformly red plastic hold in the
original photo (`scratch/spraywall-research/img/wall.jpg`); in the reference image it is a disc of
flat pink/beige/red polygons. The yellow rings were not affected — they live in the annotated
image — but **every edge detector was seeing fake internal edges inside every hold**. That is what
pulled the ring-snap solver onto paint patches, and it inflated every edge-based audit score.

Fixed by rebuilding the reference from the original photograph with the stored homography and the
same grading, no recolouring, no inpainting:

```
scratch/lasso-v4/out/clean/clean_hi.png     3168 x 4000   detection space
scratch/lasso-v4/out/clean/clean_canon.jpg  1584 x 2000   app reference
scratch/lasso-v4/out/clean/clean_meta.json   hashes + grading parameters
```

`rectified_clean.jpg` in the app is a byte copy of `clean_canon.jpg`. The old flat-colour image is
kept as the second Reference option for comparison, and the review modal now uses the selected
reference, not a hard-coded path.

## 2. What the detector does now

The user's yellow rings are **guidance, not truth**: they circle the right hold but sit loosely
outside it (final outlines average 0.86 x the ring's area). Treating the ring as the shape makes
every hold fat, which is exactly what the first ring-snap attempt did. What worked for the user in
Photopea was a magnetic lasso with a few guidance clicks. This is that, automated
(`scratch/lasso-v4/core/magnet.py`):

1. **Guides** — every drawn ring recovered as a closed polygon: 447 holds, **438 from the actual
   ring stroke, 9 circle fallbacks** (`scratch/lasso-v4/guides.json`, `guides/REPORT.md`).
   Fragmented strokes are bridged, cream-hold false positives rejected, and the stroke centreline
   is recovered rather than its inner edge.
2. **Anchors** — 14 points sampled along the ring, each slid along the ring normal to the
   strongest local edge within `-0.30r .. +0.12r`. These are the "clicks".
3. **Livewire** — between consecutive anchors, an exact Dijkstra shortest path over an edge-cost
   image (multi-scale Lab gradient), constrained to a corridor around the ring. The path follows
   the real plastic/wall boundary and bridges weak evidence, which is why corners and gaps survive.
4. **Finish** — Douglas-Peucker at a hold-scaled tolerance plus one Chaikin pass; folds are
   detected and repaired, and a polygon that still collapses falls back to the user's guide shape
   rather than shipping a sliver.
5. **Per-hold selection** — the livewire outline and the existing build are both measured on the
   **clean photo** by the independent audit harness (`scratch/lasso-v4/eval/measure.py`); each
   hold takes the better one subject to a ring gate (centroid within 0.62 r, area within
   0.42-1.30 x the ring). Where neither passes the gate the guide is used and the hold is queued
   for review.

The audit harness is deliberately separate from the solver: it measures edge support, signed
normal offset, offset spread, two-sided contrast, area and centroid against the photo, and it is
what chose between candidates. The solver cannot grade itself.

## 3. Result

447 holds in `scratch/lasso-v4/out/fused_polygons.json`. The selection is not lasso-only: on the
clean photo the two earlier edge-following methods are strong candidates, so each hold takes the
best of **A (prompt consensus) 155, the new livewire 121, D (minimal closed path) 120, the existing
build 49**, with 1 guide fallback and 2 manual overrides (176, 211 — visibly worse than the old
build, so the old silhouette was restored inside the new build). Invalid candidates
(self-intersecting, tiny, outside the image) are excluded before selection, so the result has
**0 self-intersections** and no collapsed polygons. 20 holds are flagged `needs_review`: 11, 23,
48, 84, 176, 194, 211, 264, 272, 287, 314, 331, 351, 374, 391, 399, 403, 426, 431, 444.

The live build is 444 holds: **439 rebuilt, 2 locked holds copied byte-identically (91, 124), 3
held back** (89, 194, 314 are valid but below `rebuild_core`'s 40 px² minimum). Ids 445-447 exist
in the locators and guides but not in the current app data, so they are skipped rather than
invented.

Independent audit on the clean photo (`fail_score`, lower is better, same thresholds):

| set | p10 | p50 | mean | self-intersections |
|---|---|---|---|---|
| existing build (444) | 0.0 | 12.1 | 14.7 | 12 |
| livewire only (447) | 1.7 | 10.8 | 14.3 | 0 |
| **final selection (447)** | **0.0** | **1.25** | **4.8** | **0** |

The thresholds are deliberately strict and one of them is flagged in the audit report: the
offset-spread tolerance (1.5 px) sits inside the clean photo's own edge blur, so 124 of the final
447 still "fail" it even though they track the edge. The headline is not a claim of perfection; it
is that the same measuring code that scored the old build at 12.1 scores the selection at 1.25,
with 168 holds failing at least one threshold instead of 388, and zero invalid polygons instead of
12.

## 4. Shape polish and colour tone (second review round)

Two later asks: every hold's shape polished, and the colours taken back to the previous wall's
tone. Both are applied on top of the selection.

**Shape.** Each hold's boundary is sampled every ~1.5 canonical px; every sample slides along its
normal (up to 3.2 px) to the strongest local Lab step, the offset profile is median-smoothed along
the outline, and the result is simplified and lightly smoothed. A candidate is rejected if it
folds, moves more than the window, or changes area by more than 18%. A second pass with a 4 px
window is accepted only where the independent audit score improves, per hold. Measured on the
clean photo over all 444 holds: edge support p50 0.965 → 0.971 (mean 0.920 → 0.930), signed-offset
IQR mean 1.36 → 0.99 px, failure score mean 4.69 → 2.37, median 1.19 → 0.00, zero
self-intersections. Holds that were already correct stay within ~0.5 px (mean move p50 0.49 px).

A second, wider pass (4.5 and 5.5 px window) runs on the holds the audit still flags; 23 of 61
improved and were kept.

**Colour.** Photo colours were accurate but more vivid than the previous wall. The saturation
distribution of the raw build was histogram-matched to the old build's (median 0.273 → 0.270,
p95 0.84 → 0.64), keeping hue, lightness and every tone patch. `build_v4.py --sat-map
out/sat_map.json` applies it; `--sat 0.8` gives a flat alternative.

**Cleanliness.** The tone quantiser was turning bolt holes and dark dimples into dark "tone
patches", which read as dirt under the drawn bolt. Bolt holes are now masked in the crop before
colour estimation, patches smaller than 30 px2 or small dark blobs are dropped, and at most two
large tone patches survive per hold (plus distinctly hued inserts). Patches per hold: 1459 → 821.

## 5. Review round: missing holds and bolts

The user reviewed the first Lasso wall and named three issues: some holds missing, bolt holes
wrong or unnecessary, and a few shapes still off. The first two are fixed; the third is what the
hand-tracing pass (section 7) is for.

**Missing holds.** The old locator set mixed real holds with bolt-hole records. Three records were
phantoms: **161** and **351** were bolt circles on holds **446** and **447** (both real, both
ringed by the user, and both missing from the 444-hold build because `holds.json` had dropped ids
445-447); **257** was a washer on bare wall. Meanwhile five real holds were only ever drawn as
their own bolt: **49** (dark three-bolt hold), **89** (pale curved hold), **194** (white angular
hold), **209** (small pale triangle) and **314** (green hold). Fixes:

- 445 (the orange hold the user forgot to circle), 446 and 447 added — 445 from a hand guide on the
  photo, 446/447 rebuilt from the user's rings.
- 49, 89, 194, 209, 314 redrawn from the clean photo with the livewire solver.
- 161, 257, 351 removed from the wall; their ids live on only in the old build.
- Net: still **444 holds**. Every ringed hold now overlaps a drawn silhouette.

**Bolt holes.** The old build's bolts were carried over wholesale: 445 bolts on 423 holds, some on
bare plastic, many offset from the real fixing. They are now detected from the clean photograph:
seeded from the old positions, classified on 16 radial ring features (a logistic model fitted on
120 hand-labelled positions), nudged <=2 px, colour sampled from the washer annulus, and dropped
where no fixing is visible. Final: **279 bolts on 273 rebuilt holds** (the two locked holds keep theirs, so the wall shows 281
bolts on 275). The shipped
set is the detected 288 minus nine scan hits on printed logos and moulded dimples. Estimated
precision ~0.87 for the old-position set and ~0.85 for the scan additions; dark holds with
low-contrast washers still lose their bolt. See `scratch/lasso-v4/bolts/`.

## 5b. Targeted fixes from the user's review list

The user named 17 holds that were still not accurate. Each was inspected against the photo at
6-10x and re-derived, not merely smoothed:

| hold | what was wrong | fix | area (px2) |
|---|---|---|---|
| 116 | only the lower-right body drawn; upper-left lobe missing | livewire re-run from the ring | 1982 -> 2326 |
| 87 | right/top corner cut, outline slightly rotated | livewire re-run | 1154 -> 1164 |
| 363 | only the centre drawn; the moustache silhouette missing | hand trace + edge snap | 416 -> 720 |
| 307 | only the red half; the white top was outside | livewire re-run | 847 -> 1430 |
| 403 | left lobe clipped | livewire re-run | 1200 -> 1325 |
| 378 | left half only | livewire re-run | 390 -> 666 |
| 376 | roughly half the hold | livewire re-run | 953 -> 1412 |
| 428 | one lobe; second bolt outside the shape | livewire re-run | 491 -> 690 |
| 331 | partial | livewire re-run | 330 -> 391 |
| 282 | a sliver of the crescent | livewire re-run | 392 -> 424 |
| 111 | lower half only; upper-left lobe missing | HSV colour segmentation (yellow vs wall) | 640 -> 1433 |
| 130 | drawn as an egg; the hold is a rounded-square metal plate | hand trace + edge snap | 970 -> 814 |
| 98 | borders slightly cut | livewire re-run | 9365 -> 9446 |
| 49 | right lobe (with two of its three bolts) clipped | livewire re-run | 3868 -> 4040 |
| 79 | outline too large and offset; now the leaf's exact silhouette | HSV colour segmentation (green vs wall) | 3577 -> 3304 |
| 288 | half the crescent | livewire re-run | 722 -> 879 |
| 332 | lower-right lobe cut | livewire re-run | 1131 -> 1500 |

Tone patches were also simplified (Douglas-Peucker 2 px + one smooth pass), so the ornate holds
no longer carry texture-traced patch outlines - that is what made 130 and 49 look noisy.

## 6. What to look at

- The live page, outline dropdown: **Lasso · ring-guided** (new, default) against
  **cartoon (old build)**. The reference pane shows the clean original by default.
- `scratch/lasso-v4/out/build/wall_compare_1100.png` — whole wall, old vs new.
- `scratch/lasso-v4/out/build/contact_30.png` — photo | old | new per hold.
- The `needs_review` ids and quality flags in `build_stats.json`. The review flow now shows the
  clean photo, so verdicts are made against the real edges.

## 7. Known limits

- **No ground truth exists.** Every number above is agreement with the photo's edges, not against
  your judgement. The review queue is how that gets settled.
- The rings are loose by design; where a ring is far off the hold, the gate falls back to the guide
  shape and the hold is flagged. The polish pass cannot fix a hold whose boundary is genuinely
  ambiguous (very dark holds, macro holds split into fragments).
- Dark holds remain the hard case: the livewire needs an edge, and a black hold on a dark wall has
  one only intermittently.
- The existing build is still a candidate, so 49 holds keep the old silhouette (drawn with clean
  colours). That is deliberate — better than replacing a good outline with a worse one — but a
  review pass should reduce it over time. 122 holds are the new livewire shape; the rest come from
  the earlier edge-following methods that measure best on the clean photo.
- Bolt holes are detected from the photo, not physical truth: 162 holds show none, and a fixing
  hidden by shadow or wear is not invented. Tone quantisation can still smear on the textured
  photo (holds 48, 153, 159, 426 are known).

## 8. Reproduce

```bash
cd /data/home/Homelab
PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 scratch/lasso-v4/core/clean_source.py   # clean ref
PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 scratch/lasso-v4/core/magnet.py --all \
  --out scratch/lasso-v4/out/magnet_polygons.json                                            # livewire
PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 scratch/lasso-v4/core/fuse.py \
  --photo scratch/lasso-v4/out/clean/clean_hi.png \
  --cand magnet=scratch/lasso-v4/out/magnet_polygons.json \
  --cand current=projects/spraywall-dev/holds.json \
  --out scratch/lasso-v4/out/fused_polygons.json                                            # selection
PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 scratch/lasso-v4/core/refine_shapes.py --all \
  --out scratch/lasso-v4/out/refined_polygons.json                                           # polish
PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 scratch/lasso-v4/core/refine_gate.py     # audit gate
PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 scratch/lasso-v4/eval/measure.py \
  --polys scratch/lasso-v4/out/refined2_polygons.json \
  --photo scratch/lasso-v4/out/clean/clean_hi.png --out scratch/lasso-v4/eval/report_refined_clean
cd projects/spraywall-dev
PYTHONPATH=/tmp/svgrender /workspace/.venv/bin/python3 build_v4.py \
  --polys ../../scratch/lasso-v4/out/refined2_polygons.json \
  --bolts ../../scratch/lasso-v4/out/bolts_curated.json \
  --sat-map ../../scratch/lasso-v4/out/sat_map.json
```

Ring recovery: `scratch/lasso-v4/guides/` (`01_build_closeness.py`, `02_detect_rings.py`,
`03_assign_guides.py`, `ringlib.py`, `REPORT.md`).
