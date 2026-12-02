# Outlining the holds — four-way bake-off

28 shared holds, one rough locator each, four independent methods, no ground truth.
Everything below is reproducible from `scratch/outline-research/`.

---

## 1. What the literature suggested, and how it was adapted

| Idea found | Source | How it was used here |
|---|---|---|
| Promptable segmenters tolerate imprecise prompts; perturb the prompt and take a consensus | [SAM-PD](https://arxiv.org/html/2403.04194v1), [NBBOX](https://arxiv.org/abs/2409.09424) | Agent A: 18 jittered FG/BG prompts per hold, per-pixel majority vote. No SAM on this box (no GPU/PyTorch), so GrabCut plays the promptable segmenter |
| Refine a coarse mask by re-prompting from it | [SAMRefiner](https://liner.com/review/samrefiner-taming-segment-anything-model-for-universal-mask-refinement) | Agent A: two re-prompt rounds from the consensus. **Honest result: no measurable gain** — GrabCut converges to a fixed point; it became a convergence check, not a refinement |
| Boundary errors dominate for small objects; refine the boundary band only | [Boundary Adaptation](https://arxiv.org/html/2612.00311v1) | Agent D: normal-direction search ±2.5 px per vertex with outlier rejection |
| Minimal paths / contour completion through weak evidence | [Contour completion & fast marching](https://pmc.ncbi.nlm.nih.gov/articles/PMC3238395/), [Minimal paths](https://www.ceremade.dauphine.fr/~cohen/mypapers/cohenhandbook.pdf) | Agent D: polar unwrap + exact DP for a closed minimal-cost path. This is the direct answer to the gaps that broke every flood-fill |
| Marker-controlled watershed; structure-tensor coherence suppresses isotropic texture | [Watershed for separated objects](https://www.mdpi.com/1424-8220/23/4/1787), [structure tensor coherence](https://www.sciencedirect.com/science/article/pii/S2590123026044683) | Agent B: composite gradient (colour step x coherence), watershed, Chan-Vese polish |
| Agreement / pseudo-labelling from noisy seeds, abstain on disagreement | [Self-training survey](https://arxiv.org/html/2202.12040v6) | Agent C: three independent cues, pairwise IoU agreement, global calibration, abstain below 2 agreeing cues |

## 2. Results

Sample: 28 holds, 3 of them the ones you named (orange 445, red 129, cyan 328), plus dark,
bright, large and small. Locator = your ring where one was usable, hold centroid otherwise
(flagged) — 18 rings, 6 centroid fallbacks, 4 added.

| Agent | outlined | abstained | mean conf | area vs ring | centroid shift | smoothness | corners | ms/hold |
|---|---|---|---|---|---|---|---|---|
| **A** prompt-perturbed consensus | 21/28 | 7 (25%) | 0.97 | 1.01 | 0.11 r | 11.1 | 6.0 | 4 850 |
| **B** structure tensor + watershed | 26/28 | 2 (7%) | 0.74 | 1.19 | 0.11 r | 12.5 | 5.0 | **90** |
| **C** agreement consensus | 17/28 | 11 (39%) | 0.37 | 0.84 | 0.22 r | 29.3 | 6.0 | **70** |
| **D** minimal closed path | 24/28 | 4 (14%) | 0.85 | 0.95 | **0.08 r** | 21.1 | **11.5** | 140 |

Offset-agnostic agreement (measured against the other agents, not the ring):

| Pair | IoU | | Agent | mean IoU | centroid distance from consensus |
|---|---|---|---|---|---|
| A–D | **0.91** | | A | 0.82 | 0.038 r |
| A–B | 0.79 | | D | **0.81** | **0.029 r** |
| B–D | 0.76 | | B | 0.73 | 0.091 r |
| A–C | 0.77 | | C | 0.73 | 0.090 r |
| C–D | 0.77 | | | | |
| B–C | 0.66 | | | | |

**Visual rating on the 10-hold grid** (my judgement, not a metric): A pass 6 / clip 1 / bleed 3;
B pass 6 / bleed 3; C clip 6 (systematically inset) / bleed 0; D pass 8 / clip 1 / bleed 1.

## 3. What each method actually does well and badly

**A — prompt-perturbed consensus.** Highest confidence, best-calibrated area, and it means what
it says. Cost is runtime (4.85 s/hold) and a 25% abstention rate. It failed on the darkest hold by
locking onto the specular highlight, and on locator offsets beyond ~0.5 r. Its best idea was
subtracting the bolt: seeding from a ring at 0.40–0.65 r took the worst over-segmentation from
2.64x to 1.32x.

**B — structure tensor + watershed.** Fast (90 ms) and complete (26/28), but it **inflates by 19%
on average** — it takes in some wall around the hold. The gradient is good; the marker geometry
lets it drift outward. This is the shape that would look "nearly right but slightly fat" to you.

**C — agreement consensus.** The honest one, and the least useful as an outliner: 39% abstention,
and when it does commit it is **16% smaller than the hold** because the strict-majority step
intersects the cues. Its real contribution is the abstention signal — where it abstained, A and D
also struggled. Its measured agreement stats are what told us edge-closure is the weak cue on this
wall (A–B IoU 0.19).

**D — minimal closed path.** Best agreement with A (0.91 IoU), closest to the consensus centre
(0.029 r), and by far the best corner preservation (11.5 sharp vertices vs 5–6 for the others) —
which is exactly what the radial and watershed methods lose. It is the only method that does not
need the contour to be closed, so it is not defeated by the gaps that break everything else.
Its weakness is a tendency to thread flat areas, which its own confidence score flags.

## 4. The finding that matters more than the ranking

**Your locator rings are not centred on the holds.** Measured against the agents' own consensus
outlines on the 17 holds where they agree: centroid offset **median 0.22 r, mean 0.20 r, max
0.41 r**, and the rings are about **8% larger** than the hold (area ratio median 0.84).

I first "measured" this with my own centre estimator and got 0.59 r median — that estimator was
broken (it latched onto neighbours; the visual check showed its crosses on the wall). The numbers
above come from the outlines instead, and they are the ones to trust.

Consequence, and Agent A demonstrated it: any method that requires the shape to *cover the ring
centre* marks a correct outline as wrong when the ring is offset. **The sanity gate is biased and
should not be used to rank methods** — it is reported above for transparency, not as a score.

## 5. Recommendation

1. **Inspect D first.** It agrees most closely with A (0.91), has the closest centroid and keeps
   corners. On your review screen, check blocks and gribbles first — that is where D beats the
   field.
2. **Cross-check with A.** Where A and D agree (91% IoU), accept without review. Where they
   disagree, that is your review queue, sorted by disagreement.
3. **Re-centre before the next pass.** Fit the hold centre from the D/A consensus and use that as
   the locator; it removes a median 0.22 r of systematic bias that every method currently fights.
   This is cheap and helps all four.
4. **Turning your reviews into training data.** Each hold you accept gives (a) a verified centre,
   (b) a verified polygon, and (c) the four agents' proposals for it. That is enough to fit a
   small per-hold boundary classifier: sample points on the winning outline and on the losing
   ones, extract the local patch at each, label inside/outside from your accepted polygon, and
   learn the boundary decision. With 50 accepted holds that is ~15k labelled points. That model
   is then the thing that replaces all four hand-built methods, and it is measured against your
   real judgement rather than a proxy.

## 6. Fairness, and one disagreement worth keeping

**D had more information than the others.** A, B and C were given the locator only; D also read
`rgb` and `radius` from the manifest, which are derived from each hold's own pixels and its
current outline. That is closer to ground truth than a locator, and it is exactly what its
chroma-based evidence model needs. I measured the size of the advantage by estimating plastic
colour independently from a 0.35–0.60 r annulus of the crop: against the manifest value the
median difference is **ΔE 11**, with 16 of 28 holds within a small margin and 4 beyond ΔE 25,
where the annulus is contaminated by an offset ring or a neighbour. So D's lead is real but
bought partly with information the others did not have. Read its 0.91 IoU with A as an upper
bound until a locator-only run exists.

**B disagrees with the consensus on purpose, and may be right.** B sits 19% above the A/D
consensus in area. When it contracted its polygons by 0.5–2 px to match, both agreement and the
comparison against the existing outlines got *worse*, so it kept the generous boundary and said
so. That matters because we already know the old outlines clip — if the consensus is itself
biased small, B's "fat" shapes are the closer ones and A/D are the ones clipping. There is no
ground truth to settle it, which is precisely why your review decides it rather than my table:
look at B specifically on the pale/chalk holds (129, 120, 266), which is where it flags its own
weaknesses and where the consensus is most likely to be short.

## 7. Caveats

- No ground truth exists yet; everything above is agreement between methods plus structural
  checks. Agreement is necessary, not sufficient — two methods can agree on the wrong object.
- 28 holds is a sample, not a census. The abstention sets are what to look at, not the percentages.
- Agents calibrated different things; the area differences reflect that as much as accuracy.
