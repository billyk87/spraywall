# Outlining the holds — a better method

Design note, 2 Dec 2026. Nothing implemented yet; this is the approach I'd build.

---

## 1. What is wrong with the current method

Five faults, in the order they matter.

1. **Registration is assumed, not measured.** The rectification quad was picked in 1773-px
   space, then scaled by 3.4112 to warp the 6048-px annotated image. Any difference between the
   annotated file and a clean 3.4112x upscale — a crop of a few pixels, a slightly different
   upscale kernel — becomes a **global offset** that shifts every single outline. That is very
   likely what "alignment is not exact" is. Every later stage inherits it, and no amount of
   better segmentation can recover, because the target itself is in the wrong place.
2. **The yellow ring is used as a shape prior.** It is a *locator* that the author drew roughly:
   sometimes tight, sometimes 30% wide, occasionally cutting the hold. Seeding GrabCut and the
   colour models from the ring puts its error into the answer.
3. **The colour models are built from the wrong place.** The "wall" model comes from an annulus
   around the ring. Where the ring is offset, that annulus samples the hold itself, so the
   segmentation's notion of hold-vs-wall is inverted locally.
4. **Shadow is treated as hold.** Holds sit on a dark wall and cast a soft shadow. A
   colour-distance test cannot separate "hold" from "shadow on wall" when both are dark, which
   is exactly the swelling failure.
5. **Fitting enforces a family rather than following the evidence.** Choosing rect/ellipse/poly
   and then snapping to it regularises, but a gribble that is not an ellipse gets rounded, and a
   block whose corner falls between two radial rays gets its corner shaved.

## 2. The core change

**Measure the registration first, then let each hold's own outline be decided by fused,
independent evidence, and only accept a shape that passes three tests.**

Concretely, three principles:

- **The ring decides *where to look*, never *what shape***. It is a search window: centre ± 1.8 r.
- **Nothing is invented.** Instead of inpainting the drawn strokes (which fabricates pixels
  right next to every hold, where the edge we need lives), mark stroke pixels **unknown** and
  exclude them from every model and every fit. Two images: a clean one for display, and a masked
  one for extraction.
- **Every hold carries a confidence and a reason**, and holds that fail are queued for the human
  rather than silently shipped.

## 3. The pipeline

### Layer 0 — Registration (do this before anything else)

Two stages, both measured.

**0a. Fiducial corners at full resolution.** Re-pick the wall's four corners *on the annotated
6048 image*, not by scaling old numbers: the wall's top edge, the kickboard's top line, the left
edge and the right step are all visible at that resolution. Cross-check with the panel seams,
which must come out vertical after the warp; a seam that leans by more than ~0.5° means the quad
is wrong.

**0b. Chamfer alignment against the holds themselves.** Take 60–80 of the largest holds with
high-confidence outlines. For each, sample its boundary at 1-px spacing. Build a distance
transform of the image's strong edges. Fit a 4-DoF transform (scale, tx, ty, small rotation) that
minimises the mean distance from sampled boundary points to the nearest image edge. This uses the
whole wall as one fiducial and converges in a few iterations.

Report and store: `registration.json` with the transform and the residual in px. **If the
residual is above ~1.5 px, stop and fix the source, don't proceed.** This one number is what
makes "alignment is not exact" a measurable claim instead of an impression.

### Layer 1 — Per-hold evidence (three independent candidates, fused)

Inside the search window, for every hold:

**(a) Region growing from the core.** Seed colour = median Lab of the central 40% of the ring.
Grow with a colour distance threshold, 4-connected, constrained to the window, hole-filled.

**(b) Radial step profile.** 128 rays from the centroid. Along each ray sample the image at
0.25-px steps; find the strongest *signed* transition hold→wall (not just any gradient), refine
the crossing with a parabola fit to the gradient magnitude for sub-pixel accuracy.

**(c) Three-class colour separation.** k-means with k=3 in Lab over the window: plastic, wall,
shadow. Pixels landing in the shadow class are **not** hold, which kills the swelling failure at
its root rather than by an area cap.

**Fusion.** For each of the 128 angles, take the candidate radii that agree within 2 px and use
their median; drop rays where the three disagree (those are the genuinely ambiguous directions:
occlusion, chalk, a neighbouring hold). A ray is "reliable" if at least two candidates agree.

Then the rule that keeps corners: **angles where the fused radius changes sharply are corner
candidates**. They are kept as exact vertices; straight edges are drawn between them.

### Layer 2 — Fitting, with corners protected

Fit a closed spline to the reliable boundary points by minimising

    E = Σ w_i · d(p_i, boundary)²  +  λ Σ ‖p″‖²  +  μ (Area − Area_prior)²

where `d` is distance to the fused points, the second term penalises curvature (holds have no
high-frequency wiggle — this is what removes lumpiness), and the third keeps area near the ring's
interior as a weak sanity term. Corner vertices are pinned (infinite weight) during the fit.

Family classification still helps, but as a *choice of regulariser*, not a cage: if the boundary
points are consistent with a rectangle (high convexity, four pinned corners, straight edges), use
a rect with fitted corner radii; otherwise use the spline. The difference from now: the rectangle
is chosen because the evidence looks rectangular, not because it was tried by default.

### Layer 3 — Acceptance, per hold

A hold is auto-accepted only if all three pass:

| Test | Measure | Threshold |
|---|---|---|
| Edge support | share of boundary within 1.5 px of a strong gradient | ≥ 0.90 |
| Two-sided colour | inside is hold-coloured, outside is wall or shadow | clip and swell each < 0.10 |
| Shape plausibility | curvature bounded, one component, area within 0.6–1.7× ring interior | must pass |

Holds that pass are written; the rest go to a `needs_review` queue that the existing review UI
already walks, worst-first. Every hold stores *why* it passed or failed, so a later run can be
compared against it.

### Layer 4 — Using the human approvals (your ~50, then the rest)

Approved outlines are the ground truth. Three uses, in order of payoff:

1. **Recalibrate registration (0b).** With 50 approved outlines, the chamfer fit is extremely
   reliable. This is the direct fix for the alignment problem, and it improves *every* hold at
   once — including the ones already looking right.
2. **Learn the systematic bias.** Compare approved outlines against what the algorithm produced:
   per hold family (rect / ellipse / gribble), per position (edges of the wall are worse), per
   tone (dark holds swell). If there is a consistent offset — say the algorithm runs 1.4 px small
   on dark holds — apply that correction as a prior to the unreviewed holds.
3. **Train the acceptance test.** The approved/corrected split is a labelled set. Fit a small
   classifier on the Layer-3 features so the accept threshold is chosen on evidence rather than
   by me picking 0.90.

Locked holds are never modified. They are used only as calibration targets.

### Layer 5 — Batch verification

- The two-sided audit already in `scripts/overlay_check.py` (swell / clip) as the regression gate.
- A new **offset map**: for every hold, the mean vector from generated boundary to the nearest
  strong edge. A global bias shows as a coherent field of arrows; local errors show as scattered
  ones. This is the picture that tells you whether registration is right at a glance.
- Same-hold contact sheets at 2× and 4×, so builds can be compared like-for-like.

## 4. What I would stop doing

- Stop deriving anything from the ring's *shape*. Locator only.
- Stop inpainting near holds. Mark strokes unknown and exclude them instead.
- Stop choosing a shape family and forcing the data into it. Evidence first, regulariser second.
- Stop shipping unattended. Anything failing Layer 3 waits for a human, which is already built.

## 5. Build order

| Step | Work | Why first |
|---|---|---|
| 1 | Layer 0a + 0b: re-pick corners at full res, chamfer-fit, store residual | Everything downstream is measured against this |
| 2 | Two-image source (clean for display, stroke-masked for extraction) | Removes invented pixels at the edges |
| 3 | Layer 1 fused evidence + Layer 2 corner-preserving fit | The actual accuracy gain |
| 4 | Layer 3 acceptance + `needs_review` queue | Makes the result trustworthy rather than hopeful |
| 5 | Layer 4 calibration from approved outlines | Turns your 50 into the rest |

Steps 1–2 are quick and should be done before any re-run. Steps 3–4 are the substantive work.
Step 5 waits for your reviews.

## 6. The one check that decides whether this is working

After step 1, render the offset map. If the arrows are short and random, registration is right
and any remaining error is per-hold, which steps 3–4 address. If they all point the same way,
the source mapping is still wrong and nothing else is worth doing until it isn't.
