# Lasso v4 — shared contract

Redesign of spray-wall hold outline detection. Read this before writing anything.

The user's direction, verbatim in substance: the yellow rings they drew do **not** follow the
holds exactly. They are rough guidance — drawn so the user would know which hold is which. What
worked well for them was Photopea's **magnetic lasso** with a few guidance clicks. So: a
lasso/edge-following solve seeded by their rings, not a ring-shaped prior and not another
region-growing method.

## Fix the coordinate spaces (do not guess)

| space | px | file |
|---|---|---|
| annotated photo | 6048 x 8064 | `projects/spraywall.png` (RGBA) |
| original photo | 1773 x 2364 | `scratch/spraywall-research/img/wall.jpg` |
| canonical | 1584 x 2000 | `projects/spraywall-dev/rectified.jpg`, `holds.json`, `wall.svg` |
| HIRES | 3168 x 4000 (2x canonical) | `scratch/spraywall-v3/rectified_hi.png` |

Homography `M` in `scratch/spraywall-v3/homography.json` maps **original** px to canonical px.

    S_ann = 6048 / 1773                    # annotated per original px
    A     = M @ diag(1/S_ann, 1/S_ann, 1)   # annotated -> canonical
    Ah    = diag(2, 2, 1) @ A               # annotated -> HIRES

Verified: a yellow mask warped with `Ah` lands on the hold edges of `rectified_hi.png`. Do not
re-estimate the homography unless you have evidence it is wrong.

## Inputs

- `scratch/outline-research/locators_all.json` — 447 holds:
  `hold_id`, `locator` = (x, y, r) in **HIRES**, `locator_canon` = (x, y, r) canonical,
  `locator_source` = `ring` (324) or `centroid` (123), `radius`, `rgb`.
- `projects/spraywall-dev/holds.json` — the current build: 447 holds, each `d` is the canonical
  SVG path of its silhouette, plus fill/tones/bolts/patches.
- The yellow rings are `#FFED65`-ish in the annotated photo; a rough mask is
  `scratch/spraywall-v3/masks_raw.npz` (`yellow`, tolerance sum|RGB-#FFED65| <= 90 at 6048).
  Tolerance 90 also picks up cream/tan holds — those are **false positives**, filter by shape.

## Environment

    PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3     # cv2 5.1 + numpy 2.4
    /workspace/.venv/bin/python3                             # PIL, no cv2

No PIL inside /tmp/ocvtest's cv2 env is fine — import from PIL directly (it is in the venv).
There is no scipy, no skimage, no pytorch, no GPU, no browser. Write pure numpy/cv2.

## Pipeline shape

1. `guides/` — per-hold **ring guide polygon** (HIRES + canonical), quality flag, fallback circle.
2. `core/` — the lasso solve: edge evidence + closed-path snap, confidence, fallback.
3. `out/` — canonical polygons for all 447 holds, wall SVG/PNG, contact sheets.
4. `eval/` — measurement + visual audit harness, independent of the solver.

## Rules

- Write only inside your assigned scope. Never edit `projects/spraywall-dev/` or another
  teammate's directory. All heavy intermediates go under `scratch/lasso-v4/`.
- Every claim in a report must be measured, not asserted. Keep a reproduce command block.
- Holds that fail are flagged with a reason, never silently shipped. Never invent pixels.
- Do not delete or move existing pipeline files; this is additive until integration.
