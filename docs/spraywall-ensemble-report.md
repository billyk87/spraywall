# Spray wall outlining — orchestration report

Status as of 2 Dec 2026, 14:10. Covers the four-method bake-off, the ensemble, the macro-hold
investigation, and what is and is not delivered.

Live app: <http://192.168.0.76:8100/>

---

## 1. The problem, in one paragraph

The wall has **447 holds**. The only prior is the user's hand-drawn yellow ring per hold — a
locator, not a shape. Holds are 8–40 px radius in canonical space, so a 2 px boundary error is
5–15 % of the radius and visibly clips or swells a hold. The wall is dark, chalk-hazed, painted
with speckle and graffiti, and carries bolt holes and specular highlights that all look like edges.
Every method below fought the same four things: offsets in the locator, unattached texture, holes
inside the object, and a lack of ground truth to score against.

## 2. What was built

| Artifact | Where | State |
|---|---|---|
| Shared harness (crop, canonical mapping, diagnostics, record format) | `scratch/outline-research/common.py` | done |
| 28-hold stratified sample | `scratch/outline-research/sample.json` | done |
| 447-hold locator list | `scratch/outline-research/locators_all.json` | done |
| Method A full wall (339 shapes) | `scratch/outline-research/agentA/results_full.json` | done |
| Method B full wall (375 + 72 faded) | `scratch/outline-research/agentB/results_full.json` | done |
| Method C full wall (216) | `scratch/outline-research/agentC/results_full.json` | done |
| Method D full wall (374 + 73 faded) | `scratch/outline-research/agentD/results_full.json` | done |
| Bake-off comparison + grid | `scratch/outline-research/comparison.md`, `compare_grid.png` | done |
| Ensemble fusion (tiers + macro recovery) | `scratch/outline-research/build_ensemble.py`, `agentE/results_ensemble.json` | done, macro part unreliable |
| Five wall variants + images | `projects/spraywall-dev/walls/` | done |
| Switcher in the app | `projects/spraywall-dev/index.html` | 4 of 5 wired; Ensemble option **not** added |
| Scribble refine engine | `projects/spraywall-dev/refine_core.py` | **in progress** |

## 3. The four methods

All four ran on the same 447 locators (324 ring, 123 centroid fallback), at native resolution on
padded crops, with uniform parameters and no per-hold overrides.

| | Method | Shapes | Abstain | Area vs locator | Centroid shift | Corners kept | Speed |
|---|---|---|---|---|---|---|---|
| **A** | prompt-perturbed GrabCut consensus | 339 | 108 (24 %) | 1.01× | 0.11 r | 6.0 | 559 s |
| **B** | structure tensor + watershed + Chan–Vese | 375 | 72 (16 %) | 1.19× | 0.11 r | 5.0 | 51 s |
| **C** | three-cue agreement consensus | 216 | 231 (52 %) | 0.84× | 0.22 r | 6.0 | 26 s |
| **D** | minimal closed path (polar DP) | 374 | 73 (16 %) | 0.95× | 0.08 r | **11.5** | 84 s |

Agreement on the shared 28-hold sample: **A–D 0.91 IoU** (highest pair), D lowest centroid
dispersion (0.029 r), D best corner preservation.

What each is actually good at:

- **A** — most conservative and most trustworthy per shape (median IoU 0.994 against its own
  expensive calibration run), but 24 % abstention and 10 GrabCut calls per hold. Its abstentions
  return an *empty* polygon, so they become holes rather than faint shapes.
- **B** — full coverage, fast, deliberately generous envelope. It tested contracting to match the
  consensus and both metrics got worse, so it kept the wider boundary. Weak spots: chalky
  upper-left, and centroid-sourced locators (25 % abstention there vs 12.7 % on rings).
- **C** — not an outliner. On 447 holds it loses half the wall because its strict-majority
  intersection needs two cues to agree; when it does commit it under-sizes by ~16 %. Its value is
  the **abstention signal**: where C refused, A and D also struggled.
- **D** — sharpest corners and tightest agreement with the consensus. Caveat: it read `rgb` and
  `radius` from the manifest rather than estimating from the crop, so it had more colour
  information than A/C. Measured leak: ΔE 11 median between manifest colour and an independent
  annulus estimate. Locator-only rerun was not possible — that sub-agent had exited.

## 4. Ensemble design and result

Fusion is rule-based, per hold, using each method where it is strong:

- **Tier 1 — auto-accept (125 holds).** D and B agree at IoU ≥ 0.75 and C did not abstain.
  Output D's polygon: sharp corners, and corroborated by two other methods.
- **Tier 2 — envelope-guarded (112 holds).** D and B partly agree (0.50–0.75) and the locator is
  a real ring. D's polygon is clipped inside a 1.15× dilation of B, keeping corners crisp without
  bleeding onto wall haze.
- **Tier 3 — flagged for review (210 holds).** Centroid fallbacks, C abstentions, or IoU < 0.50.
  Best available candidate is used and rendered with a **gold outline** so it reads as "check me"
  rather than disappearing into a hole.

`walls/wall_ensemble.svg` — 422 shapes, drawn **descending by area** so a parent hold sits beneath
anything mounted on it.

The tier split is the most useful single number produced here: **roughly half the wall can be
accepted without a human, and the other half announces itself.**

## 5. The macro-hold bug

**Symptom.** A large green volume with two smaller holds mounted on it rendered as the children
only; the parent was missing.

**Root cause — confirmed, and not what it first looked like.** The parent has **no locator**.
The nearest locator to the green volume (canonical 1250, 752) is **74 px away**; the nearest to the
second macro, a pink wishbone volume at (1019, 570), is a 4.6 px-radius centroid fallback that
belongs to the *mounted child*, not the parent. Every method seeds from a locator, so the parent is
never attempted. The area caps and z-order suspicions were real risks but were never reached.

**Secondary causes that would have bitten next**, all addressed:

- **Interior colour sampling.** The wall builder sampled fill colour inside 0.55 × locator radius.
  On a macro whose centre is occupied by a mounted child, that samples the child and bolts — wrong
  colour for the parent. Fixed: macro colour is now sampled from parent pixels only, with child
  polygons masked out.
- **Draw order.** SVG order was insertion order. Now sorted descending by area so parents render
  underneath children and each keeps its own `data-hold-id` collider.

**Recovery implemented, but not yet trustworthy.** `build_ensemble.py` finds uncovered hold-like
regions (local-contrast foreground minus every method's coverage), grows a region from the macro's
own colour while refusing to cross child masks, contours it, and emits it under a new id. Current
state: 3 candidates — the green volume recovered at only **area 981 against a true ~4000**
(under-grown), one **false positive** (id 450, area 25,518, a large dark wall region), and one
plausible. The growth threshold is being dominated by the mounted child's shadow; it should sample
the parent's outer lobe and use a two-sided colour test.

## 6. Interactive refine tool — in progress

The spec: click a hold, draw green "include" and red "exclude" strokes, outline recomputes locally
in < 150 ms, accepted edits accumulate into `ground_truth_verified.json`.

Constraint that shapes the design: the server runs on the host with **bare Python 3.14 — no PIL,
no numpy, no cv2, no pip**. So the solver must be pure standard library on small crops, with the
browser sending raw RGB bytes (the same trick `rebuild_core.py` already uses). The planned solver
is a seeded geodesic region grow with stroke pixels as hard foreground/background seeds and local
Lab models, then contour + Douglas–Peucker back to canonical coordinates.

`refine_core.py` exists and is being written (25 KB, 14:09). **No endpoint, no UI, no
`ground_truth_verified.json` yet.** The Ensemble dropdown option is also missing from
`index.html` — that file was handed to the same sub-agent to avoid write conflicts and it cannot
be messaged mid-run.

## 7. Reproduce

```bash
cd /data/home/Homelab/scratch/outline-research

# C and D are driven directly; A and B were run by their agents
PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 run_full.py C
PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 run_full.py D

# four variant walls + ensemble
PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 run_full.py svg
PYTHONPATH=/tmp/ocvtest /workspace/.venv/bin/python3 build_ensemble.py

# render any wall to PNG
PYTHONPATH=/tmp/svgrender /workspace/.venv/bin/python3 -c \
  "import cairosvg; cairosvg.svg2png(url='../../projects/spraywall-dev/walls/wall_ensemble.svg', write_to='/tmp/e.png', output_width=1100)"
```

## 8. Honest status

**Working:** four full-wall methods, the complete comparison with an offset-agnostic agreement
metric, the ensemble with a defensible three-tier split, five wall variants on disk, the macro bug
diagnosed to root cause with the z-order and colour-sampling components fixed.

**Not working:** macro recovery over-grows or under-grows and produces at least one false positive;
the green volume is only partly recovered. The scribble engine has no endpoint or UI yet. The
Ensemble option is not in the switcher.

**The lesson worth keeping:** the strongest signal in this whole exercise was not any method's
confidence, it was **disagreement**. Where D and B and C all agreed, the outline was almost always
right; where they split, that prediction was usually wrong. That is what the tiering encodes, and
it is also why the scribble tool matters more than another method — it turns disagreement into
labelled data at the boundary, which is the only thing that will actually close the gap.
