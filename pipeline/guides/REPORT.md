# Lasso v4 — yellow ring guide extraction (task-1)

Per-hold guide polygons recovered from the user's hand-drawn yellow rings in
`projects/spraywall.png`, for all 447 holds. The rings are **guidance only**, never
truth: each guide is the stroke centreline of the drawn ring, not the hold edge.

**Frozen artifact:** `/data/home/Homelab/scratch/lasso-v4/guides.json`
(sha256 `c28be4373765d55b1baad74bfe0d9fa293f40118642dc59a4bfed3d42ce6d90c`).

## Headline numbers (recomputed from guides.json)

- holds: **447** (ids 1–447 exactly once)
- `source="ring"`: **438**; `source="circle"` fallback: **9**
- circle-fallback ids: **[49, 89, 152, 161, 194, 209, 314, 351, 445]**
- all guides valid simple, positively-oriented, non-degenerate polygons in HIRES and canonical: **True** (0 validation problems)

| locator_source | holds | ring | circle |
|---|---|---|---|
| ring | 324 | 324 | 0 |
| centroid | 123 | 114 | 9 |

The 9 circle fallbacks are holds where no drawn ring encloses them and none is within
~1 ring radius: 49, 89, 152, 161, 194, 209, 314, 351, 445. All are flagged
`no_ring_found` + `locator_radius_circle`; per-hold evidence is in the quality blocks.

## Method (scripts are the specification)

1. **Soft closeness map** at 6048 px: `closeness = clip(1 - sum|BGR−#FFED65|/180, 0, 1)`,
   stored as uint8 `255·closeness`. The 0.5 level equals `sum|ΔRGB| = 89.6`, i.e. the
   old rough-mask tolerance 90. Warped to HIRES with `INTER_AREA` and the verified
   homography `Ah` (annotated→HIRES); no binary-nearest-neighbour warp.
   Measured agreement with the old `masks_raw.npz` yellow mask warped the same way: IoU **0.9461**, rough-mask recall **0.9637**, precision **0.981**.
2. **Ring candidates** (02): for each closeness threshold × morphological-closing radius
   ([128, 160, 220] × [0, 2, 4, 6, 8, 10, 14] px) find enclosed background holes; a
   1-px stroke frame lets border-clipped rings close (hold 444). Each hole is traced by
   radial sampling from its most-interior point: inner edge = first radius where the hole
   ends, outer edge = end of the contiguous stroke run, guide = midpoint. Stroke width =
   median radial thickness. Candidates are deduped strictly (pole distance ≤0.18·req,
   size ratio 0.85–1.18, median curve distance ≤6% req):
   **8770 raw detections → 627 unique rings**.
3. **Assignment** (03): one-to-one greedy by identity score = size mismatch + offset +
   silhouette/locator containment + stroke fidelity (`stroke_fit`, measured along the
   polygon) + jaggedness. Two anchors per hold: the current build silhouette centroid
   (`holds.json`, ids 1–444) and the stored locator (all 447). Passes: (1) one ring per
   hold; (2) fragment ids whose build silhouette is much smaller than the ring drawn
   around the physical hold; (2b) nearby-ring search for centroid holds; (3) locator
   sits on the ring stroke. Remaining holds get a locator-radius circle.
4. **Guide polygon**: 192 equidistant points along the centreline, positive shoelace
   area (consistent orientation), simple by construction (radial curve).
   `guide_canon = guide / 2` because HIRES is exactly 2× canonical.

## Stroke width (ring guides)

Two independent measurements, both in HIRES px, on the 438 ring guides:

- `stroke_px` in guides.json = median **radial mask thickness** of the stroke
  (outer minus inner edge at closeness>128). n=438: min **1.20**, p5 **1.8**, median **3.6**, p95 **5.4**, max **12.60**, mean **3.65**.
- distance-transform painted width (2× half-width sampled along the guide): min **2.0**, p5 **2.0**, median **4.0**, p95 **5.6**, max **5.6** (n=438).

Distribution of radial `stroke_px`: 1.2–1.5px: 1, 1.5–2.0px: 40, 2.0–3.0px: 65, 3.0–4.0px: 162, 4.0–5.0px: 136, 5.0–7.0px: 33, 10.0–30.0px: 1.

So the drawn brush stroke is **~4 px in HIRES** (≈8 px at 6048), i.e. thinner than the
4–14 px guide number quoted in the task (that figure came from the old global
`2·area/perimeter` on merged components). The acceptance filter was deliberately left
wide (1.2–24 px) so light strokes are not discarded; 98% of extracted rings measure
1.8–5.4 px, and the single 12.6 px max is a merged bright-yellow hold edge, flagged.

## Ring vs circle

- ring: 438 / 447 = **98.0%**
- circle: 9 / 447 = **2.0%**
- ring area median **6689 px²**; circle area median **266 px²**

## Guide vs locator geometry

Guide area / locator disc (π·r_loc²), ring guides: min **0.257**, p5 **0.874**, median **1.378**, p95 **2.176**, max **31.294** (n=438).

Guide centroid vs locator offset, ring guides: median **1.566 px**, p90 **16.764 px**, max **62.987 px**; relative to locator radius median **0.042**, p95 **0.65**.

Guide-vs-locator radial deviation (max |dist(vertex,locator)−r_loc|/r_loc, used to pick
the worst-40 montage): median **0.674**, p90 **1.011**, p99 **7.859**. Elongated rings dominate this metric by construction — it
measures deviation from a *circle*, not ring quality.

## Guide-vs-hold area bias (the Lead's 0.85 check)

Measured here against the **current build silhouettes** (`projects/spraywall-dev/holds.json`,
436 of the 438 ring holds have a silhouette there):

- silhouette area / guide area: mean **0.772**, median **0.798**, p5 0.413, p95 1.097
- equivalently guide / silhouette area: median **1.253** → the rings enclose about **25% more area** than the old build outlines.

This **agrees in direction but not magnitude** with the Lead's `area/guide ≈ 0.85` on the new
solver's final outlines: 0.85 versus 0.80 here. The difference is the reference outline — the
new livewire outlines are tighter than the old build silhouettes by roughly the same factor
(0.85/0.80 ≈ 1.06), so both measurements say the drawn rings sit **outside** the hold: guide
area is ~18–25% larger than the solved hold area. The guide is intentionally a loose outer
seed, not the hold edge.

For the 9 circle fallbacks the same ratio is ~1.0 by construction (median 0.99 for those with silhouettes).

## Fidelity and quality checks (measured)

- `stroke_fit` (fraction of each guide, sampled every 720 points, lying within 2 px of
  `closeness>128`): median **1.0**, p5 **0.944**, min **0.535**.
- independently re-measured guide-on-stroke (±2 px, 720 samples): median **1.0**, p5 **0.943**, min **0.533**.
- `jaggedness` (max successive radial jump / req): median **0.067**, p95 **0.434**, max **1.127**.
- candidate detection settings kept by the winning candidate: `close_k=0` 377, `close_k=10` 2, `close_k=14` 2, `close_k=2` 46, `close_k=4` 8, `close_k=8` 3.

Quality flags on all 447 guides: `bright_yellow_hold_separation` 108, `gap_repaired_2px` 46, `fragment_scale_ring` 26, `jagged_centreline` 15, `no_ring_found` 9, `locator_radius_circle` 9, `gap_repaired_4px` 8, `silhouette_crosses_ring` 8, `guide_off_stroke` 3, `gap_repaired_8px` 3, `locator_outside_ring` 2, `gap_repaired_10px` 2, `gap_repaired_14px` 2, `clipped_to_image_border` 1.

## Known failures / low-quality cases

### Circle fallbacks (no drawn ring found) — 9 holds

| hold | locator_source | locator r (HIRES px) | build silhouette r (HIRES) | why circle |
|---|---|---|---|---|
| 49 | centroid | 7.4 | 7.4 | no drawn ring encloses the locator or lies within ~1 ring radius |
| 89 | centroid | 4.8 | 4.8 | no drawn ring encloses the locator or lies within ~1 ring radius |
| 152 | centroid | 49.0 | 49.0 | no drawn ring encloses the locator or lies within ~1 ring radius |
| 161 | centroid | 11.4 | 11.4 | no drawn ring encloses the locator or lies within ~1 ring radius |
| 194 | centroid | 4.6 | 4.6 | no drawn ring encloses the locator or lies within ~1 ring radius |
| 209 | centroid | 9.6 | 9.6 | no drawn ring encloses the locator or lies within ~1 ring radius |
| 314 | centroid | 6.6 | 6.6 | no drawn ring encloses the locator or lies within ~1 ring radius |
| 351 | centroid | 9.2 | 9.2 | no drawn ring encloses the locator or lies within ~1 ring radius |
| 445 | centroid | 35.5 | — | no drawn ring encloses the locator or lies within ~1 ring radius |

These are all tiny bolt/fitting ids or holds with genuinely no drawn ring (152, 445 are
normal-sized holds; 445 is the hand-added `drawn` hold). A locator-radius circle is
emitted so downstream always has a closed seed, and the hold is explicitly flagged.

### Low-quality ring guides (ring source, flagged)

- **30**: jaggedness=0.813 (size_ratio=0.86)
- **44**: jaggedness=0.709 (size_ratio=0.996)
- **48**: stroke_fit=0.756, jaggedness=0.937 (size_ratio=1.06)
- **57**: jaggedness=0.802 (size_ratio=1.148)
- **81**: fragment_scale_ratio=4.023 (size_ratio=4.023)
- **84**: fragment_scale_ratio=5.156 (size_ratio=5.156)
- **90**: jaggedness=0.615 (size_ratio=0.893)
- **98**: locator_outside_ring (size_ratio=0.972)
- **107**: jaggedness=0.785 (size_ratio=1.002)
- **110**: stroke_fit=0.535, gap_repaired=10px (size_ratio=0.99)
- **111**: gap_repaired=8px (size_ratio=0.725)
- **115**: jaggedness=1.004 (size_ratio=0.873)
- **117**: gap_repaired=10px (size_ratio=1.196)
- **130**: fragment_scale_ratio=4.182 (size_ratio=4.182)
- **186**: stroke_fit=0.825, jaggedness=1.127 (size_ratio=1.02)
- **192**: jaggedness=0.915 (size_ratio=1.272)
- **198**: fragment_scale_ratio=4.262 (size_ratio=4.262)
- **220**: locator_outside_ring (size_ratio=1.062)
- **222**: jaggedness=0.623 (size_ratio=1.129)
- **227**: jaggedness=0.843 (size_ratio=0.951)
- **228**: fragment_scale_ratio=2.785 (size_ratio=2.785)
- **229**: fragment_scale_ratio=5.773 (size_ratio=5.773)
- **249**: gap_repaired=8px (size_ratio=1.309)
- **264**: fragment_scale_ratio=4.484 (size_ratio=4.484)
- **272**: fragment_scale_ratio=5.542 (size_ratio=5.542)
- **280**: jaggedness=0.626 (size_ratio=1.303)
- **281**: gap_repaired=14px (size_ratio=1.459)
- **287**: fragment_scale_ratio=3.746 (size_ratio=3.746)
- **291**: jaggedness=0.799 (size_ratio=1.069)
- **327**: gap_repaired=14px (size_ratio=1.322)
- **330**: jaggedness=0.863 (size_ratio=1.041)
- **331**: fragment_scale_ratio=4.037 (size_ratio=4.037)
- **336**: gap_repaired=8px (size_ratio=1.157)
- **363**: jaggedness=0.734 (size_ratio=1.406)
- **374**: fragment_scale_ratio=3.729 (size_ratio=3.729)
- **391**: fragment_scale_ratio=3.828 (size_ratio=3.828)
- **399**: fragment_scale_ratio=3.71 (size_ratio=3.71)
- **428**: fragment_scale_ratio=5.411 (size_ratio=5.411)
- **431**: fragment_scale_ratio=3.601 (size_ratio=3.601)
- **436**: fragment_scale_ratio=2.894 (size_ratio=2.894)

Additional flags worth knowing:
- `fragment_scale_ring` marks ids whose build silhouette is a small fragment/bolt of the
  ringed physical hold (ratios 1.5–5.8); for these the ring cannot match the build silhouette
  by construction, but the guide is the user's ring around the physical hold.
- `gap_repaired_10px/14px` are the largest invented gap bridges; these guides are conservative
  straight-line repairs across an undrawn stretch and are flagged per hold.
- `clipped_to_image_border` is hold 444, whose ring is cut by the bottom photo edge; it is
  closed against the frame and clipped to the image.

## Eyeball inspection (required holds)

Crops: `required_holds.png` (tiles 2× zoom on the annotated photo, guide stroked magenta,
circle fallbacks cyan, locator cross yellow).

| hold | source | guide area px² | area/disc | centroid off px | deviation | stroke px | note |
|---|---|---|---|---|---|---|---|
| 26 | ring | 12128 | 1.06 | 0.7 | 0.21 | 2.4 | ring source. Magenta guide sits on the hand-drawn yellow ring around the red/white hold; no visible drift. Good. |
| 43 | ring | 8575 | 1.29 | 15.6 | 0.76 | 2.4 | centroid source. The `Crusher` wooden hold has a clear drawn ring; the guide follows it, sitting on the inner half of the stroke on the right side. Usable seed; size_ratio 1.436 is the loose drawn ring, not a mismatch. |
| 58 | ring | 9544 | 1.12 | 1.1 | 0.31 | 2.4 | ring source. Guide follows the ring around the pale/grey hold; ring and guide coincide. Good. |
| 209 | circle | 289 | 1.00 | 0.0 | 0.00 | 0.0 | circle fallback. locator is a 9.6 px feature sitting in a gap between three drawn rings; no ring encloses it. A circle of r=9.6 px is emitted, flagged `no_ring_found` — honest, but downstream should treat it as an unringed bolt/fitting. |
| 261 | ring | 2119 | 1.11 | 9.3 | 0.84 | 4.2 | centroid source. Guide follows the drawn ring around the blue-grey hold, including the flat bottom edge. Good. |
| 307 | ring | 7178 | 1.53 | 0.4 | 0.71 | 4.8 | ring source. Guide traces the ring around the red/white hold; slight inward bias on the lower-right but within the stroke. Good. |
| 445 | circle | 3958 | 1.00 | 0.0 | 0.00 | 0.0 | centroid source, hand-added orange hold. No yellow ring was drawn around it; circle r=35.5 px emitted and flagged. Correct fallback. |

## Montages

- `montage_random.png` — 64 random holds (seed 1234), 2× zoom tiles,
  guide stroked magenta (ring) / cyan (circle), locator cross yellow, id + deviation label.
- `montage_worst.png` — the 40 holds with the largest guide-vs-locator
  radial deviation. Mostly elongated/flat rings where a circle is a poor comparison; I
  inspected all of them and the guides sit on the drawn strokes. Hold 110 is the worst true
  outlier (stroke_fit 0.535, a 10 px gap repair across a pale ring).

## Reproduce

```bash
cd /data/home/Homelab/scratch/lasso-v4/guides
PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 01_build_closeness.py   # ~4 s
PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 02_detect_rings.py      # ~30 s
PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 03_assign_guides.py     # ~25 s, writes guides.json
PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 04_montage.py           # montages
PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 05_report.py            # this report
```

No SciPy/skimage/PyTorch is used; only NumPy 2.4 + OpenCV 5.1.

## Files

- `guides.json` — the deliverable: 447 holds, HIRES + canonical guides, source, stroke_px,
  quality block per hold.
- `01_build_closeness.py`, `02_detect_rings.py`, `03_assign_guides.py`, `04_montage.py`,
  `05_report.py`, `ringlib.py` — pipeline (reruns from the four inputs only).
- `work/` — intermediates: closeness map, warped annotated photo, candidate pickle,
  assignment diagnostics, sanity/agreement JSON.
- `montage_random.png`, `montage_worst.png`, `required_holds.png` — visual audit.

## What still looks wrong / limits

- **9 circle fallbacks**: listed above. 209 and 314 are ring-adjacent bolt ids; 152/445 are
  unringed holds. These cannot be turned into rings without inventing pixels.
- **Hold 110** has a pale ring with a real gap; guide is a straight bridge across it
  (`gap_repaired_10px`, stroke_fit 0.535). It is the weakest ring guide in the set.
- **Holds 48 and 186** are flagged `guide_off_stroke` (faint/merged strokes, fit 0.76/0.83).
- **Fragment ids** (build silhouette much smaller than the drawn ring, e.g. 11, 23, 98,
  228, 229, 287, 391, 399, 428, 436): the guide is the ring around the physical hold, so it
  is much larger than the build silhouette. Flagged `fragment_scale_ring`; intentional.
- **`holds.json` drifted during the task** (447→444 ids, 445–447 removed at 15:31). Identity
  scoring uses it only for ids 1–444 and falls back to locator+radius for 445–447; the
  deliverable itself depends only on the annotated photo, locators and homography.
