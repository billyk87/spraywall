# The four outlining methods, as whole-wall outputs

Documented 2 Dec 2026. Each method outlined every one of the **447 holds** on the wall from the
same input: the user's rough locator ring (or the hold centroid where no ring was usable — 324
ring locators, 123 centroid fallbacks). Nothing below is hand-corrected per hold.

Live switcher: <http://192.168.0.76:8100/> → the **outline** dropdown at the top.

---

## The four outputs

| Method | Shapes drawn | Abstained | Wall file | Image |
|---|---|---|---|---|
| **A** prompt-perturbed consensus | 339 | 108 (24%) | [`walls/wall_A.svg`](../projects/spraywall-dev/walls/wall_A.svg) | [`walls/wall_A.png`](../projects/spraywall-dev/walls/wall_A.png) |
| **B** structure tensor + watershed | 447 | 72 (16%, faded) | [`walls/wall_B.svg`](../projects/spraywall-dev/walls/wall_B.svg) | [`walls/wall_B.png`](../projects/spraywall-dev/walls/wall_B.png) |
| **C** agreement consensus | 216 | 231 (52%, not drawn) | [`walls/wall_C.svg`](../projects/spraywall-dev/walls/wall_C.svg) | [`walls/wall_C.png`](../projects/spraywall-dev/walls/wall_C.png) |
| **D** minimal closed path | 447 | 73 (16%, faded) | [`walls/wall_D.svg`](../projects/spraywall-dev/walls/wall_D.svg) | [`walls/wall_D.png`](../projects/spraywall-dev/walls/wall_D.png) |

How to read the counts:

- **A returns an empty polygon when it abstains**, so its 108 abstentions are holes on the wall.
- **B and D return a polygon even when they abstain.** Those are drawn at 25% opacity, so a faint
  shape means "low confidence" and a hole means "no shape at all". B: 68 of 72 are soft-threshold
  abstentions; D: most of its 73.
- **C abstains by design** when fewer than two of its three cues agree, and draws nothing. On the
  447-hold wall that removes half the wall, which is why it is not a viable outliner — its value
  is the abstention signal.

## Rendering rules (identical for all four)

- Coordinate space: canonical **1584 x 2000**, matching the rectified photo and the app.
- Each hold is one `<path class="hold" data-hold-id="N">` — the polygon *is* the button collider.
- Fill colour is sampled from the photo inside 0.55 x the locator radius (median RGB), so a wall
  is recognisable at a glance and only the *shape* differs between variants.
- Dark panel `#14161c`; kickboard band `#8d8577` from y=1796.
- Abstained-but-drawn shapes carry `fill-opacity="0.25"`.

## What each method is, in one line

- **A** — 10 jittered GrabCut prompts per hold, per-pixel majority vote, one re-prompt round.
  Accepts only on high variant agreement and split-half stability.
- **B** — chromaticity-weighted Lab step fused with a coherence-weighted structure tensor,
  marker-controlled watershed, then fixed-means Chan–Vese polish.
- **C** — three independent cues (Lab k-means, edge closure, radial step); predicts only where at
  least two agree at IoU ≥ 0.55, and abstains otherwise.
- **D** — polar unwrap plus an exact dynamic program for the closed minimal-cost path around the
  locator, then normal-direction boundary snapping.

## Per-method notes from the full-wall run

**A** — 559 s (1.25 s/hold). The reduced ensemble was verified against the calibrated 28-hold run:
19 holds accepted by both, **median shape IoU 0.994** (p10 0.980), only two holds degraded (129,
208 — threshold crossings, not bad shapes). Its own 24-tile spot check: 21 track the hold edge,
101 over-segments onto a green-painted wall panel, 58 and 289 take in a wall wedge. Known caveat:
GrabCut consumes OpenCV's global RNG, so a hold's result depends on call order — repeat-call IoU
0.76–0.85 on ambiguous holds. Whole-pipeline reruns reproduce; individual abstain decisions could
shift if regenerated.

**B** — 51 s (0.115 s/hold). Mean area 1.17x the locator disc, deliberately generous: contracting
to match the A/D consensus made both its agreement and its score against the old outlines worse.
No shape exceeds 2.5x the locator area. Abstains are 12.7% on ring locators versus 25.2% on
centroid fallbacks, so the locator source is the strongest predictor of failure. Weakest shapes
cluster in the chalky upper-left and on centroid-sourced holds (276, 348, 366).

**C** — 26 s. 216 outlined, 231 abstained. Its strict-majority intersection also makes its shapes
systematically ~16% smaller than the hold. The useful artefact is the abstention set: where C
refused, A and D also struggled. Not usable as a wall, useful as triage.

**D** — 84 s. Closest to the A consensus (0.91 IoU on the shared sample), lowest centroid
dispersion, best corner preservation (11.5 sharp vertices vs 5–6 for the others). Caveat carried
from the bake-off: it reads `rgb` and `radius` from the manifest rather than estimating them from
the crop, so it had more colour information than A and C.

## Regenerating

```bash
cd /data/home/Homelab/scratch/outline-research

# C and D are driven directly (their authors have exited); A and B were run by their agents
PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 run_full.py C
PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 run_full.py D

# rebuild the four wall SVGs from whatever results_full.json files exist
PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 run_full.py svg

# render a PNG of any wall
PYTHONPATH=/tmp/svgrender /workspace/.venv/bin/python3 -c \
  "import cairosvg; cairosvg.svg2png(url='../../projects/spraywall-dev/walls/wall_D.svg', write_to='/tmp/d.png', output_width=1100)"
```

Inputs: `locators_all.json` (447 locators). Results: `agent{A,B,C,D}/results_full.json`.
Shared harness: `common.py`; sample-sized bake-off: `sample.json`, `comparison.md`, `compare_grid.png`.

## What the four walls show together

Coverage separates the field before quality does: C loses half the wall, and A leaves a quarter as
holes. B and D both cover everything and agree with each other and with A on the holds they are
confident about. Where they differ is the trade already documented — B runs generous, D runs tight
and keeps corners, A is the most conservative and the most expensive.

The next step that would settle it is not another method: it is your eye on the disagreements.
With ~50 accepted outlines, the four proposals per hold become labelled data at the boundary, and
that is enough to replace all four with a classifier fitted to your judgement.
