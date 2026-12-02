# Outline audit — `sam2`

* polygon set: `out/sam_polygons.json`  
  sha256(canonical polygons): `7f6856cea23ea077`, snapshot `polys_snapshot.json`
* source file last modified: 2026-12-02T19:45:26 (241929 bytes)
* reference image: `out/clean/clean_hi.png (rebuilt by core/clean_source.py; sha matches clean_meta)`  
  sha256 `73296d5601dfae1f`
* threshold calibration: `eval/calibration.json`
* measured holds: **444**
* coverage: **444 / 444** locator holds measured; 2 polygon ids with no locator (ignored)  — gaps are reported, never invented
* locators: `scratch/outline-research/locators_all.json`
* generated: 2026-12-02 19:46:37, run time 4s

Everything is measured at HIRES and reported in **canonical px** (1584x2000). Positive signed offset means the outline lies **outside** the measured edge.

## Headline

| metric | mean | p05 | p50 | p95 |
|---|---|---|---|---|
| `edge_support` | 0.953 | 0.776 | 1.000 | 1.000 |
| `grad_peak_mean_norm` | 2.13 | 1.18 | 1.97 | 3.71 |
| `offset_median` | 0.03 | -0.25 | 0.00 | 0.49 |
| `offset_iqr` | 0.75 | 0.37 | 0.62 | 1.65 |
| `offset_valid_frac` | 0.96 | 0.83 | 1.00 | 1.00 |
| `pct_outline_inside` | 0.46 | 0.17 | 0.47 | 0.71 |
| `pct_outline_outside` | 0.47 | 0.24 | 0.45 | 0.79 |
| `contrast_dE_median` | 45.0 | 20.9 | 44.9 | 67.9 |
| `area_ratio_guide` | 0.85 | 0.53 | 0.86 | 1.07 |
| `area_ratio_locator` | 0.85 | 0.53 | 0.86 | 1.07 |
| `centroid_offset_over_r` | 0.137 | 0.030 | 0.122 | 0.319 |
| `fail_score` | 1.4 | 0.0 | 0.0 | 9.2 |

54 of 444 holds fail at least one test; 3 fail three or more. Score exactly 0: 281.

## How to read the metrics

| metric | good | definition |
|---|---|---|
| `edge_support` | → 1 | fraction of boundary samples (one every 2 canonical px) whose max multi-scale Lab gradient within ±1.5 px of the outline is a *strong* edge (see threshold argument) |
| `grad_peak_mean_norm` | ↑ | mean boundary gradient / 90th-percentile gradient in the hold's 2.5 r ROI |
| `offset_median` | → 0 | median signed normal distance to the nearest strong edge; + = outline outside the edge. Displacement recovery is calibrated in `calibration.json` and tabulated below |
| `offset_iqr` | ↓ | spread (p75−p25) of that per-sample signed offset: does the outline follow one edge or wander between edges |
| `offset_valid_frac` | → 1 | fraction of samples with any strong edge in the ±3 px offset window; the rest are censored |
| `edge_peak_ratio_median` | → 1 | median(strongest gradient within ±1.5 px / strongest within ±3 px). 1.0 means the outline sits on the dominant local edge; lower means a stronger edge exists nearby. Diagnostic, largely redundant with support |
| `contrast_dE_median` | ↑ | median CIELAB ΔE76 between 2 px inside and 2 px outside the boundary |
| `roughness_ratio` | — | median 5x5 L-std outside / inside. Reported for completeness; the expected >1 direction is **contradicted by this photo** (see Limitations) |
| `area_ratio_locator` | ~1 | outline area / (π r_locator²). Ring locators are routinely larger than the hold, so do not over-read this |
| `centroid_offset_over_r` | ↓ | outline centroid offset from the locator centre / locator radius |
| `area_ratio_guide` | ~1 | outline area / ring-guide area (`guides.json`); guides are rough guidance, not truth |
| `iou_guide` | ↑ | IoU with the ring-guide polygon; agreement only, not accuracy |


## Failure thresholds and counts

| test | pass rule | failing | share | why this rule |
|---|---|---|---|---|
| edge support | `edge_support` >= 0.75 | 18 / 444 (4%) | calibration on this image: a 2 px displacement leaves support at 0.90, 3 px at 0.69; the rule is a gross-failure gate |
| offset bias | `abs(offset_median)` <= 1.2 px | 6 / 444 (1%) | on this image the recovery error at zero displacement spans 0.62 px (p10–p90); 1.2 px also sits below this image's ~2 px edge blur |
| offset spread | `offset_iqr` <= 1.5 px | 30 / 444 (7%) | the best-measured reference outlines have IQR p50 1.29 / p90 2.00 px; above that the boundary alternates between different edges |
| contrast | `contrast_dE_median` >= 3.0 dE | 0 / 444 (0%) | below ~3 dE the silhouette is at the just-noticeable limit; no claim can be made about it |
| area | `area_ratio_locator` in [0.35, 2.50] | 1 / 444 (0%) | catches collapsed or exploded polygons; generous because ring locators are rough |
| centroid | `centroid_offset_over_r` <= 0.35 | 11 / 444 (2%) | gross drift off the locator; the locator is not truth, so this is a weak prior |
| self-intersection | `self_intersections` == 0 | 0 / 444 (0%) | invalid polygon |
| tiny | `area_ratio_locator` >= 0.30 | 0 / 444 (0%) | collapsed sliver |
| duplicate | `duplicate_of` == None | 0 / 444 (0%) | same polygon claimed for two holds |
| coincident locator | `coincident_locator_of` == None | 0 / 444 (0%) | input-data issue: two hold ids share one locator; not scored as a polygon failure |

`small_locator` holds (r < 8 canonical px): 0. The ±1.5 px edge window is comparable to their radius, so their edge metrics are weak evidence. Excluding them, edge support fails 18 / 444, offset bias fails 6 / 444, spread fails 30 / 444.

> **THRESHOLD FLAG.** `OFFSET_IQR_TOL = 1.5 px` sits inside the reference set's own spread (IQR p50 1.29 px, p90 2.00 px) on this reference image, so a large share of even the best-measured outlines fail it. It was calibrated on the sharper colour-passed image, whose recoloured silhouettes gave reference IQR p50 0.50 px. Suggested clean value: ~2.0 px (reference p90). It is left unchanged here so runs stay comparable; the sensitivity table below quantifies the effect.

> **THRESHOLD NOTE.** `OFFSET_MEDIAN_TOL = 1.2 px`; the reference set's own |offset_median| is 0.13 px (p50) on this image, so the usable margin is that much smaller.

> **SENSITIVITY NOTE.** On this reference image a 2 px uniform displacement leaves edge support at 0.90 and a 3 px displacement at 0.69; the `EDGE_SUPPORT_GOOD = 0.75` gate therefore only catches gross failure (~2.5–3 px). The signed offset is the sharp metric.

**Threshold sensitivity on this set** (same metrics, alternative cut-offs; the run itself
uses the fixed values above):

| metric | cut-off | holds failing |
|---|---|---|
| `edge_support` | < 0.6 | 7 / 444 |
| `edge_support` | < 0.75 | 18 / 444 |
| `edge_support` | < 0.85 | 48 / 444 |
| `edge_support` | < 0.9 | 72 / 444 |
| `abs(offset_median)` | abs > 1.2 px | 6 / 444 |
| `abs(offset_median)` | abs > 1.5 px | 2 / 444 |
| `abs(offset_median)` | abs > 2 px | 1 / 444 |
| `offset_iqr` | > 2 px | 9 / 444 |
| `offset_iqr` | > 1.5 px | 30 / 444 |
| `offset_iqr` | > 2.5 px | 4 / 444 |
| `offset_iqr` | > 3.5 px | 0 / 444 |

## Failure score

`score = 100 * Σ wᵢ·cᵢ + hard penalties`, clipped to [0, 100]. Each `cᵢ` is a clip(·,0,1) ramp
from a *good* level (0) to a *failure* level (1), so a hold at every good level scores 0.

| component | weight | 0 at | 1 at |
|---|---|---|---|
| support | 0.34 | edge_support >= 0.75 | edge_support = 0 |
| offset | 0.22 | abs(median) <= 0.60 px | abs(median) >= 2.40 px |
| spread | 0.16 | IQR <= 1.5 px | IQR >= 3.0 px |
| contrast | 0.10 | dE >= 7.0 | dE = 0 |
| area | 0.10 | ratio in [1/1.8, 1.8] | ratio >= 3.24 or <= 0.31 |
| centroid | 0.08 | centroid offset <= 0.17 r | centroid offset >= 0.52 r |

Hard penalties: self-intersection, tiny and duplicate +35 each; outside the image +18.
Weights are ordered by evidence strength: support and offset are direct measurements of where the
photo's edge is; spread says whether the boundary is consistently on one edge; contrast says whether
the silhouette is visible; area and centroid are weak locator priors.

| score band | holds |
|---|---|
| 0 (no penalty) | 281 |
| 0–5 | 125 |
| 5–15 | 33 |
| 15–30 | 5 |
| 30–50 | 0 |
| 50–100 | 0 |

## Worst 40 holds

Ranked by failure score; `sheet_worst.png` shows photo | this set | current build for each.

| rank | id | score | fails | small | edge_sup | off_med | off_iqr | dE | area/r² | cen/r | reasons |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 391 | 23 | 2 |  | 0.66 | -0.25 | 2.84 | 14.6 | 0.46 | 0.21 | edge_support, offset_spread |
| 2 | 427 | 20 | 1 |  | 0.90 | +2.25 | 1.00 | 28.1 | 0.95 | 0.06 | offset_bias |
| 3 | 396 | 18 | 3 |  | 0.92 | +1.39 | 1.91 | 19.5 | 0.70 | 0.37 | offset_bias, offset_spread, centroid |
| 4 | 414 | 15 | 3 |  | 0.71 | +1.35 | 1.88 | 25.0 | 0.79 | 0.19 | edge_support, offset_bias, offset_spread |
| 5 | 3 | 15 | 1 |  | 0.41 | -0.25 | 0.62 | 18.1 | 0.78 | 0.05 | edge_support |
| 6 | 374 | 15 | 2 |  | 0.54 | +0.12 | 2.00 | 17.2 | 1.02 | 0.15 | edge_support, offset_spread |
| 7 | 117 | 14 | 2 |  | 0.94 | +0.25 | 0.62 | 38.5 | 7.06 | 0.35 | area, centroid |
| 8 | 408 | 14 | 1 |  | 0.96 | +1.62 | 1.31 | 50.6 | 0.62 | 0.24 | offset_bias |
| 9 | 49 | 13 | 3 |  | 0.60 | +0.12 | 1.72 | 13.3 | 0.58 | 0.36 | edge_support, offset_spread, centroid |
| 10 | 77 | 13 | 1 |  | 1.00 | -0.44 | 2.73 | 41.4 | 1.17 | 0.04 | offset_spread |
| 11 | 432 | 12 | 1 |  | 0.94 | +0.65 | 2.61 | 29.6 | 0.92 | 0.18 | offset_spread |
| 12 | 7 | 12 | 1 |  | 0.52 | -0.38 | 0.38 | 18.4 | 0.99 | 0.25 | edge_support |
| 13 | 435 | 12 | 1 |  | 0.82 | -0.25 | 2.60 | 42.4 | 0.77 | 0.16 | offset_spread |
| 14 | 395 | 11 | 1 |  | 1.00 | +1.41 | 1.40 | 33.7 | 0.62 | 0.24 | offset_bias |
| 15 | 111 | 11 | 1 |  | 1.00 | +0.12 | 0.50 | 76.9 | 2.13 | 0.78 | centroid |
| 16 | 12 | 11 | 1 |  | 0.51 | -0.17 | 0.38 | 17.0 | 0.80 | 0.08 | edge_support |
| 17 | 299 | 10 | 1 |  | 0.94 | +0.75 | 2.05 | 22.7 | 0.49 | 0.10 | offset_spread |
| 18 | 331 | 10 | 1 |  | 0.89 | +1.38 | 1.31 | 16.9 | 0.56 | 0.18 | offset_bias |
| 19 | 10 | 9 | 1 |  | 0.54 | +0.12 | 0.91 | 16.3 | 0.91 | 0.09 | edge_support |
| 20 | 307 | 9 | 1 |  | 0.97 | +0.44 | 2.38 | 43.3 | 0.88 | 0.05 | offset_spread |
| 21 | 378 | 9 | 1 |  | 0.81 | +1.00 | 0.86 | 37.5 | 0.82 | 0.37 | centroid |
| 22 | 287 | 9 | 1 |  | 0.84 | +0.25 | 2.36 | 26.7 | 0.70 | 0.10 | offset_spread |
| 23 | 368 | 9 | 0 |  | 0.91 | +1.16 | 0.89 | 32.4 | 0.48 | 0.09 | — |
| 24 | 444 | 9 | 1 |  | 0.55 | +0.00 | 1.41 | 9.2 | 0.57 | 0.05 | edge_support |
| 25 | 376 | 9 | 0 |  | 0.96 | +0.00 | 0.44 | 54.0 | 0.39 | 0.31 | — |
| 26 | 224 | 8 | 1 |  | 1.00 | +0.14 | 1.94 | 40.3 | 1.03 | 0.33 | offset_spread |
| 27 | 403 | 7 | 0 |  | 0.88 | +0.38 | 0.88 | 23.2 | 0.36 | 0.17 | — |
| 28 | 385 | 7 | 1 |  | 0.88 | +0.75 | 0.62 | 30.1 | 0.55 | 0.40 | centroid |
| 29 | 92 | 7 | 1 |  | 0.99 | +0.25 | 2.11 | 29.1 | 0.86 | 0.06 | offset_spread |
| 30 | 200 | 7 | 1 |  | 0.97 | +0.25 | 2.00 | 39.6 | 0.84 | 0.23 | offset_spread |
| 31 | 229 | 6 | 2 |  | 0.65 | +0.57 | 1.67 | 23.0 | 0.77 | 0.04 | edge_support, offset_spread |
| 32 | 170 | 6 | 1 |  | 1.00 | +0.22 | 2.09 | 43.4 | 0.91 | 0.13 | offset_spread |
| 33 | 390 | 6 | 0 |  | 1.00 | +0.75 | 0.62 | 49.8 | 0.51 | 0.31 | — |
| 34 | 415 | 6 | 1 |  | 1.00 | +0.19 | 1.62 | 35.3 | 0.50 | 0.29 | offset_spread |
| 35 | 314 | 6 | 2 |  | 0.94 | +0.00 | 1.57 | 21.7 | 0.80 | 0.40 | offset_spread, centroid |
| 36 | 282 | 5 | 1 |  | 1.00 | +0.12 | 2.00 | 44.9 | 0.95 | 0.08 | offset_spread |
| 37 | 416 | 5 | 0 |  | 0.98 | -0.25 | 0.68 | 36.2 | 0.50 | 0.33 | — |
| 38 | 379 | 5 | 0 |  | 1.00 | +0.25 | 0.57 | 48.9 | 0.48 | 0.28 | — |
| 39 | 326 | 5 | 1 |  | 0.76 | +0.17 | 1.96 | 21.6 | 0.64 | 0.08 | offset_spread |
| 40 | 438 | 5 | 1 |  | 0.89 | +0.29 | 1.70 | 35.9 | 0.74 | 0.29 | offset_spread |

## By locator source

| source | n | edge_support p50 | offset_median p50 | area ratio p50 | score p50 |
|---|---|---|---|---|---|
| ring | 324 | 1.000 | +0.00 | 0.85 | 0.0 |
| centroid | 120 | 1.000 | +0.00 | 0.90 | 0.0 |

## Cross-reference IoU (secondary, not pass/fail)

Per-hold IoU against other sets, over the holds present in both. Agreement only — two
wrong sets can agree, and a set can disagree with a better one.

| reference | n common | mean IoU | p10 | p50 | holds IoU>=0.7 |
|---|---|---|---|---|---|
| ring guide | 444 | 0.773 | 0.582 | 0.809 | 328 |

## Threshold argument (measured on the reference image above)

* **Edge strength floor 5.0 dE/px.** 400 random 40x40 canonical patches of bare wall (>=3.2 r from every locator) have a *p95* multi-scale Lab gradient of 2.53 dE/px at the median patch (p90 across patches 10.9 dE/px — wall speckle, screws and chalk are real edges). The floor is ~2x the typical bare-wall strong gradient, so texture alone does not pass for a hold edge, while a real hold boundary on this set has a median peak gradient of 13.7 dE/px.
* **Edge support 0.75.** Measured transfer function (`calibrate.py`, 60 well-constrained holds, uniform normal displacement): support 0.93 at -2 px, 1.00 at +0 px, 0.90 at +2 px, 0.69 at +3 px. Support is a gross-failure gate (it only collapses past ~2.5 px), not a precision metric; the precision comes from the signed offset.
* **Offset ±1.2 px.** The same calibration recovers a known uniform normal displacement as -2.62, -1.88, -1.00, -0.50, +0.00, +0.50, +0.96, +1.89, +2.74 px for true -3.0, -2.0, -1.0, -0.5, +0.0, +0.5, +1.0, +2.0, +3.0 (p10-p90 of per-hold medians ±0.25 px). 1.2 px is ~10x that error and below the photo's own ~2 px edge blur.
* **Offset IQR 1.5 px.** The 60 best-measured reference outlines have per-hold IQR p50 1.29 px (p90 2.00 px); 1.5 px sits between that and this set's median.
* **Contrast 3.0 dE.** 2.3 dE is the classic just-noticeable difference for large uniform fields; 3 dE is the level below which the outline cannot be checked by eye or by any edge method on this photo.
* **Locator area.** Ring locators are drawn by hand around a hold and are consistently larger than it: ring-sourced area ratio median is 0.85 while centroid-sourced holds sit at 1.00 by construction. The [0.35, 2.5] band only catches gross errors.

Calibration table (`calibrate.py`, uniform displacement of 60 well-constrained reference outlines):

| true offset (px) | recovered median | p10 | p90 | edge support |
|---|---|---|---|---|
| -3.0 | -2.62 | -3.00 | -2.08 | 0.800 |
| -2.0 | -1.88 | -2.20 | -1.50 | 0.928 |
| -1.0 | -1.00 | -1.25 | -0.62 | 0.987 |
| -0.5 | -0.50 | -0.75 | -0.12 | 1.000 |
| +0.0 | +0.00 | -0.25 | +0.38 | 1.000 |
| +0.5 | +0.50 | +0.12 | +0.81 | 1.000 |
| +1.0 | +0.96 | +0.62 | +1.25 | 0.985 |
| +2.0 | +1.89 | +1.61 | +2.14 | 0.901 |
| +3.0 | +2.74 | +2.34 | +3.00 | 0.690 |

The offset is recovered to within 0.62 px (p10–p90) at zero displacement, and edge
support only reacts once the boundary is more than ~2 px from the edge.

Roughness prior check (local high-pass L std, hold interior vs bare wall):

| window (HIRES px) | inside hold | bare wall | out/in |
|---|---|---|---|
| win5 | 2.78 | 0.95 | 0.34 |
| win9 | 4.33 | 1.38 | 0.32 |
| win17 | 6.40 | 1.77 | 0.28 |

## What this harness cannot measure

* **There is no ground truth.** No hand-traced reference exists for these 444 holds, so every
  number is agreement-with-the-photo, not accuracy against truth. A method that looks
  plausible on most holds can hide inside the averages; the worst-hold sheet is the
  counterweight and must be looked at.
* **Partially visible holds.** Holds obscured by another hold, cut by the frame or in deep
  shadow cannot be measured; their low scores are evidence about the photo, not the method.
* **Roughness prior is contradicted.** The task assumed holds are smooth and the wall is
  rough. Measured instead (local high-pass L std, hold interior vs bare wall): 2.8 vs 1.0 at win5; 4.3 vs 1.4 at win9; 6.4 vs 1.8 at win17 —
  the **wall is smoother**. Holds carry shading, specular highlights and bolts.
  `roughness_ratio` is reported but not used as a pass/fail test: it would measure the
  wrong thing.
* **Overlapping silhouettes.** Two holds can overlap in the photo; an outline that is
  correct on the visible part but cuts through the neighbour scores like a bad outline.
* **Small locators (r < 8 px).** For those holds the 1.5 px search window is comparable to
  the hold itself; the numbers are reported but weak.

## Reproduce

```bash
cd /data/home/Homelab
PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 \
  scratch/lasso-v4/eval/measure.py --polys out/sam_polygons.json \
  --photo out/clean/clean_hi.png (rebuilt by core/clean_source.py; sha matches clean_meta) --out ../../work/out/report_sam2
```

The measured polygons are pinned in `polys_snapshot.json` next to this report;
`--polys` accepts that file, so these numbers can be reproduced even if the source
polygon file changes later.

