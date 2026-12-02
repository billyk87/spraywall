# Outline audit — `fused_clean`

> **NOTE.** FINAL SELECTION, re-run as the owned report (replaces an earlier run of the same geometry from /tmp/magnet/fused_list.json, poly signature 8e1460042df2ebfb). Composition: A 155, livewire/magnet 122, D 120, existing build 49, guide 1. Measured on the clean reference. Thresholds unchanged; the OFFSET_IQR_TOL flag below still applies, so the headline score should be read together with the sensitivity table.

* polygon set: `/data/home/Homelab/scratch/lasso-v4/out/fused_polygons.json`  
  sha256(canonical polygons): `8e1460042df2ebfb`, snapshot `polys_snapshot.json`
* source file last modified: 2026-12-02T16:23:03 (814908 bytes)
* reference image: `/data/home/Homelab/scratch/lasso-v4/out/clean/clean_hi.png`  
  sha256 `73296d5601dfae1f`
* threshold calibration: `/data/home/Homelab/scratch/lasso-v4/eval/calibration.json`
* measured holds: **447**
* coverage: **447 / 447** locator holds measured
* locators: `scratch/outline-research/locators_all.json`
* generated: 2026-12-02 16:25:14, run time 7s

Everything is measured at HIRES and reported in **canonical px** (1584x2000). Positive signed offset means the outline lies **outside** the measured edge.

## Headline

| metric | mean | p05 | p50 | p95 |
|---|---|---|---|---|
| `edge_support` | 0.917 | 0.703 | 0.965 | 1.000 |
| `grad_peak_mean_norm` | 1.87 | 1.07 | 1.76 | 2.99 |
| `offset_median` | -0.12 | -1.00 | -0.12 | 0.72 |
| `offset_iqr` | 1.36 | 0.73 | 1.28 | 2.24 |
| `offset_valid_frac` | 0.94 | 0.77 | 0.99 | 1.00 |
| `pct_outline_inside` | 0.54 | 0.26 | 0.53 | 0.86 |
| `pct_outline_outside` | 0.43 | 0.13 | 0.44 | 0.70 |
| `contrast_dE_median` | 41.7 | 17.2 | 41.6 | 62.9 |
| `area_ratio_guide` | 0.80 | 0.50 | 0.83 | 1.01 |
| `area_ratio_locator` | 1.62 | 0.72 | 1.04 | 1.90 |
| `centroid_offset_over_r` | 0.263 | 0.036 | 0.148 | 0.630 |
| `fail_score` | 4.8 | 0.0 | 1.3 | 22.4 |

168 of 447 holds fail at least one test; 19 fail three or more. Score exactly 0: 165.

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
| edge support | `edge_support` >= 0.75 | 29 / 447 (6%) | calibration on this image: a 2 px displacement leaves support at 0.90, 3 px at 0.69; the rule is a gross-failure gate |
| offset bias | `abs(offset_median)` <= 1.2 px | 20 / 447 (4%) | on this image the recovery error at zero displacement spans 0.62 px (p10–p90); 1.2 px also sits below this image's ~2 px edge blur |
| offset spread | `offset_iqr` <= 1.5 px | 124 / 447 (28%) | the best-measured reference outlines have IQR p50 1.29 / p90 2.00 px; above that the boundary alternates between different edges |
| contrast | `contrast_dE_median` >= 3.0 dE | 0 / 447 (0%) | below ~3 dE the silhouette is at the just-noticeable limit; no claim can be made about it |
| area | `area_ratio_locator` in [0.35, 2.50] | 21 / 447 (5%) | catches collapsed or exploded polygons; generous because ring locators are rough |
| centroid | `centroid_offset_over_r` <= 0.35 | 52 / 447 (12%) | gross drift off the locator; the locator is not truth, so this is a weak prior |
| self-intersection | `self_intersections` == 0 | 0 / 447 (0%) | invalid polygon |
| tiny | `area_ratio_locator` >= 0.30 | 1 / 447 (0%) | collapsed sliver |
| duplicate | `duplicate_of` == None | 0 / 447 (0%) | same polygon claimed for two holds |
| coincident locator | `coincident_locator_of` == None | 2 / 447 (0%) | input-data issue: two hold ids share one locator; not scored as a polygon failure |

`small_locator` holds (r < 8 canonical px): 21. The ±1.5 px edge window is comparable to their radius, so their edge metrics are weak evidence. Excluding them, edge support fails 18 / 426, offset bias fails 12 / 426, spread fails 112 / 426.

> **THRESHOLD FLAG.** `OFFSET_IQR_TOL = 1.5 px` sits inside the reference set's own spread (IQR p50 1.29 px, p90 2.00 px) on this reference image, so a large share of even the best-measured outlines fail it. It was calibrated on the sharper colour-passed image, whose recoloured silhouettes gave reference IQR p50 0.50 px. Suggested clean value: ~2.0 px (reference p90). It is left unchanged here so runs stay comparable; the sensitivity table below quantifies the effect.

> **THRESHOLD NOTE.** `OFFSET_MEDIAN_TOL = 1.2 px`; the reference set's own |offset_median| is 0.13 px (p50) on this image, so the usable margin is that much smaller.

> **SENSITIVITY NOTE.** On this reference image a 2 px uniform displacement leaves edge support at 0.90 and a 3 px displacement at 0.69; the `EDGE_SUPPORT_GOOD = 0.75` gate therefore only catches gross failure (~2.5–3 px). The signed offset is the sharp metric.

**Threshold sensitivity on this set** (same metrics, alternative cut-offs; the run itself
uses the fixed values above):

| metric | cut-off | holds failing |
|---|---|---|
| `edge_support` | < 0.6 | 18 / 447 |
| `edge_support` | < 0.75 | 29 / 447 |
| `edge_support` | < 0.85 | 73 / 447 |
| `edge_support` | < 0.9 | 119 / 447 |
| `abs(offset_median)` | abs > 1.2 px | 20 / 447 |
| `abs(offset_median)` | abs > 1.5 px | 8 / 447 |
| `abs(offset_median)` | abs > 2 px | 1 / 447 |
| `offset_iqr` | > 2 px | 43 / 447 |
| `offset_iqr` | > 1.5 px | 124 / 447 |
| `offset_iqr` | > 2.5 px | 14 / 447 |
| `offset_iqr` | > 3.5 px | 3 / 447 |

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
| 0 (no penalty) | 165 |
| 0–5 | 172 |
| 5–15 | 68 |
| 15–30 | 29 |
| 30–50 | 9 |
| 50–100 | 4 |

## Worst 40 holds

Ranked by failure score; `sheet_worst.png` shows photo | this set | current build for each.

| rank | id | score | fails | small | edge_sup | off_med | off_iqr | dE | area/r² | cen/r | reasons |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 391 | 71 | 4 | y | 0.19 | +1.19 | 4.23 | 4.2 | 13.28 | 1.56 | no_edge, edge_support, offset_spread, area, centroid |
| 2 | 211 | 60 | 3 |  | 0.76 | +1.69 | 1.47 | 28.9 | 0.26 | 0.27 | tiny, offset_bias, area |
| 3 | 403 | 59 | 2 |  | 0.05 | +3.00 | 0.60 | 3.1 | 1.82 | 0.11 | no_edge, displaced, edge_support, offset_bias |
| 4 | 23 | 51 | 4 |  | 0.45 | +0.84 | 3.62 | 14.4 | 5.65 | 1.08 | edge_support, offset_spread, area, centroid |
| 5 | 272 | 47 | 5 | y | 0.62 | +1.56 | 2.60 | 14.4 | 28.24 | 4.03 | edge_support, offset_bias, offset_spread, area, centroid |
| 6 | 331 | 46 | 5 | y | 0.67 | +1.62 | 2.60 | 14.7 | 12.33 | 1.39 | edge_support, offset_bias, offset_spread, area, centroid |
| 7 | 399 | 44 | 4 | y | 0.51 | +0.81 | 2.66 | 13.1 | 11.65 | 2.43 | edge_support, offset_spread, area, centroid |
| 8 | 374 | 38 | 4 | y | 0.47 | -0.27 | 2.18 | 10.5 | 12.02 | 1.91 | edge_support, offset_spread, area, centroid |
| 9 | 314 | 34 | 2 | y | 0.30 | -1.47 | 0.72 | 13.9 | 0.78 | 0.31 | edge_support, offset_bias |
| 10 | 264 | 34 | 4 | y | 0.91 | -1.54 | 1.91 | 26.7 | 16.49 | 4.17 | offset_bias, offset_spread, area, centroid |
| 11 | 48 | 34 | 3 |  | 0.70 | -1.66 | 4.84 | 15.4 | 0.73 | 0.29 | edge_support, offset_bias, offset_spread |
| 12 | 431 | 33 | 3 | y | 0.85 | +0.75 | 2.70 | 28.1 | 12.43 | 2.82 | offset_spread, area, centroid |
| 13 | 351 | 31 | 1 | y | 0.07 | +0.00 | 0.00 | 10.9 | 1.00 | 0.13 | no_edge, edge_support |
| 14 | 444 | 28 | 2 |  | 0.51 | -0.12 | 3.01 | 8.5 | 1.31 | 0.25 | edge_support, offset_spread |
| 15 | 176 | 28 | 2 |  | 0.90 | -0.88 | 2.76 | 52.0 | 0.31 | 0.25 | offset_spread, area |
| 16 | 194 | 28 | 3 | y | 0.50 | -1.81 | 1.69 | 16.1 | 0.96 | 0.03 | edge_support, offset_bias, offset_spread |
| 17 | 426 | 27 | 3 |  | 0.53 | +1.33 | 2.12 | 21.1 | 1.93 | 0.18 | edge_support, offset_bias, offset_spread |
| 18 | 11 | 26 | 3 |  | 0.88 | -0.03 | 2.25 | 27.8 | 4.73 | 0.92 | offset_spread, area, centroid |
| 19 | 84 | 26 | 3 | y | 0.94 | -1.25 | 1.28 | 41.4 | 24.38 | 3.54 | offset_bias, area, centroid |
| 20 | 287 | 26 | 3 | y | 0.87 | +1.25 | 1.22 | 19.0 | 12.28 | 3.23 | offset_bias, area, centroid |
| 21 | 130 | 25 | 3 | y | 0.95 | +0.62 | 2.08 | 30.2 | 15.60 | 2.56 | offset_spread, area, centroid |
| 22 | 229 | 23 | 2 |  | 0.50 | +0.38 | 2.39 | 17.5 | 1.29 | 0.28 | edge_support, offset_spread |
| 23 | 21 | 22 | 3 |  | 0.77 | -0.25 | 2.23 | 38.6 | 0.32 | 0.41 | offset_spread, area, centroid |
| 24 | 446 | 22 | 2 |  | 0.86 | -1.12 | 0.75 | 40.8 | 2.84 | 1.23 | area, centroid |
| 25 | 81 | 21 | 2 | y | 0.84 | -0.88 | 1.00 | 27.9 | 14.16 | 2.77 | area, centroid |
| 26 | 55 | 21 | 2 |  | 0.90 | -1.13 | 2.09 | 53.7 | 0.64 | 0.61 | offset_spread, centroid |
| 27 | 161 | 20 | 3 | y | 0.61 | -1.56 | 1.66 | 14.4 | 0.90 | 0.21 | edge_support, offset_bias, offset_spread |
| 28 | 198 | 20 | 2 | y | 0.82 | -0.78 | 1.47 | 28.7 | 16.71 | 3.14 | area, centroid |
| 29 | 7 | 20 | 2 |  | 0.43 | +0.00 | 2.00 | 14.4 | 0.99 | 0.18 | edge_support, offset_spread |
| 30 | 98 | 19 | 3 |  | 0.79 | -0.50 | 1.60 | 37.3 | 28.17 | 2.84 | offset_spread, area, centroid |
| 31 | 111 | 19 | 2 |  | 1.00 | -1.44 | 2.03 | 39.5 | 0.55 | 0.29 | offset_bias, offset_spread |
| 32 | 209 | 19 | 2 | y | 0.56 | -1.00 | 1.75 | 14.7 | 1.09 | 0.29 | edge_support, offset_spread |
| 33 | 217 | 18 | 1 |  | 0.95 | -0.75 | 3.12 | 34.8 | 1.57 | 0.19 | offset_spread |
| 34 | 167 | 18 | 2 |  | 0.99 | -0.25 | 1.38 | 59.2 | 12.59 | 1.41 | area, centroid |
| 35 | 295 | 18 | 2 | y | 1.00 | +0.31 | 1.21 | 54.6 | 20.16 | 2.49 | area, centroid |
| 36 | 10 | 17 | 1 |  | 0.49 | -0.80 | 0.88 | 17.0 | 0.92 | 0.30 | edge_support |
| 37 | 160 | 17 | 1 |  | 0.42 | -0.25 | 0.79 | 10.6 | 1.35 | 0.26 | edge_support |
| 38 | 49 | 17 | 1 | y | 0.42 | -0.75 | 1.50 | 16.9 | 0.99 | 0.09 | edge_support |
| 39 | 44 | 17 | 2 |  | 0.74 | +0.00 | 2.83 | 35.7 | 0.78 | 0.28 | edge_support, offset_spread |
| 40 | 74 | 16 | 2 |  | 0.92 | +0.25 | 2.25 | 35.7 | 0.76 | 0.55 | offset_spread, centroid |

## By locator source

| source | n | edge_support p50 | offset_median p50 | area ratio p50 | score p50 |
|---|---|---|---|---|---|
| ring | 324 | 0.963 | -0.11 | 1.08 | 1.1 |
| centroid | 123 | 0.966 | -0.14 | 1.00 | 1.8 |

## Cross-reference IoU (secondary, not pass/fail)

Per-hold IoU against other sets, over the holds present in both. Agreement only — two
wrong sets can agree, and a set can disagree with a better one.

| reference | n common | mean IoU | p10 | p50 | holds IoU>=0.7 |
|---|---|---|---|---|---|
| current build | 444 | 0.802 | 0.667 | 0.840 | 383 |
| agent A | 339 | 0.903 | 0.739 | 0.952 | 310 |
| agent B | 447 | 0.701 | 0.482 | 0.741 | 282 |
| agent C | 216 | 0.754 | 0.622 | 0.793 | 161 |
| agent D | 447 | 0.816 | 0.509 | 0.886 | 359 |
| ring guide | 447 | 0.758 | 0.581 | 0.785 | 323 |

## Threshold argument (measured on the reference image above)

* **Edge strength floor 5.0 dE/px.** 400 random 40x40 canonical patches of bare wall (>=3.2 r from every locator) have a *p95* multi-scale Lab gradient of 2.53 dE/px at the median patch (p90 across patches 10.9 dE/px — wall speckle, screws and chalk are real edges). The floor is ~2x the typical bare-wall strong gradient, so texture alone does not pass for a hold edge, while a real hold boundary on this set has a median peak gradient of 13.0 dE/px.
* **Edge support 0.75.** Measured transfer function (`calibrate.py`, 60 well-constrained holds, uniform normal displacement): support 0.93 at -2 px, 1.00 at +0 px, 0.90 at +2 px, 0.69 at +3 px. Support is a gross-failure gate (it only collapses past ~2.5 px), not a precision metric; the precision comes from the signed offset.
* **Offset ±1.2 px.** The same calibration recovers a known uniform normal displacement as -2.62, -1.88, -1.00, -0.50, +0.00, +0.50, +0.96, +1.89, +2.74 px for true -3.0, -2.0, -1.0, -0.5, +0.0, +0.5, +1.0, +2.0, +3.0 (p10-p90 of per-hold medians ±0.25 px). 1.2 px is ~10x that error and below the photo's own ~2 px edge blur.
* **Offset IQR 1.5 px.** The 60 best-measured reference outlines have per-hold IQR p50 1.29 px (p90 2.00 px); 1.5 px sits between that and this set's median.
* **Contrast 3.0 dE.** 2.3 dE is the classic just-noticeable difference for large uniform fields; 3 dE is the level below which the outline cannot be checked by eye or by any edge method on this photo.
* **Locator area.** Ring locators are drawn by hand around a hold and are consistently larger than it: ring-sourced area ratio median is 1.08 while centroid-sourced holds sit at 1.00 by construction. The [0.35, 2.5] band only catches gross errors.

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

* **There is no ground truth.** No hand-traced reference exists for these 447 holds, so every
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
  scratch/lasso-v4/eval/measure.py --polys /data/home/Homelab/scratch/lasso-v4/out/fused_polygons.json \
  --photo /data/home/Homelab/scratch/lasso-v4/out/clean/clean_hi.png --out /data/home/Homelab/scratch/lasso-v4/eval/report_fused_clean
```

The measured polygons are pinned in `polys_snapshot.json` next to this report;
`--polys` accepts that file, so these numbers can be reproduced even if the source
polygon file changes later.

Contact sheets (written next to this report):

* `sheet_worst.png (5508x2466, worst 40)`
* `sheet_random.png (5508x1778, stratified random 30)`
* `overview.png (whole wall, this set red, current green)`

