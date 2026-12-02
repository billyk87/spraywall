# Outlines, round 5: SAM 2 against the photo

2 Dec 2026. Builds on `spraywall-lasso-v4.md`. The ring-guided lasso build stays in the
app as **Lasso · ring-guided (previous)**; the new default is **SAM 2 · photo colours**.

![photo | previous build | this build](img/sam2_before_after.jpg)

## Why

Laid over the clean photo at 2-3x, the lasso outlines were often loose, offset or cut short:
116, 119, 106, 73, 102, 199, 232, 264, 66 and the small dark holds at the bottom (376, 403,
391) had the outline well off the plastic. The audit still rated many of them well, because
the clean photo is heavily textured (chalk halos, sharpening) and there is a strong edge
near almost any line. Edge-following alone was the limit, not the tuning.

## What it does

`pipeline/core/sam_outline.py` runs **SAM 2.1 (hiera-large)** on a crop around every hold
of the clean photo (`clean_hi.png`, the same reference as before), prompted by the previous
outline:

* boxes: the previous outline's box at two paddings, and the ring guide's box;
* points: one positive point at the outline's interior maximum, the interior points of
  neighbouring holds as negatives (each box run with and without them), and a point-only
  prompt so a hold whose previous outline was far too big can still come out tight;
* 3 masks per prompt, about 24 candidates per hold. Each is cleaned (the component on the
  prior, holes filled, thin spurs such as bolt loops trimmed when that costs < 8% of the
  area) and gated (overlap with the prior, area ratio, no overlap with neighbours, not
  touching the crop, not ragged);
* ranking: SAM's own score + agreement with the other surviving candidates + edge strength
  along the boundary − raggedness. The best mask and up to 3 distinct alternatives are kept
  (`pipeline/out/sam_candidates.json`).

Run time is about 90 s for every hold on a 12 GB GPU.

## Review

Every hold whose SAM outline differs from the previous one by IoU < 0.9 (198 holds) was
checked by eye: photo | previous | SAM best | two alternatives. A random 24 of the
0.90-0.95 group were spot-checked too.

* SAM's top mask was kept for 423 holds.
* An alternative was better for 11 (403, 376, 326, 99, 280, 102, 373, 165, 391, 415, 367):
  mostly a shadow blob or a stub of a neighbour on the top mask.
* The 8 holds locked in the review flow (80, 87, 91, 116, 124, 190, 216, 444) are untouched.
* 101, the small insert on the big green volume, keeps its previous outline: every SAM mask
  for it overlaps the volume, so all were gated out.

The choices are code, not hand edits: `pipeline/core/sam_assemble.py` (`PICK_ALT`).

## Two things that were wrong, not just loose

* **117 was outlined on bare wall.** Its outline sat in the gap between 130 and the red/white
  S-shaped hold, and the S-shaped hold itself was never drawn. It was re-prompted round the
  S-shape and now has its three bolts.
* **Two holds were never outlined.** `pipeline/core/sam_find_missing.py` runs SAM's
  automatic mask generator over the whole wall and lists hold-sized objects no outline
  covers. Of ~100 hits, almost all are chalk marks, tick lists and shadows, but two are
  real holds: a green/white hold at (897, 1306), now **448**, and a green/white hold at
  (1250, 761), now **449**. A small orange object at (349, 1059) above 280 was left out:
  too blurred to tell a hold from tape. The scan output is `pipeline/out/missing_candidates.json`.

## Measured

Same audit (`eval/measure.py`, unchanged) on the same clean photo, 444 ring-guided holds:

| | previous (`refined7`) | SAM 2 |
|---|---|---|
| edge support, mean / p50 | 0.929 / 0.972 | **0.953 / 1.000** |
| boundary offset spread (IQR), mean | 1.00 px | **0.75 px** |
| signed offset, p50 | −0.12 px | **0.00 px** |
| self-intersections | 1 | **0** |
| holds failing edge support | 21 | **18** |

SAM masks sat ~0.2 px outside the photo edge (offset p50 +0.19 px), so every SAM outline is
inset by 0.2 px in `sam_assemble.py`; that is what centres the offset. Centroid "fails" rose
from 4 to 11: that check compares the outline with the hand-drawn ring, and the SAM outline
moved onto the real hold (117 is the clearest case). Full report:
`pipeline/eval/report_sam2_clean/`.

## Sprite colours

`eval/colour_error.py` compares the median photo colour inside each hold with the median
rendered colour inside the same outline:

| | previous build | SAM 2 · photo colours | SAM 2 · muted colours |
|---|---|---|---|
| ΔE mean / p50 / p90 | 9.2 / 7.9 / 17.4 | **7.1 / 6.3 / 13.3** | 9.3 / 8.2 / 17.5 |
| chroma, colourful holds (render / photo) | 0.77 | **0.97** | 0.78 |
| chroma, near-grey holds (render vs photo) | 9.7 vs 7.1 | **7.3 vs 6.9** | 9.5 vs 6.9 |

Part of the colour error came from the outlines (a loose outline averages in wall), but most
came from the saturation map (`sat_map.json`), which pulls every colour toward the old
cartoon build's palette. That map also gave grey and white holds a warm, tan cast. The
default build now uses the photo's colours (`build_v4.py` without `--sat-map`). The muted
look is still there as **SAM 2 · muted colours** (`walls/wall_sam_muted.svg`) for anyone who
preferred it.

## Bolts

`pipeline/core/sam_bolts.py` keeps the curated bolts whose centre is inside the new outline
(278 kept; one on 217 now falls 0.5 px outside and is dropped) and adds hand-placed bolts for
117, 448 and 449, which had none: 283 bolts on 275 rebuilt holds; with the locked holds'
own bolts the wall shows 285 bolts on 277 holds (previously 282 on 276).

## Reproduce

```bash
cd pipeline
# clean reference: core/clean_source.py (set ORIG/HOMO/OUT to data/wall.jpg,
# data/homography.json, out/clean; output sha 73296d56... as before)
pip install torch torchvision opencv-python-headless cairosvg \
    "git+https://github.com/facebookresearch/sam2.git"
curl -LO https://dl.fbaipublicfiles.com/segment_anything_2/092824/sam2.1_hiera_large.pt
python3 core/sam_outline.py --ckpt sam2.1_hiera_large.pt      # -> out/sam_candidates_run.json
python3 core/sam_assemble.py                                  # -> out/sam_polygons.json
python3 core/sam_bolts.py                                     # -> out/bolts_sam.json
python3 eval/locators_from_guides.py out/guides.json eval/locators.json
python3 eval/measure.py --polys out/sam_polygons.json --photo out/clean/clean_hi.png \
    --current none --guides out/guides.json --locators eval/locators.json \
    --no-sheets --out eval/report_sam2_clean
cd ../app
python3 build_v4.py --polys ../pipeline/out/sam_polygons.json --photo rectified_clean.jpg \
    --bolts ../pipeline/out/bolts_sam.json --stats ../pipeline/out/build_stats_sam.json \
    --locators ../pipeline/eval/locators.json
python3 build_v4.py --polys ../pipeline/out/sam_polygons.json --photo rectified_clean.jpg \
    --bolts ../pipeline/out/bolts_sam.json --sat-map ../pipeline/out/sat_map.json \
    --svg walls/wall_sam_muted.svg --png walls/wall_sam_muted.png \
    --out /tmp/muted.json --stats /tmp/muted_stats.json --locators ../pipeline/eval/locators.json
```

`sam_assemble.py` reads the committed `out/sam_candidates.json`, which also holds the 117
re-prompt and the two new holds; a fresh `sam_outline.py` run writes
`sam_candidates_run.json` so it doesn't overwrite them.

## Limits

* Still no ground truth: the review was by eye on the photo, and the audit measures edges.
* Dark holds on the dark lower wall are still the weakest (374, 391, 436 are SAM's best
  guess at a blurry silhouette).
* The locked holds keep their old outlines and sprites. 116 in particular now looks
  scribbly next to the rest; unlock it in the review flow if you want SAM's version.
* `test/refine.ui.test.js` fails on this repo before and after this change: the page has
  no element at the line-157 lookup. Not touched here.
